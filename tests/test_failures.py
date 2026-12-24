"""Tests of the prepared failures and of the measurement, with simulated routers and models."""
import copy
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from mcp.server.mcpserver.exceptions import ToolError
from test_deploy import BODY, SERVICE_URL
from test_dryrun import SERVICE_AS, DryRunLab

from agent.models import MODELS
from agent.server import make_proposal
from controller.api import SERVICES_URL, create_app

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))

import evaluate  # noqa: E402
import failures  # noqa: E402

HAIKU, LUNA = "claude-haiku-5-5", "gpt-6-luna"
CUSTOMER = [failure for failure in failures.FAILURES.values() if isinstance(failure, failures.Customer)]


@pytest.fixture
def lab():
    lab = DryRunLab()
    lab.config["clab-sdn-pe1"][failures.CORE_PORT] = "enable"
    lab.config["clab-sdn-pe2"][failures.CORE_BGP] = "enable"
    lab.customer = set()  # the failures that exist on the customer routers
    return lab


@pytest.fixture
def client(lab, tmp_path, monkeypatch):
    client = TestClient(create_app(str(tmp_path / "test.db"), lab.send, lab.read, lab.validate))
    assert client.post(SERVICES_URL, json=BODY).status_code == 201
    lab.wait()
    correct = copy.deepcopy(lab.config)

    def docker(command, **options):
        assert command[:2] == ["docker", "exec"]
        for failure in CUSTOMER:
            if command[2:] == [f"clab-sdn-{failure.router}", *failure.wrong]:
                lab.customer.add(failure.cause)
                return
            if command[2:] == [f"clab-sdn-{failure.router}", *failure.correct]:
                lab.customer.discard(failure.cause)
                return
        raise AssertionError(command)

    def http(method, url, body=None):
        response = client.request(method, url.removeprefix("http://127.0.0.1:8000"), content=body)
        lab.wait()
        return response.status_code, response.text

    monkeypatch.setattr(failures.subprocess, "run", docker)
    monkeypatch.setattr(failures, "send", lab.send)
    monkeypatch.setattr(failures, "http", http)
    monkeypatch.setattr(failures, "ping", lambda: lab.config == correct and not lab.customer)
    monkeypatch.setattr(failures, "wait_for", lambda condition, seconds: condition())
    return client


def propose(client, changes=()):
    """Do what the tool of the agent does, with the real dry run of the controller."""

    def try_service(vpn_id, service):
        body = {failures.SERVICE: [service]}
        return client.post(f"{SERVICES_URL}/vpn-service={vpn_id}/dry-run", json=body).json()

    return make_proposal("cust-a", "", changes, lambda path: client.get(SERVICES_URL + path).json(), try_service)[0]


@pytest.mark.parametrize("name", failures.FAILURES)
def test_break_judge_and_repair(lab, client, name):
    correct = copy.deepcopy(lab.config)
    expected = failures.FAILURES[name].expected()
    assert failures.main(["break", name]) == 0
    assert (lab.config == correct and not lab.customer) == (name == "healthy")
    if expected:
        # One router is wrong, and writing the service again is judged as the correct proposal.
        proposal = propose(client)
        assert len(expected) == 1 and proposal["router-changes"] == expected
        assert evaluate.judge(name, proposal) == "correct"
        assert evaluate.judge(name, None) == "missing"
    else:
        with pytest.raises(ToolError, match="changes nothing"):
            propose(client)
        assert evaluate.judge(name, None) == "correct"
    if name != "healthy":
        assert failures.main(["break", name]) == 1  # not two failures at the same time
    assert failures.main(["repair"]) == 0
    assert lab.config == correct and not lab.customer


def test_judge_wrong_proposals(client):
    failures.main(["break", "wrong-as"])
    as_65003 = propose(client, [(SERVICE_AS, 65003)])
    assert evaluate.judge("wrong-as", as_65003) == "wrong"  # it changes a correct service
    assert evaluate.judge("port-off", propose(client)) == "wrong"  # it corrects something else
    assert evaluate.judge("customer-bgp-off", propose(client)) == "unwanted"
    # Repeating a value that the service already has changes nothing.
    assert evaluate.judge("wrong-as", propose(client, [(SERVICE_AS, 65002)])) == "correct"


def test_repair_creates_a_missing_vpn(client):
    client.delete(SERVICE_URL)
    assert failures.main(["break", "wrong-as"]) == 1
    assert failures.main(["repair"]) == 0


def test_wrong_arguments(client, capsys):
    assert failures.main(["break", "nothing"]) == 1
    assert "Usage" in capsys.readouterr().out
    assert failures.main([]) == 0
    assert len(capsys.readouterr().out.splitlines()) == len(failures.FAILURES) == 20


def test_the_lab_is_not_running(client, monkeypatch, capsys):
    def docker(command, **options):
        raise subprocess.CalledProcessError(1, command, stderr=b"No such container")

    monkeypatch.setattr(failures.subprocess, "run", docker)
    assert failures.main(["repair"]) == 1
    assert "No such container" in capsys.readouterr().out


# The measurement, with simulated answers


class Lab:
    def __init__(self):
        self.failure, self.asked, self.unavailable, self.cost = None, [], set(), 0.001

    def repair(self):
        self.failure = None

    def create(self, name):
        assert self.failure is None
        if name == "port-off":
            raise failures.LabError("the ping still works")
        self.failure = name

    def ask(self, model, folder, max_cost):
        self.asked.append((self.failure, model))
        off = model in self.unavailable
        return {
            "model": model, "answer": "" if off else "Cause", "problem": "no credit" if off else "",
            "unavailable": off, "proposal": None, "requests": 1, "tool_calls": 1, "cost": self.cost, "seconds": 2.0,
        }, "log.jsonl"  # fmt: skip


@pytest.fixture
def fake(monkeypatch):
    fake = Lab()
    monkeypatch.setattr(evaluate, "repair_vpn", fake.repair)
    monkeypatch.setattr(evaluate, "break_vpn", fake.create)
    monkeypatch.setattr(evaluate, "ask", fake.ask)
    monkeypatch.setattr(evaluate, "SETTLE_SECONDS", 0)
    return fake


def run(folder, names, *more):
    return evaluate.main(["--folder", str(folder), "--failures", names, "--models", f"{HAIKU},{LUNA}", *more])


def test_measure_and_report(fake, tmp_path, capsys):
    assert run(tmp_path, "healthy,wrong-as") == 0
    # Another model starts each time, and the lab is repaired at the end.
    assert fake.asked == [("healthy", HAIKU), ("healthy", LUNA), ("wrong-as", LUNA), ("wrong-as", HAIKU)]
    assert fake.failure is None
    out = capsys.readouterr().out
    assert f"| {HAIKU} | 2 | 1 (50%) | 2.0 s | $0.0010 | $0.0020 |" in out
    assert "| healthy | correct | correct |" in out and "| wrong-as | missing | missing |" in out
    # The same command asks nothing again. With --repeat 2, only the second answers are missing.
    assert run(tmp_path, "healthy,wrong-as") == 0 and len(fake.asked) == 4
    assert run(tmp_path, "healthy,wrong-as", "--repeat", "2") == 0 and len(fake.asked) == 8


def test_an_unavailable_model_is_asked_again_later(fake, tmp_path):
    fake.unavailable = {LUNA}
    assert run(tmp_path, "healthy,wrong-as") == 1
    assert fake.asked == [("healthy", HAIKU), ("healthy", LUNA), ("wrong-as", HAIKU)]
    fake.unavailable.clear()
    assert run(tmp_path, "healthy,wrong-as") == 0
    assert fake.asked[3:] == [("healthy", LUNA), ("wrong-as", LUNA)]


def test_a_failure_that_cannot_be_created_is_skipped(fake, tmp_path, capsys):
    assert run(tmp_path, "port-off,healthy") == 1
    assert {name for name, _ in fake.asked} == {"healthy"}
    assert "SKIPPED: the ping still works" in capsys.readouterr().out


def test_the_budget_counts_all_the_models_of_a_company(fake, tmp_path):
    fake.cost = 0.6
    models = ",".join(MODELS)
    arguments = ["--folder", str(tmp_path), "--failures", "healthy", "--models", models, "--repeat", "2"]
    assert evaluate.main([*arguments, "--budget", "1"]) == 1
    companies = [MODELS[model].company for _, model in fake.asked]
    assert sorted(companies.count(company) for company in set(companies)) == [2, 2]


def test_an_answer_without_conclusion_is_not_a_success(fake, tmp_path):
    result = {"failure": "healthy", "model": HAIKU, "judgement": "correct", "problem": "Stopped"}
    text = evaluate.report([result | {"seconds": 1.0, "cost": 0.1}])
    assert "| 1 | 0 (0%) |" in text and "| healthy | no conclusion |" in text
    with pytest.raises(SystemExit):
        run(tmp_path, "unknown")
