"""One command for the whole demo: start everything, open Claude Code, and clean up afterwards."""

import json
import logging
import os
import shutil
import socket
import subprocess
import tempfile
import threading
import time
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from pathlib import Path

import uvicorn
from starlette.types import ASGIApp

from operator_simulator.app import build_simulator
from telecom_mcp_gateway.audit import mask_server_logs
from telecom_mcp_gateway.auth import READ_SCOPE, WRITE_SCOPE
from telecom_mcp_gateway.config import load_settings
from telecom_mcp_gateway.local import CONFIG, SIMULATOR_PORT, ensure_keys, new_api_keys, sign_token
from telecom_mcp_gateway.policy import READ_TOOLS
from telecom_mcp_gateway.server import build_app

SERVER_LOG = Path(".local/demo-server.log")
# Claude Code runs outside the repository, so it cannot read the answers in the source code.
# The folder stays the same between runs, so Claude Code asks only once whether to trust it.
WORKSPACE = Path.home() / "telecom-demo"

QUESTIONS = """
Ask these in order:

  1. Customer +2105550101 bought data today and got no receipt. What happened?
  2. Their phone is on now. Send the receipt again and check that it arrived.
  3. Run the resend for XN-SMS-1001 again, so I can show that it does not send twice.
  4. Look up +2145550101.   (A customer in another country, so Claude finds nothing.)

Claude Code asks you to approve each resend. To finish, type /exit.
"""


def listen(port: int) -> socket.socket:
    try:
        return socket.create_server(("127.0.0.1", port))
    except OSError as error:
        raise SystemExit(
            f"Port {port} is in use. Stop the other demo or local-stack, then try again."
        ) from error


@contextmanager
def serve(app: ASGIApp, listener: socket.socket) -> Iterator[None]:
    """Run an app in the background. It stops when the block ends, whatever the reason."""
    server = uvicorn.Server(uvicorn.Config(app, log_config=None))
    thread = threading.Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
    thread.start()
    try:
        deadline = time.monotonic() + 10
        while not server.started:
            if not thread.is_alive() or time.monotonic() > deadline:
                raise SystemExit(f"The demo did not start. See {SERVER_LOG}.")
            time.sleep(0.01)
        yield
    finally:
        server.should_exit = True
        thread.join(timeout=5)


def write_connection(path: Path, url: str, token: str) -> None:
    """Save the connection in a file, because other programs can see a command line."""
    server = {"type": "http", "url": url, "headers": {"Authorization": f"Bearer {token}"}}
    path.write_text(json.dumps({"mcpServers": {"telecom": server}}))


def claude_command(claude: str, connection: Path) -> list[str]:
    """Connect only the gateway, and approve only its read tools in advance."""
    read_tools = ",".join(f"mcp__telecom__{tool}" for tool in sorted(READ_TOOLS))
    return [
        claude,
        "--strict-mcp-config",
        "--mcp-config",
        str(connection),
        "--allowedTools",
        read_tools,
        "--permission-mode",
        "default",
        "--setting-sources",  # Leave out personal hooks, plugins and status lines.
        "project,local",
        "--verbose",  # Show each tool call and its result.
    ]


def claude_environment(environment: Mapping[str, str]) -> dict[str, str]:
    """Keep the platforms' keys from Claude, and personal details off the screen."""
    kept = {k: v for k, v in environment.items() if not k.startswith("OPERATOR_API_KEY_")}
    return kept | {
        "IS_DEMO": "1",  # Hides the email address and organization name.
        "CLAUDE_CODE_HIDE_CWD": "1",
        "CLAUDE_CODE_DISABLE_CLAUDE_MDS": "1",
        "CLAUDE_CODE_ENABLE_PROMPT_SUGGESTION": "false",  # No grey text in the question box.
    }


def main() -> None:
    claude = shutil.which("claude")
    if claude is None:
        raise SystemExit("Install Claude Code first: https://code.claude.com/docs")
    if not CONFIG.exists():
        raise SystemExit("Run this command from the root of the repository.")

    private_key = ensure_keys()
    logging.basicConfig(filename=SERVER_LOG, filemode="w", level=logging.INFO)
    mask_server_logs()
    api_keys = new_api_keys()
    settings = load_settings(CONFIG)
    token = sign_token(private_key, country="XN", scopes=(READ_SCOPE, WRITE_SCOPE))
    WORKSPACE.mkdir(exist_ok=True)

    with (
        listen(SIMULATOR_PORT) as simulator_socket,
        listen(settings.port) as gateway_socket,
        serve(build_simulator(api_keys), simulator_socket),
        serve(build_app(settings), gateway_socket),
        tempfile.TemporaryDirectory() as private_folder,
    ):
        connection = Path(private_folder) / "connection.json"
        write_connection(connection, settings.resource_url, token)
        print(QUESTIONS, flush=True)
        subprocess.run(  # noqa: S603
            claude_command(claude, connection),
            cwd=WORKSPACE,
            env=claude_environment(os.environ),
            check=False,
        )
    print(f"\nThe demo has stopped. Every call is in {settings.audit_log_file}.")
