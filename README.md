# SDN Controller with an IETF L3VPN Service API and an AI Operations Agent

[![Tests](https://github.com/SamiSaleh1/sdn-l3vpn-ai-agent/actions/workflows/tests.yml/badge.svg)](https://github.com/SamiSaleh1/sdn-l3vpn-ai-agent/actions/workflows/tests.yml)

*[Résumé en français](#résumé-en-français)*

A network operator connects the sites of a company with a VPN service (L3VPN). This project contains two programs
that work on a lab of five virtual routers:

- **A controller** receives a VPN request in a standard IETF format (a subset of
  [RFC 9182](https://www.rfc-editor.org/rfc/rfc9182)) and configures all the routers, or none of them.
- **An AI agent** uses a language model to find why a VPN does not work. It can read the network and
  propose a correction, but only a person can approve the change.

## Results

- **Create, test, delete:** an automatic test creates a VPN, checks that the two customer sites can ping each other, deletes the
  VPN, and checks that no configuration is left on the routers.
- **AI agent:** 20 prepared cases, 4 language models, 80 answers. 78 decisions were correct, and no wrong change was
  proposed. But 5 answers contained a false statement, which is why a person must approve.
  See the [evaluation report](docs/evaluation-report.md).

## How it works

```text
 VPN request (JSON, RFC 9182)              Question: "Why can't site A reach site B?"
            |                                               |
            v                                               v
 +----------------------+   read, dry run,       +----------------------+
 |      Controller      |   approved change      |       AI agent       |<--> Language model
 | check, translate,    |<-----------------------|  tools (MCP): read   |     (Anthropic or OpenAI)
 | deploy or undo       |                        |  and propose only    |
 +----------------------+                        +----------------------+
            | gNMI: write                                   | gNMI: read
            v                                               v
     CE1 ------- PE1 ------- P ------- PE2 ------- CE2
    site A       (operator network: IS-IS, BGP EVPN, VXLAN)      site B
```

PE1, PE2 and P run Nokia SR Linux. CE1 and CE2, the customer routers, run FRR. The details and the reasons for each choice
are in the [design document](docs/design.md).

## Example

PE2 has a wrong AS number for the customer router CE2, so the two sites cannot communicate. This is a real answer of the
agent, shortened, from the model `gpt-6-luna`: 10 tool calls, 19 seconds, less than US$0.001.

```text
Question: Why can't site A reach site B in VPN cust-a?

Cause:     the service expects AS 65002, but pe2 uses AS 65099. The BGP session is not established.
Where:     pe2, network instance cust-a, BGP customer group for neighbor 192.168.2.2.
Proposal:  /network-instance[name=cust-a]/protocols/bgp/group[group-name=customer]/peer-as
           65099 -> 65002
Dry run:   Every router would accept. Nothing is applied
```

A person approved the proposal, the controller applied it, and the VPN came up again. The
[web page](docs/web-page.md) of the controller shows the state that it reads from the routers:

![Web page of the controller: VPN cust-a is up on pe1 and pe2](docs/images/web-page.png)

## Try it without the lab

You need Git and Python 3.12. No router and no API key are needed: the tests use simulated routers.

```bash
git clone https://github.com/SamiSaleh1/sdn-l3vpn-ai-agent.git
cd sdn-l3vpn-ai-agent
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
```

The installation can take several minutes. On Windows with Git Bash, the third and fourth commands are `py -3.12 -m venv .venv` and
`source .venv/Scripts/activate`.

```bash
python -m pytest                                   # run the unit tests
python tools/validate_l3nm.py examples/cust-a.json # check a request against the YANG modules
python tools/show_config.py examples/cust-a.json   # show the router configuration it gives
```

## Run everything

### 1. Prepare a machine

The project was tested on Rocky Linux 9 with 4 processors and 16 GB of memory (AWS `t3.xlarge`). With 8 GB, only about
900 MB stayed free. Install:

- [Docker](https://docs.docker.com/engine/install/rockylinux/)
- [Containerlab](https://containerlab.dev/install/) (tested with version 0.83.0)
- Git and Python 3.12: `sudo dnf -y install git python3.12`

Your user must be in the groups `docker` and `clab_admins`. Then install the project with the commands of the previous
section.

### 2. Start the lab

```bash
containerlab deploy -t lab/sdn.clab.yml --reconfigure
```

### 3. Start the controller

The password is the default one of SR Linux, given in the
[Containerlab documentation](https://containerlab.dev/manual/kinds/srl/).

```bash
read -rsp 'Router password: ' SDN_PASSWORD; export SDN_PASSWORD
uvicorn --factory controller.api:create_app
```

The controller stays in this window. The web page with the list of VPNs is at `http://127.0.0.1:8000/`.

### 4. Create a VPN and test it

Open a second window, in the folder of the project:

```bash
source .venv/bin/activate
URL=http://127.0.0.1:8000/restconf/data/ietf-l3vpn-ntw:l3vpn-ntw/vpn-services
curl -i -d @examples/cust-a.json $URL
docker exec clab-sdn-ce1 ping -c 3 -I 172.16.1.1 172.16.2.1
```

The controller answers `201 Created`. The ping works after about one minute. To delete the VPN:

```bash
curl -i -X DELETE $URL/vpn-service=cust-a
```

`python tools/lab_test.py` does all of this automatically, in about 5 minutes. Set `SDN_PASSWORD` in this window
first, and delete the VPN.

### 5. Use the AI agent

The agent needs an API key from [Anthropic](https://platform.claude.com/) or [OpenAI](https://platform.openai.com/), and
`SDN_PASSWORD` in the same window. In the evaluation, one question cost less than US$0.07.

```bash
read -rsp 'Router password: ' SDN_PASSWORD; export SDN_PASSWORD
read -rsp 'Anthropic key: ' ANTHROPIC_API_KEY; export ANTHROPIC_API_KEY
python tools/failures.py break wrong-as
python -m agent.diagnose "Why can't site A reach site B in VPN cust-a?"
```

The VPN `cust-a` must exist and work before the `break` command. Read the proposal, then type `yes` to apply it. The complete
demonstration is in [docs/demo.md](docs/demo.md).

### 6. Finish

```bash
containerlab destroy -t lab/sdn.clab.yml
```

The controller also runs [in Docker](docs/docker.md) and [on Kubernetes](docs/kubernetes.md).

## Content of the repository

| Folder | Content |
|---|---|
| `controller/` | The controller: API, checks, translation, deployment, web page |
| `agent/` | The AI agent, its tools and the approval |
| `lab/` | The five routers and their first configuration |
| `yang/` | The IETF modules, and the file that defines the supported subset |
| `examples/` | Valid requests, and wrong ones that must be refused |
| `tests/`, `tools/` | Unit tests; lab test, failures and evaluation |
| `k8s/`, `Dockerfile` | Deployment in containers |

| Document | Subject |
|---|---|
| [design.md](docs/design.md) | Architecture, decisions and limits |
| [rfc9182-subset.md](docs/rfc9182-subset.md) | Which part of RFC 9182 is supported, and why |
| [evaluation-report.md](docs/evaluation-report.md) | Results of the AI agent, and [the method](docs/evaluation.md) |
| [vendor-study.md](docs/vendor-study.md) | AI agents of Cisco, Nokia, Huawei and Juniper |
| [netconf-gnmi.md](docs/netconf-gnmi.md) | Comparison of the two protocols, with measurements |
| [modify-dry-run.md](docs/modify-dry-run.md) | Change a VPN, and try the change first |
| [agent.md](docs/agent.md), [agent-tools.md](docs/agent-tools.md) | The agent, its safety rules and its tools |

## Limits

- The lab has five virtual routers and one router vendor in the operator network. It is not a real operator network.
- Only a subset of RFC 9182 is supported. A field that is not supported is refused.
- The API follows the style of RESTCONF, but it is not a compliant RESTCONF server.
- The API has no login, so it must stay on the local machine.
- The data that the agent reads is sent to the company of the chosen language model.

This is a learning and demonstration project, not production software.

## Résumé en français

Un opérateur relie les sites d'une entreprise avec un service VPN (L3VPN). Ce projet reproduit cette situation dans un
laboratoire de cinq routeurs virtuels (Nokia SR Linux et FRRouting). Il contient deux programmes en Python :

- **Un contrôleur SDN.** Il reçoit une demande de VPN dans un format standard de l'IETF (un sous-ensemble de la RFC 9182),
  la vérifie avec les modèles YANG, la traduit en configuration, puis l'envoie aux routeurs avec gNMI. Si un routeur
  refuse, la modification est annulée sur tous les routeurs.
- **Un agent d'intelligence artificielle.** Il utilise un modèle de langage pour trouver la cause d'une panne. Il peut
  seulement lire l'état du réseau et proposer une correction. Chaque proposition est vérifiée et testée sans être
  appliquée, puis une personne décide.

**Résultats.** Un test automatique crée un VPN, vérifie que les deux sites communiquent, supprime le VPN et vérifie qu'il ne
reste aucune configuration. L'agent a été évalué sur 20 cas préparés avec 4 modèles de langage, soit 80 réponses :
78 décisions sont correctes et aucune mauvaise modification n'a été proposée. Cependant, 5 réponses contiennent une
affirmation fausse : la validation humaine reste donc nécessaire.

**Limites.** Le laboratoire est petit, seule une partie de la RFC 9182 est prise en charge, et l'API suit le style RESTCONF
sans être entièrement conforme. C'est un projet d'apprentissage et de démonstration, pas un logiciel de production.

L'installation est décrite plus haut, dans [Run everything](#run-everything). Les documents détaillés sont en anglais.
