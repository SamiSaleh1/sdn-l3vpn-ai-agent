"""Checks that YANG cannot do: they need the inventory or the other services."""
import re
from collections.abc import Iterator
from ipaddress import ip_address, ip_interface

from controller.model import InvalidRequest


class Conflict(Exception):
    """The request is correct but uses something another VPN already uses."""


def accesses(service: dict) -> Iterator[tuple[str, dict]]:
    """Yield (PE name, network access) for each customer link of a service."""
    for node in service["vpn-nodes"]["vpn-node"]:
        for access in node["vpn-network-accesses"]["vpn-network-access"]:
            yield node["ne-id"], access


def interfaces(service: dict) -> set[tuple[str, str]]:
    return {(pe, access["interface-id"]) for pe, access in accesses(service)}


def profiles(service: dict) -> list[dict]:
    return service["vpn-instance-profiles"]["vpn-instance-profile"]


def route_targets(service: dict) -> set[str]:
    return {
        rt["route-target"]
        for profile in profiles(service)
        for family in profile["address-family"]
        for target in family["vpn-targets"]["vpn-target"]
        for rt in target["route-targets"]
    }


def _only(items: list, what: str) -> dict:
    if len(items) != 1:
        raise InvalidRequest(f"{what}: exactly one entry is supported")
    return items[0]


def _check_link(pe: str, access: dict) -> None:
    where = f"{pe} {access['interface-id']}"
    ipv4 = access["ip-connection"]["ipv4"]
    local = ip_interface(f"{ipv4['local-address']}/{ipv4['prefix-length']}")
    customer = ip_address(_only(ipv4["address"], f"{where}: address")["customer-address"])
    if customer not in local.network:
        raise InvalidRequest(f"{where}: {customer} is not in the network {local.network}")
    if customer == local.ip:
        raise InvalidRequest(f"{where}: the PE and the customer have the same address")
    if local.network.prefixlen < 31:
        reserved = {local.network.network_address, local.network.broadcast_address}
        if reserved & {local.ip, customer}:
            raise InvalidRequest(f"{where}: the first and last addresses of {local.network} cannot be used")
    routing = _only(access["routing-protocols"]["routing-protocol"], f"{where}: routing-protocol")
    if "bgp" in routing:
        used = routing["bgp"]["neighbor"]
    else:
        static = routing.get("static", {}).get("cascaded-lan-prefixes", {})
        used = [route["next-hop"] for route in static.get("ipv4-lan-prefixes", [])]
    for address in used:
        if address != str(customer):
            raise InvalidRequest(f"{where}: {address} is not the customer address {customer}")


def check_service(service: dict, inventory: dict) -> None:
    """Check one service alone. Raise InvalidRequest if something is wrong."""
    name = service["vpn-id"]
    if not re.fullmatch(r"[a-z][a-z0-9-]{0,31}", name) or name in ("default", "mgmt"):
        raise InvalidRequest(
            "vpn-id must start with a letter and contain only a-z, 0-9 and '-' "
            "(32 characters at most); 'default' and 'mgmt' are reserved"
        )
    for profile in profiles(service):
        kinds = {
            target["route-target-type"]
            for family in profile["address-family"]
            for target in family["vpn-targets"]["vpn-target"]
        }
        if "both" not in kinds and kinds != {"import", "export"}:
            raise InvalidRequest("An any-to-any VPN needs route targets for import and export")
    nodes = [node["ne-id"] for node in service["vpn-nodes"]["vpn-node"]]
    for pe in nodes:
        if pe not in inventory:
            raise InvalidRequest(f"Unknown PE: {pe}")
        if nodes.count(pe) > 1:
            raise InvalidRequest(f"{pe} appears more than once")
    for node in service["vpn-nodes"]["vpn-node"]:
        _only(node["active-vpn-instance-profiles"]["vpn-instance-profile"], f"{node['ne-id']}: profile")
    seen = set()
    for pe, access in accesses(service):
        port = (pe, access["interface-id"])
        if port[1] not in inventory[pe]["customer-interfaces"]:
            raise InvalidRequest(f"{pe} has no customer interface {port[1]}")
        if port in seen:
            raise InvalidRequest(f"{pe} {port[1]} appears more than once")
        seen.add(port)
        _check_link(pe, access)


def check_conflicts(service: dict, others: list[dict]) -> None:
    """Compare a new service with the existing ones. Raise Conflict if they clash."""
    for other in others:
        name = other["vpn-id"]
        for pe, port in sorted(interfaces(service) & interfaces(other)):
            raise Conflict(f"{pe} {port} is already used by {name}")
        for number in {p["rd-suffix"] for p in profiles(service)} & {p["rd-suffix"] for p in profiles(other)}:
            raise Conflict(f"rd-suffix {number} is already used by {name}")
        for target in sorted(route_targets(service) & route_targets(other)):
            raise Conflict(f"route target {target} is already used by {name}")
