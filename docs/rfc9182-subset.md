# Supported subset of RFC 9182 (L3NM)

The controller accepts L3VPN requests written with the YANG module `ietf-l3vpn-ntw`
(RFC 9182). It supports only the fields needed to build the lab VPN described in
`lab/configs/`. Any other field is refused, never silently ignored.

## Where the subset is defined

| File | Role |
|---|---|
| `yang/ietf-*.yang` | The IETF modules, unchanged |
| `yang/sdn-l3vpn-deviations@2026-12-23.yang` | YANG deviations: removes unsupported fields, makes needed fields mandatory |
| `yang/yang-library.json` | List of modules to load. Enables only the features `ipv4` and `rtg-bgp` of `ietf-vpn-common` |
| `docs/l3nm-subset-tree.txt` | Resulting tree, printed by pyang |
| `examples/` | Two valid requests, and invalid ones that must be refused |

## Supported fields

Paths start at `/l3vpn-ntw/vpn-services/vpn-service`. "Required" shows what this
controller requires; list keys are always required.

### VPN service

| Field | Required | Use |
|---|---|---|
| `vpn-id` | yes (key) | Name of the network instance on the routers, for example `cust-a` |
| `vpn-name`, `vpn-description`, `customer-name` | no | Stored and displayed only |
| `vpn-type` | no | Only `l3vpn` |
| `vpn-service-topology` | no | Only `any-to-any`, the default of the RFC |
| `status/oper-status` | read-only | Read from the routers: `op-up` if the network instance is up and the BGP sessions with the customers are established on every PE, `op-unknown` if a PE does not answer, `op-down` otherwise |

### VPN instance profile (values shared by the PEs)

| Field | Required | Use |
|---|---|---|
| `profile-id` | yes (key) | Referenced by each node |
| `local-as` | yes | AS number of the operator |
| `rd-suffix` | yes | Route distinguisher = router ID of the PE + `:` + this number |
| `address-family` | yes (key) | Only `ipv4` |
| `vpn-target`: `id`, `route-target`, `route-target-type` | yes | Import and export route targets |

`rd-suffix` was preferred to `rd` because each PE uses a different route
distinguisher (`10.0.0.1:100`, `10.0.0.3:100`) while the profile is shared.

### VPN node (the VPN on one PE)

| Field | Required | Use |
|---|---|---|
| `vpn-node-id` | yes (key) | Identifier of the node in the service |
| `description` | no | Stored and displayed only |
| `ne-id` | yes | Name of the PE to configure, for example `pe1` |
| `router-id` | yes | BGP router ID, also used in the route distinguisher |
| `active-vpn-instance-profiles` | yes | Profile used on this PE |

### VPN network access (one customer link)

| Field | Required | Use |
|---|---|---|
| `id` | yes (key) | Identifier of the link |
| `interface-id` | yes | Port of the PE, for example `ethernet-1/1` |
| `description` | no | Stored and displayed only |
| `ip-connection/ipv4/local-address`, `prefix-length` | yes | Address of the PE on the link |
| `address-allocation-type` | yes | Only `static-address` |
| `address`: `address-id`, `customer-address` | yes | Address of the CE |
| `primary-address` | no | Reference to one entry of `address` |
| `routing-protocol`: `id`, `type` | yes | `bgp-routing` or `static-routing` |
| `bgp/peer-as`, `bgp/neighbor` | yes, with BGP | AS number and address of the CE |
| `ipv4-lan-prefixes`: `lan`, `next-hop` | no | Static routes to the customer networks |

## Not supported

| Part of RFC 9182 | Reason |
|---|---|
| `vpn-profiles`, external connectivity | The lab has no shared policies and no internet access for customers |
| `underlay-transport` | The lab has one transport, EVPN-VXLAN, so there is nothing to choose |
| Topologies other than any-to-any, `role` | The lab has two sites of equal role |
| `rd`, `rd-auto`, `no-rd` | Replaced by the single form `rd-suffix` |
| `vpn-policies`, `maximum-routes`, `parent-service-id`, `groups` | Not needed to build the VPN |
| `connection` (VLAN tags, Layer 2 tunnels, LAG) | Each customer uses a whole untagged port |
| DHCP addressing | The lab uses fixed addresses |
| IPv6 | Left out to limit the work; the lab is IPv4 only |
| OSPF, IS-IS, RIP and VRRP towards the customer | The project covers static and BGP routing |
| Other BGP options (timers, authentication, multihop, and so on) | Router defaults are used |
| OAM, security, QoS, multicast | Outside the goal of the project |
| `admin-status` | A service is either created or deleted; it cannot be suspended |

## Where each part of the router configuration comes from

Reference: `lab/configs/pe1.cli`.

| Origin | Configuration |
|---|---|
| The request | Name of the VPN, customer port and addresses, AS numbers, route distinguisher, route targets, BGP neighbour or static routes |
| The controller | VNI, EVI, number of the VXLAN interface, policy `vpn-to-customer`, fixed settings such as `type ip-vrf` |
| Present before any VPN | Links between PE1, P and PE2, loopbacks, IS-IS, BGP EVPN session between the PEs |

RFC 9182 has no field for the VNI or the EVI of a Layer 3 VPN. Its only VNI field
(`vni-id`) belongs to a Layer 2 tunnel on the customer link. The controller therefore
takes one free number per VPN from a fixed range, uses it for both the VNI and the
EVI, and stores it with the service.

## Checks that YANG does not do

They are written in `controller/checks.py`:

- `vpn-id` can be used as a network instance name on the routers;
- `ne-id` is a PE of `controller/inventory.json`, and each PE appears once in a service;
- `interface-id` is a customer port of this PE and is not used by another VPN;
- the PE and CE addresses are different and in the same network;
- `neighbor` and the static `next-hop` are equal to `customer-address`;
- the profile has one route target for import and one for export (or one for both), of
  type 0, 1 or 2: SR Linux has one field for each direction;
- a static `lan` is a network address, such as `172.16.1.0/24`;
- `rd-suffix` and the route targets are not used by another VPN;
- one address, one profile per PE and one routing protocol per customer link.

## Translation to SR Linux

`controller/srlinux.py` turns a request into the configuration of each PE:

| Request | SR Linux |
|---|---|
| `vpn-id` | name of the `network-instance`, type `ip-vrf` |
| `interface-id`, `local-address`, `prefix-length` | `interface`, `subinterface 0`, `ipv4 address` |
| `router-id` and `rd-suffix` | `route-distinguisher rd 10.0.0.1:100` |
| `route-target` `0:65000:100` | `export-rt` and `import-rt` `target:65000:100` |
| `local-as`, `peer-as`, `customer-address` | `protocols bgp`: `autonomous-system`, `group`, `neighbor` |
| `lan`, `next-hop` | `static-routes` and `next-hop-groups` |
| (chosen by the controller) | `vxlan-interface`, `vni` and `evi`, all with the same number |

`python tools/show_config.py examples/cust-a.json` shows the result.

## Validator: yangson

| | yangson | yanglint |
|---|---|---|
| Language | Python | C (library `libyang`) |
| Installation | `pip`, also on Windows | System package, or build |
| Use in the controller | Direct Python calls | Separate program, or C binding |

yangson was chosen because the controller is written in Python. It loads the modules
and the deviations, and refuses all the requests of `examples/invalid/`. yanglint was
not tested.

    python tools/validate_l3nm.py examples/cust-a.json

## Note on the RFC example

Appendix A.1 of RFC 9182 uses the routing type `ietf-vpn-common:direct` and a
`static-addresses` object. In the published modules, the type is named
`direct-routing`, and `static-addresses` is a YANG case, which does not appear in
JSON. The requests in `examples/` follow the modules.

Figure 32 of the RFC sends the `vpn-services` container in the body of the POST.
RFC 8040, section 4.4.1, asks for the child to create, so this API expects one
`ietf-l3vpn-ntw:vpn-service`, as in `examples/`.
