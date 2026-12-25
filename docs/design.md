# Design document

This document explains how the project is built, why, and where its limits are.

## 1. Purpose

A network operator sells L3VPN services: it connects the sites of one customer through its network and keeps
the routes of each customer separate. This project contains:

- a **controller**: a program that receives a VPN request in a standard IETF format (RFC 9182, called L3NM)
  and configures all the routers concerned;
- an **AI agent**: a program that uses a language model to find the cause of a failure and to propose a
  correction, which a person must approve.

## 2. Architecture

```mermaid
flowchart TB
    user["Engineer or ordering software"] -->|"HTTP, JSON (RFC 9182)"| api
    user -->|question, approval| agent
    subgraph controller
        api[API] --> checks["Checks: YANG, inventory, conflicts"]
        checks --> translate[Translation to SR Linux]
        translate --> deploy["Deployment: all routers or none"]
        api --- db[(SQLite)]
    end
    agent["AI agent"] <-->|HTTPS| llm["Language model: Anthropic or OpenAI"]
    agent <-->|MCP| tools["7 tools: 6 read, 1 proposes"]
    agent -->|after approval| api
    tools -->|read, dry run| api
    tools -->|gNMI Get| pe & p
    deploy -->|gNMI Set| pe["PE1 and PE2"]
    pe --- p["P (core router)"]
    pe --- ce["CE1 and CE2 (customer)"]
```

The lab has five virtual routers. PE1, PE2 and P run Nokia SR Linux 26.7.2: the PEs (provider edge) connect the
customers, and P forwards the traffic between them. CE1 and CE2 (customer edge) run FRR.

- **Inside the operator network:** IS-IS gives the routes between the routers. BGP EVPN carries the customer
  routes between the PEs, and VXLAN carries the customer packets.
- **Between customer and operator:** BGP or static routes.

EVPN-VXLAN was chosen and not MPLS, because MPLS needs a licensed router model in the SR Linux container.

| Part | Files | Role |
|---|---|---|
| API | `controller/api.py`, `store.py` | Receives the requests, stores the services in SQLite |
| Validation | `model.py`, `checks.py`, `yang/` | Refuses a wrong request before any router is contacted |
| Translation | `srlinux.py` | Service model (what is asked) to device model (how a router is configured) |
| Deployment | `deploy.py`, `gnmi.py` | Applies a change on all the routers, or on none |
| Dry run | `dryrun.py`, `jsonrpc.py` | Shows the effect of a change without applying it |
| Agent | `agent/` | Diagnosis, proposal, approval |

## 3. The subset of RFC 9182

RFC 9182 describes many kinds of VPN. This project keeps the part that is needed to build a complete VPN in
the lab:

| Kept | Reason |
|---|---|
| `vpn-service`, `vpn-node`, `vpn-network-access` | The service, its routers and its customer links: the core of the model |
| `vpn-instance-profile` | The AS number and the route targets, shared by the PEs |
| Any-to-any topology, IPv4 | The lab connects two sites of equal role |
| BGP and static routing to the customer | One dynamic method and one manual method |

| Left out | Reason |
|---|---|
| IPv6, VLAN tags, DHCP, OSPF, IS-IS and RIP to the customer | Each one adds translation and tests, but does not change the design |
| QoS, multicast, security, OAM | Outside the goal of the project |
| Hub-and-spoke topology | Needs at least one more site to be useful |

The subset is written as YANG *deviations*: statements that say how a program differs from the official
module. The IETF files stay unchanged. **A field that is not supported is refused, never ignored**, so the customer
does not believe that it is applied. The complete list is in [rfc9182-subset.md](rfc9182-subset.md).

RFC 9182 has no field for the VXLAN number (VNI) of an L3VPN. The controller chooses a free one between 100 and 199.

## 4. How a service is created

1. **YANG check:** are the fields, types and required values correct?
2. **Other checks:** does this PE exist, is the port free, is the route target already used by another VPN?
3. **Translation** into one configuration per PE.
4. **The service is saved** before the routers are changed, so that no VPN is on the routers without being
   known by the controller.
5. **Every PE applies its part for a limited time** (120 seconds), with the gNMI extension *Commit Confirmed*.
6. If all the PEs accept, the controller confirms. If one fails, it cancels on all of them and removes the service
   from its list. If it cannot be sure that a router has undone the change, it keeps the service in the list and
   names the router to check.

If the controller stops before step 6, the routers undo the change by themselves. A modification (`PUT`) and
a deletion use the same method.

## 5. Main decisions

| Decision | Alternative | Reason |
|---|---|---|
| gNMI to configure the routers | NETCONF | One request contains the whole change, in JSON. NETCONF was measured on one operation: [comparison](netconf-gnmi.md) |
| Timed change, then confirmation | Delete the configuration after an error | Also works when the controller stops or loses a router |
| yangson for YANG | yanglint | A Python library, called directly by the controller |
| SQLite, one change at a time | A database server | Sufficient for one controller, and nothing to install |
| State read from the routers at each request | State saved in the database | A saved state can be wrong after a failure |
| MCP for the tools of the agent | Functions written for one company | The same tools work with the models of Anthropic and OpenAI |

## 6. Safety of the AI agent

A language model can be wrong, so its rights are limited by the program and not only by its instructions:

1. **The tools cannot change anything.** Six of them read, and one asks for a dry run.
2. **The model cannot send a free command.** It chooses a tool, a router from a list and a name.
3. **Each proposal is checked** against YANG and the rules of the controller, then by the routers, without being applied.
4. **A person decides.** Only the complete word `yes` applies a proposal. A second dry run checks first that
   nothing has changed since.
5. **Everything is logged:** question, tools, answers, cost, decision and result.

In the evaluation (20 cases, 4 models, 80 answers), 78 decisions were correct and no wrong change was proposed, but
5 answers contained a false statement. This is why step 4 is necessary. See the
[evaluation report](evaluation-report.md).

## 7. Tests

| Test | What it proves | Where it runs |
|---|---|---|
| Unit tests, with simulated routers | Checks, translation, rollback, agent | GitHub Actions, at each push |
| Comparison with the configuration written by hand | The translation gives the VPN that was first built manually | GitHub Actions |
| `tools/lab_test.py` | Create a VPN: the ping works. Delete it: the ping fails and nothing is left | On the lab |
| `tools/evaluate.py` | Success rate, time and cost of the agent | On the lab, with API keys |

## 8. Limits

**Scope**

- Five virtual routers and one router vendor. Another vendor needs its own translation file.
- A subset of RFC 9182, and an API in the *style* of RESTCONF. It is not a compliant RESTCONF server (RFC 8040):
  for example, it has no `PATCH`, and the dry run is an addition of this project.

**Security**

- The API has no login. It listens on the local machine only.
- The agent's tools use the same router account as the controller. A read-only account would be safer.
- The data that the tools read is sent to Anthropic or OpenAI. An operator would have to decide if this is
  acceptable.

**Reliability**

- One controller only. If it stops, the VPNs continue to work, but nothing can be changed.
- If the controller stops exactly between two confirmations, one PE can keep the change and the other one undo
  it. Sending the service again with `PUT`, or the deletion again, corrects this.
- The state `op-up` does not check the routes between the PEs. In 9 of the 19 failures of the evaluation, it
  stayed `op-up` although the sites could not reach each other.

This is a learning and demonstration system, not production software.

## 9. What would come next

1. A login for the API, and a read-only router account for the agent.
2. A state that also checks the routes between the PEs.
3. A second router vendor, to prove that the service model does not depend on Nokia.
4. IPv6 and VLAN tags on the customer links.
