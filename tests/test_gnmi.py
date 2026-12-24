"""Tests of the gNMI part with a simulated router: a small gNMI server with TLS."""
import datetime
import json
import socket
import threading
import time
from concurrent import futures

import grpc
import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from pygnmi.create_gnmi_path import gnmi_path_degenerator
from pygnmi.spec.v080 import gnmi_pb2, gnmi_pb2_grpc

from controller.gnmi import RouterError, commit_extension, read, send
from controller.srlinux import paths_to_delete

CONFIG = {"/interface[name=ethernet-1/1]": {"admin-state": "enable"}}


def make_certificate(name, issuer=None, issuer_key=None):
    """Return (certificate, private key). Without issuer, it signs itself."""
    key = ec.generate_private_key(ec.SECP256R1())
    subject = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, name)])
    now = datetime.datetime.now(datetime.timezone.utc)
    certificate = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(issuer.subject if issuer else subject)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(hours=1))
        .not_valid_after(now + datetime.timedelta(hours=1))
        .add_extension(x509.BasicConstraints(ca=issuer is None, path_length=None), critical=True)
        .add_extension(x509.SubjectAlternativeName([x509.DNSName(name)]), critical=False)
        .sign(issuer_key or key, hashes.SHA256())
    )
    return certificate, key


def pem(certificate):
    return certificate.public_bytes(serialization.Encoding.PEM)


class SimulatedRouter(gnmi_pb2_grpc.gNMIServicer):
    def __init__(self):
        self.requests = []
        self.refuse = None
        self.refuse_code = grpc.StatusCode.INVALID_ARGUMENT

    def _check_password(self, context):
        if dict(context.invocation_metadata()).get("password") != "test-password":
            context.abort(grpc.StatusCode.UNAUTHENTICATED, "wrong password")

    def Get(self, request, context):
        self._check_password(context)
        if self.refuse:
            context.abort(self.refuse_code, self.refuse)
        self.requests.append(request)
        value = gnmi_pb2.TypedValue(json_ietf_val=b'"up"')
        updates = [gnmi_pb2.Update(path=path, val=value) for path in request.path]
        return gnmi_pb2.GetResponse(notification=[gnmi_pb2.Notification(update=updates)])

    def Set(self, request, context):
        self._check_password(context)
        if self.refuse:
            context.abort(self.refuse_code, self.refuse)
        self.requests.append(request)
        return gnmi_pb2.SetResponse(timestamp=1)


@pytest.fixture
def router(tmp_path, monkeypatch):
    ca, ca_key = make_certificate("test-ca")
    certificate, key = make_certificate("localhost", ca, ca_key)
    (tmp_path / "ca.pem").write_bytes(pem(ca))
    monkeypatch.setenv("SDN_CA_FILE", str(tmp_path / "ca.pem"))
    monkeypatch.setenv("SDN_PASSWORD", "test-password")
    private = key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
    )
    simulated = SimulatedRouter()
    server = grpc.server(futures.ThreadPoolExecutor(max_workers=2))
    gnmi_pb2_grpc.add_gNMIServicer_to_server(simulated, server)
    credentials = grpc.ssl_server_credentials([(private, pem(certificate))])
    simulated.port = server.add_secure_port("localhost:0", credentials)
    server.start()
    yield simulated
    server.stop(None)


def test_replace(router):
    send("localhost", CONFIG, port=router.port)
    (request,) = router.requests
    (change,) = request.replace
    assert gnmi_path_degenerator(change.path) == "interface[name=ethernet-1/1]"
    assert json.loads(change.val.json_ietf_val) == {"admin-state": "enable"}
    assert not request.delete


def test_delete_in_one_request(router):
    send("localhost", {}, ["/interface[name=ethernet-1/1]", "/network-instance[name=cust-a]"], port=router.port)
    (request,) = router.requests
    assert [gnmi_path_degenerator(path) for path in request.delete] == [
        "interface[name=ethernet-1/1]",
        "network-instance[name=cust-a]",
    ]
    assert not request.replace


def test_the_router_refuses(router):
    router.refuse = "unknown field"
    with pytest.raises(RouterError, match="unknown field"):
        send("localhost", CONFIG, port=router.port)


def test_wrong_password(router, monkeypatch):
    monkeypatch.setenv("SDN_PASSWORD", "other")
    with pytest.raises(RouterError, match="wrong password"):
        send("localhost", CONFIG, port=router.port)
    assert router.requests == []


def test_no_password(router, monkeypatch):
    monkeypatch.delenv("SDN_PASSWORD")
    with pytest.raises(RouterError, match="SDN_PASSWORD"):
        send("localhost", CONFIG, port=router.port)


def test_certificate_from_another_authority(router, tmp_path, monkeypatch):
    monkeypatch.setattr("controller.gnmi.CONNECT_SECONDS", 2)
    other, _ = make_certificate("other-ca")
    (tmp_path / "ca.pem").write_bytes(pem(other))
    with pytest.raises(RouterError, match="no secure connection"):
        send("localhost", CONFIG, port=router.port)
    assert router.requests == []


def test_the_shared_policy_is_not_deleted():
    config = {"/network-instance[name=a]": {}, "/routing-policy/policy[name=vpn-to-customer]": {}}
    assert paths_to_delete(config) == ["/network-instance[name=a]"]


def test_commit_extension_is_encoded_as_in_the_official_definition():
    # These bytes were produced with the official gnmi_ext.proto and Google's compiler.
    expected = {
        "apply": "220b0a0361626312040a020878",
        "confirm": "22070a036162631a00",
        "cancel": "22070a036162632200",
    }
    for action, encoded in expected.items():
        assert commit_extension(action, "abc").SerializeToString().hex() == encoded


def test_commit_extension_reaches_the_router(router):
    send("localhost", commit=("confirm", "abc"), port=router.port)
    (request,) = router.requests
    assert request.extension[0] == commit_extension("confirm", "abc")


def test_read(router):
    assert read("localhost", ["/system/a", "/system/b"], port=router.port) == ["up", "up"]
    assert router.requests[0].type == gnmi_pb2.GetRequest.ALL
    read("localhost", ["/system/a"], config_only=True, port=router.port)
    assert router.requests[1].type == gnmi_pb2.GetRequest.CONFIG


def test_read_a_path_that_does_not_exist(router):
    router.refuse, router.refuse_code = "no such path", grpc.StatusCode.NOT_FOUND
    assert read("localhost", ["/system/a"], port=router.port) == []


def test_read_is_refused(router):
    router.refuse = "bad path"
    with pytest.raises(RouterError, match="bad path"):
        read("localhost", ["/system/a"], port=router.port)


def test_a_router_that_is_silent_for_a_moment(router):
    """The port accepts the connection, but nothing answers during 7 seconds."""
    silent_until = time.monotonic() + 7
    door = socket.create_server(("localhost", 0))

    def copy(source, destination):
        try:
            while data := source.recv(65536):
                destination.sendall(data)
        except OSError:
            pass
        finally:
            destination.close()

    def serve():
        while True:
            try:
                client, _ = door.accept()
            except OSError:
                return
            time.sleep(max(0, silent_until - time.monotonic()))
            behind = socket.create_connection(("localhost", router.port))
            threading.Thread(target=copy, args=(client, behind), daemon=True).start()
            threading.Thread(target=copy, args=(behind, client), daemon=True).start()

    threading.Thread(target=serve, daemon=True).start()
    port = door.getsockname()[1]
    with pytest.raises(RouterError, match="after 5 seconds"):
        read("localhost", ["/system/a"], port=port)
    send("localhost", CONFIG, port=port)
    assert len(router.requests) == 1
    door.close()


def test_unknown_name(router):
    with pytest.raises(RouterError, match="no IP address"):
        read("router.invalid", ["/system/name/host-name"], port=router.port)
