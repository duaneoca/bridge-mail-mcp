"""`bridge-mail-mcp serve` as an MCP client starts it: a real child process on stdio."""

import fcntl
import os
import signal
import sqlite3
import subprocess
import sys
import time
from collections.abc import Iterator
from contextlib import closing, contextmanager
from pathlib import Path

import mcp_types as types
import pytest
from mcp import Client, StdioServerParameters

from bridge_mail_mcp import cli, policy, server
from bridge_mail_mcp.settings import Account, Settings, save


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


def child(home: Path) -> StdioServerParameters:
    env = dict(os.environ, BRIDGE_MAIL_MCP_HOME=str(home))
    return StdioServerParameters(
        command=sys.executable, args=["-m", "bridge_mail_mcp", "serve"], env=env
    )


@contextmanager
def app_open(home: Path) -> Iterator[None]:
    """Hold the lock the menu bar app holds while it runs (decision 0032)."""
    fd = os.open(home / "app.lock", os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


def rows(home: Path, sql: str) -> list[tuple[object, ...]]:
    with closing(sqlite3.connect(home / "activity.db")) as connection:
        return list(connection.execute(sql))


@pytest.mark.anyio
@pytest.mark.parametrize("mode", ["legacy", "2026-07-28"])
async def test_serve_speaks_mcp_on_stdio(tmp_path: Path, mode: str) -> None:
    home = tmp_path / "home"
    async with Client(child(home), mode=mode) as client:
        if mode == "legacy":  # the newer protocol has no handshake to name the server
            assert client.server_info is not None
            assert client.server_info.name == "bridge-mail-mcp"
        listed = [tool.name for tool in (await client.list_tools()).tools]
        refused = await client.call_tool("get_permissions")
    # Not set up yet: only get_permissions is listed, and it refuses.
    assert listed == ["get_permissions"]
    assert refused.is_error
    assert isinstance(refused.content[0], types.TextContent)
    assert refused.content[0].text == policy.NOT_SET_UP
    assert rows(home, "SELECT tool, transport, caller, reason FROM calls") == [
        ("get_permissions", "stdio", "local", "not_set_up")
    ]
    # A clean stop removes this server's heartbeat row.
    assert rows(home, "SELECT pid FROM heartbeat") == []
    assert (home / "logs" / "server.log").exists()


@pytest.mark.anyio
async def test_serve_answers_under_read_only(tmp_path: Path) -> None:
    home = tmp_path / "home"
    home.mkdir(mode=0o700)
    account = Account("me@example.test", "127.0.0.1", 1143, "starttls")
    save(home / "settings.json", Settings(account=account))
    with app_open(home):
        async with Client(child(home), mode="legacy") as client:
            listed = {tool.name for tool in (await client.list_tools()).tools}
            allowed = await client.call_tool("get_permissions")
    assert listed == set(policy.READ_ONLY_TOOLS)
    assert not allowed.is_error
    assert isinstance(allowed.content[0], types.TextContent)
    assert '"profile": "read_only"' in allowed.content[0].text


@pytest.mark.anyio
async def test_serve_refuses_while_the_app_is_closed(tmp_path: Path) -> None:
    home = tmp_path / "home"
    home.mkdir(mode=0o700)
    account = Account("me@example.test", "127.0.0.1", 1143, "starttls")
    save(home / "settings.json", Settings(account=account, profile="organize"))
    async with Client(child(home), mode="legacy") as client:
        listed = [tool.name for tool in (await client.list_tools()).tools]
        refused = await client.call_tool("get_permissions")
        with app_open(home):
            allowed = await client.call_tool("get_permissions")
        again = await client.call_tool("search", {"query": "x"})
    assert listed == ["get_permissions"]
    assert isinstance(refused.content[0], types.TextContent)
    assert refused.content[0].text == policy.APP_NOT_RUNNING
    assert not allowed.is_error  # the same server, once the app opened
    assert isinstance(again.content[0], types.TextContent)
    assert again.content[0].text == policy.APP_NOT_RUNNING  # and closed again
    assert not (home / "app.lock").stat().st_mode & 0o077


def test_sigterm_stops_serve_while_stdin_is_open(tmp_path: Path) -> None:
    """A client that sends SIGTERM without closing stdin still stops the server, cleanly."""
    home = tmp_path / "home"
    params = child(home)
    process = subprocess.Popen(  # noqa: S603 - our own module, a fixed command
        [params.command, *params.args],
        stdin=subprocess.PIPE,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        env=params.env,
    )
    try:
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:  # wait for the first heartbeat row
            try:
                if (home / "activity.db").exists() and rows(home, "SELECT pid FROM heartbeat"):
                    break
            except sqlite3.OperationalError:
                pass  # the file exists before the server has created its tables
            time.sleep(0.1)
        assert rows(home, "SELECT pid FROM heartbeat") == [(process.pid,)]
        process.send_signal(signal.SIGTERM)
        assert process.wait(timeout=10) == 128 + signal.SIGTERM
    finally:
        if process.poll() is None:
            process.kill()
        assert process.stdin is not None
        process.stdin.close()
    assert rows(home, "SELECT pid FROM heartbeat") == []
    assert b"Stopped" in (home / "logs" / "server.log").read_bytes()


def test_the_cli_runs_the_server(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(server, "main", lambda: 7)
    assert cli.main(["serve"]) == 7
