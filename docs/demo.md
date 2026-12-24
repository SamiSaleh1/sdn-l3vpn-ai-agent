# Demonstration: break the VPN, find the cause, approve, ping

All the commands run on the machine of the lab, in the folder of the project. The keys of the models
are described in [agent.md](agent.md).

## 1. Prepare

    source .venv/bin/activate
    containerlab deploy -t lab/sdn.clab.yml --reconfigure
    export SDN_PASSWORD='...'
    export SDN_DB=~/demo.db; rm -f ~/demo.db
    nohup uvicorn --factory controller.api:create_app > ~/controller.log 2>&1 &
    URL=http://127.0.0.1:8000/restconf/data/ietf-l3vpn-ntw:l3vpn-ntw/vpn-services

The password is the default one of SR Linux in Containerlab.

## 2. Create the VPN

    curl -i -d @examples/cust-a.json $URL
    docker exec clab-sdn-ce1 ping -c 3 -I 172.16.1.1 172.16.2.1

The answer is `201 Created`. The ping works after about one minute.

## 3. Break it

    python tools/failures.py break wrong-as
    docker exec clab-sdn-ce1 ping -c 3 -I 172.16.1.1 172.16.2.1

## 4. Ask the agent, and approve

    python -m agent.diagnose "Why can't site A reach site B in VPN cust-a?"

Read the proposal, then type `yes`.

    docker exec clab-sdn-ce1 ping -c 3 -I 172.16.1.1 172.16.2.1

## The prepared failures

`python tools/failures.py` shows the 20 cases, and `python tools/failures.py repair` repairs all of them
(it creates the VPN again). [evaluation.md](evaluation.md) says what the agent should do for each one.

Good cases for a demonstration:

| Name | Cause | Expected from the agent |
|---|---|---|
| `wrong-as` | PE2 has a wrong AS number for CE2 | A proposal for PE2 |
| `wrong-route-target` | PE1 imports the routes of another route target | A proposal for PE1. The state of the VPN stays "up" |
| `customer-bgp-off` | CE2 has switched off its BGP session | No proposal: the customer router is not managed here |

## 5. Finish

    kill %1
    containerlab destroy -t lab/sdn.clab.yml
