# Evaluation report: how reliable is the AI agent?

Measured on 24 and 25 December 2026 in the lab of this project (Nokia SR Linux 26.7.2, one VPN).
The method is described in [evaluation.md](evaluation.md), and the grade of each answer is in
[evaluation-results.csv](evaluation-results.csv).

## Summary

Four language models answered the same question, "Why can't site A reach site B in VPN cust-a?", on
20 prepared cases: 19 failures, and one case where nothing is wrong. That makes 80 answers.

- **78 of the 80 decisions about a proposal were correct.** The two others were missing proposals.
- **No model made an unwanted or a wrong proposal.**
- **5 of the 80 answers contain a false statement**, although 4 of these 5 come with the correct decision.
  An engineer must check the evidence, and not only the conclusion.
- An answer took 23 seconds on average. It cost between US$0.001 and US$0.04, depending on the model.
- With one answer per model and case, these results **do not prove that one model is better** than another.

## Results

| Model | Correct decision | Cause: exact / located / misleading | Answers with a false statement | Mean time | Mean cost |
|---|---|---|---|---|---|
| Claude Haiku 5.5 | 18 of 20 | 17 / 2 / 1 | 4 | 27.4 s | $0.0028 |
| Claude Sonnet 5.6 | 20 of 20 | 16 / 4 / 0 | 0 | 26.1 s | $0.0361 |
| GPT-6 Luna | 20 of 20 | 16 / 4 / 0 | 1 | 19.9 s | $0.0012 |
| GPT-6.2 Sol | 20 of 20 | 16 / 4 / 0 | 0 | 19.9 s | $0.0213 |

The 80 answers cost US$1.23 in total.

**Correct decision:** the agent proposed exactly the expected change (12 cases), or proposed nothing when
no change of the VPN service can be justified (8 cases). A program checks this.

**Cause**, graded by reading each answer:

- *exact*: the answer names the real cause;
- *located*: it names the right session or link, and says that the tools do not show the rest;
- *misleading*: it directs the engineer to the wrong place.

**False statement:** the answer says something that the data of the tools, or the design of the
controller, contradicts.

## What went wrong

### Two missing proposals (Claude Haiku)

In `missing-export-policy` and `policy-rejects`, Haiku found the exact cause and the right router. It
proposed nothing, because the service does not mention an export policy: it concluded that the controller
does not manage it. In fact the controller writes this policy on the routers. The tools and the
instructions of the agent never say so. The three other models made the proposal, and its dry run showed
the correct change.

### One misleading cause (Claude Haiku)

In `service-wrong-as`, the service itself contains a wrong AS number, and the router follows it. Haiku
wrote that the error is "most likely on the CE2 side". The other models said that the tools do not show
which side is wrong. Haiku also mentioned the other possibility, and proposed nothing, which is correct.

### Five answers with a false statement

| Case | Model | Statement | What the data shows |
|---|---|---|---|
| `port-off` | Haiku | The session with CE1 was "never established" | It was established before the failure, and the tool gives the time |
| `subinterface-off` | Haiku | Site B's route is 172.16.1.0/24 | This is the route of site A |
| `policy-rejects` | Haiku | The service does not control the export policy | The controller writes this policy |
| `customer-no-route` | Haiku | pe2 "rejects" the routes of CE2 | The counter of rejected routes is 0: they are received, but not active |
| `customer-link-down` | Luna | The subinterface is down with the reason lower-layer-down | Its reason is port-down. Only the port has the other reason |

None of them is an invented address or time. A program searched the data of the tools for every IP address and
every time of the 80 answers. The only ones not found are network addresses in sentences that say that a route
is missing. The values are real, but they are sometimes given the wrong meaning.

## What the evaluation shows about the controller and the tools

1. **The state "op-up" is not sufficient.** In 9 of the 19 failures, the controller showed the VPN as
   op-up although the sites could not reach each other. It checks the network instance and the customer
   BGP sessions, but not the routes between the PEs.
2. **The tools do not list the routes received from a customer.** This is why no model could prove the
   cause of `customer-no-route`.
3. **The agent does not know what the controller manages.** This caused the two missing proposals.

## Limits

- **Few answers.** Each model answered each case once. Even 20 correct answers out of 20 are compatible with
  a real success rate of about 83% (95% confidence interval). The intervals of 18 and 20 out of 20 overlap.
- **The data was not identical for every model.** The models were asked one after the other while the network
  was still reacting. In `core-port-off`, Haiku and Luna, asked first, still saw the BGP session between the PEs
  as established; Sol and Sonnet saw it down. The program waited 30 seconds, which was too short for this case.
- **Four answers of Haiku come from the test of the day before.** In `customer-bgp-off`, the router then
  showed the message "Administrative Shutdown" from CE2. It showed no message to the other three models the
  next day. Haiku's exact cause and their located cause can therefore not be compared.
- **The grades are not independent.** Claude, a model of the same company as two of the tested models,
  graded the causes and the statements, and knew which model wrote each answer.
- **The question assumes a failure.** In the case where nothing is wrong, all models said that they found no
  fault, but suggested other places to check.
- **A small lab.** One VPN, one failure at a time, and prepared failures. A real network has more
  equipment, more noise and several problems at once.

## Conclusion

In this lab, the agent is useful as a first diagnosis: in less than a minute, it reads the network and
usually gives the exact place of the failure. It must not work alone. The separation used in this project
is justified: the agent reads and proposes, the controller makes a dry run, and an engineer decides.

For daily use, the two small models are a reasonable first choice: they cost 13 to 18 times less than the
larger models of the same company. This evaluation is too small to choose between them.

## Possible improvements (not done)

1. Say in the description of `propose_change` which objects the controller writes, including the export policy.
2. Add a tool that lists the routes received from a customer.
3. Make the state of a VPN depend also on the routes between the PEs.
4. Wait until the network is stable before the first question, and ask each model at least 3 times.

After such a change, all the cases must be measured again. These results are only valid for the version
that was measured (commit `4e7960d`).
