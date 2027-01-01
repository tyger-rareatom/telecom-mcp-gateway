"""The checks that wrap every tool call: write permission and the audit log.

They live in one middleware, so a new tool gets both without any code of its own.
"""

import time
import uuid

from mcp import MCPError
from mcp.server import MethodHandler, MethodMiddleware, ServerRequestContext
from mcp.types import (
    INTERNAL_ERROR,
    CallToolRequestParams,
    CallToolResult,
    ListToolsResult,
    PaginatedRequestParams,
    Result,
    TextContent,
)

from telecom_mcp_gateway.audit import AuditLog, mask
from telecom_mcp_gateway.auth import READ_SCOPE, WRITE_SCOPE, current_caller, current_country_code

# A tool that is not listed here needs the write scope. Forgetting to list a new
# read tool makes it too strict, never too open.
READ_TOOLS = frozenset(
    {
        "get_subscriber",
        "list_recent_activity",
        "get_ussd_session",
        "trace_message",
        "get_charge",
    }
)

# The only result fields that the audit log keeps. They show whether a resend sent a new SMS
# or repeated an earlier one. Every other field stays out, because it can hold customer data.
AUDITED_RESULT_FIELDS = ("new_message_id", "already_resent")


def required_scope(tool_name: str) -> str:
    return READ_SCOPE if tool_name in READ_TOOLS else WRITE_SCOPE


def _text(result: CallToolResult) -> str:
    return " ".join(block.text for block in result.content if isinstance(block, TextContent))


def _audited_fields(result: Result) -> dict[str, object]:
    content = result.structured_content if isinstance(result, CallToolResult) else None
    if not isinstance(content, dict):
        return {}
    return {name: mask(content[name]) for name in AUDITED_RESULT_FIELDS if name in content}


class ToolPolicy(MethodMiddleware):
    def __init__(self, audit_log: AuditLog) -> None:
        self._audit_log = audit_log

    async def on_list_tools(
        self,
        ctx: ServerRequestContext,
        params: PaginatedRequestParams,
        call_next: MethodHandler[PaginatedRequestParams, ListToolsResult],
    ) -> ListToolsResult:
        """Show only the tools that this caller can use."""
        result = await call_next(ctx, params)
        scopes = current_caller().scopes
        result.tools = [tool for tool in result.tools if required_scope(tool.name) in scopes]
        result.cache_scope = "private"  # The list differs between callers.
        return result

    async def on_call_tool(
        self,
        ctx: ServerRequestContext,
        params: CallToolRequestParams,
        call_next: MethodHandler[CallToolRequestParams, Result],
    ) -> Result:
        caller = current_caller()
        entry = {
            "call_id": str(uuid.uuid4()),
            "user": caller.subject,
            "client": caller.client_id,
            "country": current_country_code(),
            "tool": mask(params.name),
            "arguments": mask(params.arguments or {}),
        }

        scope = required_scope(params.name)
        if scope not in caller.scopes:
            self._record(entry, status="denied")
            message = f"Not allowed: this tool needs the {scope} permission."
            return CallToolResult(content=[TextContent(text=message)], is_error=True)

        # Record first. If the log is unavailable, the tool does not run.
        self._record(entry, status="started")
        started = time.perf_counter()
        outcome: dict[str, object] = {"status": "failed"}
        try:
            result = await call_next(ctx, params)
            if isinstance(result, CallToolResult) and result.is_error:
                outcome = {"status": "error", "reason": mask(_text(result))}
            else:
                outcome = {"status": "ok", **_audited_fields(result)}
            return result
        finally:
            duration_ms = round((time.perf_counter() - started) * 1000)
            self._record(entry, **outcome, duration_ms=duration_ms)

    def _record(self, entry: dict[str, object], **outcome: object) -> None:
        try:
            self._audit_log.write(**entry, **outcome)
        except OSError as error:
            raise MCPError(INTERNAL_ERROR, "The audit log is unavailable.") from error
