"""Tests of the HTTP API. No router is needed."""
import json
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from controller.api import SERVICES_URL, WEB, create_app
from controller.gnmi import RouterError
from controller.model import SERVICE

EXAMPLES = Path(__file__).resolve().parent.parent / "examples"


def accept(*args, **kwargs):
    """A router that accepts every change."""


def no_state(address, paths):
    """A router where the VPN has no state yet."""
    return []


@pytest.fixture
def database(tmp_path):
    return str(tmp_path / "test.db")


@pytest.fixture
def client(database):
    return TestClient(create_app(database, accept, no_state))


@pytest.fixture
def body():
    return json.loads((EXAMPLES / "cust-a.json").read_text(encoding="utf-8"))


def link(body, node=0):
    return body[SERVICE][0]["vpn-nodes"]["vpn-node"][node]["vpn-network-accesses"]["vpn-network-access"][0]


def profile(body):
    return body[SERVICE][0]["vpn-instance-profiles"]["vpn-instance-profile"][0]


def error(response):
    return response.json()["ietf-restconf:errors"]["error"][0]


def test_create_read_delete(client, body):
    created = client.post(SERVICES_URL, json=body)
    assert created.status_code == 201
    url = created.headers["Location"]
    assert url == f"{SERVICES_URL}/vpn-service=cust-a"

    read = client.get(url)
    assert read.status_code == 200
    assert read.headers["content-type"] == "application/yang-data+json"
    service = read.json()[SERVICE][0]
    assert service.pop("status") == {"oper-status": {"status": "ietf-vpn-common:op-down"}}
    assert service == body[SERVICE][0]

    assert client.delete(url).status_code == 204
    assert client.get(url).status_code == 404
    assert client.delete(url).status_code == 404
    assert client.get(SERVICES_URL).json() == {"ietf-l3vpn-ntw:vpn-services": {"vpn-service": []}}


def test_services_survive_a_restart(client, database, body):
    client.post(SERVICES_URL, json=body)
    restarted = TestClient(create_app(database, accept, no_state))
    assert restarted.get(f"{SERVICES_URL}/vpn-service=cust-a").status_code == 200


def test_same_name_twice(client, body):
    client.post(SERVICES_URL, json=body)
    again = client.post(SERVICES_URL, json=body)
    assert again.status_code == 409
    assert error(again)["error-tag"] == "resource-denied"


def test_body_is_not_json(client):
    response = client.post(SERVICES_URL, content="{")
    assert response.status_code == 400
    assert error(response)["error-tag"] == "malformed-message"


@pytest.mark.parametrize("wrong", [[], {}, {SERVICE: []}, {SERVICE: {}}, {"other": 1}])
def test_body_without_one_service(client, wrong):
    assert client.post(SERVICES_URL, json=wrong).status_code == 400


def set_ipv4(**fields):
    fields = {name.replace("_", "-"): value for name, value in fields.items()}
    return lambda body: link(body)["ip-connection"]["ipv4"].update(fields)


def set_service(field, value):
    return lambda body: body[SERVICE][0].update({field: value})


def set_node(field, value):
    return lambda body: body[SERVICE][0]["vpn-nodes"]["vpn-node"][0].update({field: value})


CASES = {
    "unknown PE": (set_node("ne-id", "pe9"), "Unknown PE: pe9"),
    "same PE twice": (set_node("ne-id", "pe2"), "pe2 appears more than once"),
    "unknown port": (lambda b: link(b).update({"interface-id": "ethernet-1/9"}), "no customer interface"),
    "port to the core": (lambda b: link(b).update({"interface-id": "ethernet-1/2"}), "no customer interface"),
    "customer in another network": (set_ipv4(local_address="192.168.7.1"), "is not in the network"),
    "same address twice": (set_ipv4(local_address="192.168.1.2"), "same address"),
    "network address": (set_ipv4(local_address="192.168.1.0"), "cannot be used"),
    "wrong neighbour": (
        lambda b: link(b)["routing-protocols"]["routing-protocol"][0]["bgp"].update({"neighbor": ["192.168.1.3"]}),
        "is not the customer address",
    ),
    "reserved name": (set_service("vpn-id", "default"), "reserved"),
    "bad name": (set_service("vpn-id", "a/b"), "vpn-id must"),
    "import only": (
        lambda b: profile(b)["address-family"][0]["vpn-targets"]["vpn-target"][0].update(
            {"route-target-type": "import"}
        ),
        "one route target for import and one for export",
    ),
    "route target type 6": (
        lambda b: profile(b)["address-family"][0]["vpn-targets"]["vpn-target"][0].update(
            {"route-targets": [{"route-target": "6:00:11:22:33:44:55"}]}
        ),
        "only types 0, 1 and 2",
    ),
    "two route targets": (
        lambda b: profile(b)["address-family"][0]["vpn-targets"]["vpn-target"][0]["route-targets"].append(
            {"route-target": "0:65000:200"}
        ),
        "exactly one entry",
    ),
}


@pytest.mark.parametrize("name", CASES)
def test_refused_by_the_controller(client, body, name):
    change, message = CASES[name]
    change(body)
    response = client.post(SERVICES_URL, json=body)
    assert response.status_code == 400
    assert message in error(response)["error-message"]
    assert client.get(SERVICES_URL).json()["ietf-l3vpn-ntw:vpn-services"]["vpn-service"] == []


def test_conflicts_with_another_vpn(client, body):
    assert client.post(SERVICES_URL, json=body).status_code == 201
    body[SERVICE][0]["vpn-id"] = "cust-b"
    taken = client.post(SERVICES_URL, json=body)
    assert (taken.status_code, error(taken)["error-tag"]) == (409, "in-use")
    assert "ethernet-1/1 is already used by cust-a" in error(taken)["error-message"]


def test_shared_rd_and_route_target(body):
    from copy import deepcopy

    from controller.checks import Conflict, check_conflicts

    other = deepcopy(body)
    other[SERVICE][0]["vpn-id"] = "cust-b"
    for node in (0, 1):
        link(other, node)["interface-id"] = "ethernet-1/3"
    with pytest.raises(Conflict, match="rd-suffix 100"):
        check_conflicts(other[SERVICE][0], [body[SERVICE][0]])
    profile(other)["rd-suffix"] = 101
    with pytest.raises(Conflict, match="route target"):
        check_conflicts(other[SERVICE][0], [body[SERVICE][0]])


def test_wrong_static_prefix(client):
    body = json.loads((EXAMPLES / "cust-a-static.json").read_text(encoding="utf-8"))
    static = link(body)["routing-protocols"]["routing-protocol"][0]["static"]
    static["cascaded-lan-prefixes"]["ipv4-lan-prefixes"][0]["lan"] = "172.16.1.5/24"
    response = client.post(SERVICES_URL, json=body)
    assert response.status_code == 400
    assert "172.16.1.5/24 has host bits set" in error(response)["error-message"]


UP, CONNECTING, DOWN = ["up", "established"], ["up", "active"], ["down", "idle"]


@pytest.mark.parametrize(
    "pe1, pe2, expected",
    [
        (UP, UP, "op-up"),
        (UP, CONNECTING, "op-down"),
        (DOWN, UP, "op-down"),
        (UP, ["up"], "op-down"),
        (UP, [], "op-down"),
        (UP, [{"oper-state": "down"}, "idle"], "op-down"),
        (UP, None, "op-unknown"),
    ],
)
def test_status_comes_from_the_routers(database, body, pe1, pe2, expected):
    def read(address, paths):
        assert len(paths) == 2
        values = {"clab-sdn-pe1": pe1, "clab-sdn-pe2": pe2}[address]
        if values is None:
            raise RouterError("no answer")
        return values

    client = TestClient(create_app(database, accept, read))
    client.post(SERVICES_URL, json=body)
    service = client.get(f"{SERVICES_URL}/vpn-service=cust-a").json()[SERVICE][0]
    assert service["status"]["oper-status"]["status"] == f"ietf-vpn-common:{expected}"


def test_web_page(client):
    page = client.get("/")
    assert page.status_code == 200
    assert page.headers["content-type"].startswith("text/html")
    files = re.findall(r'(?:href|src)="([^"]+)"', page.text)
    assert "web/page.js" in files
    for name in files:
        assert client.get(f"/{name}").status_code == 200, name


def test_web_page_reads_the_right_address():
    assert f'"{SERVICES_URL.lstrip("/")}"' in (WEB / "page.js").read_text(encoding="utf-8")
