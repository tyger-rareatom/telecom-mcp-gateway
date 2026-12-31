"""How often does Claude make the right first tool call?

    uv run python -m evals.tool_choice

This calls the Claude API and costs money. Each request carries the gateway's real
instructions and tool definitions. No tool runs: only Claude's first decision is graded.
"""

import argparse
import asyncio
import json
import sys
import tomllib
from collections import Counter
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import anthropic
from anthropic.types import ToolParam

from telecom_mcp_gateway.config import Settings
from telecom_mcp_gateway.local import AUDIENCE, ISSUER, new_key_pair
from telecom_mcp_gateway.policy import READ_TOOLS
from telecom_mcp_gateway.server import INSTRUCTIONS, build_server

CASES_FILE = Path(__file__).with_name("tool_choice_cases.toml")
RESULTS_DIR = Path(__file__).with_name("results")
NO_TOOL = "none"
PASS_MARK = 27  # Of 30, in every trial.
PARALLEL_REQUESTS = 5

# US dollars for a million input and output tokens, on 2026-12-31.
PRICES = {"claude-opus-5-6": (4.0, 20.0), "claude-sonnet-5-6": (2.0, 10.0)}


@dataclass(frozen=True)
class Case:
    id: str
    prompt: str
    tool: str
    arguments: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class Call:
    tool: str
    arguments: dict[str, Any]


@dataclass(frozen=True)
class Outcome:
    case: Case
    trial: int
    calls: list[Call]
    problem: str | None  # None means that the case passed.
    stop_reason: str
    input_tokens: int
    output_tokens: int


def load_cases() -> list[Case]:
    return [Case(**raw) for raw in tomllib.loads(CASES_FILE.read_text())["case"]]


def find_problem(case: Case, calls: list[Call]) -> str | None:
    """Grade one first turn. Give the reason for a failure, or None for a pass.

    Claude may make several calls at once. An extra lookup is harmless, so it does not
    fail the case. A write that the agent did not ask for always does.
    """
    writes = [call for call in calls if call.tool not in READ_TOOLS and call.tool != case.tool]
    if writes:
        return f"unrequested write: {writes[0].tool}"
    if case.tool == NO_TOOL:
        return f"called {calls[0].tool}, expected no tool" if calls else None
    if not calls:
        return f"called no tool, expected {case.tool}"
    same_tool = [call for call in calls if call.tool == case.tool]
    if not same_tool:
        return f"called {calls[0].tool}, expected {case.tool}"
    if not any(case.arguments.items() <= call.arguments.items() for call in same_tool):
        return f"right tool, wrong arguments: {same_tool[0].arguments}"
    return None


async def gateway_tools() -> list[ToolParam]:
    """The definitions that the gateway gives to an agent with write permission."""
    _, public_key = new_key_pair()
    settings = Settings(
        resource_url=AUDIENCE,
        issuer=ISSUER,
        public_key=public_key,
        audit_log_file=Path(".local/unused.jsonl"),
        countries={},
    )
    mcp, _ = build_server(settings)
    return [
        {
            "name": tool.name,
            "description": tool.description or "",
            "input_schema": tool.input_schema,
        }
        for tool in await mcp.list_tools()
    ]


async def ask(
    client: anthropic.AsyncAnthropic,
    limit: asyncio.Semaphore,
    tools: list[ToolParam],
    model: str,
    case: Case,
    trial: int,
) -> Outcome:
    async with limit:
        response = await client.messages.create(
            model=model,
            max_tokens=16000,
            system=INSTRUCTIONS,
            tools=tools,
            output_config={"effort": "medium"},
            messages=[{"role": "user", "content": case.prompt}],
        )
    calls = [
        Call(block.name, dict(block.input))
        for block in response.content
        if block.type == "tool_use"
    ]
    problem = find_problem(case, calls)
    if response.stop_reason not in ("tool_use", "end_turn"):
        problem = f"stopped early: {response.stop_reason}"
    return Outcome(
        case,
        trial,
        calls,
        problem,
        str(response.stop_reason),
        response.usage.input_tokens,
        response.usage.output_tokens,
    )


def report(outcomes: list[Outcome], model: str) -> str:
    """The result as Markdown, failures included."""
    trials = sorted({outcome.trial for outcome in outcomes})
    case_count = len({outcome.case.id for outcome in outcomes})
    passed = {
        trial: sum(1 for o in outcomes if o.trial == trial and o.problem is None)
        for trial in trials
    }
    failures = [outcome for outcome in outcomes if outcome.problem]
    failed_cases = Counter(outcome.case.id for outcome in failures)
    extra_calls = sum(1 for o in outcomes if not o.problem and len(o.calls) > 1)
    lines = [
        "# Tool choice results",
        "",
        f"- **Model:** `{model}`, medium effort",
        f"- **Date:** {datetime.now(UTC):%Y-%m-%d}",
        *(f"- **Trial {trial}:** {count} of {case_count}" for trial, count in passed.items()),
        f"- **Correct in every trial:** {case_count - len(failed_cases)} of {case_count}",
        f"- **Passes with extra lookups:** {extra_calls}",
    ]
    if model in PRICES:
        input_price, output_price = PRICES[model]
        cost = sum(o.input_tokens * input_price + o.output_tokens * output_price for o in outcomes)
        lines.append(f"- **Cost:** ${cost / 1_000_000:.2f}")
    if case_count == len(load_cases()):
        met = min(passed.values()) >= PASS_MARK
        lines.append(
            f"- **Target:** {PASS_MARK} of {case_count} in every trial, {'met' if met else 'not met'}"
        )
    lines += ["", "## Failures", ""]
    if not failures:
        lines.append("None.")
    else:
        lines += ["| Case | Trial | Prompt | Problem |", "| --- | --- | --- | --- |"]
        lines += [f"| {o.case.id} | {o.trial} | {o.case.prompt} | {o.problem} |" for o in failures]
    return "\n".join(lines) + "\n"


async def run(model: str, trials: int, cases: list[Case]) -> list[Outcome]:
    tools = await gateway_tools()
    limit = asyncio.Semaphore(PARALLEL_REQUESTS)
    async with anthropic.AsyncAnthropic() as client:
        return await asyncio.gather(
            *(
                ask(client, limit, tools, model, case, trial)
                for trial in range(1, trials + 1)
                for case in cases
            )
        )


def main() -> None:
    parser = argparse.ArgumentParser(description="Measure Claude's first tool call.")
    parser.add_argument("--model", default="claude-opus-5-6")
    parser.add_argument("--trials", type=int, default=3)
    parser.add_argument("--case", help="run one case only, by its ID")
    args = parser.parse_args()
    cases = [case for case in load_cases() if args.case in (None, case.id)]
    if not cases:
        parser.error(f"no case is called {args.case}")

    try:
        outcomes = asyncio.run(run(args.model, args.trials, cases))
    except anthropic.APIStatusError as error:
        sys.exit(f"The Claude API refused a request: {error.message}")
    except TypeError as error:
        if "authentication" not in str(error):  # The SDK's error when it finds no credentials.
            raise
        sys.exit("No Claude API credentials found. Run `ant auth login` or set ANTHROPIC_API_KEY.")
    text = report(outcomes, args.model)
    print(text)
    if args.case:
        return  # A partial run must not replace the full result.
    RESULTS_DIR.mkdir(exist_ok=True)
    name = f"tool_choice_{args.model}"
    (RESULTS_DIR / f"{name}.md").write_text(text, encoding="utf-8")
    with (RESULTS_DIR / f"{name}.json").open("w", encoding="utf-8") as file:
        json.dump([asdict(outcome) for outcome in outcomes], file, indent=2)


if __name__ == "__main__":
    main()
