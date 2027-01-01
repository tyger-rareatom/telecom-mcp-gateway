"""What Claude can learn from the tools, and what it must not see."""

import json
from datetime import UTC, datetime, timedelta

import pytest

from tests.conftest import Connect, Stack
from tests.helpers import READ, WRITE, error, ok

pytestmark = pytest.mark.anyio


async def test_a_missing_receipt_can_be_explained_from_the_phone_number(connect: Connect) -> None:
    async with connect("XN") as client:
        activity = await ok(client, "list_recent_activity", phone_number="+2105550101")
        ids = {item["type"]: item["id"] for item in activity["items"]}
        charge = await ok(client, "get_charge", charge_id=ids["charge"])
        message = await ok(client, "trace_message", message_id=ids["sms"])

    assert [item["type"] for item in activity["items"]] == ["sms", "charge", "ussd_session"]
    assert (charge["payment_status"], charge["product_status"]) == ("completed", "delivered")
    assert message["status"] == "failed"
    assert "switched off" in message["events"][-1]["detail"]


async def test_a_timed_out_session_has_no_charge(connect: Connect) -> None:
    async with connect("XN") as client:
        session = await ok(client, "get_ussd_session", session_id="XN-USSD-1002")
    assert session["outcome"] == "timed_out"
    assert session["charge_id"] is None
    assert session["steps"][-1]["customer_input"] is None


async def test_a_paid_product_that_never_arrived_is_visible(connect: Connect) -> None:
    async with connect("XN") as client:
        charge = await ok(client, "get_charge", charge_id="XN-CHG-1003")
    assert (charge["payment_status"], charge["product_status"]) == ("completed", "not_delivered")


@pytest.mark.parametrize(
    ("country", "phone_number", "amount"),
    [
        ("XN", "+2105550101", "11.00"),
        ("XE", "+2145550101", "275.00"),
        ("XS", "+2155550101", "1650"),
    ],
)
async def test_amounts_use_each_currency_s_decimals(
    connect: Connect, country: str, phone_number: str, amount: str
) -> None:
    async with connect(country) as client:
        subscriber = await ok(client, "get_subscriber", phone_number=phone_number)
    assert subscriber["balance"] == {"amount": amount, "currency": f"{country}D"}


async def test_names_and_sms_text_never_leave_the_gateway(connect: Connect) -> None:
    async with connect("XN") as client:
        subscriber = await ok(client, "get_subscriber", phone_number="+2105550101")
        message = await ok(client, "trace_message", message_id="XN-SMS-1001")
    assert "Test Customer" not in json.dumps([subscriber, message])
    assert "full_name" not in subscriber
    assert "text" not in message


async def test_activity_reports_when_there_is_more(connect: Connect) -> None:
    async with connect("XN") as client:
        short = await ok(client, "list_recent_activity", phone_number="+2105550101", limit=1)
        full = await ok(client, "list_recent_activity", phone_number="+2105550101")
    assert (len(short["items"]), short["has_more"]) == (1, True)
    assert (len(full["items"]), full["has_more"]) == (3, False)


async def test_malformed_ids_never_reach_the_platform(connect: Connect, stack: Stack) -> None:
    async with connect("XN") as client:
        for bad in ("../../XE/v1/messages/XE-SMS-2001", "XN-SMS-1001/resend", "1001", ""):
            await error(client, "trace_message", message_id=bad)
    assert stack.simulator.requests == []


async def test_an_outage_is_not_reported_as_a_missing_record(
    connect: Connect, stack: Stack
) -> None:
    stack.simulator.lose_responses = 2
    async with connect("XN") as client:
        message = await error(client, "get_charge", charge_id="XN-CHG-1001")
    assert "not responding" in message
    assert "No charge" not in message


async def test_one_failed_read_is_retried(connect: Connect, stack: Stack) -> None:
    stack.simulator.lose_responses = 1
    async with connect("XN") as client:
        await ok(client, "get_charge", charge_id="XN-CHG-1001")


async def test_two_instances_can_serve_one_client_in_turn(connect: Connect, stack: Stack) -> None:
    """No session state: the resend goes to one instance and the repeat to the other."""
    first_url, second_url = stack.urls
    async with (
        connect("XN", READ, WRITE, url=first_url) as first,
        connect("XN", READ, WRITE, url=second_url) as second,
    ):
        for client in (first, second, first, second):
            await ok(client, "trace_message", message_id="XN-SMS-1001")
        sent = await ok(first, "resend_message", message_id="XN-SMS-1001")
        repeat = await ok(second, "resend_message", message_id="XN-SMS-1001")
    assert repeat["already_resent"] is True
    assert repeat["new_message_id"] == sent["new_message_id"]


async def test_the_records_are_recent_and_in_the_past(connect: Connect) -> None:
    async with connect("XN", READ, WRITE) as client:
        sent = await ok(client, "resend_message", message_id="XN-SMS-1001")
        activity = await ok(client, "list_recent_activity", phone_number="+2105550101")
    now = datetime.now(UTC)
    times = [datetime.fromisoformat(item["time"]) for item in activity["items"]]
    assert activity["items"][0]["id"] == sent["new_message_id"]
    assert all(now - timedelta(hours=3) < time <= now for time in times)


async def test_an_unknown_number_does_not_send_claude_in_a_circle(connect: Connect) -> None:
    async with connect("XN") as client:
        message = await error(client, "list_recent_activity", phone_number="+2105559999")
    assert "Check the number" in message
    assert "with list_recent_activity" not in message
