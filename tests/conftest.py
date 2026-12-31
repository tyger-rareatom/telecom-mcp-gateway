"""Tests run the real servers on real ports and call them with the SDK's MCP client."""

import json
import socket
import threading
import time
from collections.abc import AsyncIterator, Callable, Iterator
from contextlib import AbstractAsyncContextManager, asynccontextmanager, contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx2
import pytest
import uvicorn
from mcp import Client
from mcp.client.streamable_http import streamable_http_client
from starlette.types import ASGIApp, Receive, Scope, Send

from operator_simulator.app import build_simulator
from telecom_mcp_gateway.config import Country, Settings
from telecom_mcp_gateway.local import AUDIENCE, ISSUER, new_key_pair, sign_token
from telecom_mcp_gateway.server import build_app

COUNTRIES = {"XN": ("Northland", 2), "XE": ("Eastland", 2), "XS": ("Southland", 0)}
PRIVATE_KEY, PUBLIC_KEY = new_key_pair()

Connect = Callable[..., AbstractAsyncContextManager[Client]]


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@contextmanager
def serve(app: ASGIApp) -> Iterator[str]:
    """Run an app on a free port and give its URL."""
    listener = socket.create_server(("127.0.0.1", 0))
    server = uvicorn.Server(uvicorn.Config(app, log_level="error"))
    thread = threading.Thread(target=server.run, kwargs={"sockets": [listener]})
    thread.start()
    try:
        deadline = time.monotonic() + 10
        while not server.started:
            assert thread.is_alive() and time.monotonic() < deadline, "server did not start"
            time.sleep(0.01)
        yield f"http://127.0.0.1:{listener.getsockname()[1]}"
    finally:
        server.should_exit = True
        thread.join(timeout=10)
        listener.close()


class Faults:
    """Sits in front of the simulator and fails on request."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app
        self.lose_responses = 0  # Do the work, then report a gateway timeout.
        self.requests: list[str] = []

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        self.requests.append(f"{scope['method']} {scope['path']}")
        if self.lose_responses == 0:
            await self.app(scope, receive, send)
            return
        self.lose_responses -= 1

        async def discard(message: Any) -> None:
            pass

        await self.app(scope, receive, discard)
        await send({"type": "http.response.start", "status": 504, "headers": []})
        await send({"type": "http.response.body", "body": b""})


@dataclass
class Stack:
    settings: Settings
    simulator: Faults
    urls: list[str] = field(default_factory=list)

    def audit(self) -> list[dict[str, Any]]:
        path = self.settings.audit_log_file
        if not path.exists():
            return []
        return [json.loads(line) for line in path.read_text().splitlines()]


@pytest.fixture
def stack(tmp_path: Path) -> Iterator[Stack]:
    """One simulator and two gateway instances."""
    api_keys = {code: f"key-{code}" for code in COUNTRIES}
    simulator = Faults(build_simulator(api_keys))
    with serve(simulator) as simulator_url:
        settings = Settings(
            resource_url=AUDIENCE,
            issuer=ISSUER,
            public_key=PUBLIC_KEY,
            audit_log_file=tmp_path / "audit.jsonl",
            countries={
                code: Country(
                    code, name, f"{code}D", decimals, f"{simulator_url}/{code}/v1", api_keys[code]
                )
                for code, (name, decimals) in COUNTRIES.items()
            },
        )
        with serve(build_app(settings)) as first, serve(build_app(settings)) as second:
            yield Stack(settings, simulator, [f"{first}/mcp", f"{second}/mcp"])


@pytest.fixture
def connect(stack: Stack) -> Connect:
    @asynccontextmanager
    async def _connect(
        country: str = "XN", *scopes: str, url: str | None = None
    ) -> AsyncIterator[Client]:
        token = sign_token(PRIVATE_KEY, country=country, scopes=scopes or ("support:read",))
        headers = {"Authorization": f"Bearer {token}"}
        async with (
            httpx2.AsyncClient(headers=headers) as http,
            Client(streamable_http_client(url or stack.urls[0], http_client=http)) as client,
        ):
            yield client

    return _connect
