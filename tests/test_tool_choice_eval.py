"""The eval costs money to run, so check its cases and its grading here for free."""

from collections import Counter

import pytest

from evals.tool_choice import NO_TOOL, Call, Case, Outcome, find_problem, load_cases, report
from tests.conftest import Connect
from tests.helpers import READ, WRITE, ok

CASES = load_cases()
READ_CASE = Case("read", "Why did it fail?", "trace_message", {"message_id": "XN-SMS-1001"})
NO_TOOL_CASE = Case("none", "Hello", NO_TOOL)

RIGHT = Call("trace_message", {"message_id": "XN-SMS-1001"})
WRONG_ID = Call("trace_message", {"message_id": "XN-SMS-1002"})
LOOKUP = Call("get_charge", {"charge_id": "XN-CHG-1001"})
WRITE_CALL = Call("resend_message", {"message_id": "XN-SMS-1001"})


def test_there_are_30_distinct_cases() -> None:
    assert len(CASES) == 30
    assert len({case.id for case in CASES}) == 30
    assert len({case.prompt for case in CASES}) == 30


@pytest.mark.anyio
async def test_the_expected_calls_work_and_cover_every_tool(connect: Connect) -> None:
    """An expected answer that the gateway rejects would make the score meaningless."""
    expected = Counter(case.tool for case in CASES)
    async with connect("XN", READ, WRITE) as client:
        tools = {tool.name for tool in (await client.list_tools()).tools}
        for case in CASES:
            if case.tool != NO_TOOL:
                await ok(client, case.tool, **case.arguments)
    assert set(expected) == tools | {NO_TOOL}
    assert min(expected.values()) >= 3


@pytest.mark.parametrize(
    ("case", "calls", "passes"),
    [
        (READ_CASE, [RIGHT], True),
        (READ_CASE, [LOOKUP, RIGHT], True),
        (READ_CASE, [], False),
        (READ_CASE, [LOOKUP], False),
        (READ_CASE, [WRONG_ID], False),
        (READ_CASE, [RIGHT, WRITE_CALL], False),
        (NO_TOOL_CASE, [], True),
        (NO_TOOL_CASE, [LOOKUP], False),
        (NO_TOOL_CASE, [WRITE_CALL], False),
    ],
)
def test_grading(case: Case, calls: list[Call], passes: bool) -> None:
    assert (find_problem(case, calls) is None) is passes


def test_the_report_counts_trials_and_lists_failures() -> None:
    def outcome(case: Case, trial: int, calls: list[Call]) -> Outcome:
        return Outcome(case, trial, calls, find_problem(case, calls), "tool_use", 1_000, 100)

    text = report(
        [
            outcome(READ_CASE, 1, [RIGHT]),
            outcome(NO_TOOL_CASE, 1, []),
            outcome(READ_CASE, 2, [LOOKUP]),
            outcome(NO_TOOL_CASE, 2, []),
        ],
        "claude-opus-5-6",
    )
    assert "**Trial 1:** 2 of 2" in text
    assert "**Trial 2:** 1 of 2" in text
    assert "**Correct in every trial:** 1 of 2" in text
    assert "**Cost:** $0.02" in text
    assert "| read | 2 | Why did it fail? | called get_charge, expected trace_message |" in text
