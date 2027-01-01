"""The demo command must keep a person in charge of the one tool that sends an SMS."""

import json
import socket
from pathlib import Path
from types import SimpleNamespace

import pytest

from telecom_mcp_gateway import demo
from telecom_mcp_gateway.demo import claude_command, claude_environment, listen, write_connection
from telecom_mcp_gateway.local import new_key_pair
from telecom_mcp_gateway.policy import READ_TOOLS


def test_only_the_read_tools_are_approved_in_advance() -> None:
    command = claude_command("claude", Path("connection.json"))
    approved = command[command.index("--allowedTools") + 1].split(",")
    assert set(approved) == {f"mcp__telecom__{tool}" for tool in READ_TOOLS}
    assert command[command.index("--permission-mode") + 1] == "default"


def test_the_gateway_is_the_only_mcp_server() -> None:
    assert "--strict-mcp-config" in claude_command("claude", Path("connection.json"))


def test_every_resend_asks_even_after_dont_ask_again() -> None:
    """Claude Code saves "don't ask again" in the demo folder. An ask rule wins over it."""
    command = claude_command("claude", Path("connection.json"))
    settings = json.loads(command[command.index("--settings") + 1])
    assert settings == {"permissions": {"ask": ["mcp__telecom__resend_message"]}}


def test_the_token_is_not_saved_or_on_the_command_line(tmp_path: Path) -> None:
    connection = tmp_path / "connection.json"
    write_connection(connection, "http://127.0.0.1:8000/mcp")
    server = json.loads(connection.read_text())["mcpServers"]["telecom"]
    assert server["headers"] == {"Authorization": "Bearer ${GATEWAY_TOKEN}"}
    assert "GATEWAY_TOKEN" in claude_environment({}, "token")


def test_nothing_is_remembered_between_runs() -> None:
    assert claude_environment({}, "token")["CLAUDE_CODE_DISABLE_AUTO_MEMORY"] == "1"


def test_a_second_start_keeps_the_first_ones_log(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    log = tmp_path / "server.log"
    log.write_text("first run")
    with socket.create_server(("127.0.0.1", 0)) as taken:
        monkeypatch.setattr(demo, "SIMULATOR_PORT", taken.getsockname()[1])
        monkeypatch.setattr(demo, "SERVER_LOG", log)
        monkeypatch.setattr(demo, "WORKSPACE", tmp_path / "workspace")
        monkeypatch.setattr(demo, "find_claude", lambda: "claude")
        monkeypatch.setattr(demo, "ensure_keys", lambda: new_key_pair()[0])
        monkeypatch.setattr(demo, "load_settings", lambda _: SimpleNamespace(port=0))
        monkeypatch.setattr(demo, "new_api_keys", dict)
        monkeypatch.setattr(demo, "mask_server_logs", lambda: None)
        # pytest sets up logging first, so the real call would do nothing here.
        monkeypatch.setattr("logging.basicConfig", lambda **_: log.write_text(""))
        with pytest.raises(SystemExit, match="is in use"):
            demo.run_demo()
    assert log.read_text() == "first run"


def test_the_window_stays_open_after_any_error(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def fail() -> None:
        raise PermissionError("no access to the key")

    prompts: list[str] = []
    monkeypatch.setattr(demo, "run_demo", fail)
    monkeypatch.setattr("sys.argv", ["demo", "--wait"])
    monkeypatch.setattr("builtins.input", prompts.append)
    demo.main()
    assert "no access to the key" in capsys.readouterr().err
    assert prompts == ["Press Enter to close this window."]


def test_claude_does_not_get_the_platform_keys() -> None:
    environment = claude_environment({"OPERATOR_API_KEY_XN": "key", "PATH": "/bin"}, "token")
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
    environment = claude_environment(inherited, "token")
    assert "CLAUDECODE" not in environment
    assert "CLAUDE_CODE_SESSION_ID" not in environment
    assert environment["CLAUDE_CODE_USE_BEDROCK"] == "1"  # The user's own settings stay.
    assert environment["CLAUDE_CONFIG_DIR"] == "/config"
