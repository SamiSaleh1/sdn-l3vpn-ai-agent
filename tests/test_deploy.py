"""Tests of the rollback, with simulated routers that keep their configuration."""
import copy
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from controller.api import SERVICES_URL, create_app
from controller.gnmi import RouterError
from controller.srlinux import POLICY_PATH

ROOT = Path(__file__).resolve().parent.parent
BODY = json.loads((ROOT / "examples" / "cust-a.json").read_text(encoding="utf-8"))
SERVICE_URL = f"{SERVICES_URL}/vpn-service=cust-a"
OLD = {"/interface[name=ethernet-1/1]": {"description": "before"}}


class Lab:
    """Two routers. "fail" contains the (router, action) pairs that must fail."""

    def __init__(self):
        self.config = {"clab-sdn-pe1": copy.deepcopy(OLD), "clab-sdn-pe2": copy.deepcopy(OLD)}
        self.before = {}  # configuration to restore, for routers waiting for "confirm"
        self.fail = set()
        self.lost_answers = set()  # the router obeys, but its answer does not arrive

    def send(self, address, replace=None, delete=(), commit=None):
        action = commit[0] if commit else "permanent"
        if (address, action) in self.fail:
            raise RouterError(f"{address}: failed")
        if action in ("confirm", "cancel"):
            if address not in self.before:
                raise RouterError(f"{address}: nothing to {action}")
            before = self.before.pop(address)
            if action == "cancel":
                self.config[address] = before
        else:
            if address in self.before:
                raise RouterError(f"{address}: waiting for a confirmation")
            if action == "apply":
                self.before[address] = copy.deepcopy(self.config[address])
            for path in delete:
                self.config[address].pop(path, None)
            self.config[address].update(replace or {})
        if (address, action) in self.lost_answers:
            raise RouterError(f"{address}: no answer")

    def wait(self):
        """The time to confirm is over: the routers undo what was not confirmed."""
        self.config.update(self.before)
        self.before.clear()

    def has_vpn(self):
        return ["/network-instance[name=cust-a]" in config for config in self.config.values()]


@pytest.fixture
def lab():
    return Lab()


@pytest.fixture
def client(lab, tmp_path):
    return TestClient(create_app(str(tmp_path / "test.db"), lab.send, lambda address, paths: []))


def error_tag(response):
    assert response.status_code == 500
    return response.json()["ietf-restconf:errors"]["error"][0]["error-tag"]


def test_create_and_delete_on_both_routers(lab, client):
    assert client.post(SERVICES_URL, json=BODY).status_code == 201
    lab.wait()
    assert lab.has_vpn() == [True, True]
    assert client.delete(SERVICE_URL).status_code == 204
    lab.wait()
    assert [list(config) for config in lab.config.values()] == [[POLICY_PATH], [POLICY_PATH]]


@pytest.mark.parametrize("router", ["clab-sdn-pe1", "clab-sdn-pe2"])
def test_one_router_fails_during_creation(lab, client, router):
    lab.fail.add((router, "apply"))
    assert error_tag(client.post(SERVICES_URL, json=BODY)) == "operation-failed"
    assert list(lab.config.values()) == [OLD, OLD]
    assert client.get(SERVICE_URL).status_code == 404
    # The same request works once the router is repaired.
    lab.fail.clear()
    assert client.post(SERVICES_URL, json=BODY).status_code == 201


def test_a_router_applies_but_its_answer_is_lost(lab, client):
    lab.lost_answers.add(("clab-sdn-pe2", "apply"))
    assert error_tag(client.post(SERVICES_URL, json=BODY)) == "operation-failed"
    assert list(lab.config.values()) == [OLD, OLD]


def test_cancel_fails_and_the_router_undoes_the_change_itself(lab, client):
    lab.fail.update({("clab-sdn-pe2", "apply"), ("clab-sdn-pe1", "cancel")})
    assert error_tag(client.post(SERVICES_URL, json=BODY)) == "operation-failed"
    lab.wait()
    assert list(lab.config.values()) == [OLD, OLD]


@pytest.mark.parametrize("problem", ["fail", "lost_answers"])
def test_second_confirmation_fails(lab, client, problem):
    getattr(lab, problem).add(("clab-sdn-pe2", "confirm"))
    assert error_tag(client.post(SERVICES_URL, json=BODY)) == "operation-failed"
    lab.wait()
    assert lab.has_vpn() == [False, False]
    assert client.get(SERVICE_URL).status_code == 404


def test_a_router_disappears_before_the_confirmation(lab, client):
    lab.fail.update({("clab-sdn-pe2", action) for action in ("confirm", "cancel", "permanent")})
    response = client.post(SERVICES_URL, json=BODY)
    assert error_tag(response) == "rollback-failed"
    assert "Check the configuration of: pe2" in response.text
    # The service stays known, so that it can be deleted later.
    assert client.get(SERVICE_URL).status_code == 200
    lab.wait()
    lab.fail.clear()
    assert client.delete(SERVICE_URL).status_code == 204
    assert lab.has_vpn() == [False, False]


@pytest.mark.parametrize("action", ["apply", "confirm"])
def test_one_router_fails_during_deletion(lab, client, action):
    client.post(SERVICES_URL, json=BODY)
    lab.fail.add(("clab-sdn-pe2", action))
    assert error_tag(client.delete(SERVICE_URL)) == "operation-failed"
    lab.wait()
    assert lab.has_vpn() == [True, True]
    assert client.get(SERVICE_URL).status_code == 200
