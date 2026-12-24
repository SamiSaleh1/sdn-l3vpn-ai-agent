# The tools of the AI agent

`agent/server.py` gives the agent six tools, with MCP (Model Context Protocol), an open protocol
that describes tools to language models. The agent starts this program and talks to it through its
standard input and output, so no network port is open.

| Tool | Arguments | Answer |
|---|---|---|
| `list_vpn_services` | | The VPN services of the controller and their state |
| `get_vpn_service` | `vpn_id` | One service as it was requested: what the routers should have |
| `get_interfaces` | `router`, `network_instance` | State and addresses of the interfaces |
| `get_bgp_neighbors` | `router`, `network_instance` | State of the BGP sessions, AS numbers, last errors |
| `get_routes` | `router`, `network_instance` | The IPv4 routing table |
| `get_configuration` | `router`, `network_instance` | What is configured on the router now |

`router` is `pe1`, `pe2` or `p`. `network_instance` is the name of a VPN, or `default` for the
operator's own network.

## Safety

- **The tools only read.** The program imports the function that reads a router, not the one that
  changes it.
- **Fixed list of tools.** The model cannot send a command or a path of its own: it chooses a tool,
  a router from a list, and a name that contains only a-z, 0-9 and `-`.
- **Login data is removed** from the answers before the model sees them.

## Limits

- The program logs in to the routers with the same account as the controller, which can also write.
  A read-only account on the routers would add a second protection.
- The customer routers (CE1, CE2) cannot be read: they belong to the customer.
- There is no tool for IS-IS. Its effects are visible in the routes and BGP sessions of `default`.

## Call a tool by hand

    python tools/call_tool.py
    python tools/call_tool.py get_bgp_neighbors pe1 cust-a

`list_vpn_services` and `get_vpn_service` need the controller, at `http://127.0.0.1:8000` or at the
address in `SDN_CONTROLLER_URL`.
