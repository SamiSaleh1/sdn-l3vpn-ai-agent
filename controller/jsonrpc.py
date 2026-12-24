"""Ask a router to check a change without applying it.

gNMI has no request for this, so the controller uses the JSON-RPC interface of
SR Linux and its method "validate". Containerlab enables this interface.
SDN_USER, SDN_PASSWORD and SDN_CA_FILE are used as for gNMI.
"""
import base64
import json
import os
import ssl
import urllib.error
import urllib.request
from collections.abc import Iterable

from controller.gnmi import CA_FILE, RouterError

PORT = 443
SECONDS = 20


class Refused(RouterError):
    """The router answered, and it would refuse the change."""


def validate(address: str, replace: dict[str, dict], delete: Iterable[str] = (), port: int = PORT) -> None:
    """Raise Refused if the router would not accept this change. Nothing is applied."""
    password = os.environ.get("SDN_PASSWORD")
    if not password:
        raise RouterError("The variable SDN_PASSWORD is not set")
    commands = [{"action": "delete", "path": path} for path in delete]
    commands += [{"action": "replace", "path": path, "value": value} for path, value in replace.items()]
    body = {"jsonrpc": "2.0", "id": 1, "method": "validate", "params": {"commands": commands}}
    login = f"{os.environ.get('SDN_USER', 'admin')}:{password}".encode()
    request = urllib.request.Request(
        f"https://{address}:{port}/jsonrpc",
        data=json.dumps(body).encode(),
        headers={
            "Authorization": f"Basic {base64.b64encode(login).decode()}",
            "Content-Type": "application/json",
        },
    )
    try:
        security = ssl.create_default_context(cafile=os.environ.get("SDN_CA_FILE", CA_FILE))
        with urllib.request.urlopen(request, timeout=SECONDS, context=security) as response:
            answer = json.load(response)
    except urllib.error.HTTPError as err:
        raise RouterError(f"{address}: JSON-RPC answered with the error {err.code}") from err
    except (OSError, ValueError) as err:
        raise RouterError(f"{address}: no JSON-RPC answer on port {port}: {err}") from err
    if not isinstance(answer, dict) or ("error" in answer) == ("result" in answer):
        raise RouterError(f"{address}: the JSON-RPC answer is not understood")
    if "error" in answer:
        raise Refused(f"{address}: {answer['error'].get('message', 'refused without a reason')}")
