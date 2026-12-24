"""Send configuration to a router, and read from it, with gNMI.

Settings are read from environment variables:
SDN_PASSWORD  password of the router (required)
SDN_USER      user name (default: admin)
SDN_CA_FILE   certificate that signed the routers' certificates
              (default: the file created by Containerlab)
"""
import json
import os
import socket
from collections.abc import Iterable
from pathlib import Path

import grpc
from pygnmi.create_gnmi_path import gnmi_path_generator
from pygnmi.spec.v080.gnmi_ext_pb2 import Extension
from pygnmi.spec.v080.gnmi_pb2 import Encoding, GetRequest, SetRequest, TypedValue, Update
from pygnmi.spec.v080.gnmi_pb2_grpc import gNMIStub

PORT = 57400
CA_FILE = Path(__file__).resolve().parent.parent / "lab" / "clab-sdn" / ".tls" / "ca" / "ca.pem"
# In the lab, a router was once silent for about 25 seconds and then worked again.
CONNECT_SECONDS = 30
ANSWER_SECONDS = 20
# Reading the state must stay quick, even when a router is down.
READ_CONNECT_SECONDS = 5
# A router undoes an unconfirmed change by itself after this time. It is longer than
# two slow requests (2 x 50 seconds): the most that a router waits when there are two PEs.
ROLLBACK_SECONDS = 120


class RouterError(Exception):
    """The router cannot be reached, or it refused the request."""

    def __init__(self, message: str, not_found: bool = False) -> None:
        super().__init__(message)
        self.not_found = not_found


def _field(number: int, content: bytes) -> bytes:
    """Encode one Protocol Buffers field (content shorter than 128 bytes)."""
    return bytes([number << 3 | 2, len(content)]) + content


def commit_extension(action: str, commit_id: str) -> Extension:
    """Build the gNMI "Commit Confirmed" extension.

    apply:   apply the change, and undo it after ROLLBACK_SECONDS without "confirm"
    confirm: keep the change
    cancel:  undo the change now

    pygnmi does not know this extension, so it is encoded here from its definition:
    https://github.com/openconfig/gnmi/blob/master/proto/gnmi_ext/gnmi_ext.proto
    """
    number = {"apply": 2, "confirm": 3, "cancel": 4}[action]
    duration = _field(1, bytes([1 << 3, ROLLBACK_SECONDS])) if action == "apply" else b""
    commit = _field(1, commit_id.encode()) + _field(number, duration)
    return Extension.FromString(_field(4, commit))


def send(
    address: str,
    replace: dict[str, dict] | None = None,
    delete: Iterable[str] = (),
    commit: tuple[str, str] | None = None,
    port: int = PORT,
) -> None:
    """Change the configuration of one router with one gNMI Set request.

    The router applies the whole request or nothing at all.
    commit: (action, identifier), see commit_extension(). Without it, the change
    is permanent at once.
    """
    request = SetRequest(
        delete=[gnmi_path_generator(path) for path in delete],
        replace=[
            Update(path=gnmi_path_generator(path), val=TypedValue(json_ietf_val=json.dumps(value).encode()))
            for path, value in (replace or {}).items()
        ],
        extension=[commit_extension(*commit)] if commit else [],
    )
    _call(address, port, "Set", request, CONNECT_SECONDS)


def read(
    address: str,
    paths: list[str],
    config_only: bool = False,
    port: int = PORT,
    connect_seconds: int = READ_CONNECT_SECONDS,
) -> list:
    """Return the values that one router has at these paths, with one gNMI Get request.

    A path that does not exist on the router gives no value.
    """
    request = GetRequest(
        path=[gnmi_path_generator(path) for path in paths],
        type=GetRequest.CONFIG if config_only else GetRequest.ALL,
        encoding=Encoding.JSON_IETF,
    )
    try:
        answer = _call(address, port, "Get", request, connect_seconds)
    except RouterError as err:
        if err.not_found:
            return []
        raise
    return [
        json.loads(update.val.json_ietf_val)
        for notification in answer.notification
        for update in notification.update
    ]


def _call(address: str, port: int, name: str, request: SetRequest | GetRequest, connect_seconds: int):
    """Open a secure connection, send one request and return the answer."""
    password = os.environ.get("SDN_PASSWORD")
    if not password:
        raise RouterError("The variable SDN_PASSWORD is not set")
    ca_file = Path(os.environ.get("SDN_CA_FILE", CA_FILE))
    try:
        credentials = grpc.ssl_channel_credentials(ca_file.read_bytes())
    except OSError as err:
        raise RouterError(f"The certificate file {ca_file} cannot be read") from err
    try:
        socket.getaddrinfo(address, port)
    except OSError as err:
        raise RouterError(f"{address}: no IP address found for this name") from err
    login = [("username", os.environ.get("SDN_USER", "admin")), ("password", password)]
    with grpc.secure_channel(f"{address}:{port}", credentials) as channel:
        try:
            grpc.channel_ready_future(channel).result(timeout=connect_seconds)
            return getattr(gNMIStub(channel), name)(request, metadata=login, timeout=ANSWER_SECONDS)
        except grpc.FutureTimeoutError as err:
            message = f"{address}: no secure connection on port {port} after {connect_seconds} seconds"
            raise RouterError(message) from err
        except grpc.RpcError as err:
            not_found = err.code() == grpc.StatusCode.NOT_FOUND
            raise RouterError(f"{address}: {err.details()}", not_found) from err
