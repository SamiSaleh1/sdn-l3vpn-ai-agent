"""Tests of the agent. The language models are simulated: no key is needed and nothing is paid.

The real libraries of Anthropic and OpenAI send their requests to a simulated server.
"""
import asyncio
import json

import anthropic
import httpx2
import openai
import pytest
from mcp import Client
from test_agent_tools import TOOLS, Network

from agent.connection import server_parameters
from agent.diagnose import MAX_REQUESTS, Log, diagnose
from agent.models import MODELS, Usage
from agent.server import create_server

HAIKU, LUNA = "claude-haiku-5-5", "gpt-6-luna"
BGP = ("get_bgp_neighbors", {"router": "pe1", "network_instance": "cust-a"})


def claude_answer(calls=(), text="", stop=None):
    content = [{"type": "thinking", "thinking": "", "signature": "abc"}]
    content += [{"type": "text", "text": text}] if text else []
    content += [
        {"type": "tool_use", "id": f"id{n}", "name": name, "input": values}
        for n, (name, values) in enumerate(calls)
    ]
    return {
        "id": "msg_1", "type": "message", "role": "assistant", "model": HAIKU, "content": content,
        "stop_reason": stop or ("tool_use" if calls else "end_turn"), "stop_sequence": None,
        "usage": {
            "input_tokens": 1000, "cache_creation_input_tokens": 2000,
            "cache_read_input_tokens": 3000, "output_tokens": 400,
        },
    }  # fmt: skip


def openai_answer(calls=(), text="", stop=None):
    output = [{"type": "reasoning", "id": "rs_1", "summary": [], "encrypted_content": "abc"}]
    output += [
        {
            "type": "function_call", "id": f"fc{n}", "call_id": f"id{n}", "name": name, "status": "completed",
            "arguments": values if isinstance(values, str) else json.dumps(values),
        }
        for n, (name, values) in enumerate(calls)
    ]  # fmt: skip
    if text:
        part = {"type": "output_text", "text": text, "annotations": []}
        if stop == "refusal":
            part = {"type": "refusal", "refusal": text}
        output.append(
            {"type": "message", "id": "m1", "role": "assistant", "status": "completed", "content": [part]}
        )
    cut = stop == "max_output_tokens"
    return {
        "id": "resp_1", "object": "response", "created_at": 1, "model": LUNA, "output": output,
        "status": "incomplete" if cut else "completed", "incomplete_details": {"reason": stop} if cut else None,
        "parallel_tool_calls": True, "tool_choice": "auto", "tools": [],
        "usage": {
            "input_tokens": 6000, "input_tokens_details": {"cached_tokens": 3000, "cache_write_tokens": 2000},
            "output_tokens": 400, "output_tokens_details": {"reasoning_tokens": 100}, "total_tokens": 6400,
        },
    }  # fmt: skip


ANSWER = {HAIKU: claude_answer, LUNA: openai_answer}
both_models = pytest.mark.parametrize("model", [HAIKU, LUNA])


class Provider:
    """The simulated server. It gives the prepared answers and keeps the requests."""

    def __init__(self, answers, status=200):
        self.answers, self.status, self.requests = list(answers), status, []

    def handle(self, request):
        self.requests.append(json.loads(request.content))
        answer = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        return httpx2.Response(self.status, json=answer)

    def client(self, model):
        library = anthropic.Anthropic if model == HAIKU else openai.OpenAI
        web = httpx2.Client(transport=httpx2.MockTransport(self.handle))
        return library(api_key="test-key", http_client=web, max_retries=0)


@pytest.fixture
def ask(tmp_path):
    """Run the agent on the simulated network: returns the summary and the lines of the log."""

    def try_service(vpn_id, service):
        difference = {"path": "/peer-as", "now": 65099, "new": 65001}
        return {"routers": {"pe1": {"differences": [difference], "accepted": True}}}

    def run(model, provider, max_cost=1.0):
        network, log = Network(), Log(tmp_path, model)

        async def start():
            async with Client(create_server(network.read, network.read_services, try_service)) as tools:
                return await diagnose("Why?", model, tools, log, max_cost, provider.client(model))

        summary = asyncio.run(start())
        return summary, [json.loads(line) for line in log.path.read_text(encoding="utf-8").splitlines()]

    return run


@both_models
def test_the_agent_uses_the_tools_then_concludes(ask, model):
    answer = ANSWER[model]
    routes = ("get_routes", {"router": "pe1", "network_instance": "cust-a"})
    provider = Provider([answer([BGP, routes]), answer(text="Cause: wrong AS number")])
    summary, log = ask(model, provider)

    assert (summary["answer"], summary["problem"]) == ("Cause: wrong AS number", "")
    assert (summary["requests"], summary["tool_calls"]) == (2, 2)
    # Both companies counted the same tokens and have the same prices here.
    assert summary["cost"] == pytest.approx(2 * (1000 * 0.10 + 2000 * 0.125 + 3000 * 0.01 + 400 * 0.50) / 1e6)

    assert [line["event"] for line in log] == ["question", "model", "tool", "tool", "model", "end"]
    assert log[2]["name"] == "get_bgp_neighbors" and "65099" in log[2]["text"]
    assert "test-key" not in json.dumps(log)

    first, second = provider.requests
    assert {tool["name"] for tool in first["tools"]} == TOOLS
    # The second request repeats the first one, then the complete answer of the model, then the results.
    history = "messages" if model == HAIKU else "input"
    assert second[history][:1] == first[history]
    assert "abc" in json.dumps(second[history])  # the thinking of the model
    if model == HAIKU:
        results = second["messages"][-1]["content"]
        assert [(r["tool_use_id"], r["is_error"]) for r in results] == [("id0", False), ("id1", False)]
    else:
        results = second["input"][-2:]
        assert [r["call_id"] for r in results] == ["id0", "id1"]
        assert second["store"] is False
    assert "65099" in json.dumps(results[0])


@both_models
def test_the_proposal_is_kept_for_the_engineer(ask, model):
    answer = ANSWER[model]
    arguments = {"vpn_id": "cust-a", "reason": "Wrong AS", "changes": []}
    wrong = ("propose_change", arguments | {"changes": [{"path": "nothing", "new_value": 1}]})
    provider = Provider([answer([("propose_change", arguments)]), answer([wrong]), answer(text="Done")])
    summary, log = ask(model, provider)
    assert summary["proposal"]["arguments"] == arguments
    assert summary["proposal"]["router-changes"]["pe1"][0]["now"] == 65099
    assert log[-1]["proposal"] == summary["proposal"]
    assert ask(model, Provider([answer(text="Done")]))[0]["proposal"] is None


@both_models
def test_tool_errors_go_back_to_the_model(ask, model):
    answer = ANSWER[model]
    wrong_router = ("get_routes", {"router": "ce1", "network_instance": "cust-a"})
    provider = Provider([answer([("delete_vpn", {}), wrong_router]), answer(text="Done")])
    summary, log = ask(model, provider)
    assert summary["answer"] == "Done"
    assert log[2]["is_error"] and "no tool named delete_vpn" in log[2]["text"]
    assert log[3]["is_error"] and "validation error" in log[3]["text"]


def test_incorrect_json_from_the_model(ask):
    provider = Provider([openai_answer([("get_routes", '{"router": ')]), openai_answer(text="Done")])
    summary, log = ask(LUNA, provider)
    assert summary["answer"] == "Done"
    assert "not a correct JSON object" in log[2]["text"]


@pytest.mark.parametrize(
    ("model", "stop"),
    [(HAIKU, "refusal"), (HAIKU, "max_tokens"), (LUNA, "refusal"), (LUNA, "max_output_tokens")],
)
def test_incomplete_answers_are_not_conclusions(ask, model, stop):
    summary, _ = ask(model, Provider([ANSWER[model](text="Cause: I", stop=stop)]))
    assert summary["answer"] == ""
    assert stop in summary["problem"]
    assert summary["cost"] > 0


@both_models
def test_a_cut_answer_runs_no_tool(ask, model):
    stop = "max_tokens" if model == HAIKU else "max_output_tokens"
    summary, _ = ask(model, Provider([ANSWER[model]([BGP], stop=stop)]))
    assert summary["tool_calls"] == 0 and stop in summary["problem"]


@both_models
def test_the_agent_stops_at_its_limits(ask, model):
    provider = Provider([ANSWER[model]([BGP])])  # asks for the same tool for ever
    assert "limit of $0.00" in ask(model, provider, max_cost=0.001)[0]["problem"]
    assert len(provider.requests) == 2
    assert ask(model, provider)[0]["requests"] == MAX_REQUESTS


@both_models
@pytest.mark.parametrize(("status", "text"), [(401, "refused the key"), (400, "error 400"), (529, "error 529")])
def test_errors_of_the_company(ask, model, status, text):
    error = {"type": "error", "error": {"type": "problem", "message": "Your credit is too low"}}
    summary, log = ask(model, Provider([error], status))
    assert text in summary["problem"]
    assert log[-1]["event"] == "end"


def test_price_of_each_kind_of_token():
    million = 1_000_000
    assert Usage(million, million, million, million).cost(MODELS["gpt-6.2-sol"]) == pytest.approx(14.6)


def test_the_tool_server_never_receives_the_keys(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "secret")
    monkeypatch.setenv("OPENAI_API_KEY", "secret")
    monkeypatch.setenv("SDN_PASSWORD", "router")
    assert server_parameters().env == {"SDN_PASSWORD": "router"}
