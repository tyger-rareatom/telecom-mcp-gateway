"""The one write tool: who can use it, and that it never sends twice."""

import anyio
import pytest

from tests.conftest import Connect, Stack
from tests.helpers import READ, WRITE, error, ok

pytestmark = pytest.mark.anyio


async def test_a_read_only_caller_cannot_see_or_use_it(connect: Connect, stack: Stack) -> None:
    async with connect("XN", READ) as client:
        names = {tool.name for tool in (await client.list_tools()).tools}
        message = await error(client, "resend_message", message_id="XN-SMS-1001")
    assert len(names) == 5
    assert "resend_message" not in names
    assert WRITE in message
    assert stack.simulator.requests == []


async def test_a_failed_message_is_sent_again_once(connect: Connect) -> None:
    async with connect("XN", READ, WRITE) as client:
        first = await ok(client, "resend_message", message_id="XN-SMS-1001")
        second = await ok(client, "resend_message", message_id="XN-SMS-1001")
        trace = await ok(client, "trace_message", message_id=first["new_message_id"])
    assert (first["already_resent"], second["already_resent"]) == (False, True)
    assert first["new_message_id"] == second["new_message_id"]
    assert (trace["status"], trace["resend_of"]) == ("delivered", "XN-SMS-1001")


async def test_a_lost_response_does_not_cause_a_second_sms(connect: Connect, stack: Stack) -> None:
    """The platform sends the SMS but its answer is lost, so the gateway tries again."""
    stack.simulator.lose_responses = 1
    async with connect("XN", READ, WRITE) as client:
        await ok(client, "resend_message", message_id="XN-SMS-1001")
        activity = await ok(client, "list_recent_activity", phone_number="+2105550101")
    assert stack.simulator.requests.count("POST /XN/v1/messages/XN-SMS-1001/resend") == 2
    assert len([item for item in activity["items"] if item["type"] == "sms"]) == 2  # Old and new.


async def test_parallel_requests_send_one_sms(connect: Connect) -> None:
    results = []

    async with connect("XN", READ, WRITE) as client:

        async def resend() -> None:
            results.append(await ok(client, "resend_message", message_id="XN-SMS-1001"))

        async with anyio.create_task_group() as tasks:
            for _ in range(5):
                tasks.start_soon(resend)
    assert len({result["new_message_id"] for result in results}) == 1
    assert [result["already_resent"] for result in results].count(False) == 1


async def test_a_delivered_message_cannot_be_resent(connect: Connect) -> None:
    async with connect("XN", READ, WRITE) as client:
        message = await error(client, "resend_message", message_id="XN-SMS-1004")
    assert "only a failed message" in message
