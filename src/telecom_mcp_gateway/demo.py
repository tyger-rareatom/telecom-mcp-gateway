"""One command for the whole demo: start everything, open Claude Code, and clean up afterwards."""

import argparse
import json
import logging
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import traceback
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

# When Claude Code opens the demo, it passes on variables that describe its own session.
# These are the ones that hold the user's settings instead.
USER_SETTINGS = (
    "CLAUDE_CODE_USE_",
    "CLAUDE_CODE_OAUTH_TOKEN",
    "CLAUDE_CODE_GIT_BASH_PATH",
    "CLAUDE_CONFIG_DIR",
)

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


def write_connection(path: Path, url: str) -> None:
    """Save the connection without the token. Claude Code fills it in from its environment."""
    headers = {"Authorization": "Bearer ${GATEWAY_TOKEN}"}
    server = {"type": "http", "url": url, "headers": headers}
    path.write_text(json.dumps({"mcpServers": {"telecom": server}}))


def claude_command(claude: str, connection: Path) -> list[str]:
    """Connect only the gateway, and approve only its read tools in advance."""
    read_tools = ",".join(f"mcp__telecom__{tool}" for tool in sorted(READ_TOOLS))
    # If someone chooses "don't ask again", Claude Code saves that for the next run too. An ask rule
    # wins over a saved approval, so a person still approves every SMS.
    always_ask = {"permissions": {"ask": ["mcp__telecom__resend_message"]}}
    return [
        claude,
        "--strict-mcp-config",
        "--mcp-config",
        str(connection),
        "--allowedTools",
        read_tools,
        "--settings",
        json.dumps(always_ask),
        "--permission-mode",
        "default",
        "--setting-sources",  # Leave out personal hooks, plugins and status lines.
        "project,local",
        "--verbose",  # Show each tool call and its result.
    ]


def claude_environment(environment: Mapping[str, str], token: str) -> dict[str, str]:
    """Keep the platforms' keys from Claude, and personal details off the screen."""
    kept = {k: v for k, v in environment.items() if not k.startswith("OPERATOR_API_KEY_")}
    if "CLAUDECODE" in kept:
        kept = {
            k: v
            for k, v in kept.items()
            if not k.startswith("CLAUDE") or k.startswith(USER_SETTINGS)
        }
    return kept | {
        "GATEWAY_TOKEN": token,
        "IS_DEMO": "1",  # Hides the email address and organization name.
        "CLAUDE_CODE_HIDE_CWD": "1",
        "CLAUDE_CODE_DISABLE_CLAUDE_MDS": "1",
        "CLAUDE_CODE_DISABLE_AUTO_MEMORY": "1",  # Each run starts fresh.
        "CLAUDE_CODE_ENABLE_PROMPT_SUGGESTION": "false",  # No grey text in the question box.
    }


def find_claude() -> str:
    claude = shutil.which("claude")
    if claude is None:
        raise SystemExit("Install Claude Code first: https://code.claude.com/docs")
    if not CONFIG.exists():
        raise SystemExit("Run this command from the root of the repository.")
    return claude


def open_window() -> None:
    """Start the demo in its own window, so that it can be started from inside Claude Code."""
    find_claude()
    for port in (SIMULATOR_PORT, 8000):
        listen(port).close()
    if sys.platform != "win32":
        raise SystemExit("Open a new terminal in this folder and run: uv run demo")
    subprocess.Popen(
        [sys.executable, "-m", "telecom_mcp_gateway.demo", "--wait"],
        creationflags=subprocess.CREATE_NEW_CONSOLE,
    )
    print("The demo is opening in a new window. The questions to ask are at the top of it.")


def run_demo() -> None:
    claude = find_claude()
    private_key = ensure_keys()
    api_keys = new_api_keys()
    settings = load_settings(CONFIG)
    token = sign_token(private_key, country="XN", scopes=(READ_SCOPE, WRITE_SCOPE))
    WORKSPACE.mkdir(exist_ok=True)

    with (
        listen(SIMULATOR_PORT) as simulator_socket,
        listen(settings.port) as gateway_socket,
    ):
        # Only now, because a second start must not empty the log of the demo that is running.
        logging.basicConfig(filename=SERVER_LOG, filemode="w", level=logging.INFO)
        mask_server_logs()
        with (
            serve(build_simulator(api_keys), simulator_socket),
            serve(build_app(settings), gateway_socket),
            tempfile.TemporaryDirectory() as private_folder,
        ):
            connection = Path(private_folder) / "connection.json"
            write_connection(connection, settings.resource_url)
            print(QUESTIONS, flush=True)
            subprocess.run(  # noqa: S603
                claude_command(claude, connection),
                cwd=WORKSPACE,
                env=claude_environment(os.environ, token),
                check=False,
            )
    print(f"\nThe demo has stopped. Every call is in {settings.audit_log_file}.")


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the whole demo in Claude Code.")
    parser.add_argument("--new-window", action="store_true", help="open it in a new window")
    parser.add_argument("--wait", action="store_true", help="keep the window open at the end")
    args = parser.parse_args()
    if args.new_window:
        open_window()
        return
    try:
        run_demo()
    except SystemExit as error:
        if not args.wait:
            raise
        print(error)
    except Exception:
        if not args.wait:
            raise
        traceback.print_exc()
    if args.wait:
        input("Press Enter to close this window.")


if __name__ == "__main__":
    main()
