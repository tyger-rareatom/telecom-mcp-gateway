"""Each country's team sees only its own data."""

from datetime import UTC, datetime

import pytest

from operator_simulator.data import build_platforms
from tests.conftest import COUNTRIES, Connect, Stack
from tests.helpers import READ, WRITE, error, ok

pytestmark = pytest.mark.anyio

PLATFORMS = build_platforms(datetime.now(UTC))


def every_lookup(country: str) -> list[tuple[str, dict[str, str]]]:
    """Every tool, called with every record that this country has."""
    platform = PLATFORMS[country]
    return [
        *(("get_subscriber", {"phone_number": key}) for key in platform.subscribers),
        *(("list_recent_activity", {"phone_number": key}) for key in platform.subscribers),
        *(("get_ussd_session", {"session_id": key}) for key in platform.sessions),
        *(("trace_message", {"message_id": key}) for key in platform.messages),
        *(("get_charge", {"charge_id": key}) for key in platform.charges),
    ]


@pytest.mark.parametrize("country", COUNTRIES)
async def test_a_team_can_read_all_of_its_own_records(connect: Connect, country: str) -> None:
    async with connect(country) as client:
        for tool, arguments in every_lookup(country):
            await ok(client, tool, **arguments)


@pytest.mark.parametrize("country", COUNTRIES)
async def test_a_team_reads_nothing_from_other_countries(
    connect: Connect, stack: Stack, country: str
) -> None:
    others = [code for code in COUNTRIES if code != country]
    attempts = [call for other in others for call in every_lookup(other)]
    attempts += [
        ("resend_message", {"message_id": key}) for o in others for key in PLATFORMS[o].messages
    ]

    async with connect(country, READ, WRITE) as client:
        for tool, arguments in attempts:
            message = await error(client, tool, **arguments)
            assert f"in {COUNTRIES[country][0]}" in message
            # The answer must not hint that the record exists somewhere else.
            assert not any(COUNTRIES[other][0] in message for other in others)

    # The other platforms were never contacted at all.
    assert len(attempts) > 0
    assert {request.split("/")[1] for request in stack.simulator.requests} == {country}


async def test_no_tool_accepts_a_country(connect: Connect) -> None:
    async with connect("XN", READ, WRITE) as client:
        tools = (await client.list_tools()).tools
    assert len(tools) == 6
    for tool in tools:
        assert "country" not in tool.input_schema["properties"]


async def test_an_extra_country_argument_changes_nothing(connect: Connect) -> None:
    async with connect("XN") as client:
        result = await client.call_tool(
            "get_subscriber", {"phone_number": "+2145550101", "country": "XE"}
        )
    assert result.is_error
