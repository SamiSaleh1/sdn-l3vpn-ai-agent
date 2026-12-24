"""Apply a proposal of the agent, only after the approval of an engineer.

The language model cannot reach this file: it is not a tool, and agent/server.py does not import it.
"""
import json
import os
import time
import urllib.error
import urllib.request
from collections.abc import Callable

from mcp.server.mcpserver.exceptions import ToolError

from agent.server import make_proposal, read_controller, reason_of, try_change
from controller.api import SERVICES_URL
from controller.model import SERVICE

WRITE_SECONDS = 300  # the controller can wait a long time for a slow router
UP_SECONDS = 180


class NotApplied(Exception):
    """The change was not made, or its result is not known. The message says which one."""


def approved(ask: Callable[[str], str] = input) -> bool:
    """Only the complete word "yes" is an approval."""
    try:
        return ask('Apply this proposal? Type "yes" to apply it, anything else to refuse: ').strip().lower() == "yes"
    except (EOFError, KeyboardInterrupt):
        return False


def write_service(vpn_id: str, service: dict) -> None:
    """Replace the service in the controller, which changes all its routers or none."""
    url = os.environ.get("SDN_CONTROLLER_URL", "http://127.0.0.1:8000") + f"{SERVICES_URL}/vpn-service={vpn_id}"
    request = urllib.request.Request(url, json.dumps({SERVICE: [service]}).encode(), method="PUT")
    try:
        with urllib.request.urlopen(request, timeout=WRITE_SECONDS):
            pass
    except urllib.error.HTTPError as err:
        raise NotApplied(f"The controller answered with the error {err.code}: {reason_of(err)}") from err
    except OSError as err:
        raise NotApplied(f"The controller gave no answer, so the result is not known: {err}") from err


def apply_proposal(
    proposal: dict,
    read_services: Callable = read_controller,
    try_service: Callable = try_change,
    write: Callable = write_service,
) -> None:
    """Make the dry run again, and apply the proposal only if the result is what was approved."""
    changes = [(change["path"], change["new"]) for change in proposal["service-changes"]]
    vpn_id = proposal["vpn-id"]
    try:
        now, service = make_proposal(vpn_id, proposal["reason"], changes, read_services, try_service)
    except ToolError as err:
        raise NotApplied(f"Nothing was applied. The second dry run failed: {err}") from err
    if any(now[part] != proposal[part] for part in ("service-changes", "router-changes")):
        raise NotApplied("Nothing was applied: the network has changed since the proposal. Ask the agent again")
    write(vpn_id, service)


def wait_until_up(
    vpn_id: str, read_services: Callable = read_controller, seconds: float = UP_SECONDS, pause: float = 5
) -> str:
    """Return the state of the VPN as soon as it is op-up, or its last state after some time."""
    end = time.monotonic() + seconds
    while True:
        try:
            service = read_services(f"/vpn-service={vpn_id}")[SERVICE][0]
            state = service["status"]["oper-status"]["status"].split(":")[-1]
        except ToolError as err:
            state = f"unknown ({err})"
        if state == "op-up" or time.monotonic() > end:
            return state
        time.sleep(pause)
