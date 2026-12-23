"""Tests of the gNMI part with a simulated router: a small gNMI server with TLS."""
import datetime
import json
from concurrent import futures

import grpc
import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from pygnmi.create_gnmi_path import gnmi_path_degenerator
from pygnmi.spec.v080 import gnmi_pb2, gnmi_pb2_grpc

from controller.gnmi import RouterError, send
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

    def _check_password(self, context):
        if dict(context.invocation_metadata()).get("password") != "test-password":
            context.abort(grpc.StatusCode.UNAUTHENTICATED, "wrong password")

    def Capabilities(self, request, context):
        self._check_password(context)
        return gnmi_pb2.CapabilityResponse(
            supported_encodings=[gnmi_pb2.Encoding.JSON_IETF], gNMI_version="0.10.0"
        )

    def Set(self, request, context):
        self._check_password(context)
        if self.refuse:
            context.abort(grpc.StatusCode.INVALID_ARGUMENT, self.refuse)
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
    send("localhost", CONFIG, [], router.port)
    (request,) = router.requests
    (change,) = request.replace
    assert gnmi_path_degenerator(change.path) == "interface[name=ethernet-1/1]"
    assert json.loads(change.val.json_ietf_val) == {"admin-state": "enable"}
    assert not request.delete


def test_delete_in_one_request(router):
    send("localhost", {}, ["/interface[name=ethernet-1/1]", "/network-instance[name=cust-a]"], router.port)
    (request,) = router.requests
    assert [gnmi_path_degenerator(path) for path in request.delete] == [
        "interface[name=ethernet-1/1]",
        "network-instance[name=cust-a]",
    ]
    assert not request.replace


def test_the_router_refuses(router):
    router.refuse = "unknown field"
    with pytest.raises(RouterError, match="unknown field"):
        send("localhost", CONFIG, [], router.port)


def test_wrong_password(router, monkeypatch):
    monkeypatch.setenv("SDN_PASSWORD", "other")
    with pytest.raises(RouterError, match="wrong password"):
        send("localhost", CONFIG, [], router.port)
    assert router.requests == []


def test_no_password(router, monkeypatch):
    monkeypatch.delenv("SDN_PASSWORD")
    with pytest.raises(RouterError, match="SDN_PASSWORD"):
        send("localhost", CONFIG, [], router.port)


def test_certificate_from_another_authority(router, tmp_path):
    other, _ = make_certificate("other-ca")
    (tmp_path / "ca.pem").write_bytes(pem(other))
    with pytest.raises(RouterError, match="no secure connection"):
        send("localhost", CONFIG, [], router.port)
    assert router.requests == []


def test_the_shared_policy_is_not_deleted():
    config = {"/network-instance[name=a]": {}, "/routing-policy/policy[name=vpn-to-customer]": {}}
    assert paths_to_delete(config) == ["/network-instance[name=a]"]
