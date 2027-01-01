"""The demo command must keep a person in charge of the one tool that sends an SMS."""

import json
import socket
from pathlib import Path

import pytest

from telecom_mcp_gateway.demo import claude_command, claude_environment, listen, write_connection
from telecom_mcp_gateway.policy import READ_TOOLS


def test_only_the_read_tools_are_approved_in_advance() -> None:
    command = claude_command("claude", Path("connection.json"))
    approved = command[command.index("--allowedTools") + 1].split(",")
    assert set(approved) == {f"mcp__telecom__{tool}" for tool in READ_TOOLS}
    assert command[command.index("--permission-mode") + 1] == "default"


def test_the_gateway_is_the_only_mcp_server() -> None:
    assert "--strict-mcp-config" in claude_command("claude", Path("connection.json"))


def test_the_token_is_not_on_the_command_line(tmp_path: Path) -> None:
    connection = tmp_path / "connection.json"
    write_connection(connection, "http://127.0.0.1:8000/mcp", "secret-token")
    server = json.loads(connection.read_text())["mcpServers"]["telecom"]
    assert server["headers"] == {"Authorization": "Bearer secret-token"}
    assert "secret-token" not in " ".join(claude_command("claude", connection))


def test_claude_does_not_get_the_platform_keys() -> None:
    environment = claude_environment({"OPERATOR_API_KEY_XN": "key", "PATH": "/bin"})
    assert "OPERATOR_API_KEY_XN" not in environment
    assert environment["PATH"] == "/bin"


def test_a_port_in_use_is_explained() -> None:
    with socket.create_server(("127.0.0.1", 0)) as taken:
        port = taken.getsockname()[1]
        with pytest.raises(SystemExit, match=f"Port {port} is in use"):
            listen(port)


def test_the_demo_is_a_separate_session_when_claude_code_opens_it() -> None:
    inherited = {
        "CLAUDECODE": "1",
        "CLAUDE_CODE_SESSION_ID": "outer",
        "CLAUDE_CODE_USE_BEDROCK": "1",
        "CLAUDE_CONFIG_DIR": "/config",
    }
    environment = claude_environment(inherited)
    assert "CLAUDECODE" not in environment
    assert "CLAUDE_CODE_SESSION_ID" not in environment
    assert environment["CLAUDE_CODE_USE_BEDROCK"] == "1"  # The user's own settings stay.
    assert environment["CLAUDE_CONFIG_DIR"] == "/config"
