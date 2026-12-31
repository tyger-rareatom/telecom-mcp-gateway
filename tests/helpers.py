from typing import Any

from mcp import Client
from mcp.types import TextContent

READ = "support:read"
WRITE = "support:write"


async def ok(client: Client, tool: str, **arguments: Any) -> dict[str, Any]:
    """Call a tool, require success and return its structured result."""
    result = await client.call_tool(tool, arguments)
    assert not result.is_error, result.content
    assert isinstance(result.structured_content, dict)
    return result.structured_content


async def error(client: Client, tool: str, **arguments: Any) -> str:
    """Call a tool, require a tool error and return the message that Claude sees."""
    result = await client.call_tool(tool, arguments)
    assert result.is_error, result.structured_content
    assert isinstance(result.content[0], TextContent)
    return result.content[0].text
