"""One support case from start to finish, over MCP. Start local-stack first.

The customer says: "I bought a data bundle this morning and never got a receipt."
"""

import asyncio
import os

import httpx2
from mcp import Client
from mcp.client.streamable_http import streamable_http_client

URL = "http://127.0.0.1:8000/mcp"
CUSTOMER = "+2105550101"


async def main() -> None:
    headers = {"Authorization": f"Bearer {os.environ['GATEWAY_TOKEN']}"}
    async with (
        httpx2.AsyncClient(headers=headers) as http,
        Client(streamable_http_client(URL, http_client=http)) as client,
    ):
        for tool, arguments in (
            ("list_recent_activity", {"phone_number": CUSTOMER}),
            ("get_charge", {"charge_id": "XN-CHG-1001"}),
            ("trace_message", {"message_id": "XN-SMS-1001"}),
            ("resend_message", {"message_id": "XN-SMS-1001"}),
            ("resend_message", {"message_id": "XN-SMS-1001"}),  # A retry sends nothing new.
            ("trace_message", {"message_id": "XE-SMS-2001"}),  # Another country's record.
        ):
            result = await client.call_tool(tool, arguments)
            print(f"\n> {tool} {arguments}")
            for block in result.content:
                print(getattr(block, "text", block))


if __name__ == "__main__":
    asyncio.run(main())
