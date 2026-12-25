# Vendor study: AI agents in SDN controllers

What Cisco, Nokia, Huawei and Juniper say publicly about AI agents in their controllers for operator
networks. Sources read on 25 December 2026.

**Method.** This study uses only public documents. No product was tested. Almost all the sources are written by
the vendors or repeat their announcements, so they show what the vendors *say*, not what the products are proven to do.
"Not found" means: not found in the sources listed at the end.

## Summary

- All four vendors present AI agents for their controllers, and **finding the cause of failures** is a use that
  all of them describe or make possible.
- They do not give the agent the same freedom. Cisco describes changes after human approval, Nokia speaks of limits set by
  the operator, and Huawei describes some repairs made without mentioning an approval.
- **MCP** (Model Context Protocol, which connects tools to language models) appears for all four: in the documents of
  Cisco and Juniper, in the announcement of Nokia, and as a plan for Huawei.
- **No source gives a success rate that can be verified**, with a list of test cases and a method.

## Comparison

| | Cisco | Nokia | Huawei | Juniper (HPE) |
|---|---|---|---|---|
| Controller | Crosswork Network Controller | Network Services Platform (NSP) | iMaster NCE-IP | Routing Director (before: Paragon Automation) |
| AI part | Crosswork AI | Agent framework in NSP | NetMaster | MCP server |
| State | Release 2.0 | Announced for the end of 2026 | Presented as a product | Published. Beta in release 2.8.0 |
| Who supplies the agent | Cisco, and the customer with a development kit | Nokia | Huawei | The customer: Claude, ChatGPT, Copilot... |
| Changes to the network | Proposed, then executed after approval | "Guided actions" | Yes, for some failures | Possible with the tools |
| Human approval | Described | Limits set by the operator. Approval step not found | Not found | An approval workflow that must be enabled |
| Check before a change | Impact analysis and rollback plan (2025 article) | Not found | Simulation in a digital copy of the network | A tool validates the service data |
| Language model | Free choice | Not found | Pangu (Huawei), for its assistant | Free choice |

## Cisco: Crosswork AI

Crosswork AI is a set of specialised agents that works with Crosswork Network Controller and with NSO, Cisco's
configuration software [1]. Release 2.0 contains agents that:

- detect configuration changes that are not intended;
- find the combinations of factors that lead to link or BGP failures;
- search for the cause of a problem: the agent lists possible causes, then checks them with network data. The engineer
  can remove or add a possible cause [1].

Cisco describes the most complete safety rules of the four. In a 2025 article, the agents are "read-only by default", and
they prepare a correction with the differences, the impact and a way back. Rules block the change unless a person approves
[2]. Another paper of 2025 describes an agent that executes the correction after approval, through the MCP server of NSO [11].
The article described a future product, and the notes of release 2.0 do not repeat these rules. NSO, which
applies the changes, offers a dry run, rollback, an audit log and an MCP server [3].

Customers can write their own agents, choose the language model, and install the product in their own network [1][4].

## Nokia: NSP

In June 2026, Nokia announced a framework for AI agents in NSP, expected by the end of 2026 [5]. The first agent is for
troubleshooting: it looks for the probable cause and shows its reasoning, so that the engineer can verify it [6].

Nokia insists on trust. The agents use the data of the controller (topology, configuration, services, recent
changes) and act inside the policies and access rights defined by the operator [5]. Operators are advised to start with a few
simple cases. MCP is announced for communication with external agents [5].

The sources do not explain how an approval works, or which language model is used.

## Huawei: NetMaster

Huawei describes a digital map of the network (iMaster NCE-IP) and an AI part, NetMaster, with three agents [7]:

- **failures:** finds the cause and suggests a repair. Failures that are not caused by hardware are repaired remotely
  by the system itself;
- **optimisation:** follows the quality of the services and suggests improvements;
- **changes:** simulates a change in a digital copy of the network (protocols, routes, traffic), and uses a language
  model to find its risks.

This is the description with the most autonomy. Huawei's goal is level 4 of the "autonomous network" scale [7]. The page
does not say if a person approves a repair. According to an article of December 2026, Huawei plans to open MCP and A2A
(a protocol between agents) to its partners [8].

**The figures need care.** The page mentions "95%", but this is the share of common repair methods that the AI has learned,
not a success rate [7].

## Juniper (HPE): Routing Director

Juniper made a different choice. For its WAN controller, it publishes an MCP server, and the customer connects an agent of
their choice [9]. The code is public [10].

The first release (2.8.0) mainly read data, and MCP was a beta feature [9]. The notes of release 2.11.0 add tools that create and
modify VPN services [10].

The same notes contain an unusually clear warning: the list of forbidden commands does not cover the configuration. Commands that
delete a configuration "are not blocked", and a language model can trigger them. Juniper recommends enabling the approval
workflow [10].

## Comparison with this project

| Rule of this project | Similar idea at the vendors |
|---|---|
| The tools of the agent only read | Cisco: read-only by default (2025 article) |
| Each proposal has a dry run | Cisco: dry run in NSO. Huawei: simulation |
| A person approves each change | Cisco: approval. Juniper: approval workflow, to be enabled |
| Everything is logged | Cisco: audit log |
| Tools connected with MCP | Cisco and Juniper; announced or planned by Nokia and Huawei |

Two differences are important:

1. **The protection is in the program.** The agent of this project has no tool that changes a router, so it cannot
   delete a configuration, even by mistake. The warning of Juniper shows the risk of the other choice: tools that can write,
   with an approval that must be enabled.
2. **The results are published with their method and their errors**: 20 cases, 80 answers, 78 correct decisions
   ([report](evaluation-report.md)).

The commercial products do much more: large networks, several router vendors, a history of measurements, user roles and
support. This project is not a competitor. It reproduces the same questions at a small scale.

## Conclusion

The vendors agree on the first use, diagnosis, and move towards the same protocol, MCP. They differ on
the most important question for an operator: **what can the agent do without a person?** Before choosing a product, an operator
should ask for:

1. the list of actions that are possible without approval;
2. the check made before each change, and the way back;
3. the success rate, with the test cases and the errors;
4. the place where the language model runs, and the data that it receives.

## Limits of this study

- Some pages could not be opened, including Nokia's own announcement. For Nokia, the study uses two articles about it.
- Source [8] says that it was written by an AI program and reviewed by editors. It is used only for one plan of Huawei.
- The products change quickly. This text describes the public information at the end of 2026.

## Sources

1. Cisco, *Release Notes for Crosswork AI, Release 2.0*, updated 1 October 2026: https://www.cisco.com/c/en/us/td/docs/cloud-systems-management/crosswork-ai/2-0/release-notes/cisco-crosswork-ai-2-0-release-notes.html
2. Cisco, *Revolutionizing Network Troubleshooting with Deep Research AI Agents*, 13 November 2025: https://blogs.cisco.com/sp/revolutionizing-network-troubleshooting-with-deep-research-ai-agents
3. Cisco, *Crosswork Network Services Orchestrator Solution Overview*, updated 4 September 2026: https://www.cisco.com/c/en/us/products/collateral/cloud-systems-management/network-services-orchestrator/network-orchestrator-so.html
4. Cisco, *Cisco Crosswork AI, At a glance*, May 2026: https://www.cisco.com/c/en/us/products/collateral/networking/software/crosswork-network-automation/crosswork-ai-aag.pdf
5. SDxCentral, *Nokia adds agentic AI to network services platform*, 16 June 2026: https://www.sdxcentral.com/news/nokia-adds-agentic-ai-to-network-services-platform/
6. FAIR EDIH, *Nokia adds AI agents to network management software, promising operators they will keep control*, June 2026: https://www.fairedih.fi/en/2026/06/16/nokia-adds-ai-agents-to-network-management-software-promising-operators-they-will-keep-control/
7. Huawei, *IP Autonomous Driving Network* (in Chinese), no date: https://carrier.huawei.com/cn/products/fixed-network/nce/NCE-IP
8. Unite.AI, *Huawei Details Stellar AI Automation for Enterprise Networks*, 14 December 2026: https://www.unite.ai/huawei-details-stellar-ai-automation-for-enterprise-networks/
9. Juniper, *Query Routing Director Using MCP*, user guide 2.8.0: https://www.juniper.net/documentation/us/en/software/juniper-routing-director2.8.0/user-guide/topics/topic-map/mcp-server-use.html
10. Juniper, *Routing Director MCP Server*, code and release notes: https://github.com/Juniper/routing-director-mcp-server
11. Cisco, *Optimizing NOC Operations Through an Agentic Approach*, updated 10 November 2025: https://www.cisco.com/c/en/us/products/collateral/cloud-systems-management/crosswork-network-automation/c11-5510101-00-optimizing-noc-operations-through-an-agentic-approach-wp-v1a.html
