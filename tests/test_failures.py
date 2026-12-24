"""Tests of the prepared failures, with simulated routers and a simulated customer router."""
import copy
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from test_deploy import BODY, SERVICE_URL
from test_dryrun import DryRunLab, dry_run

from controller.api import SERVICES_URL, create_app

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))

import failures  # noqa: E402

DIFFERENCES = {
    "wrong-as": ("pe2", f"{failures.VRF}/protocols/bgp/group[group-name=customer]/peer-as", 65099, 65002),
    "wrong-route-target": (
        "pe1",
        f"{failures.VRF}/protocols/bgp-vpn/bgp-instance[id=1]/route-target/import-rt",
        "target:65000:999",
        "target:65000:100",
    ),
    "port-off": ("pe1", f"{failures.PORT}/admin-state", "disable", "enable"),
}


@pytest.fixture
def lab():
    return DryRunLab()


@pytest.fixture
def client(lab, tmp_path, monkeypatch):
    client = TestClient(create_app(str(tmp_path / "test.db"), lab.send, lab.read, lab.validate))
    assert client.post(SERVICES_URL, json=BODY).status_code == 201
    lab.wait()
    correct = copy.deepcopy(lab.config)
    lab.customer_off = False

    def docker(command, **options):
        assert command[:4] == ["docker", "exec", "clab-sdn-ce2", "vtysh"]
        lab.customer_off = command[-1] == "neighbor 192.168.2.1 shutdown"
        assert lab.customer_off or command[-1] == "no neighbor 192.168.2.1 shutdown"

    def http(method, url, body):
        assert url.endswith(SERVICE_URL)
        response = client.request(method, SERVICE_URL, content=body)
        lab.wait()
        return response.status_code, response.text

    monkeypatch.setattr(failures.subprocess, "run", docker)
    monkeypatch.setattr(failures, "send", lab.send)
    monkeypatch.setattr(failures, "http", http)
    monkeypatch.setattr(failures, "ping", lambda: lab.config == correct and not lab.customer_off)
    monkeypatch.setattr(failures, "wait_for", lambda condition, seconds: condition())
    return client


@pytest.mark.parametrize("name", failures.FAILURES)
def test_break_and_repair(lab, client, name):
    correct = copy.deepcopy(lab.config)
    assert failures.main(["break", name]) == 0
    found = [
        (pe, change["path"], change["now"], change["new"])
        for pe, answer in dry_run(client, BODY).items()
        for change in answer["differences"]
    ]
    # One wrong value on one router, or nothing at all if the customer router is the cause.
    assert found == ([DIFFERENCES[name]] if failures.FAILURES[name].can_be_proposed else [])
    assert failures.main(["break", name]) == 1  # not two failures at the same time
    assert failures.main(["repair"]) == 0
    assert lab.config == correct and not lab.customer_off


def test_repair_without_the_vpn(client, capsys):
    client.delete(SERVICE_URL)
    assert failures.main(["repair"]) == 1
    assert "404" in capsys.readouterr().out


def test_wrong_arguments(client, capsys):
    assert failures.main(["break", "nothing"]) == 1
    assert "Usage" in capsys.readouterr().out
    assert failures.main([]) == 0
    assert len(capsys.readouterr().out.splitlines()) == len(failures.FAILURES)


def test_the_lab_is_not_running(client, monkeypatch, capsys):
    def docker(command, **options):
        raise subprocess.CalledProcessError(1, command, stderr=b"No such container")

    monkeypatch.setattr(failures.subprocess, "run", docker)
    assert failures.main(["repair"]) == 1
    assert "No such container" in capsys.readouterr().out
