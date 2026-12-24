"""HTTP API of the controller, with RESTCONF-style URLs (RFC 8040).

Start it with: uvicorn --factory controller.api:create_app
"""
import json
import os
import threading
from collections.abc import Callable
from pathlib import Path

from fastapi import Depends, FastAPI, Request, Response
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from controller.checks import Conflict, check_conflicts, check_service
from controller.deploy import Change, DeployError, deploy
from controller.dryrun import dry_run
from controller.gnmi import RouterError
from controller.gnmi import read as gnmi_read
from controller.gnmi import send as gnmi_send
from controller.jsonrpc import validate as router_validate
from controller.model import SERVICE, InvalidRequest, load_model, read_service
from controller.srlinux import paths_to_delete, state_paths, translate
from controller.store import Store

SERVICES_URL = "/restconf/data/ietf-l3vpn-ntw:l3vpn-ntw/vpn-services"
INVENTORY = Path(__file__).parent / "inventory.json"
WEB = Path(__file__).parent / "web"


class YangJSON(JSONResponse):
    media_type = "application/yang-data+json"


class RestconfError(Exception):
    def __init__(self, code: int, tag: str, message: str) -> None:
        self.code, self.tag, self.message = code, tag, message


async def json_body(request: Request) -> object:
    try:
        return json.loads(await request.body())
    except ValueError as err:
        raise RestconfError(400, "malformed-message", f"The body is not correct JSON: {err}") from err


def deploy_error(err: DeployError) -> RestconfError:
    if err.uncertain:
        routers = ", ".join(err.uncertain)
        return RestconfError(500, "rollback-failed", f"{err}. Check the configuration of: {routers}")
    return RestconfError(500, "operation-failed", f"{err}. The change is undone on every router, in 2 minutes at most")


def create_app(
    db_path: str | None = None,
    send: Callable = gnmi_send,
    read: Callable = gnmi_read,
    validate: Callable = router_validate,
) -> FastAPI:
    """Create the application. The tests replace the last three with simulated routers."""
    app = FastAPI(title="SDN controller: L3VPN services", default_response_class=YangJSON)
    model = load_model()
    inventory = json.loads(INVENTORY.read_text(encoding="utf-8"))
    store = Store(db_path or os.environ.get("SDN_DB", "sdn.db"))
    writing = threading.Lock()  # one change at a time

    @app.exception_handler(RestconfError)
    def restconf_error(_: Request, err: RestconfError) -> YangJSON:
        error = {"error-type": "application", "error-tag": err.tag, "error-message": err.message}
        return YangJSON({"ietf-restconf:errors": {"error": [error]}}, err.code)

    def find(vpn_id: str) -> dict:
        row = store.get(vpn_id)
        if row is None:
            raise RestconfError(404, "invalid-value", f"No VPN service named {vpn_id}")
        return row

    def with_status(row: dict) -> dict:
        """Return the stored service with its status, read from the routers."""
        status = "op-up"
        try:
            for pe, paths in state_paths(row["body"]).items():
                values = read(inventory[pe]["address"], paths)
                if len(values) != len(paths) or any(v not in ("up", "established") for v in values):
                    status = "op-down"
        except RouterError:
            status = "op-unknown"  # a router does not answer
        return {**row["body"], "status": {"oper-status": {"status": f"ietf-vpn-common:{status}"}}}

    def checked(body: object, vpn_id: str | None = None) -> dict:
        """Return the service of a request, once it has passed every check of the controller."""
        try:
            service = read_service(model, body)
            check_service(service, inventory)
        except InvalidRequest as err:
            raise RestconfError(400, "invalid-value", str(err)) from err
        if vpn_id not in (None, service["vpn-id"]):
            raise RestconfError(400, "invalid-value", f"The vpn-id must stay {vpn_id}")
        return service

    def refuse_conflicts(service: dict) -> None:
        others = [row["body"] for row in store.all() if row["vpn_id"] != service["vpn-id"]]
        try:
            check_conflicts(service, others)
        except Conflict as err:
            raise RestconfError(409, "in-use", str(err)) from err

    def modification(row: dict, service: dict) -> dict[str, Change]:
        """Return the change of each PE that uses the old or the new version of a service."""
        old, new = translate(row["body"], row["vni"]), translate(service, row["vni"])
        changes = {}
        for pe in old | new:
            before, after = old.get(pe, {}), new.get(pe, {})
            changes[pe] = Change(
                inventory[pe]["address"],
                replace=after,
                delete=[path for path in paths_to_delete(before) if path not in after],
                undo_replace=before,
                undo_delete=[path for path in paths_to_delete(after) if path not in before],
            )
        return changes

    @app.get(SERVICES_URL)
    def list_services() -> YangJSON:
        services = [with_status(row) for row in store.all()]
        return YangJSON({"ietf-l3vpn-ntw:vpn-services": {"vpn-service": services}})

    @app.get(SERVICES_URL + "/vpn-service={vpn_id}")
    def read_one(vpn_id: str) -> YangJSON:
        return YangJSON({SERVICE: [with_status(find(vpn_id))]})

    @app.post(SERVICES_URL, status_code=201)
    def create_service(body: object = Depends(json_body)) -> Response:
        service = checked(body)
        name = service["vpn-id"]
        with writing:
            if store.get(name):
                raise RestconfError(409, "resource-denied", f"{name} already exists")
            refuse_conflicts(service)
            # Saved first, so that a service on the routers is always known here.
            vni = store.add(service)
            if vni is None:
                raise RestconfError(409, "resource-denied", "No VNI is free")
            changes = {
                pe: Change(inventory[pe]["address"], replace=config, undo_delete=paths_to_delete(config))
                for pe, config in translate(service, vni).items()
            }
            try:
                deploy(changes, send)
            except DeployError as err:
                if not err.uncertain:
                    store.delete(name)
                raise deploy_error(err) from err
        return Response(status_code=201, headers={"Location": f"{SERVICES_URL}/vpn-service={name}"})

    @app.put(SERVICES_URL + "/vpn-service={vpn_id}", status_code=204)
    def replace_service(vpn_id: str, body: object = Depends(json_body)) -> Response:
        """Replace a service. With the same content, it corrects routers that were changed by hand."""
        service = checked(body, vpn_id)
        with writing:
            row = find(vpn_id)
            refuse_conflicts(service)
            try:
                deploy(modification(row, service), send)
            except DeployError as err:
                raise deploy_error(err) from err
            store.update(service)
        return Response(status_code=204)

    @app.post(SERVICES_URL + "/vpn-service={vpn_id}/dry-run")
    def try_service(vpn_id: str, body: object = Depends(json_body)) -> JSONResponse:
        """Make every check of a replacement and show its effect. Nothing is changed or saved."""
        service = checked(body, vpn_id)
        with writing:
            row = find(vpn_id)
            refuse_conflicts(service)
            try:
                routers = dry_run(modification(row, service), read, validate)
            except RouterError as err:
                raise RestconfError(500, "operation-failed", f"The dry run is not complete: {err}") from err
        return JSONResponse({"routers": routers})

    @app.delete(SERVICES_URL + "/vpn-service={vpn_id}", status_code=204)
    def delete_service(vpn_id: str) -> Response:
        with writing:
            row = find(vpn_id)
            changes = {
                pe: Change(inventory[pe]["address"], delete=paths_to_delete(config), undo_replace=config)
                for pe, config in translate(row["body"], row["vni"]).items()
            }
            try:
                deploy(changes, send)
            except DeployError as err:
                raise deploy_error(err) from err
            store.delete(vpn_id)
        return Response(status_code=204)

    @app.get("/", include_in_schema=False)
    def web_page() -> FileResponse:
        return FileResponse(WEB / "index.html")

    app.mount("/web", StaticFiles(directory=WEB))
    return app
