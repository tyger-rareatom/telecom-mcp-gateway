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

### Connect Claude Code

```bash
claude mcp add --transport http telecom http://127.0.0.1:8000/mcp --header "Authorization: Bearer $GATEWAY_TOKEN"
```

In PowerShell, write `$env:GATEWAY_TOKEN` instead of `$GATEWAY_TOKEN`. Then ask:

- "Customer +2105550101 bought data and got no receipt. What happened?"
- "Customer +2105550103 says they paid and got no data. Is that right?"
- "Look up +2145550101." This is an Eastland customer, so Claude finds nothing.

### Run the checks

```bash
uv run pytest
uv run ruff check .
uv run mypy
```

## Find your way around

| Path | Contents |
| --- | --- |
| [`server.py`](src/telecom_mcp_gateway/server.py) | The six tools, and how the parts connect |
| [`auth.py`](src/telecom_mcp_gateway/auth.py) | Token checks, and where the country is decided |
| [`policy.py`](src/telecom_mcp_gateway/policy.py) | Permission and audit checks around every call |
| [`operator_api.py`](src/telecom_mcp_gateway/operator_api.py) | Calls to a country's platform, with retries |
| [`models.py`](src/telecom_mcp_gateway/models.py) | The fields that Claude can see |
| [`operator_simulator/`](src/operator_simulator) | The simulated platforms |
| [`docs/design.md`](docs/design.md) | Why it is built this way |
| [`docs/security.md`](docs/security.md) | Threats, defences and known gaps |

## Not built yet

- Sign-in through a real identity provider. `dev-token` stands in for it.
- A measured score for how often Claude picks the right tool.
- Kubernetes and Terraform files.
- A Java and Spring Boot version of the simulator.
