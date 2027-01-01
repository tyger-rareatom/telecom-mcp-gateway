"""Every tool call leaves a record, and a call that cannot be recorded does not run."""

import logging
import sys

import pytest
from mcp import MCPError
from uvicorn.logging import AccessFormatter

from telecom_mcp_gateway.audit import mask_server_logs
from tests.conftest import Connect, Stack
from tests.helpers import READ, WRITE, error, ok

pytestmark = pytest.mark.anyio


async def test_a_call_is_recorded_before_and_after(connect: Connect, stack: Stack) -> None:
    async with connect("XN") as client:
        await ok(client, "get_charge", charge_id="XN-CHG-1001")
    started, finished = stack.audit()
    assert (started["status"], finished["status"]) == ("started", "ok")
    assert started["call_id"] == finished["call_id"]
    assert finished["duration_ms"] >= 0
    for entry in (started, finished):
        assert entry["user"] == "demo-agent"
        assert entry["country"] == "XN"
        assert entry["tool"] == "get_charge"
        assert entry["arguments"] == {"charge_id": "XN-CHG-1001"}


async def test_refused_and_failed_calls_are_recorded_too(connect: Connect, stack: Stack) -> None:
    async with connect("XN", READ) as client:
        await error(client, "resend_message", message_id="XN-SMS-1001")  # No permission.
        await error(client, "get_charge", charge_id="XE-CHG-2001")  # Another country's record.
        await error(client, "get_charge", charge_id="not an id")  # Invalid argument.
        await error(client, "delete_everything")  # No such tool.
    statuses = [(entry["tool"], entry["status"]) for entry in stack.audit()]
    assert statuses == [
        ("resend_message", "denied"),
        ("get_charge", "started"),
        ("get_charge", "error"),
        ("get_charge", "started"),
        ("get_charge", "error"),
        ("delete_everything", "denied"),
    ]


async def test_a_repeated_resend_is_marked_as_a_repeat(connect: Connect, stack: Stack) -> None:
    async with connect("XN", READ, WRITE) as client:
        sent = await ok(client, "resend_message", message_id="XN-SMS-1001")
        await ok(client, "resend_message", message_id="XN-SMS-1001")
    first, second = [entry for entry in stack.audit() if entry["status"] == "ok"]
    assert (first["already_resent"], second["already_resent"]) == (False, True)
    assert first["new_message_id"] == second["new_message_id"] == sent["new_message_id"]


async def test_a_resend_with_one_lost_answer_is_marked_as_a_repeat(
    connect: Connect, stack: Stack
) -> None:
    stack.simulator.lose_responses = 1  # The gateway's second try finds the SMS already sent.
    async with connect("XN", READ, WRITE) as client:
        await ok(client, "resend_message", message_id="XN-SMS-1001")
    assert (stack.audit()[-1]["status"], stack.audit()[-1]["already_resent"]) == ("ok", True)


async def test_a_resend_with_both_answers_lost_is_an_error_then_a_repeat(
    connect: Connect, stack: Stack
) -> None:
    """The SMS was sent, but the gateway cannot know that until the next call."""
    stack.simulator.lose_responses = 2
    async with connect("XN", READ, WRITE) as client:
        await error(client, "resend_message", message_id="XN-SMS-1001")
        await ok(client, "resend_message", message_id="XN-SMS-1001")
    unknown, repeat = [entry for entry in stack.audit() if entry["status"] != "started"]
    assert unknown["status"] == "error"
    assert "not responding" in unknown["reason"]
    assert "already_resent" not in unknown
    assert repeat["already_resent"] is True


async def test_a_refused_resend_is_recorded_with_its_reason(connect: Connect, stack: Stack) -> None:
    async with connect("XN", READ, WRITE) as client:
        sent = await ok(client, "resend_message", message_id="XN-SMS-1001")
        await error(client, "resend_message", message_id=sent["new_message_id"])  # Delivered.
    entry = stack.audit()[-1]
    assert entry["status"] == "error"
    assert "only a failed message can be" in entry["reason"]
    assert "already_resent" not in entry


async def test_customer_data_in_results_is_not_recorded(connect: Connect, stack: Stack) -> None:
    async with connect("XN") as client:
        await ok(client, "get_subscriber", phone_number="+2105550101")
    started, finished = stack.audit()
    assert finished.keys() - started.keys() == {"duration_ms"}


async def test_phone_numbers_are_masked(connect: Connect, stack: Stack) -> None:
    async with connect("XN") as client:
        await ok(client, "get_subscriber", phone_number="+2105550101")
        # Also when Claude puts the number in the wrong place.
        await error(client, "get_charge", charge_id="+2105550101", note={"2105550101": 2105550101})
    assert stack.audit()[0]["arguments"] == {"phone_number": "+210***101"}
    assert "5550101" not in stack.settings.audit_log_file.read_text()


async def test_an_attempt_on_another_country_s_customer_is_recognisable(
    connect: Connect, stack: Stack
) -> None:
    async with connect("XN") as client:
        await error(client, "get_subscriber", phone_number="+2145550101")
    entry = stack.audit()[-1]
    assert entry["arguments"] == {"phone_number": "+214***101"}
    assert "No subscriber +214***101 in Northland" in entry["reason"]


def test_server_logs_hide_phone_numbers(capsys: pytest.CaptureFixture[str]) -> None:
    """Use the web server's real access log format, which reads the arguments one by one."""
    original = logging.getLogRecordFactory()
    handler = logging.StreamHandler(sys.stderr)
    handler.setFormatter(AccessFormatter("%(client_addr)s %(request_line)s %(status_code)s"))
    logger = logging.getLogger("test.access")
    logger.addHandler(handler)
    try:
        mask_server_logs()
        path = "/XN/v1/subscribers/%2B2105550101/activity?limit=10"
        logger.error('%s - "%s %s HTTP/%s" %d', "127.0.0.1:50000", "GET", path, "1.1", 200)
    finally:
        logging.setLogRecordFactory(original)
        logger.removeHandler(handler)
    line = capsys.readouterr().err
    assert "2105550101" not in line
    assert "GET /XN/v1/subscribers/%2B210***101/activity?limit=10 HTTP/1.1 200" in line


async def test_no_audit_log_means_no_access(connect: Connect, stack: Stack) -> None:
    stack.settings.audit_log_file.mkdir()  # A directory here makes every write fail.
    async with connect("XN", READ, WRITE) as client:
        with pytest.raises(MCPError, match="audit log is unavailable"):
            await client.call_tool("resend_message", {"message_id": "XN-SMS-1001"})
    assert stack.simulator.requests == []
