# NETCONF and gNMI: comparison

The controller configures the VPNs with gNMI. One operation is also done with NETCONF:
writing the description of a customer port (`controller/netconf.py`). The same operation
with both protocols shows what differs.

| | NETCONF | gNMI |
|---|---|---|
| Defined in | RFC 6241 (IETF), 2011 | gNMI specification (OpenConfig) |
| Transport | SSH, port 830 | gRPC over HTTP/2 with TLS, port 57400 on SR Linux |
| Data format | XML | JSON or binary values |
| Data model | YANG | YANG |
| How the router proves its identity | SSH host key | TLS certificate |
| Requests for one change | 5: `lock`, `edit-config`, `validate`, `commit`, `unlock` | 1: `Set` |
| Check without applying | Yes: `validate` on the candidate | Not in the `Set` request |
| Automatic undo without confirmation | `confirmed-commit` | `Commit Confirmed` extension |
| Continuous measurements from the router | Not used here: SR Linux does not support NETCONF notifications | `Subscribe` |

**Candidate:** a second copy of the configuration. NETCONF changes this copy, asks the
router to validate it, then makes it active with `commit`. On SR Linux this copy is shared
between users, so the controller locks it first.

## Measurements

`tools/compare_protocols.py`, on PE1 (SR Linux 26.7.2 in Containerlab), 2026-12-24.
Median time in seconds, with a new connection for each operation:

| | Write | Read |
|---|---|---|
| NETCONF | 1.29 | 0.87 |
| gNMI | 0.22 | 0.23 |

There were 5 writes with each protocol, and each value was read with both protocols (10
reads each); all values were the same. The times include opening the connection, which the
test does not measure separately. They describe this lab and these two Python libraries,
not the protocols in general.

## Choice for this project

gNMI for the VPNs:

- one request contains the whole change, and the router applies all of it or none;
- the JSON configuration is built directly from Python dictionaries;
- the same protocol can also send measurements continuously.

NETCONF is the better choice when a change must be checked by the router before it is
applied, or for a router that does not support gNMI.

## Try it

The router's SSH key must be known first. This command trusts the key it receives, so it
is only suitable for a lab:

    ssh-keyscan -p 830 clab-sdn-pe1 clab-sdn-pe2 > known_hosts
    python tools/compare_protocols.py examples/cust-a.json pe1

## Sources

- RFC 6241, NETCONF: https://www.rfc-editor.org/rfc/rfc6241
- gNMI specification: https://github.com/openconfig/reference/blob/master/rpc/gnmi/gnmi-specification.md
- SR Linux 26.7 System Management Guide: https://documentation.nokia.com/srlinux/26-7/books/system-mgmt/netconf.html
