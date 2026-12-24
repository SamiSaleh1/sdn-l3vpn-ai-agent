"""Tests of the agent's tools, with a simulated controller and simulated routers."""
import asyncio
import json
import sys
from pathlib import Path

import pytest
from mcp import Client, StdioServerParameters

from agent import server as agent_server
from agent.server import create_server
from controller.gnmi import RouterError
from controller.model import SERVICE
from controller.srlinux import translate

ROOT = Path(__file__).resolve().parent.parent
BODY = json.loads((ROOT / "examples" / "cust-a.json").read_text(encoding="utf-8"))[SERVICE][0]
VRF = "/network-instance[name=cust-a]"
TOOLS = {
    "list_vpn_services", "get_vpn_service", "get_interfaces",
    "get_bgp_neighbors", "get_routes", "get_configuration", "propose_change",
}  # fmt: skip

STATE = {
    "/interface[name=ethernet-1/1]": {
        "admin-state": "enable",
        "oper-state": "up",
        "statistics": {"in-octets": "5"},
        "subinterface": [
            {"index": 0, "oper-state": "up", "srl_nokia-if-ip:ipv4": {"address": [{"ip-prefix": "192.168.1.1/30"}]}}
        ],
    },
    f"{VRF}/vxlan-interface[name=vxlan1.100]": {"oper-state": "down", "oper-down-reason": "no-vni"},
    f"{VRF}/protocols/bgp/neighbor[peer-address=192.168.1.2]": {
        "session-state": "active",
        "peer-as": 65099,
        "afi-safi": [{"afi-safi-name": "srl_nokia-common:ipv4-unicast", "received-routes": 0}],
        "sent-messages": {"last-notification-error-code": "Open Message Error", "total-messages": "8"},
        "authentication": {"password": "do-not-show"},
    },
    f"{VRF}/route-table": {
        "srl_nokia-ip-route-tables:ipv4-unicast": {
            "route": [{"ipv4-prefix": "172.16.2.0/24", "route-owner": "bgp_evpn_mgr", "next-hop-group": "7"}]
        },
        "srl_nokia-ip-route-tables:next-hop-group": [{"index": "7", "next-hop": [{"id": 0, "next-hop": "9"}]}],
        "srl_nokia-ip-route-tables:next-hop": [{"index": "9", "type": "indirect", "ip-address": "10.0.0.3"}],
    },
}


class Network:
    """A simulated router pe1 with the VPN cust-a, and the controller that created it."""

    def __init__(self):
        self.config = translate(BODY, 100)["pe1"]
        self.requests = []
        self.silent = False

    def read(self, address, paths, config_only=False):
        self.requests.append((address, *paths))
        if self.silent:
            raise RouterError(f"{address}: no secure connection")
        source = self.config if config_only else STATE
        return [source[path] for path in paths if path in source]

    def read_services(self, path):
        service = BODY | {"status": {"oper-status": {"status": "ietf-vpn-common:op-down"}}}
        return {SERVICE: [service]} if path else {"ietf-l3vpn-ntw:vpn-services": {"vpn-service": [service]}}


@pytest.fixture
def network():
    return Network()


@pytest.fixture
def call(network):
    async def request(name, arguments):
        async with Client(create_server(network.read, network.read_services)) as client:
            return await client.call_tool(name, arguments)

    def run(name, **arguments):
        result = asyncio.run(request(name, arguments))
        text = result.content[0].text
        return text if result.is_error else json.loads(text)

    return run


def test_services(call):
    assert call("list_vpn_services") == {
        "services": [
            {"vpn-id": "cust-a", "customer-name": "Customer A", "state": "op-down", "routers": ["pe1", "pe2"]}
        ]
    }
    assert call("get_vpn_service", vpn_id="cust-a")["vpn-nodes"] == BODY["vpn-nodes"]


def test_interfaces(call):
    interfaces = call("get_interfaces", router="pe1", network_instance="cust-a")["interfaces"]
    assert interfaces == {
        "ethernet-1/1": {
            "admin-state": "enable",
            "oper-state": "up",
            "subinterfaces": [{"index": 0, "oper-state": "up", "ipv4": ["192.168.1.1/30"]}],
        },
        "vxlan1.100": {"oper-state": "down", "oper-down-reason": "no-vni"},
    }


def test_bgp_neighbors(call):
    answer = call("get_bgp_neighbors", router="pe1", network_instance="cust-a")
    neighbor = answer["neighbors"]["192.168.1.2"]
    assert (neighbor["session-state"], neighbor["peer-as"], neighbor["local-as"]) == ("active", 65099, 65000)
    assert neighbor["address-families"] == [{"afi-safi-name": "ipv4-unicast", "received-routes": 0}]
    assert neighbor["last-notification-sent"] == {"last-notification-error-code": "Open Message Error"}


def test_routes(call):
    assert call("get_routes", router="pe1", network_instance="cust-a") == {
        "routes": [
            {
                "ipv4-prefix": "172.16.2.0/24",
                "route-owner": "bgp_evpn_mgr",
                "next-hops": [{"type": "indirect", "ip-address": "10.0.0.3"}],
            }
        ]
    }


def test_configuration(call, network):
    # Every object that the controller creates for a VPN can be read by the agent.
    assert call("get_configuration", router="pe1", network_instance="cust-a") == network.config
    network.config[VRF]["protocols"]["bgp"]["authentication"] = {"password": "do-not-show"}
    del network.config["/interface[name=ethernet-1/1]"]
    answer = call("get_configuration", router="pe1", network_instance="cust-a")
    assert answer["/interface[name=ethernet-1/1]"] is None
    assert "do-not-show" not in json.dumps(answer)


def test_errors_are_explained_to_the_model(call, network):
    assert "pe1 has no network instance named cust-b" in call(
        "get_routes", router="pe1", network_instance="cust-b"
    )
    network.silent = True
    assert "pe1 cannot be read" in call("get_bgp_neighbors", router="pe1", network_instance="cust-a")


@pytest.mark.parametrize(
    "arguments",
    [
        {"router": "ce1", "network_instance": "cust-a"},
        {"router": "pe1", "network_instance": "cust-a]/protocols[x=1"},
    ],
)
def test_wrong_arguments_never_reach_a_router(call, network, arguments):
    assert "validation error" in call("get_routes", **arguments)
    assert network.requests == []


def test_controller_not_running(monkeypatch):
    monkeypatch.setenv("SDN_CONTROLLER_URL", "http://127.0.0.1:1")

    async def request():
        async with Client(create_server()) as client:
            return await client.call_tool("list_vpn_services", {})

    result = asyncio.run(request())
    assert result.is_error
    assert "The controller cannot be read" in result.content[0].text


def test_the_server_changes_nothing():
    """The real program, started like the agent starts it."""

    async def list_tools():
        parameters = StdioServerParameters(command=sys.executable, args=["-m", "agent.server"], cwd=ROOT)
        async with Client(parameters) as client:
            return (await client.list_tools()).tools

    tools = asyncio.run(list_tools())
    assert {tool.name for tool in tools} == TOOLS
    assert all(tool.annotations.read_only_hint and tool.description for tool in tools)
    assert not {"send", "gnmi_send", "deploy"} & set(vars(agent_server))
