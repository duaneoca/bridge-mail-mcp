"""The guard and the MCP layer (hard rules 4, 5, and 9).

Every call goes through `Guard.run`: settings read again, policy checked,
the row written before the tool runs, errors turned into plain sentences.
"""

import json
import logging
import re
import signal
import sqlite3
import threading
from collections.abc import AsyncIterator, Iterator, Mapping
from contextlib import asynccontextmanager, closing
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, cast

import anyio
import mcp_types as types
import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from mcp import Client
from mcp.shared.memory import create_client_server_memory_streams

from bridge_mail_mcp import logs, policy, server, tools
from bridge_mail_mcp.activity import ActivityError, ActivityLog, Heartbeat
from bridge_mail_mcp.context import CallContext
from bridge_mail_mcp.settings import DEFAULT_SETTINGS, Account, Settings, SettingsStore, save
from bridge_mail_mcp.tools import Call, ToolError

ACCOUNT = Account("me@example.test", "127.0.0.1", 1143, "starttls")
SRC = Path(server.__file__).parent


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@dataclass
class Spy:
    """Stands in for every tool. Records each call and returns what it's told to."""

    calls: list[tuple[str, Call, Mapping[str, Any]]] = field(default_factory=list)
    result: dict[str, Any] = field(default_factory=lambda: {"ok": True})
    raises: BaseException | None = None
    during: Any = None

    def handler(self, name: str) -> server.Handler:
        def run(call: Call, args: Mapping[str, Any]) -> dict[str, Any]:
            self.calls.append((name, call, args))
            if self.during is not None:
                self.during(call)
            if self.raises is not None:
                raise self.raises
            return self.result

        return run

    def handlers(self) -> dict[str, server.Handler]:
        return {name: self.handler(name) for name in tools.TOOLS}


@dataclass
class World:
    home: Path
    store: SettingsStore
    log: ActivityLog
    spy: Spy
    guard: server.Guard

    def write(self, settings: Settings) -> None:
        save(self.home / "settings.json", settings)

    def rows(self) -> list[dict[str, Any]]:
        with closing(sqlite3.connect(self.home / "activity.db")) as connection:
            connection.row_factory = sqlite3.Row
            return [dict(row) for row in connection.execute("SELECT * FROM calls ORDER BY id")]


def no_mailbox(_settings: Settings, _pin: Path) -> tools.Opener:
    def opener() -> Any:
        raise AssertionError("the spy tools never open a mailbox")

    return opener


@pytest.fixture
def world(tmp_path: Path) -> Iterator[World]:
    store = SettingsStore(tmp_path / "settings.json")
    log = ActivityLog(tmp_path / "activity.db")
    log.open()
    spy = Spy()
    guard = server.Guard(
        store, log, tmp_path / "bridge-cert.pem", handlers=spy.handlers(), opener=no_mailbox
    )
    found = World(tmp_path, store, log, spy, guard)
    found.write(replace(DEFAULT_SETTINGS, account=ACCOUNT))
    yield found
    log.close()


# Refusals


def test_a_missing_settings_file_refuses_every_tool(world: World) -> None:
    (world.home / "settings.json").unlink()
    for name in tools.TOOLS:
        outcome = world.guard.run(name, {})
        assert outcome.error == policy.NOT_SET_UP
    assert world.spy.calls == []
    rows = world.rows()
    assert [row["reason"] for row in rows] == ["not_set_up"] * len(tools.TOOLS)
    assert {row["outcome"] for row in rows} == {"refused"}


def test_a_bad_settings_file_refuses_and_logs_why_only_in_server_log(
    world: World, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.WARNING)
    (world.home / "settings.json").write_text('{"secret-looking": 1}', encoding="utf-8")
    first = world.guard.run("list_folders", {})
    world.guard.run("search", {})
    assert first.error == policy.SETTINGS_INVALID
    assert "secret-looking" not in first.error
    about = [record for record in caplog.records if "Refusing tool calls" in record.getMessage()]
    assert len(about) == 1  # once per problem, not once per call
    assert getattr(about[0], "bridge_mail_mcp_audience", None) == "file"
    assert world.rows()[0]["reason"] == "settings_invalid"


def test_paused_refuses_every_tool(world: World) -> None:
    world.write(replace(DEFAULT_SETTINGS, account=ACCOUNT, kill_switch=True, profile="organize"))
    for name in tools.TOOLS:
        assert world.guard.run(name, {}).error == policy.PAUSED
    assert world.spy.calls == []


@pytest.mark.parametrize("name", sorted(policy.WRITE_TOOLS))
def test_write_tools_refuse_under_read_only(world: World, name: str) -> None:
    outcome = world.guard.run(name, {})
    assert outcome.error == policy.not_allowed_message("read_only")
    assert world.spy.calls == []
    row = world.rows()[0]
    assert (row["tool"], row["allowed"], row["is_write"], row["reason"]) == (
        name,
        0,
        1,
        "not_allowed",
    )


def test_marking_read_needs_set_flags(world: World) -> None:
    outcome = world.guard.run("read_message", {"ref": {}, "mark_as_read": True})
    assert outcome.error == policy.MARK_AS_READ_NOT_ALLOWED
    assert world.rows()[0]["is_write"] == 1


@pytest.mark.parametrize(
    ("args", "message"),
    [
        ({"folder": "INBOX", "limt": 5}, "Unknown argument 'limt'"),
        (["INBOX"], "must be an object"),
        ("INBOX", "must be an object"),
        (None, "must be an object"),
    ],
)
def test_bad_arguments_are_refused_before_the_tool(world: World, args: Any, message: str) -> None:
    outcome = world.guard.run("list_recent", args)
    assert outcome.error is not None
    assert message in outcome.error
    assert world.spy.calls == []
    assert world.rows()[0]["reason"] == "bad_argument"


def test_unknown_tools_are_refused(world: World) -> None:
    assert world.guard.run("delete_message", {}).error == "There is no tool named 'delete_message'."
    world.guard.handlers = {}
    assert world.guard.run("list_folders", {}).error == "There is no tool named 'list_folders'."
    assert [row["reason"] for row in world.rows()] == ["unknown_tool", "unknown_tool"]


def test_client_chosen_tool_names_never_reach_server_log(
    world: World, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG, logger="bridge_mail_mcp")
    forged = "x\n2026-12-07 00:00:00 ERROR forged line"
    world.guard.run(forged, {})
    world.guard.run("list_recent", {"bogus": 1})
    messages = [record.getMessage() for record in caplog.records]
    assert "an unknown tool: refused (unknown_tool)" in messages
    assert "list_recent: refused (bad_argument)" in messages
    assert not any("forged" in message for message in messages)


def test_a_refusal_that_cant_be_logged_is_still_refused(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(*_args: object, **_kwargs: object) -> int:
        raise ActivityError("the activity log can't be written (disk full)")

    monkeypatch.setattr(world.log, "begin_call", broken)
    world.write(replace(DEFAULT_SETTINGS, account=ACCOUNT, kill_switch=True))
    assert world.guard.run("search", {}).error == policy.PAUSED


def test_a_call_that_cant_be_logged_doesnt_run(
    world: World, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    def broken(*_args: object, **_kwargs: object) -> int:
        raise ActivityError("the activity log can't be written (/Users/someone/private)")

    monkeypatch.setattr(world.log, "begin_call", broken)
    outcome = world.guard.run("list_folders", {})
    assert outcome.error == server.LOG_UNAVAILABLE
    assert world.spy.calls == []
    detail = [record for record in caplog.records if "/Users/someone" in record.getMessage()]
    assert all(getattr(record, "bridge_mail_mcp_audience", None) == "file" for record in detail)


# Calls that run


def test_an_allowed_call_runs_with_the_exact_arguments_and_is_logged(world: World) -> None:
    args = {"folder": "INBOX", "limit": 5}

    def work(call: Call) -> None:
        call.audit.folder = "INBOX"
        call.audit.message_count = 5
        call.audit.counts["matches"] = 9
        call.audit.subject = "Lunch"

    world.spy.during = work
    outcome = world.guard.run("search", args)
    assert outcome == server.Outcome(result={"ok": True})
    [(name, call, given_args)] = world.spy.calls
    assert name == "search"
    assert given_args is args
    assert call.settings.account == ACCOUNT
    row = world.rows()[0]
    assert row["allowed"] == 1
    assert row["outcome"] == "ok"
    assert row["folder"] == "INBOX"
    assert row["message_count"] == 5
    assert row["summary"] == "9 matches"
    assert row["subject"] is None  # subjects are off by default
    assert row["transport"] == "stdio"
    assert row["caller"] == "local"
    assert row["duration_ms"] >= 0


def test_subjects_are_logged_only_when_switched_on(world: World) -> None:
    world.write(replace(DEFAULT_SETTINGS, account=ACCOUNT, include_subjects=True))

    def work(call: Call) -> None:
        call.audit.subject = "Lunch"

    world.spy.during = work
    world.guard.run("search", {})
    assert world.rows()[0]["subject"] == "Lunch"


def test_the_call_context_is_recorded(world: World) -> None:
    world.guard.context = CallContext(transport="http", caller="someone@example.test")
    world.guard.run("list_folders", {})
    row = world.rows()[0]
    assert (row["transport"], row["caller"]) == ("http", "someone@example.test")


def test_missing_arguments_are_an_empty_object(world: World) -> None:
    assert world.guard.run("list_folders", {}).result == {"ok": True}


def test_tool_errors_come_back_as_their_sentence(world: World) -> None:
    world.spy.raises = ToolError("Folder not found. Use list_folders to see the names.")
    outcome = world.guard.run("list_recent", {"folder": "Nope"})
    assert outcome.error == "Folder not found. Use list_folders to see the names."
    assert world.rows()[0]["outcome"] == "error"


def test_unexpected_errors_are_described_only_in_server_log(
    world: World, caplog: pytest.LogCaptureFixture
) -> None:
    world.spy.raises = RuntimeError("Are you free for lunch on Friday?")
    outcome = world.guard.run("list_folders", {})
    assert outcome.error == server.INTERNAL_ERROR
    assert world.rows()[0]["outcome"] == "error"
    for record in caplog.records:
        text = record.getMessage() + str(record.exc_info)
        if "lunch" in text:
            assert getattr(record, "bridge_mail_mcp_audience", None) == "file"


def test_settings_are_read_again_for_each_call(world: World) -> None:
    assert world.guard.run("create_draft", {}).error is not None
    world.write(replace(DEFAULT_SETTINGS, account=ACCOUNT, profile="organize"))
    assert world.guard.run("create_draft", {}).result == {"ok": True}


def test_the_tool_can_read_the_settings_again(world: World) -> None:
    world.write(replace(DEFAULT_SETTINGS, account=ACCOUNT, profile="organize"))
    seen: list[Settings] = []

    def work(call: Call) -> None:
        world.write(replace(DEFAULT_SETTINGS, account=ACCOUNT, kill_switch=True))
        seen.append(call.current_settings())

    world.spy.during = work
    world.guard.run("set_flags", {})
    assert seen[0].kill_switch


def test_the_real_tools_get_a_bridge_opener(tmp_path: Path) -> None:
    guard = server.Guard(
        SettingsStore(tmp_path / "s.json"), ActivityLog(tmp_path / "a.db"), tmp_path
    )
    assert guard.handlers == tools.TOOLS
    assert guard.opener is tools.bridge_opener


# Summaries and write detection


def test_summaries_hold_known_counts_only() -> None:
    audit = tools.Audit(counts={"folders": 3, "marked_read": 2, "subject": 1, "not_found": True})
    assert server.summary(audit) == "3 folders, 2 marked read"
    assert server.summary(tools.Audit()) is None


def test_every_count_a_tool_records_has_a_label() -> None:
    text = (SRC / "tools.py").read_text(encoding="utf-8")
    used = set(re.findall(r'counts\["(\w+)"\]', text))
    assert used
    assert used <= set(server.COUNT_LABELS)


@pytest.mark.parametrize(
    ("tool", "args", "expected"),
    [
        ("create_draft", {}, True),
        ("move_message", None, True),
        ("set_flags", {}, True),
        ("read_message", {"mark_as_read": True}, True),
        ("read_thread", {"mark_as_read": True}, True),
        ("read_message", {"mark_as_read": 1}, False),
        ("read_message", {}, False),
        ("read_message", "mark", False),
        ("list_recent", {"mark_as_read": True}, False),
    ],
)
def test_is_write(tool: str, args: object, expected: bool) -> None:
    assert server.is_write(tool, args) is expected


# Fail closed, whatever the file says


@settings(
    max_examples=150, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture]
)
@given(st.binary(max_size=400))
def test_random_settings_files_never_allow_a_write(world: World, raw: bytes) -> None:
    (world.home / "settings.json").write_bytes(raw)
    world.spy.calls.clear()
    for name in sorted(policy.WRITE_TOOLS):
        world.guard.run(name, {})
    assert world.spy.calls == []


# The MCP layer


async def tool_names(client: Client) -> list[str]:
    return [tool.name for tool in (await client.list_tools()).tools]


@pytest.mark.anyio
@pytest.mark.parametrize("mode", ["legacy", "2026-07-28"])
async def test_the_tool_list_follows_the_settings(world: World, mode: str) -> None:
    app = server.McpApp(world.guard)
    async with Client(app.build(), mode=mode) as client:
        assert set(await tool_names(client)) == set(policy.READ_ONLY_TOOLS)
        world.write(replace(DEFAULT_SETTINGS, account=ACCOUNT, profile="organize"))
        assert set(await tool_names(client)) == set(tools.TOOLS)
        world.write(replace(DEFAULT_SETTINGS, account=ACCOUNT, kill_switch=True))
        assert await tool_names(client) == ["get_permissions"]
        (world.home / "settings.json").unlink()
        assert await tool_names(client) == ["get_permissions"]


@pytest.mark.anyio
async def test_listed_tools_match_the_specs(world: World) -> None:
    world.write(replace(DEFAULT_SETTINGS, account=ACCOUNT, profile="organize"))
    async with Client(server.McpApp(world.guard).build()) as client:
        listed = (await client.list_tools()).tools
    for tool in listed:
        spec = tools.SPECS[tool.name]
        assert tool.description == spec.description
        assert tool.input_schema == spec.input_schema


@pytest.mark.anyio
async def test_calls_go_through_the_guard(world: World) -> None:
    world.spy.result = {"folders": [{"name": "INBOX"}], "note": "Grüße"}
    async with Client(server.McpApp(world.guard).build()) as client:
        ok = await client.call_tool("list_folders")
        refused = await client.call_tool("create_draft", {"to": ["a@example.test"]})
    assert not ok.is_error
    assert isinstance(ok.content[0], types.TextContent)
    assert json.loads(ok.content[0].text) == world.spy.result
    assert "Grüße" in ok.content[0].text
    assert refused.is_error
    assert isinstance(refused.content[0], types.TextContent)
    assert refused.content[0].text == policy.not_allowed_message("read_only")
    assert [name for name, _call, _args in world.spy.calls] == ["list_folders"]
    assert [row["tool"] for row in world.rows()] == ["list_folders", "create_draft"]


@dataclass
class Recorder:
    """A message handler that remembers list-changed notices."""

    seen: anyio.Event = field(default_factory=anyio.Event)

    async def __call__(self, message: object) -> None:
        if isinstance(message, types.ToolListChangedNotification):
            self.seen.set()


class FakeHeartbeat:
    def __init__(self) -> None:
        self.on_tools_changed: Any = None
        self.started = False

    def start(self) -> None:
        self.started = True


@pytest.mark.anyio
async def test_serve_stdio_announces_list_changes(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with create_client_server_memory_streams() as (client_streams, server_streams):

        @asynccontextmanager
        async def fake_stdio() -> AsyncIterator[Any]:
            yield server_streams

        @asynccontextmanager
        async def transport() -> AsyncIterator[Any]:
            yield client_streams

        monkeypatch.setattr(server, "stdio_server", fake_stdio)
        heartbeat = FakeHeartbeat()
        recorder = Recorder()
        app = server.McpApp(world.guard)
        async with anyio.create_task_group() as group:
            group.start_soon(server.serve_stdio, app, cast(Heartbeat, heartbeat))
            async with Client(transport(), mode="legacy", message_handler=recorder) as client:
                assert heartbeat.started
                assert "get_permissions" in await tool_names(client)
                changed = threading.Thread(target=heartbeat.on_tools_changed, args=(frozenset(),))
                changed.start()
                with anyio.fail_after(5):
                    await recorder.seen.wait()
                changed.join()
            await client_streams[1].aclose()
        assert heartbeat.on_tools_changed is None


@pytest.mark.anyio
async def test_list_change_notices_survive_closed_sessions(world: World) -> None:
    app = server.McpApp(world.guard)

    class Gone:
        async def send_tool_list_changed(self) -> None:
            raise anyio.ClosedResourceError

    class BrokenBus:
        async def publish(self, _event: object) -> None:
            raise RuntimeError("no listeners")

    app.bus = BrokenBus()  # type: ignore[assignment]
    await app.tools_changed()  # no client yet: nothing to tell
    app._session = Gone()  # type: ignore[assignment]
    await app.tools_changed()
    assert app._session is None


def test_main_runs_the_stdio_server_and_cleans_up(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("BRIDGE_MAIL_MCP_HOME", str(tmp_path / "home"))
    ran: list[server.McpApp] = []

    async def fake_serve(app: server.McpApp, heartbeat: Any) -> None:
        ran.append(app)
        assert heartbeat.transport == "stdio"

    monkeypatch.setattr(server, "serve_stdio", fake_serve)
    monkeypatch.setattr(signal, "signal", lambda *_args: None)
    monkeypatch.setattr(logs, "setup_logging", lambda: logging.getLogger("bridge_mail_mcp"))
    assert server.main() == 0
    assert ran
    assert (tmp_path / "home" / "activity.db").exists()


def test_main_starts_even_when_the_activity_log_cant_open(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = tmp_path / "home"
    home.mkdir(mode=0o700)
    (home / "activity.db").mkdir()  # a folder where the file should be
    save(home / "settings.json", replace(DEFAULT_SETTINGS, account=ACCOUNT))
    monkeypatch.setenv("BRIDGE_MAIL_MCP_HOME", str(home))

    async def fake_serve(app: server.McpApp, _heartbeat: Any) -> None:
        assert app.guard.run("list_folders", {}).error == server.LOG_UNAVAILABLE

    monkeypatch.setattr(server, "serve_stdio", fake_serve)
    monkeypatch.setattr(signal, "signal", lambda *_args: None)
    monkeypatch.setattr(logs, "setup_logging", lambda: logging.getLogger("bridge_mail_mcp"))
    assert server.main() == 0


def test_sigterm_stops_cleanly() -> None:
    with pytest.raises(SystemExit) as stopped:
        server._stop_on_signal(15, None)
    assert stopped.value.code == 143
