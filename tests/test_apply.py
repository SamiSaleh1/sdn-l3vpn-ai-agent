"""Tests of the approval: a real controller program, with simulated routers behind it."""
import asyncio
import copy
import json
import socket
import threading
import time

import pytest
import uvicorn
from mcp import Client
from test_deploy import BODY
from test_dryrun import SERVICE_AS, VRF, DryRunLab, router_as, set_router_as

from agent import diagnose
from agent import server as agent_server
from agent.apply import NotApplied, apply_proposal, approved, wait_until_up
from controller.api import create_app
from controller.model import SERVICE


class LiveLab(DryRunLab):
    """On PE2, the BGP session works only with the AS number 65002."""

    def read(self, address, paths, config_only=False):
        if config_only or self.silent:
            return super().read(address, paths, config_only)
        broken = address == "clab-sdn-pe2" and router_as(self) != 65002
        return ["up", "active" if broken else "established"]


@pytest.fixture
def lab(tmp_path, monkeypatch):
    lab = LiveLab()
    app = create_app(str(tmp_path / "test.db"), lab.send, lab.read, lab.validate)
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        server = uvicorn.Server(uvicorn.Config(app, log_level="warning"))
        thread = threading.Thread(target=server.run, args=([listener],), daemon=True)
        thread.start()
        while not server.started:
            assert thread.is_alive()
            time.sleep(0.02)
        monkeypatch.setenv("SDN_CONTROLLER_URL", f"http://127.0.0.1:{listener.getsockname()[1]}")
        request = agent_server.urllib.request.Request(
            f"http://127.0.0.1:{listener.getsockname()[1]}{agent_server.SERVICES_URL}", json.dumps(BODY).encode()
        )
        agent_server.urllib.request.urlopen(request).close()
        lab.wait()
        yield lab
        server.should_exit = True
        thread.join(10)


def propose(changes=()):
    return agent_server.make_proposal(
        "cust-a", "Wrong AS", list(changes), agent_server.read_controller, agent_server.try_change
    )[0]


def stored_as():
    service = agent_server.read_controller("/vpn-service=cust-a")[SERVICE][0]
    link = service["vpn-nodes"]["vpn-node"][1]["vpn-network-accesses"]["vpn-network-access"][0]
    return link["routing-protocols"]["routing-protocol"][0]["bgp"]["peer-as"]


@pytest.mark.parametrize(
    ("typed", "expected"), [("yes", True), (" YES ", True), ("y", False), ("", False), ("no", False), ("yes no", False)]
)
def test_only_yes_is_an_approval(typed, expected):
    assert approved(lambda question: typed) is expected


@pytest.mark.parametrize("error", [EOFError, KeyboardInterrupt])
def test_no_answer_is_a_refusal(error):
    def ask(question):
        raise error

    assert approved(ask) is False


@pytest.fixture
def decide(tmp_path, monkeypatch):
    """Take the decision, and return the result with the lines of the log."""

    def run(proposal, typed):
        monkeypatch.setattr(diagnose, "approved", lambda: approved(lambda question: typed))
        log = diagnose.Log(tmp_path / "logs", "test")
        result = diagnose.decide(proposal, log)
        return result, [json.loads(line) for line in log.path.read_text(encoding="utf-8").splitlines()]

    return run


def test_approved(lab, decide):
    correct = copy.deepcopy(lab.config)
    set_router_as(lab, 65099)
    result, log = decide(propose(), "yes")
    lab.wait()
    assert result is True
    assert lab.config == correct
    assert (log[0]["event"], log[0]["approved"]) == ("decision", True)
    assert log[0]["proposal"]["router-changes"]["pe2"][0]["now"] == 65099 and log[0]["user"]
    assert (log[1]["event"], log[1]["problem"], log[1]["state"]) == ("apply", "", "op-up")


def test_refused(lab, decide):
    set_router_as(lab, 65099)
    before = copy.deepcopy(lab.config)
    result, log = decide(propose(), "no")
    assert result is True
    assert lab.config == before
    assert [line["event"] for line in log] == ["decision"] and log[0]["approved"] is False


def test_a_change_of_the_service_is_saved(lab):
    apply_proposal(propose([(SERVICE_AS, 65003)]))
    lab.wait()
    assert (router_as(lab), stored_as()) == (65003, 65003)
    assert wait_until_up("cust-a", seconds=0.1, pause=0.05) == "op-down"


def change_router(lab):
    set_router_as(lab, 65098)


def change_other_value(lab):
    lab.config["clab-sdn-pe1"][VRF]["admin-state"] = "disable"


def repair_router(lab):
    set_router_as(lab, 65002)


def silence(lab):
    lab.silent = True


def refuse(lab):
    lab.refuse = "not possible"


@pytest.mark.parametrize("event", [change_router, change_other_value, repair_router, silence, refuse])
def test_nothing_is_applied_if_the_network_changed_after_the_proposal(lab, decide, event):
    set_router_as(lab, 65099)
    proposal = propose()
    event(lab)
    before = copy.deepcopy(lab.config)
    result, log = decide(proposal, "yes")
    assert result is False
    assert log[1]["problem"].startswith("Nothing was applied")
    assert lab.config == before and lab.before == {}


def test_nothing_is_applied_if_the_service_changed_after_the_proposal(lab):
    first, second = propose([(SERVICE_AS, 65003)]), propose([(SERVICE_AS, 65004)])
    apply_proposal(second)
    with pytest.raises(NotApplied, match="has changed since the proposal"):
        apply_proposal(first)
    assert stored_as() == 65004


def test_a_router_fails_during_the_application(lab, decide):
    set_router_as(lab, 65099)
    before = copy.deepcopy(lab.config)
    proposal = propose()
    lab.fail.add(("clab-sdn-pe2", "apply"))
    result, log = decide(proposal, "yes")
    assert result is False
    assert "error 500" in log[1]["problem"] and "undone on every router" in log[1]["problem"]
    assert lab.config == before


def test_the_model_cannot_apply(lab):
    async def names():
        async with Client(agent_server.create_server()) as tools:
            return {tool.name for tool in (await tools.list_tools()).tools}

    assert not any(word in name for name in asyncio.run(names()) for word in ("apply", "write", "approve"))
    assert not {"write_service", "apply_proposal"} & set(vars(agent_server))


@pytest.mark.parametrize(("person", "decisions"), [(True, 1), (False, 0)])
def test_the_question_is_asked_only_to_a_person(tmp_path, monkeypatch, person, decisions):
    proposal = {"vpn-id": "a", "reason": "r\x1b[2J", "service-changes": [], "router-changes": {}, "dry-run": "ok"}
    asked = []

    async def answer(*args):
        return {
            "model": "test", "answer": "Cause", "problem": "", "proposal": proposal,
            "requests": 1, "tool_calls": 1, "seconds": 1, "cost": 0.1,
        }  # fmt: skip

    monkeypatch.setattr(diagnose, "ROOT", tmp_path)
    monkeypatch.setattr(diagnose, "LOGS", tmp_path / "logs")
    monkeypatch.setattr(diagnose, "diagnose", answer)
    monkeypatch.setattr(diagnose, "decide", lambda *args: asked.append(args) or True)
    monkeypatch.setattr("sys.stdin.isatty", lambda: person, raising=False)
    monkeypatch.setattr("sys.argv", ["diagnose", "Why?"])
    assert diagnose.main() == 0
    assert len(asked) == decisions
    assert "\x1b" not in diagnose.describe(proposal)
