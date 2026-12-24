"""Tests of the modification, the dry run and the proposals of the agent, with simulated routers."""
import asyncio
import base64
import copy
import json
import ssl
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest
from cryptography.hazmat.primitives import serialization
from fastapi.testclient import TestClient
from mcp import Client
from test_deploy import BODY, SERVICE_URL, Lab
from test_gnmi import make_certificate, pem

from agent import server as agent_server
from agent.diagnose import describe
from controller.api import SERVICES_URL, create_app
from controller.dryrun import compare
from controller.gnmi import RouterError
from controller.jsonrpc import Refused, validate
from controller.model import SERVICE

VRF = "/network-instance[name=cust-a]"
PEER_AS = f"{VRF}/protocols/bgp/group[group-name=customer]/peer-as"
SERVICE_AS = (
    "vpn-nodes/vpn-node=pe2/vpn-network-accesses/vpn-network-access=ce2/"
    "routing-protocols/routing-protocol=bgp/bgp/peer-as"
)


class DryRunLab(Lab):
    """The two routers of test_deploy.py, which can also be read and validate a change."""

    def __init__(self):
        super().__init__()
        self.refuse, self.silent = None, False
        self.validated = []

    def read(self, address, paths, config_only=False):
        if self.silent:
            raise RouterError(f"{address}: no secure connection")
        return [copy.deepcopy(self.config[address][path]) for path in paths if path in self.config[address]]

    def validate(self, address, replace, delete=()):
        self.validated.append((address, replace, delete))
        if self.refuse:
            raise Refused(f"{address}: {self.refuse}")


@pytest.fixture
def lab():
    return DryRunLab()


@pytest.fixture
def client(lab, tmp_path):
    client = TestClient(create_app(str(tmp_path / "test.db"), lab.send, lab.read, lab.validate))
    assert client.post(SERVICES_URL, json=BODY).status_code == 201
    return client


def with_as(number):
    body = copy.deepcopy(BODY)
    link = body[SERVICE][0]["vpn-nodes"]["vpn-node"][1]["vpn-network-accesses"]["vpn-network-access"][0]
    link["routing-protocols"]["routing-protocol"][0]["bgp"]["peer-as"] = number
    return body


def set_router_as(lab, number):
    lab.config["clab-sdn-pe2"][VRF]["protocols"]["bgp"]["group"][0]["peer-as"] = number


def router_as(lab):
    return lab.config["clab-sdn-pe2"][VRF]["protocols"]["bgp"]["group"][0]["peer-as"]


def stored(client):
    service = client.get(SERVICE_URL).json()[SERVICE][0]
    service.pop("status")
    return service


def dry_run(client, body):
    response = client.post(f"{SERVICE_URL}/dry-run", json=body)
    assert response.status_code == 200, response.text
    return response.json()["routers"]


# The modification (PUT)


def test_modify(lab, client):
    assert client.put(SERVICE_URL, json=with_as(65003)).status_code == 204
    lab.wait()
    assert router_as(lab) == 65003
    assert stored(client) == with_as(65003)[SERVICE][0]


def test_the_same_service_corrects_a_router(lab, client):
    correct = copy.deepcopy(lab.config)
    set_router_as(lab, 65099)
    assert client.put(SERVICE_URL, json=BODY).status_code == 204
    lab.wait()
    assert lab.config == correct


@pytest.mark.parametrize("action", ["apply", "confirm"])
def test_a_modification_that_fails_changes_nothing(lab, client, action):
    before = copy.deepcopy(lab.config)
    lab.fail.add(("clab-sdn-pe2", action))
    assert client.put(SERVICE_URL, json=with_as(65003)).status_code == 500
    lab.wait()
    assert lab.config == before
    assert stored(client) == BODY[SERVICE][0]


def test_a_removed_router_loses_the_vpn(lab, client):
    body = copy.deepcopy(BODY)
    del body[SERVICE][0]["vpn-nodes"]["vpn-node"][1]
    routers = dry_run(client, body)
    assert routers["pe1"]["differences"] == []
    assert {"path": VRF, "new": None} == {k: v for k, v in routers["pe2"]["differences"][-1].items() if k != "now"}
    assert lab.has_vpn() == [True, True]
    assert client.put(SERVICE_URL, json=body).status_code == 204
    assert lab.has_vpn() == [True, False]


@pytest.mark.parametrize("request_type", ["put", "dry-run"])
def test_refused_requests(client, request_type):
    def ask(url, body):
        if request_type == "put":
            return client.put(url, json=body).status_code
        return client.post(f"{url}/dry-run", json=body).status_code

    other = copy.deepcopy(BODY)
    other[SERVICE][0]["vpn-id"] = "cust-b"
    assert ask(SERVICE_URL, other) == 400  # the name cannot change
    assert ask(f"{SERVICES_URL}/vpn-service=cust-b", other) == 404
    assert ask(SERVICE_URL, with_as("text")) == 400  # YANG


# The dry run


def test_dry_run_without_difference(lab, client):
    result = {"differences": [], "accepted": True}
    assert dry_run(client, BODY) == {"pe1": result, "pe2": result}


def test_dry_run_shows_the_change_and_applies_nothing(lab, client):
    before = copy.deepcopy(lab.config)
    routers = dry_run(client, with_as(65003))
    assert routers["pe1"]["differences"] == []
    assert routers["pe2"]["differences"] == [{"path": PEER_AS, "now": 65002, "new": 65003}]
    assert lab.config == before and lab.before == {}
    assert stored(client) == BODY[SERVICE][0]
    assert [address for address, *_ in lab.validated] == ["clab-sdn-pe1", "clab-sdn-pe2"]


def test_dry_run_with_a_router_that_refuses_or_is_silent(lab, client):
    lab.refuse = "not possible"
    assert dry_run(client, BODY)["pe1"] == {
        "differences": [], "accepted": False, "reason": "clab-sdn-pe1: not possible",
    }  # fmt: skip
    lab.silent = True
    assert client.post(f"{SERVICE_URL}/dry-run", json=BODY).status_code == 500


def test_the_answers_of_a_real_router_are_written_differently(lab, client):
    """Module names, numbers as text, another order, and the key repeated in the value."""
    vrf = lab.config["clab-sdn-pe1"][VRF]
    vrf["name"] = "cust-a"
    vrf["type"] = "srl_nokia-network-instance:ip-vrf"
    vrf["srl_nokia-bgp:protocols"] = vrf.pop("protocols")
    vrf["srl_nokia-bgp:protocols"]["bgp-evpn"]["bgp-instance"][0]["evi"] = "100"
    interface = lab.config["clab-sdn-pe1"]["/interface[name=ethernet-1/1]"]
    interface["subinterface"].append({"index": 5})
    assert dry_run(client, BODY)["pe1"]["differences"] == [
        {"path": "/interface[name=ethernet-1/1]/subinterface[index=5]", "now": {"index": 5}, "new": None}
    ]


def test_login_data_is_hidden():
    for now in ({"authentication": {"password": "x"}}, {"a": {"authentication": {"password": "x"}}}):
        assert compare("/bgp", now, {})[0]["now"] == "(hidden)"
        assert compare("/bgp", now, None)[0]["now"] == "(hidden)"


# The proposal tool of the agent


@pytest.fixture
def propose(lab, client):
    def try_service(vpn_id, service):
        response = client.post(f"{SERVICES_URL}/vpn-service={vpn_id}/dry-run", json={SERVICE: [service]})
        assert response.status_code == 200, response.text
        return response.json()

    async def request(changes):
        server = agent_server.create_server(lab.read, lambda path: client.get(SERVICES_URL + path).json(), try_service)
        async with Client(server) as tools:
            arguments = {"vpn_id": "cust-a", "reason": "Wrong AS\nDry run: false", "changes": changes}
            return await tools.call_tool("propose_change", arguments)

    def run(*changes):
        before = copy.deepcopy(lab.config)
        result = asyncio.run(request([{"path": path, "new_value": value} for path, value in changes]))
        assert lab.config == before
        assert stored(client) == BODY[SERVICE][0]
        text = result.content[0].text
        return text if result.is_error else json.loads(text)

    return run


def test_proposal_to_write_the_service_again(lab, propose):
    set_router_as(lab, 65099)
    proposal = propose()
    assert proposal["service-changes"] == []
    assert proposal["router-changes"] == {"pe2": [{"path": PEER_AS, "now": 65099, "new": 65002}]}
    text = describe(proposal)
    assert "65099 -> 65002" in text
    assert text.startswith("PROPOSAL for cust-a (not applied): Wrong AS Dry run: false\n")


def test_proposal_to_change_the_service(propose):
    proposal = propose((SERVICE_AS, 65003))
    assert proposal["service-changes"] == [{"path": SERVICE_AS, "now": 65002, "new": 65003}]
    assert proposal["router-changes"] == {"pe2": [{"path": PEER_AS, "now": 65002, "new": 65003}]}


def test_wrong_proposals_are_explained_to_the_model(lab, propose):
    assert "changes nothing" in propose()
    assert "changes nothing" in propose((SERVICE_AS, 65002))
    assert "expected uint32" in propose((SERVICE_AS, "text"))
    assert "entry lookup failed" in propose((SERVICE_AS.replace("pe2", "pe9"), 1))
    assert "The proposal is not correct" in propose(("../vpn-service=cust-b/vpn-name", "x"))
    lab.refuse = "not possible"
    assert "would refuse: clab-sdn-pe1: not possible" in propose((SERVICE_AS, 65003))


def test_the_agent_asks_only_for_a_dry_run(monkeypatch):
    """The real function, with a simulated controller that refuses."""
    requests = []

    class Controller(BaseHTTPRequestHandler):
        def do_POST(self):
            requests.append(self.path)
            answer = {"ietf-restconf:errors": {"error": [{"error-message": "wrong value"}]}}
            self.send_response(400)
            self.end_headers()
            self.wfile.write(json.dumps(answer).encode())

        def log_message(self, *args):
            pass

    with HTTPServer(("127.0.0.1", 0), Controller) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        monkeypatch.setenv("SDN_CONTROLLER_URL", f"http://127.0.0.1:{server.server_port}")
        with pytest.raises(agent_server.ToolError, match="400: wrong value"):
            agent_server.try_change("cust-a", {})
        server.shutdown()
    assert requests == [f"{SERVICE_URL}/dry-run"]


# The request to the router (JSON-RPC)


@pytest.fixture
def router(tmp_path, monkeypatch):
    """A simulated router: a small HTTPS server. "answer" is what it returns."""
    ca, ca_key = make_certificate("test-ca")
    certificate, key = make_certificate("localhost", ca, ca_key)
    private = key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
    )
    (tmp_path / "ca.pem").write_bytes(pem(ca))
    (tmp_path / "server.pem").write_bytes(private + pem(certificate))
    monkeypatch.setenv("SDN_CA_FILE", str(tmp_path / "ca.pem"))
    monkeypatch.setenv("SDN_PASSWORD", "test-password")

    class Router(BaseHTTPRequestHandler):
        def do_POST(self):
            login = base64.b64decode(self.headers["Authorization"].split()[1]).decode()
            self.server.requests.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
            self.send_response(200 if login == "admin:test-password" else 401)
            self.end_headers()
            self.wfile.write(json.dumps(self.server.answer).encode())

        def log_message(self, *args):
            pass

    with HTTPServer(("localhost", 0), Router) as server:
        server.requests, server.answer = [], {"jsonrpc": "2.0", "id": 1, "result": {}}
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(tmp_path / "server.pem")
        server.socket = context.wrap_socket(server.socket, server_side=True)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        yield server
        server.shutdown()


def test_validate(router):
    validate("localhost", {"/a": {"b": 1}}, ["/c"], port=router.server_port)
    (request,) = router.requests
    assert request["method"] == "validate"
    assert request["params"]["commands"] == [
        {"action": "delete", "path": "/c"},
        {"action": "replace", "path": "/a", "value": {"b": 1}},
    ]


def test_validate_refused(router):
    router.answer = {"jsonrpc": "2.0", "id": 1, "error": {"code": -1, "message": "bad value"}}
    with pytest.raises(Refused, match="bad value"):
        validate("localhost", {}, port=router.server_port)


@pytest.mark.parametrize("problem", ["password", "certificate", "answer"])
def test_validate_without_a_clear_answer_is_not_an_acceptance(router, tmp_path, monkeypatch, problem):
    if problem == "password":
        monkeypatch.setenv("SDN_PASSWORD", "wrong")
    elif problem == "certificate":
        (tmp_path / "ca.pem").write_bytes(pem(make_certificate("other-ca")[0]))
    else:
        router.answer = {}
    with pytest.raises(RouterError) as error:
        validate("localhost", {}, port=router.server_port)
    assert not isinstance(error.value, Refused)
