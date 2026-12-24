"""Tests of the NETCONF part with a simulated router: a small NETCONF server over SSH."""
import socket
import threading
from xml.etree import ElementTree

import paramiko
import pytest

from controller.gnmi import RouterError
from controller.netconf import IF, NC, read_description, set_description

END = b"]]>]]>"


class SimulatedRouter(paramiko.ServerInterface):
    def __init__(self):
        self.running = {}
        self.candidate = {}
        self.operations = []
        self.refuse = None
        self.key = paramiko.ECDSAKey.generate()
        self.door = socket.create_server(("127.0.0.1", 0))
        self.port = self.door.getsockname()[1]
        threading.Thread(target=self._accept, daemon=True).start()

    def _accept(self):
        while True:
            try:
                client, _ = self.door.accept()
            except OSError:
                return
            transport = paramiko.Transport(client)
            transport.add_server_key(self.key)
            try:
                transport.start_server(server=self)
            except (paramiko.SSHException, EOFError):
                continue

    def check_auth_password(self, username, password):
        good = (username, password) == ("admin", "test-password")
        return paramiko.AUTH_SUCCESSFUL if good else paramiko.AUTH_FAILED

    def get_allowed_auths(self, username):
        return "password"

    def check_channel_request(self, kind, chanid):
        return paramiko.OPEN_SUCCEEDED

    def check_channel_subsystem_request(self, channel, name):
        threading.Thread(target=self._serve, args=(channel,), daemon=True).start()
        return name == "netconf"

    def _serve(self, channel):
        names = ["base:1.0", "capability:candidate:1.0", "capability:validate:1.1"]
        capabilities = "".join(f"<capability>urn:ietf:params:netconf:{name}</capability>" for name in names)
        channel.sendall(
            f'<hello xmlns="{NC}"><capabilities>{capabilities}</capabilities>'
            "<session-id>1</session-id></hello>".encode() + END
        )
        received = b""
        while data := channel.recv(65536):
            received += data
            while END in received:
                message, received = received.split(END, 1)
                request = ElementTree.fromstring(message.strip())
                if request.tag == f"{{{NC}}}rpc":
                    answer = self._answer(request[0])
                    reply = f'<rpc-reply xmlns="{NC}" message-id="{request.get("message-id")}">{answer}</rpc-reply>'
                    channel.sendall(reply.encode() + END)

    def _answer(self, operation):
        name = operation.tag.split("}")[1]
        self.operations.append(name)
        if name == self.refuse:
            return (
                "<rpc-error><error-type>application</error-type><error-tag>invalid-value</error-tag>"
                "<error-severity>error</error-severity><error-message>refused by the router</error-message></rpc-error>"
            )
        port = operation.findtext(f".//{{{IF}}}name")
        if name == "edit-config":
            self.candidate[port] = operation.findtext(f".//{{{IF}}}description")
        elif name == "commit":
            self.running = dict(self.candidate)
        elif name == "discard-changes":
            self.candidate = dict(self.running)
        elif name == "get-config":
            data = ElementTree.Element("data", xmlns=NC)
            if port in self.running:
                interface = ElementTree.SubElement(data, "interface", xmlns=IF)
                ElementTree.SubElement(interface, "name").text = port
                ElementTree.SubElement(interface, "description").text = self.running[port]
            return ElementTree.tostring(data, "unicode")
        return "<ok/>"


@pytest.fixture
def router(tmp_path, monkeypatch):
    simulated = SimulatedRouter()
    write_known_hosts(tmp_path, simulated.port, simulated.key)
    monkeypatch.setenv("SDN_KNOWN_HOSTS", str(tmp_path / "known_hosts"))
    monkeypatch.setenv("SDN_PASSWORD", "test-password")
    yield simulated
    simulated.door.close()


def write_known_hosts(folder, port, key):
    line = f"[127.0.0.1]:{port} {key.get_name()} {key.get_base64()}\n"
    (folder / "known_hosts").write_text(line, encoding="utf-8")


def test_write_then_read(router):
    text = "Customer <A> & sons"
    set_description("127.0.0.1", "ethernet-1/1", text, router.port)
    assert router.running == {"ethernet-1/1": text}
    changes = ["lock", "edit-config", "validate", "commit", "unlock"]
    assert [name for name in router.operations if name != "close-session"] == changes
    assert read_description("127.0.0.1", "ethernet-1/1", router.port) == text


def test_no_description(router):
    assert read_description("127.0.0.1", "ethernet-1/1", router.port) is None


@pytest.mark.parametrize("step", ["edit-config", "validate", "commit"])
def test_refused_change_is_discarded(router, step):
    router.refuse = step
    with pytest.raises(RouterError, match="refused by the router"):
        set_description("127.0.0.1", "ethernet-1/1", "text", router.port)
    assert router.running == router.candidate == {}
    assert router.operations.index("discard-changes") < router.operations.index("unlock")


def test_somebody_else_has_the_lock(router):
    router.refuse = "lock"
    with pytest.raises(RouterError, match="refused by the router"):
        set_description("127.0.0.1", "ethernet-1/1", "text", router.port)
    assert "edit-config" not in router.operations


def test_wrong_password(router, monkeypatch):
    monkeypatch.setenv("SDN_PASSWORD", "other")
    with pytest.raises(RouterError):
        read_description("127.0.0.1", "ethernet-1/1", router.port)


def test_wrong_host_key(router, tmp_path):
    write_known_hosts(tmp_path, router.port, paramiko.ECDSAKey.generate())
    with pytest.raises(RouterError):
        read_description("127.0.0.1", "ethernet-1/1", router.port)
    assert router.operations == []


def test_unknown_router(router, tmp_path):
    (tmp_path / "known_hosts").write_text("", encoding="utf-8")
    with pytest.raises(RouterError, match="has no key"):
        read_description("127.0.0.1", "ethernet-1/1", router.port)


def test_router_is_not_reachable(router, tmp_path):
    with socket.socket() as closed:
        closed.bind(("127.0.0.1", 0))  # reserved, but nothing listens on it
        port = closed.getsockname()[1]
        write_known_hosts(tmp_path, port, router.key)
        with pytest.raises(RouterError):
            read_description("127.0.0.1", "ethernet-1/1", port)
