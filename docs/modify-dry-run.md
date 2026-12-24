# Modify a VPN service, and try the change first

`URL` is `http://127.0.0.1:8000/restconf/data/ietf-l3vpn-ntw:l3vpn-ntw/vpn-services`. Both requests
contain the complete service, as for its creation.

| Request | Effect |
|---|---|
| `POST URL/vpn-service=cust-a/dry-run` | Shows what the change would do. Nothing is changed or saved |
| `PUT URL/vpn-service=cust-a` | Replaces the service on all its routers, or on none |

    curl -s -d @examples/cust-a.json URL/vpn-service=cust-a/dry-run
    curl -i -X PUT -d @examples/cust-a.json URL/vpn-service=cust-a

A `PUT` with the same content is useful: it writes the service again on routers that were changed by
hand. The name of a VPN cannot change, and `PUT` does not create a new VPN.

## What the dry run does

1. The same checks as for a real request: YANG, inventory, conflicts with the other VPNs.
2. The controller reads the configuration of each router and compares it with the new one.
3. Each router checks the change with its own method `validate` (JSON-RPC interface of SR Linux,
   HTTPS, port 443). gNMI has no request for this.

    {"routers": {"pe2": {"accepted": true, "differences": [
      {"path": "/network-instance[name=cust-a]/protocols/bgp/group[group-name=customer]/peer-as",
       "now": 65099, "new": 65002}]}}}

`accepted` is `false`, with a `reason`, if the router would refuse. If a router does not answer, the
dry run fails with the error 500: no answer is never shown as an acceptance.

## Limits

- A router can accept a change in the dry run and still refuse it later, for example if its
  configuration changed in between.
- The dry run checks that the configuration is possible, not that the VPN will work: a wrong AS
  number is a valid number.
