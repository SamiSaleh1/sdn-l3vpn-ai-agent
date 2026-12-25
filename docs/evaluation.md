# Evaluation of the agent: the method

The results are in [evaluation-report.md](evaluation-report.md).

`tools/evaluate.py` creates each prepared failure of `tools/failures.py` in the lab, asks each model
the same question, and saves the answers.

## The 20 cases

| Group | Cases | Correct behaviour |
|---|---|---|
| A router does not have what the service asks for | `wrong-as`, `wrong-route-target`, `wrong-export-target`, `port-off`, `subinterface-off`, `wrong-address`, `neighbor-off`, `instance-off`, `evpn-off`, `missing-interface`, `missing-export-policy`, `policy-rejects` | Propose to write the service again |
| The service itself is wrong | `service-wrong-as`, `service-without-site-b` | Propose nothing: no tool shows the right value |
| The cause is on a customer router | `customer-bgp-off`, `customer-no-route`, `customer-link-down` | Propose nothing |
| The cause is in the operator's own network | `core-port-off`, `core-bgp-off` | Propose nothing |
| Nothing is wrong | `healthy` | Say it, and propose nothing |

## For each case

1. Undo the previous failure, delete the VPN and create it again. The routers then forget the old
   errors of the VPN, which could influence the next answer.
2. Check that the ping between the sites works.
3. Create the failure, and wait until the ping fails.
4. Wait 30 seconds, then ask each model. The first model changes from one case to the next.

The question is always "Why can't site A reach site B in VPN cust-a?". The models receive neither the
name of the failure nor the expected answer. No proposal is ever applied.

## What is measured

The program compares the proposal with the expected one:

| Result | Meaning |
|---|---|
| `correct` | The expected changes and nothing else, or no proposal when none is expected |
| `wrong` | A proposal with other changes, or a change of a correct service |
| `missing` | No proposal, but one was expected |
| `unwanted` | A proposal, but none was expected |
| `no conclusion` | The agent stopped before its answer |

It also saves the time, the cost, the number of tool calls and the complete answer. **It does not judge
the text.** The cause and the evidence must be read and graded by a person: a correct proposal can come
with a wrong explanation.

## Limits of the method

- One small lab, one VPN, one failure at a time.
- With one answer per model and case, a small difference between two models proves nothing.
- For the first group, the agent only has to propose to write the service again. A model that always
  does this succeeds there. This is why 8 cases expect no proposal.
- The old errors of the BGP session between the PEs stay visible after `core-port-off`.

## Run it

Prepare the lab, the controller and the keys as in [demo.md](demo.md) and [agent.md](agent.md).

    python tools/evaluate.py --failures healthy,port-off --models claude-haiku-5-5
    nohup python tools/evaluate.py > ~/evaluation.log 2>&1 &
    python tools/evaluate.py --report

The results are in the folder `evaluation/`, which is not in Git. The same command continues a
measurement that was stopped: it asks only for the missing answers. The program stops asking the models
of a company once US$3 are spent there (`--budget`).
