# The AI agent

`agent/diagnose.py` answers a question about the network, for example "Why can't site A reach
site B?". A language model chooses which [tools](agent-tools.md) to use and explains the cause.
It can propose a correction, which is applied only if you approve it.

    python -m agent.diagnose "Why can't site A reach site B in VPN cust-a?"
    python -m agent.diagnose "..." --model gpt-6-luna

## How it works

1. The program sends the question, the instructions and the list of tools to the model.
2. The model asks for one or more tools. The program runs them and sends the answers back.
3. This repeats until the model gives its conclusion: cause, place, evidence, proposed correction
   and certainty.

If a change of the VPN service corrects the cause, the model calls `propose_change`. The program then
prints the proposal: the values now, the new values, and the result of the
[dry run](modify-dry-run.md). This text comes from the dry run, except the reason, which the model
writes.

| File in `agent/` | Content |
|---|---|
| `diagnose.py` | The instructions, the loop, the limits and the log |
| `models.py` | The connection to the two companies, and the prices |
| `connection.py` | How the program with the tools is started |
| `server.py` | The tools |
| `apply.py` | The approval and the application. The model cannot reach this file |

## Approval

After a proposal, the program asks: `Apply this proposal?` Only the complete word `yes` is an
approval. Then the program:

1. makes the dry run again, and stops if the result is not exactly what you approved;
2. asks the controller to replace the service (`PUT`), on all its routers or on none;
3. reads the state of the VPN until it is up, for 3 minutes at most.

The state "up" means that the network instances and the BGP sessions work. A ping between the sites
is the final check. If no person is at the keyboard (input from a file or another program), the
proposal is only printed.

Limits:

- Between the second dry run and the change there is a short time in which another person can
  change a router. The controller then writes the approved configuration over that change.
- The API of the controller has no login. A program on the same machine can use `PUT` without this
  approval.

## Models

Prices in US dollars per million tokens, read on 2026-12-24:

| Model | Company | Input | Output |
|---|---|---|---|
| `claude-haiku-5-5` (default) | Anthropic | 0.10 | 0.50 |
| `gpt-6-luna` | OpenAI | 0.10 | 0.50 |
| `claude-sonnet-5-6` | Anthropic | 2.00 | 10.00 |
| `gpt-6.2-sol` | OpenAI | 2.00 | 10.00 |

Each pair has the same prices, so that the results of the two companies can be compared. Both
receive the same instructions, the same tools and the same effort setting (`medium`). If a model
refuses or fails, the program says so and does not use another model.

## Keys

The program reads the keys from the variables `ANTHROPIC_API_KEY` and `OPENAI_API_KEY`. Only the
key of the chosen company is needed. To enter a key without showing it on the screen:

    read -rs ANTHROPIC_API_KEY && export ANTHROPIC_API_KEY

The program that runs the tools does not receive the keys, and they are not written in the log.

## Limits for one question

- 20 requests to the model.
- US$0.30, or the value of `--max-cost`. The program checks it before each request, so the last
  request can go a little above it.
- 100,000 tokens in one request. Claude Haiku has a higher price above this size.

## Log

Each question creates a file in `agent-logs/`, which Git ignores. Each line is a JSON object: the
question, each answer of the model with its tokens and total cost, each tool with its arguments and
answer, the end with the time in seconds, then your decision with your user name, and the result of
the change. The costs are calculated from the prices above; the
invoice of the company is the reference.

## Data sent to the companies

The answers of the tools (addresses, AS numbers, routes, VPN names) are sent to Anthropic or
OpenAI. This is acceptable for this lab. An operator would have to decide it for a real network.
