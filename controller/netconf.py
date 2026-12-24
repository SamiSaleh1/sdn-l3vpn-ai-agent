"""Write and read the description of a router's port with NETCONF (RFC 6241).

The controller uses gNMI for the VPNs. This module does one operation with
NETCONF, to compare the two protocols (see docs/netconf-gnmi.md).

NETCONF runs over SSH. The router proves its identity with an SSH host key, which
must be in the file "known_hosts" at the root of the project (or in the file named
by SDN_KNOWN_HOSTS). SDN_USER and SDN_PASSWORD are used as for gNMI.
"""
import os
from pathlib import Path
from xml.etree import ElementTree

import paramiko
from ncclient import NCClientError, manager

from controller.gnmi import RouterError

PORT = 830
KNOWN_HOSTS = Path(__file__).resolve().parent.parent / "known_hosts"
NC = "urn:ietf:params:xml:ns:netconf:base:1.0"
IF = "urn:nokia.com:srlinux:chassis:interfaces"


def set_description(address: str, interface: str, text: str, port: int = PORT) -> None:
    """Write the description, or leave the router as it was if anything is refused."""
    config = ElementTree.Element(f"{{{NC}}}config")
    _interface(config, interface, text)
    try:
        with _connect(address, port) as session, session.locked("candidate"):
            try:
                session.edit_config(target="candidate", config=ElementTree.tostring(config, "unicode"))
                session.validate("candidate")
                session.commit()
            except NCClientError:
                session.discard_changes()
                raise
    except NCClientError as err:
        raise RouterError(f"{address}: {err}") from err


def read_description(address: str, interface: str, port: int = PORT) -> str | None:
    """Read the description in the running configuration (None if there is none)."""
    request = ElementTree.Element(f"{{{NC}}}filter", type="subtree")
    _interface(request, interface)
    try:
        with _connect(address, port) as session:
            answer = session.get_config("running", filter=ElementTree.tostring(request, "unicode"))
    except NCClientError as err:
        raise RouterError(f"{address}: {err}") from err
    return ElementTree.fromstring(answer.data_xml).findtext(f".//{{{IF}}}description")


def _interface(parent: ElementTree.Element, name: str, description: str | None = None) -> None:
    """Add <interface> to the XML. Without text, <description/> selects the field."""
    interface = ElementTree.SubElement(parent, f"{{{IF}}}interface")
    ElementTree.SubElement(interface, f"{{{IF}}}name").text = name
    ElementTree.SubElement(interface, f"{{{IF}}}description").text = description


def _connect(address: str, port: int) -> manager.Manager:
    password = os.environ.get("SDN_PASSWORD")
    if not password:
        raise RouterError("The variable SDN_PASSWORD is not set")
    file = os.environ.get("SDN_KNOWN_HOSTS", str(KNOWN_HOSTS))
    try:
        keys = paramiko.HostKeys(file).lookup(f"[{address}]:{port}")
    except OSError as err:
        raise RouterError(f"The file {file} cannot be read") from err
    if not keys:
        raise RouterError(f"The file {file} has no key for {address}, port {port}")
    try:
        return manager.connect(
            host=address,
            port=port,
            username=os.environ.get("SDN_USER", "admin"),
            password=password,
            hostkey_b64=next(iter(keys.values())).get_base64(),
            allow_agent=False,
            look_for_keys=False,
            timeout=30,
        )
    except OSError as err:
        raise RouterError(f"{address}: no NETCONF connection on port {port}: {err}") from err
