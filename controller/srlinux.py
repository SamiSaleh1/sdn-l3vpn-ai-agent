"""Translate a VPN service into Nokia SR Linux configuration.

The result is a dictionary {PE name: {path: value}}. A path names one object of
the router, and the value is its complete configuration. These are the two things
a gNMI "Set" request contains.

In each list entry, the first member is the key of the list. to_cli() uses this.
"""
import re

from controller.checks import accesses, profiles

TUNNEL = "vxlan1"
# The same policy is used by every VPN with BGP, so its content never changes.
POLICY = "vpn-to-customer"
POLICY_PATH = f"/routing-policy/policy[name={POLICY}]"
POLICY_VALUE = {
    "default-action": {"policy-result": "reject"},
    "statement": [
        {"name": "10", "match": {"protocol": "bgp-evpn"}, "action": {"policy-result": "accept"}}
    ],
}


def translate(service: dict, vni: int) -> dict[str, dict[str, dict]]:
    """Return the configuration of each PE of the service."""
    config = {}
    for node in service["vpn-nodes"]["vpn-node"]:
        chosen = node["active-vpn-instance-profiles"]["vpn-instance-profile"][0]["profile-id"]
        profile = next(p for p in profiles(service) if p["profile-id"] == chosen)
        pe = node["ne-id"]
        ports = [access for name, access in accesses(service) if name == pe]
        config[pe] = _translate_node(service["vpn-id"], node["router-id"], profile, ports, vni)
    return config


def _translate_node(name: str, router_id: str, profile: dict, ports: list[dict], vni: int) -> dict:
    vxlan = f"{TUNNEL}.{vni}"
    targets = _route_targets(profile)
    config = {_interface_path(port): _interface(port) for port in ports}
    config[f"/tunnel-interface[name={TUNNEL}]/vxlan-interface[index={vni}]"] = {
        "type": "routed",
        "ingress": {"vni": vni},
    }
    protocols = {
        "bgp-evpn": {
            "bgp-instance": [{"id": 1, "admin-state": "enable", "vxlan-interface": vxlan, "evi": vni}]
        },
        "bgp-vpn": {
            "bgp-instance": [
                {
                    "id": 1,
                    "route-distinguisher": {"rd": f"{router_id}:{profile['rd-suffix']}"},
                    "route-target": {"export-rt": targets["export"], "import-rt": targets["import"]},
                }
            ]
        },
    }
    instance = {
        "type": "ip-vrf",
        "admin-state": "enable",
        "interface": [{"name": f"{port['interface-id']}.0"} for port in ports],
        "vxlan-interface": [{"name": vxlan}],
        "protocols": protocols,
    }
    bgp_ports = [port for port in ports if "bgp" in _routing(port)]
    if bgp_ports:
        config[POLICY_PATH] = POLICY_VALUE
        protocols["bgp"] = _bgp(profile["local-as"], router_id, bgp_ports)
    instance.update(_static_routes([port for port in ports if "static" in _routing(port)]))
    config[f"/network-instance[name={name}]"] = instance
    return config


def _routing(port: dict) -> dict:
    return port["routing-protocols"]["routing-protocol"][0]


def _customer_address(port: dict) -> str:
    return port["ip-connection"]["ipv4"]["address"][0]["customer-address"]


def _interface_path(port: dict) -> str:
    return f"/interface[name={port['interface-id']}]"


def _interface(port: dict) -> dict:
    ipv4 = port["ip-connection"]["ipv4"]
    address = f"{ipv4['local-address']}/{ipv4['prefix-length']}"
    return {
        "admin-state": "enable",
        "subinterface": [
            {
                "index": 0,
                "admin-state": "enable",
                "ipv4": {"admin-state": "enable", "address": [{"ip-prefix": address}]},
            }
        ],
    }


def _route_targets(profile: dict) -> dict[str, str]:
    """Return the import and export targets, written the SR Linux way.

    RFC 9182 writes 0:65000:100 (the first number is the type of route target);
    SR Linux writes target:65000:100.
    """
    result = {}
    for target in profile["address-family"][0]["vpn-targets"]["vpn-target"]:
        value = "target:" + target["route-targets"][0]["route-target"].split(":", 1)[1]
        kind = target["route-target-type"]
        for direction in ("import", "export") if kind == "both" else (kind,):
            result[direction] = value
    return result


def _group(port: dict, ports: list[dict]) -> str:
    """Name of the group for one customer link."""
    return "customer" if len(ports) == 1 else f"customer-{port['id']}"


def _bgp(local_as: int, router_id: str, ports: list[dict]) -> dict:
    return {
        "admin-state": "enable",
        "autonomous-system": local_as,
        "router-id": router_id,
        "afi-safi": [{"afi-safi-name": "ipv4-unicast", "admin-state": "enable"}],
        # Accept the customer's routes without an import policy.
        "ebgp-default-policy": {"import-reject-all": False},
        "group": [
            {
                "group-name": _group(port, ports),
                "peer-as": _routing(port)["bgp"]["peer-as"],
                "export-policy": [POLICY],
            }
            for port in ports
        ],
        "neighbor": [
            {
                "peer-address": _customer_address(port),
                "peer-group": _group(port, ports),
                "admin-state": "enable",
            }
            for port in ports
        ],
    }


def _static_routes(ports: list[dict]) -> dict:
    routes, groups = [], []
    for port in ports:
        prefixes = _routing(port)["static"].get("cascaded-lan-prefixes", {}).get("ipv4-lan-prefixes", [])
        if prefixes:
            group = _group(port, ports)
            routes += [{"prefix": route["lan"], "next-hop-group": group} for route in prefixes]
            groups.append(
                {"name": group, "nexthop": [{"index": 1, "ip-address": _customer_address(port)}]}
            )
    if not routes:
        return {}
    return {"static-routes": {"route": routes}, "next-hop-groups": {"group": groups}}


def state_paths(service: dict) -> dict[str, list[str]]:
    """Return, for each PE, the paths that show if the VPN works.

    The network instance must be "up", and the BGP session with each customer
    must be "established".
    """
    instance = f"/network-instance[name={service['vpn-id']}]"
    paths = {node["ne-id"]: [f"{instance}/oper-state"] for node in service["vpn-nodes"]["vpn-node"]}
    for pe, port in accesses(service):
        if "bgp" in _routing(port):
            neighbor = f"neighbor[peer-address={_customer_address(port)}]"
            paths[pe].append(f"{instance}/protocols/bgp/{neighbor}/session-state")
    return paths


def to_cli(config: dict[str, dict]) -> list[str]:
    """Write the configuration of one PE as SR Linux "set /" commands."""
    lines = []
    for path, value in config.items():
        words = re.sub(r"\[[\w-]+=([^\]]+)\]", r" \1", path)
        words = re.sub(r"/(?=[a-z-]+( |/|$))", " ", words).split()
        _write(["set", "/", *words], value, lines)
    return lines


def _write(words: list[str], value: object, lines: list[str]) -> None:
    if isinstance(value, dict):
        for name, child in value.items():
            _write([*words, name], child, lines)
    elif isinstance(value, list) and isinstance(value[0], dict):
        for entry in value:
            key, *others = entry.items()
            if others:
                _write([*words, str(key[1])], dict(others), lines)
            else:
                lines.append(" ".join([*words, str(key[1])]))
    elif isinstance(value, list):
        lines.append(" ".join([*words, "[", *map(str, value), "]"]))
    else:
        text = str(value).lower() if isinstance(value, bool) else str(value)
        lines.append(" ".join([*words, text]))


def paths_to_delete(config: dict[str, dict]) -> list[str]:
    """Return the paths that remove a VPN from one PE.

    The policy stays, because other VPNs may use it.
    """
    return [path for path in config if path != POLICY_PATH]
