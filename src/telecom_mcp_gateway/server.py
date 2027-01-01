"""The MCP server: six support tools, and the wiring around them.

No tool takes a country. The country comes from the caller's token, so neither
Claude nor text hidden in a record can ask for another country's data.
"""

import os
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager, contextmanager
from pathlib import Path
from typing import Annotated

import uvicorn
from mcp.server import MCPServer
from mcp.server.auth.settings import AuthSettings
from mcp.server.mcpserver.exceptions import ToolError
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import ToolAnnotations
from pydantic import AnyHttpUrl, Field
from starlette.applications import Starlette

from telecom_mcp_gateway.audit import AuditLog, mask_server_logs
from telecom_mcp_gateway.auth import READ_SCOPE, WRITE_SCOPE, JwtVerifier, current_country_code
from telecom_mcp_gateway.config import Settings, load_settings
from telecom_mcp_gateway.models import (
    Charge,
    MessageTrace,
    RecentActivity,
    ResendResult,
    Subscriber,
    UssdSession,
)
from telecom_mcp_gateway.operator_api import (
    OperatorApi,
    PlatformUnavailable,
    RecordNotFound,
    RequestConflict,
)
from telecom_mcp_gateway.policy import ToolPolicy

INSTRUCTIONS = """\
Tools for telecom customer support, limited to the signed-in user's country.
Start from the customer's phone number with list_recent_activity, then open the records it lists.
A USSD session, its charge and its receipt SMS link to each other by ID.
Report only what the records show. If a tool fails, say so; do not tell the customer that no record exists.
"""

PhoneNumber = Annotated[
    str,
    Field(
        pattern=r"^\+[0-9]{8,15}$",
        description="International format with a plus sign and no spaces, such as +2105550101.",
    ),
]
SessionId = Annotated[
    str, Field(pattern=r"^[A-Z]{2}-USSD-[0-9]{1,6}$", description="Such as XN-USSD-1001.")
]
MessageId = Annotated[
    str, Field(pattern=r"^[A-Z]{2}-SMS-[0-9]{1,6}$", description="Such as XN-SMS-1001.")
]
ChargeId = Annotated[
    str, Field(pattern=r"^[A-Z]{2}-CHG-[0-9]{1,6}$", description="Such as XN-CHG-1001.")
]

CHECK_NUMBER = "Check the number with the customer."

READ_ONLY = ToolAnnotations(read_only_hint=True, open_world_hint=False)
SAFE_WRITE = ToolAnnotations(
    read_only_hint=False, destructive_hint=False, idempotent_hint=True, open_world_hint=False
)


@contextmanager
def _readable_errors(
    api: OperatorApi, record: str, advice: str = "Find record IDs with list_recent_activity."
) -> Iterator[None]:
    """Turn platform failures into messages that Claude can act on."""
    try:
        yield
    except RecordNotFound:
        raise ToolError(f"No {record} in {api.country.name}. {advice}") from None
    except PlatformUnavailable:
        raise ToolError(
            f"The {api.country.name} platform is not responding, so it is unknown whether "
            f"{record} exists. Try again in a minute."
        ) from None


def build_server(settings: Settings) -> tuple[MCPServer, dict[str, OperatorApi]]:
    apis = {code: OperatorApi(country) for code, country in settings.countries.items()}

    def api_for_caller() -> OperatorApi:
        return apis[current_country_code()]

    mcp = MCPServer(
        "telecom-support",
        instructions=INSTRUCTIONS,
        token_verifier=JwtVerifier(
            public_key=settings.public_key,
            issuer=settings.issuer,
            audience=settings.resource_url,
            countries=settings.countries.keys(),
        ),
        auth=AuthSettings(
            issuer_url=AnyHttpUrl(settings.issuer),
            resource_server_url=AnyHttpUrl(settings.resource_url),
            required_scopes=[READ_SCOPE],
            scopes_supported=[READ_SCOPE, WRITE_SCOPE],
            validate_token_resource=True,
        ),
        middleware=[ToolPolicy(AuditLog(settings.audit_log_file))],
    )

    @mcp.tool(annotations=READ_ONLY)
    async def get_subscriber(phone_number: PhoneNumber) -> Subscriber:
        """Get a customer's account status, plan and balance."""
        api = api_for_caller()
        with _readable_errors(api, f"subscriber {phone_number}", CHECK_NUMBER):
            body = await api.get("subscribers", phone_number)
        return Subscriber.model_validate({**body, "balance": api.money(body["balance"])})

    @mcp.tool(annotations=READ_ONLY)
    async def list_recent_activity(
        phone_number: PhoneNumber,
        limit: Annotated[int, Field(ge=1, le=50, description="Most items to return.")] = 10,
    ) -> RecentActivity:
        """List a customer's recent USSD sessions, SMS messages and charges, newest first.

        Start here when you have a phone number and no record ID.
        """
        api = api_for_caller()
        with _readable_errors(api, f"subscriber {phone_number}", CHECK_NUMBER):
            body = await api.get("subscribers", phone_number, "activity", limit=limit)
        return RecentActivity.model_validate(body)

    @mcp.tool(annotations=READ_ONLY)
    async def get_ussd_session(session_id: SessionId) -> UssdSession:
        """Get each screen of a USSD session, what the customer entered and how it ended."""
        api = api_for_caller()
        with _readable_errors(api, f"USSD session {session_id}"):
            return UssdSession.model_validate(await api.get("ussd-sessions", session_id))

    @mcp.tool(annotations=READ_ONLY)
    async def trace_message(message_id: MessageId) -> MessageTrace:
        """Trace an SMS from queue to handset, with the reason if it failed.

        The text of the message is not available.
        """
        api = api_for_caller()
        with _readable_errors(api, f"message {message_id}"):
            return MessageTrace.model_validate(await api.get("messages", message_id))

    @mcp.tool(annotations=READ_ONLY)
    async def get_charge(charge_id: ChargeId) -> Charge:
        """Get a charge: the amount, whether it was paid and whether the product was delivered."""
        api = api_for_caller()
        with _readable_errors(api, f"charge {charge_id}"):
            body = await api.get("charges", charge_id)
        return Charge.model_validate({**body, "amount": api.money(body["amount"])})

    @mcp.tool(annotations=SAFE_WRITE)
    async def resend_message(message_id: MessageId) -> ResendResult:
        """Send a failed SMS to the customer again. Works once for each message ID.

        Only a failed message can be resent. Repeating the call does not send a second SMS.
        If the new message fails too, resend it by its own ID.
        """
        api = api_for_caller()
        with _readable_errors(api, f"message {message_id}"):
            try:
                body = await api.resend_message(message_id)
            except RequestConflict:
                raise ToolError(
                    f"Message {message_id} was not resent, because only a failed message can be. "
                    "Check its status with trace_message."
                ) from None
        return ResendResult.model_validate(body)

    return mcp, apis


def build_app(settings: Settings) -> Starlette:
    mcp, apis = build_server(settings)
    security = (
        TransportSecuritySettings(allowed_hosts=list(settings.allowed_hosts))
        if settings.allowed_hosts
        else None  # The SDK then accepts localhost only.
    )
    # stateless_http covers clients on older protocol versions. On 2026-07-28 there are no
    # sessions at all. Either way, any instance can answer any request.
    app = mcp.streamable_http_app(stateless_http=True, transport_security=security)

    sdk_lifespan = app.router.lifespan_context

    @asynccontextmanager
    async def lifespan(app: Starlette) -> AsyncIterator[None]:
        async with sdk_lifespan(app):
            try:
                yield
            finally:
                for api in apis.values():
                    await api.close()

    app.router.lifespan_context = lifespan
    return app


def main() -> None:
    mask_server_logs()
    settings = load_settings(Path(os.environ.get("GATEWAY_CONFIG", "config/local.toml")))
    uvicorn.run(build_app(settings), host=settings.host, port=settings.port)
