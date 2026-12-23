"""HTTP API of the controller, with RESTCONF-style URLs (RFC 8040).

Start it with: uvicorn --factory controller.api:create_app
"""
import json
import os
import threading
from pathlib import Path

from fastapi import Depends, FastAPI, Request, Response
from fastapi.responses import JSONResponse

from controller.checks import Conflict, check_conflicts, check_service
from controller.model import SERVICE, InvalidRequest, load_model, read_service
from controller.store import Store

SERVICES_URL = "/restconf/data/ietf-l3vpn-ntw:l3vpn-ntw/vpn-services"
INVENTORY = Path(__file__).parent / "inventory.json"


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


def with_status(row: dict) -> dict:
    """Return the stored service with its read-only status."""
    return {**row["body"], "status": {"oper-status": {"status": f"ietf-vpn-common:{row['status']}"}}}


def create_app(db_path: str | None = None) -> FastAPI:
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

    @app.get(SERVICES_URL)
    def list_services() -> YangJSON:
        services = [with_status(row) for row in store.all()]
        return YangJSON({"ietf-l3vpn-ntw:vpn-services": {"vpn-service": services}})

    @app.get(SERVICES_URL + "/vpn-service={vpn_id}")
    def read_one(vpn_id: str) -> YangJSON:
        return YangJSON({SERVICE: [with_status(find(vpn_id))]})

    @app.post(SERVICES_URL, status_code=201)
    def create_service(body: object = Depends(json_body)) -> Response:
        try:
            service = read_service(model, body)
            check_service(service, inventory)
        except InvalidRequest as err:
            raise RestconfError(400, "invalid-value", str(err)) from err
        name = service["vpn-id"]
        with writing:
            if store.get(name):
                raise RestconfError(409, "resource-denied", f"{name} already exists")
            try:
                check_conflicts(service, [row["body"] for row in store.all()])
            except Conflict as err:
                raise RestconfError(409, "in-use", str(err)) from err
            # No router is configured yet, so the service is down.
            if store.add(service, "op-down") is None:
                raise RestconfError(409, "resource-denied", "No VNI is free")
        return Response(status_code=201, headers={"Location": f"{SERVICES_URL}/vpn-service={name}"})

    @app.delete(SERVICES_URL + "/vpn-service={vpn_id}", status_code=204)
    def delete_service(vpn_id: str) -> Response:
        with writing:
            find(vpn_id)
            store.delete(vpn_id)
        return Response(status_code=204)

    return app
