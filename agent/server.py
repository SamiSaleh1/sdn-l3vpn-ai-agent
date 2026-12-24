"""MCP server: the tools that the AI agent uses to look at the network.

Every tool only reads, or tries a change without applying it (propose_change).
No function that changes a router or a VPN service is imported here.
The agent starts this program and talks to it through its standard input and output.

Settings: the variables of controller/gnmi.py, and
SDN_CONTROLLER_URL  address of the controller (default: http://127.0.0.1:8000)
"""
import json
import os
import urllib.error
import urllib.request
from collections.abc import Callable
from typing import Annotated, Any, Literal

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import BaseModel, Field

from controller.api import INVENTORY, SERVICES_URL
from controller.dryrun import without_modules
from controller.gnmi import RouterError
from controller.gnmi import read as gnmi_read
from controller.model import SERVICE, InvalidRequest, change_value, load_model

Router = Literal["pe1", "pe2", "p"]
Name = Annotated[str, Field(pattern=r"^[a-z][a-z0-9-]{0,31}$")]
Instance = Annotated[
    str,
    Field(
        pattern=r"^[a-z][a-z0-9-]{0,31}$",
        description="The vpn-id of a VPN, or 'default' for the operator's own network",
    ),
]
CONTROLLER_SECONDS = 90
MAX_ROUTES = 100

INTERFACE_FIELDS = ("admin-state", "oper-state", "oper-down-reason", "last-change")
BGP_FIELDS = (
    "admin-state", "session-state", "last-state", "last-event", "last-established",
    "peer-as", "peer-group", "peer-type",
)  # fmt: skip
FAMILY_FIELDS = (
    "afi-safi-name", "admin-state", "oper-state",
    "received-routes", "active-routes", "rejected-routes", "sent-routes",
)  # fmt: skip
NOTIFICATION_FIELDS = (
    "last-notification-time", "last-notification-error-code", "last-notification-error-subcode",
)  # fmt: skip
ROUTE_FIELDS = ("ipv4-prefix", "route-type", "route-owner", "active", "metric", "preference")


def clean(value: object) -> object:
    """Remove what the language model does not need: module names, and any login data."""
    if isinstance(value, dict):
        members = {without_modules(name): child for name, child in value.items()}
        return {name: clean(child) for name, child in members.items() if name != "authentication"}
    if isinstance(value, list):
        return [clean(child) for child in value]
    return without_modules(value)


class ServiceChange(BaseModel):
    path: str = Field(
        description="Path of an existing value in the answer of get_vpn_service. A list entry is chosen "
        "with its identifier, for example: vpn-nodes/vpn-node=pe1/vpn-network-accesses/"
        "vpn-network-access=ce1/routing-protocols/routing-protocol=bgp/bgp/peer-as"
    )
    new_value: Any = Field(description="The value to write there, with the same JSON type as the old one")


def pick(value: dict, fields: tuple[str, ...]) -> dict:
    return {name: value[name] for name in fields if name in value}


def read_controller(path: str) -> dict:
    return _ask_controller(path)


def try_change(vpn_id: str, service: dict) -> dict:
    """Ask the controller for a dry run: this address never changes anything."""
    return _ask_controller(f"/vpn-service={vpn_id}/dry-run", json.dumps({SERVICE: [service]}).encode())


def _ask_controller(path: str, body: bytes | None = None) -> dict:
    """Without a body, the request is a GET. With a body, it is a POST."""
    url = os.environ.get("SDN_CONTROLLER_URL", "http://127.0.0.1:8000") + SERVICES_URL + path
    try:
        with urllib.request.urlopen(url, body, timeout=CONTROLLER_SECONDS) as answer:
            return json.load(answer)
    except urllib.error.HTTPError as err:
        if err.code == 404:
            raise ToolError("The controller does not know this VPN service") from err
        raise ToolError(f"The controller answered with the error {err.code}: {reason_of(err)}") from err
    except (OSError, ValueError) as err:
        raise ToolError(f"The controller cannot be read: {err}") from err


def reason_of(err: urllib.error.HTTPError) -> str:
    try:
        return json.load(err)["ietf-restconf:errors"]["error"][0]["error-message"]
    except (OSError, ValueError, LookupError, TypeError):
        return "no explanation"


def make_proposal(
    vpn_id: str, reason: str, changes: list[tuple[str, Any]], read_services: Callable, try_service: Callable
) -> tuple[dict, dict]:
    """Make the dry run of a correction. Return its result, and the new service."""
    model = load_model()
    service = read_services(f"/vpn-service={vpn_id}")[SERVICE][0]
    service.pop("status", None)
    service_changes = []
    try:
        for path, new in changes:
            old, service = change_value(model, service, path, new)
            service_changes.append({"path": path, "now": old, "new": new})
    except InvalidRequest as err:
        raise ToolError(f"The proposal is not correct: {err}") from err
    routers = try_service(vpn_id, service)["routers"]
    refused = [answer["reason"] for answer in routers.values() if not answer["accepted"]]
    if refused:
        raise ToolError(f"The dry run failed, a router would refuse: {'; '.join(refused)}")
    differences = {pe: answer["differences"] for pe, answer in routers.items() if answer["differences"]}
    if not differences and all(change["now"] == change["new"] for change in service_changes):
        raise ToolError("This proposal changes nothing: the routers already have this configuration")
    proposal = {
        "vpn-id": vpn_id,
        "reason": reason,
        "service-changes": service_changes,
        "router-changes": differences,
        "dry-run": "Every router would accept. Nothing is applied",
    }
    return proposal, service


def create_server(
    read: Callable = gnmi_read, read_services: Callable = read_controller, try_service: Callable = try_change
) -> MCPServer:
    """Create the server. The tests replace the three functions with simulated ones."""
    server = MCPServer("sdn-network-reader", log_level="WARNING")
    inventory = json.loads(INVENTORY.read_text(encoding="utf-8"))
    # The P router carries no VPN, so the controller does not know it.
    addresses = {name: router["address"] for name, router in inventory.items()} | {"p": "clab-sdn-p"}
    tool = server.tool(annotations=ToolAnnotations(read_only_hint=True), structured_output=False)

    def get(router: str, path: str, config_only: bool = False) -> dict | None:
        """Read one object of a router, or return None if the router does not have it."""
        try:
            values = read(addresses[router], [path], config_only=config_only)
        except RouterError as err:
            raise ToolError(f"{router} cannot be read: {err}") from err
        return clean(values[0]) if values else None

    def instance_config(router: str, instance: str) -> dict:
        config = get(router, f"/network-instance[name={instance}]", config_only=True)
        if not config:
            raise ToolError(f"{router} has no network instance named {instance}")
        return config

    def names(config: dict, kind: str) -> list[str]:
        return [entry["name"] for entry in config.get(kind, [])]

    def ports(config: dict) -> list[str]:
        """ethernet-1/1.0 is the subinterface 0 of the interface ethernet-1/1."""
        return list(dict.fromkeys(name.rpartition(".")[0] for name in names(config, "interface")))

    @tool
    def list_vpn_services() -> dict:
        """List the VPN services that the controller manages, with their state.

        op-up: the VPN works on its routers. op-down: a router reports a problem.
        op-unknown: a router does not answer.
        """
        services = read_services("")["ietf-l3vpn-ntw:vpn-services"]["vpn-service"]
        return {
            "services": [
                {
                    "vpn-id": service["vpn-id"],
                    "customer-name": service.get("customer-name"),
                    "state": service["status"]["oper-status"]["status"].split(":")[-1],
                    "routers": [node["ne-id"] for node in service["vpn-nodes"]["vpn-node"]],
                }
                for service in services
            ]
        }

    @tool
    def get_vpn_service(vpn_id: Name) -> dict:
        """Read one VPN service as it was requested (RFC 9182 format).

        This is what the routers should have: interfaces, addresses, AS numbers, route targets.
        """
        return read_services(f"/vpn-service={vpn_id}")[SERVICE][0]

    @tool
    def get_interfaces(router: Router, network_instance: Instance) -> dict:
        """Read the state of the interfaces of one network instance of a router."""
        config = instance_config(router, network_instance)
        result = {}
        for name in ports(config):
            state = get(router, f"/interface[name={name}]") or {}
            subinterfaces = [
                {"index": sub.get("index")}
                | pick(sub, INTERFACE_FIELDS)
                | {"ipv4": [a.get("ip-prefix") for a in sub.get("ipv4", {}).get("address", [])]}
                for sub in state.get("subinterface", [])
            ]
            result[name] = pick(state, INTERFACE_FIELDS) | {"subinterfaces": subinterfaces}
        for name in names(config, "vxlan-interface"):
            path = f"/network-instance[name={network_instance}]/vxlan-interface[name={name}]"
            result[name] = pick(get(router, path) or {}, INTERFACE_FIELDS)
        return {"interfaces": result}

    @tool
    def get_bgp_neighbors(router: Router, network_instance: Instance) -> dict:
        """Read the BGP sessions of one network instance of a router.

        In a VPN, the neighbors are the customer's routers. In 'default', they are the other PEs.
        A session works only in the state 'established'.
        """
        bgp = instance_config(router, network_instance).get("protocols", {}).get("bgp")
        if not bgp:
            return {"neighbors": {}, "note": "BGP is not configured in this network instance"}
        result = {}
        for address in [entry["peer-address"] for entry in bgp.get("neighbor", [])]:
            path = f"/network-instance[name={network_instance}]/protocols/bgp/neighbor[peer-address={address}]"
            state = get(router, path) or {}
            result[address] = pick(state, BGP_FIELDS) | {
                "local-as": bgp.get("autonomous-system"),
                "address-families": [pick(family, FAMILY_FIELDS) for family in state.get("afi-safi", [])],
                "last-notification-sent": pick(state.get("sent-messages", {}), NOTIFICATION_FIELDS),
                "last-notification-received": pick(state.get("received-messages", {}), NOTIFICATION_FIELDS),
            }
        return {"bgp-admin-state": bgp.get("admin-state", "enable"), "neighbors": result}

    @tool
    def get_routes(router: Router, network_instance: Instance) -> dict:
        """Read the IPv4 routing table of one network instance of a router."""
        instance_config(router, network_instance)
        table = get(router, f"/network-instance[name={network_instance}]/route-table") or {}
        next_hops = {entry.get("index"): entry for entry in table.get("next-hop", [])}
        groups = {
            entry.get("index"): [
                pick(next_hops.get(hop.get("next-hop"), {}), ("type", "ip-address", "subinterface"))
                for hop in entry.get("next-hop", [])
            ]
            for entry in table.get("next-hop-group", [])
        }
        routes = table.get("ipv4-unicast", {}).get("route", [])
        result = {
            "routes": [
                pick(route, ROUTE_FIELDS) | {"next-hops": groups.get(route.get("next-hop-group"), [])}
                for route in routes[:MAX_ROUTES]
            ]
        }
        if len(routes) > MAX_ROUTES:
            result["note"] = f"Only the first {MAX_ROUTES} of {len(routes)} routes are shown"
        return result

    @tool
    def get_configuration(router: Router, network_instance: Instance) -> dict:
        """Read the configuration of one network instance and of the objects that it uses.

        The objects are its interfaces, its VXLAN interfaces and its BGP export policies.
        null means that the configuration uses an object that does not exist.
        """
        config = instance_config(router, network_instance)
        paths = [f"/interface[name={name}]" for name in ports(config)]
        for name in names(config, "vxlan-interface"):
            tunnel, _, index = name.rpartition(".")
            paths.append(f"/tunnel-interface[name={tunnel}]/vxlan-interface[index={index}]")
        policies = {
            policy
            for group in config.get("protocols", {}).get("bgp", {}).get("group", [])
            for policy in group.get("export-policy", [])
        }
        paths += [f"/routing-policy/policy[name={name}]" for name in sorted(policies)]
        used = {path: get(router, path, config_only=True) for path in paths}
        return {f"/network-instance[name={network_instance}]": config} | used

    @tool
    def propose_change(vpn_id: Name, reason: str, changes: list[ServiceChange]) -> dict:
        """Propose a correction of one VPN service. NOTHING IS APPLIED: an engineer decides later.

        The controller checks the proposal and makes a dry run: it shows what would change on each
        router, and each router says if it would accept.

        changes: the values to change in the service. Use an empty list if the service is right but
        a router does not have what the service asks for: the controller then proposes to write the
        service on the routers again.
        """
        values = [(change.path, change.new_value) for change in changes]
        return make_proposal(vpn_id, reason, values, read_services, try_service)[0]

    return server


if __name__ == "__main__":
    create_server().run()
