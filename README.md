# Telecom MCP gateway

Support teams at a telecom group answer questions like "I paid for data and got no receipt" by
searching several systems by hand. This gateway lets them ask Claude instead. Claude looks up the
USSD session, the charge and the SMS, and each country's team can reach only its own customers.

It is a [Model Context Protocol](https://modelcontextprotocol.io) (MCP) server in Python.

**All data is synthetic.** The countries are fictional and their dialling codes are unassigned, so
no phone number here belongs to a real person.

## How it works

```mermaid
flowchart LR
    agent[Support agent] --> claude[Claude]
    claude -- "MCP over HTTP<br/>signed token" --> gateway
    subgraph gateway [Gateway]
        token[Check token] --> policy[Check permission<br/>and write audit log] --> tools[Six tools]
    end
    tools -- "Northland key" --> xn[Northland platform]
    tools -- "Eastland key" --> xe[Eastland platform]
    tools -- "Southland key" --> xs[Southland platform]
```

| Tool | What it answers |
| --- | --- |
| `list_recent_activity` | What happened on this phone number lately? |
| `get_subscriber` | Is the account active, and what is the balance? |
| `get_ussd_session` | What did the customer see and enter, and how did it end? |
| `trace_message` | Was the SMS delivered? If not, why? |
| `get_charge` | Did the customer pay, and did they get the product? |
| `resend_message` | Send a failed SMS again. Needs the write permission. |

## What the tests prove

| Claim | Test |
| --- | --- |
| No team can read another country's records, tried with every record and every tool | [`test_isolation.py`](tests/test_isolation.py) |
| A token issued for a different server gets a 401 | [`test_tokens.py`](tests/test_tokens.py) |
| A retry never sends a second SMS, even when the first answer is lost | [`test_resend.py`](tests/test_resend.py) |
| Two gateway instances can serve one client in turn | [`test_tools.py`](tests/test_tools.py) |
| A call that cannot be recorded does not run | [`test_audit.py`](tests/test_audit.py) |

The tests start the real servers on real ports and call them with the MCP client from the official SDK.

## Run it

You need [uv](https://docs.astral.sh/uv/getting-started/installation/). It installs Python and the
packages for you.

### See the demo

```bash
uv run demo
```

This also needs [Claude Code](https://code.claude.com/docs). The command starts the gateway and the
simulated platforms with fresh records, signs you in as a Northland support agent for one hour, and opens
Claude Code with the gateway as its only MCP server. It prints four questions to ask. You approve each SMS
yourself. When you leave Claude Code, everything stops.

Already in Claude Code in this folder? Type `/demo`. On Windows it opens the demo in a new window. On other
systems it tells you what to run.

### Run each part yourself

1. Start the gateway and the simulated platforms:

   ```bash
   uv sync
   uv run local-stack
   ```

2. In a second terminal, create a token for a Northland support agent. It is valid for one hour.

   ```bash
   export GATEWAY_TOKEN=$(uv run dev-token --country XN --write)
   ```

   In PowerShell: `$env:GATEWAY_TOKEN = uv run dev-token --country XN --write`

3. Run one support case from start to finish:

   ```bash
   uv run python examples/walkthrough.py
   ```

   Each failed SMS can be resent once. To start again with fresh records, stop `local-stack` with
   Ctrl+C and run it again.

### Connect Claude Code

```bash
claude mcp add --transport http telecom http://127.0.0.1:8000/mcp --header "Authorization: Bearer $GATEWAY_TOKEN"
```

In PowerShell, write `$env:GATEWAY_TOKEN` instead of `$GATEWAY_TOKEN`. Then ask:

- "Customer +2105550101 bought data today and got no receipt. What happened?"
- "Customer +2105550103 says they paid and got no data. Is that right?"
- "Look up +2145550101." This is an Eastland customer, so Claude finds nothing.

### Run the checks

```bash
uv run pytest
uv run ruff check .
uv run mypy
```

### Measure Claude's tool choice

**Result:** Claude Opus 5.6 made the right first tool call in [30 of 30 requests, in each of three
trials](evals/results/tool_choice_claude-opus-5-6.md). The target was 27 of 30.

The eval sends Claude [30 support requests](evals/tool_choice_cases.toml) with the gateway's real tool
definitions, and grades the first tool call. An extra lookup does not fail a case, but a write that
nobody asked for always does.

What the result does not show:

- **Real requests.** The 30 were written from the tool descriptions, not collected from support work.
- **Whole conversations.** No tool runs, so the eval does not test how Claude reads a result or finishes
  a case.
- **Room to improve.** With a perfect score, these requests can reveal that a change made things worse,
  not that it made them better. Harder requests are needed for that.

To run it yourself:

```bash
ant auth login   # or set ANTHROPIC_API_KEY, ant CLI: https://platform.claude.com/docs/en/cli-sdks-libraries/cli/quickstart
uv run python -m evals.tool_choice
```

This calls the Claude API. The full run cost $0.65 on 2026-12-31. Apache Ant is a different program with
the same name.

## Find your way around

| Path | Contents |
| --- | --- |
| [`server.py`](src/telecom_mcp_gateway/server.py) | The six tools, and how the parts connect |
| [`auth.py`](src/telecom_mcp_gateway/auth.py) | Token checks, and where the country is decided |
| [`policy.py`](src/telecom_mcp_gateway/policy.py) | Permission and audit checks around every call |
| [`operator_api.py`](src/telecom_mcp_gateway/operator_api.py) | Calls to a country's platform, with retries |
| [`models.py`](src/telecom_mcp_gateway/models.py) | The fields that Claude can see |
| [`demo.py`](src/telecom_mcp_gateway/demo.py) | The one-command demo |
| [`operator_simulator/`](src/operator_simulator) | The simulated platforms |
| [`evals/`](evals) | The test of Claude's tool choice |
| [`docs/design.md`](docs/design.md) | Why it is built this way |
| [`docs/security.md`](docs/security.md) | Threats, defences and known gaps |

## Not built yet

- Sign-in through a real identity provider. `dev-token` stands in for it.
- An eval of whole support conversations, with harder requests.
- Kubernetes and Terraform files.
- A Java and Spring Boot version of the simulator.
