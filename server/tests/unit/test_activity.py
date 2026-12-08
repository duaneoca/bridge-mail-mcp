import logging
import os
import socket
import sqlite3
import threading
from collections.abc import Iterator
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from bridge_mail_mcp import __version__, activity
from bridge_mail_mcp.activity import (
    ActivityError,
    ActivityLog,
    Heartbeat,
    HeartbeatRow,
    bridge_reachable,
    clean,
    settings_state,
    timestamp,
)
from bridge_mail_mcp.context import LOCAL_STDIO, CallContext
from bridge_mail_mcp.policy import READ_ONLY_TOOLS, SHIPPED_TOOLS
from bridge_mail_mcp.settings import (
    DEFAULT_SETTINGS,
    Account,
    LoadedSettings,
    SettingsStore,
    save,
)

START = datetime(2026, 12, 7, 14, 3, 22, 125_000, tzinfo=UTC)
ACCOUNT = Account("user@example.test", "127.0.0.1", 1143, "starttls")


class FakeClock:
    def __init__(self, now: datetime = START) -> None:
        self.now = now

    def __call__(self) -> datetime:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += timedelta(seconds=seconds)


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture
def log(tmp_path: Path, clock: FakeClock) -> Iterator[ActivityLog]:
    opened = ActivityLog(tmp_path / "data" / "activity.db", clock=clock)
    opened.open()
    yield opened
    opened.close()


def rows(log: ActivityLog, table: str = "calls") -> list[sqlite3.Row]:
    connection = sqlite3.connect(log.path)
    connection.row_factory = sqlite3.Row
    try:
        return list(connection.execute(f"SELECT * FROM {table} ORDER BY rowid"))  # noqa: S608
    finally:
        connection.close()


# Helpers


def test_timestamp_is_utc_text_with_milliseconds() -> None:
    assert timestamp(START) == "2026-12-07T14:03:22.125Z"
    other_zone = START.astimezone(datetime.now().astimezone().tzinfo)
    assert timestamp(other_zone) == "2026-12-07T14:03:22.125Z"


def test_clean_escapes_and_caps() -> None:
    assert clean(None, 10) is None
    assert clean("Inbox", 10) == "Inbox"
    assert clean("a\nb\x1b\N{RIGHT-TO-LEFT OVERRIDE}\ud800", 100) == "a\\nb\\x1b\\u202e\\ud800"
    assert clean("x" * 20, 10) == "x" * 10 + "..."


# Opening


def test_open_creates_private_database_with_schema(log: ActivityLog) -> None:
    assert log.path.stat().st_mode & 0o777 == 0o600
    assert log.path.parent.stat().st_mode & 0o777 == 0o700
    connection = sqlite3.connect(log.path)
    try:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == activity.SCHEMA_VERSION
        assert connection.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    finally:
        connection.close()
    log.begin_call(LOCAL_STDIO, "list_folders", allowed=True, is_write=False)
    for suffix in ("-wal", "-shm"):
        companion = log.path.with_name(log.path.name + suffix)
        assert companion.stat().st_mode & 0o777 == 0o600


def test_reopening_keeps_rows(tmp_path: Path, clock: FakeClock) -> None:
    first = ActivityLog(tmp_path / "activity.db", clock=clock)
    first.open()
    first.begin_call(LOCAL_STDIO, "search", allowed=True, is_write=False)
    first.close()
    second = ActivityLog(tmp_path / "activity.db", clock=clock)
    second.open()
    assert len(rows(second)) == 1
    second.close()


def test_open_tightens_loose_permissions(tmp_path: Path, clock: FakeClock) -> None:
    path = tmp_path / "activity.db"
    path.touch(mode=0o644)
    path.chmod(0o644)
    opened = ActivityLog(path, clock=clock)
    opened.open()
    assert path.stat().st_mode & 0o777 == 0o600
    opened.close()


def test_newer_format_is_refused(tmp_path: Path, clock: FakeClock) -> None:
    path = tmp_path / "activity.db"
    connection = sqlite3.connect(path)
    connection.execute("PRAGMA user_version = 99")
    connection.close()
    with pytest.raises(ActivityError, match="format 99, expected 1"):
        ActivityLog(path, clock=clock).open()


def test_damaged_database_is_set_aside(
    tmp_path: Path, clock: FakeClock, caplog: pytest.LogCaptureFixture
) -> None:
    path = tmp_path / "activity.db"
    path.write_bytes(b"this is not a database at all" * 100)
    opened = ActivityLog(path, clock=clock)
    with caplog.at_level(logging.WARNING, logger="bridge_mail_mcp"):
        opened.open()
    assert "set aside" in caplog.text
    damaged = list(tmp_path.glob("activity.db.damaged-*"))
    assert len(damaged) == 1
    opened.begin_call(LOCAL_STDIO, "search", allowed=True, is_write=False)
    opened.close()


def test_damaged_database_that_stays_damaged_raises(
    tmp_path: Path, clock: FakeClock, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "activity.db"
    path.write_bytes(b"x" * 4096)

    def always_damaged(self: ActivityLog) -> sqlite3.Connection:
        raise sqlite3.DatabaseError("file is not a database")

    monkeypatch.setattr(ActivityLog, "_connect", always_damaged)
    with pytest.raises(ActivityError, match="can't be opened"):
        ActivityLog(path, clock=clock).open()


def test_other_database_errors_are_not_treated_as_damage(
    tmp_path: Path, clock: FakeClock, monkeypatch: pytest.MonkeyPatch
) -> None:
    def locked(self: ActivityLog) -> sqlite3.Connection:
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(ActivityLog, "_connect", locked)
    with pytest.raises(ActivityError, match="database is locked"):
        ActivityLog(tmp_path / "activity.db", clock=clock).open()
    assert list(tmp_path.glob("*.damaged-*")) == []


def test_unopened_log_refuses_writes(tmp_path: Path) -> None:
    unopened = ActivityLog(tmp_path / "activity.db")
    with pytest.raises(ActivityError, match="isn't open"):
        unopened.begin_call(LOCAL_STDIO, "search", allowed=True, is_write=False)
    unopened.close()


# Calls


def test_allowed_call_is_written_before_and_completed_after(
    log: ActivityLog, clock: FakeClock
) -> None:
    call = log.begin_call(
        LOCAL_STDIO, "move_message", allowed=True, is_write=True, folder="INBOX", message_count=3
    )
    [row] = rows(log)
    assert row["outcome"] is None
    assert row["started_at"] == "2026-12-07T14:03:22.125Z"
    assert (row["transport"], row["caller"], row["tool"]) == ("stdio", "local", "move_message")
    assert (row["allowed"], row["reason"], row["is_write"]) == (1, None, 1)
    assert (row["folder"], row["message_count"]) == ("INBOX", 3)

    log.finish_call(
        call, outcome="ok", duration_ms=42, summary="3 messages moved", include_subjects=False
    )
    [row] = rows(log)
    assert (row["outcome"], row["duration_ms"], row["summary"]) == ("ok", 42, "3 messages moved")
    assert row["message_count"] == 3


def test_refused_call_is_recorded_complete(log: ActivityLog) -> None:
    log.begin_call(
        LOCAL_STDIO, "move_message", allowed=False, is_write=True, reason="trash_or_spam"
    )
    [row] = rows(log)
    assert (row["allowed"], row["reason"], row["outcome"], row["duration_ms"]) == (
        0,
        "trash_or_spam",
        "refused",
        0,
    )


@pytest.mark.parametrize(
    "reason", ["Moving to Trash is disabled", "x" * 41, "trash-or-spam", "", "Trash"]
)
def test_reason_must_be_a_code(log: ActivityLog, reason: str) -> None:
    with pytest.raises(ValueError, match="refusal code"):
        log.begin_call(LOCAL_STDIO, "search", allowed=False, is_write=False, reason=reason)
    assert rows(log) == []


@pytest.mark.parametrize(("allowed", "reason"), [(True, "not_allowed"), (False, None)])
def test_reason_matches_allowed(log: ActivityLog, allowed: bool, reason: str | None) -> None:
    with pytest.raises(ValueError, match="needs a reason code"):
        log.begin_call(LOCAL_STDIO, "search", allowed=allowed, is_write=False, reason=reason)


def test_outside_text_is_escaped_and_capped(log: ActivityLog) -> None:
    hostile = CallContext(transport="http", caller="sub\n" + "c" * 500)
    call = log.begin_call(
        hostile,
        "tool\x1b[2J" + "t" * 200,
        allowed=True,
        is_write=False,
        folder="F\N{RIGHT-TO-LEFT OVERRIDE}" * 400,
    )
    log.finish_call(
        call,
        outcome="ok",
        duration_ms=1,
        summary="s\r\n" * 200,
        subject="Re: \x07" + "s" * 500,
        include_subjects=True,
    )
    [row] = rows(log)
    for column, limit in (
        ("caller", activity.MAX_CALLER),
        ("tool", activity.MAX_TOOL),
        ("folder", activity.MAX_FOLDER),
        ("summary", activity.MAX_SUMMARY),
        ("subject", activity.MAX_SUBJECT),
    ):
        value = row[column]
        assert len(value) <= limit + 3, column
        assert value.isprintable(), column


def test_subject_is_dropped_unless_turned_on(log: ActivityLog) -> None:
    first = log.begin_call(LOCAL_STDIO, "read_message", allowed=True, is_write=False)
    log.finish_call(
        first, outcome="ok", duration_ms=5, subject="Quarterly results", include_subjects=False
    )
    second = log.begin_call(LOCAL_STDIO, "read_message", allowed=True, is_write=False)
    log.finish_call(
        second, outcome="ok", duration_ms=5, subject="Quarterly results", include_subjects=True
    )
    assert [row["subject"] for row in rows(log)] == [None, "Quarterly results"]


def test_finish_call_updates_count_only_when_given(log: ActivityLog) -> None:
    call = log.begin_call(LOCAL_STDIO, "set_flags", allowed=True, is_write=True, message_count=4)
    log.finish_call(call, outcome="error", duration_ms=-5, message_count=2, include_subjects=False)
    [row] = rows(log)
    assert (row["outcome"], row["duration_ms"], row["message_count"]) == ("error", 0, 2)


def test_begin_call_failure_raises_activity_error(
    log: ActivityLog, monkeypatch: pytest.MonkeyPatch
) -> None:
    log.close()
    log._connection = sqlite3.connect(":memory:")  # no tables
    with pytest.raises(ActivityError, match="can't be written"):
        log.begin_call(LOCAL_STDIO, "search", allowed=True, is_write=False)


def test_finish_call_failure_is_logged_not_raised(
    log: ActivityLog, caplog: pytest.LogCaptureFixture
) -> None:
    call = log.begin_call(LOCAL_STDIO, "search", allowed=True, is_write=False)
    log.close()
    with caplog.at_level(logging.ERROR, logger="bridge_mail_mcp"):
        log.finish_call(call, outcome="ok", duration_ms=1, include_subjects=False)
    assert f"Couldn't complete activity log row {call}" in caplog.text


def test_concurrent_writes_from_threads(log: ActivityLog) -> None:
    def write_many() -> None:
        for _ in range(50):
            call = log.begin_call(LOCAL_STDIO, "search", allowed=True, is_write=False)
            log.finish_call(call, outcome="ok", duration_ms=1, include_subjects=False)

    threads = [threading.Thread(target=write_many) for _ in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert len(rows(log)) == 200
    assert all(row["outcome"] == "ok" for row in rows(log))


def test_reader_sees_rows_while_server_writes(log: ActivityLog) -> None:
    reader = sqlite3.connect(f"file:{log.path}?mode=ro", uri=True)
    try:
        log.begin_call(LOCAL_STDIO, "search", allowed=True, is_write=False)
        assert reader.execute("SELECT COUNT(*) FROM calls").fetchone()[0] == 1
    finally:
        reader.close()


# Pruning


def test_prune_removes_only_old_calls(log: ActivityLog, clock: FakeClock) -> None:
    log.begin_call(LOCAL_STDIO, "search", allowed=True, is_write=False)
    clock.advance(timedelta(days=29).total_seconds())
    log.begin_call(LOCAL_STDIO, "list_recent", allowed=True, is_write=False)
    clock.advance(timedelta(days=2).total_seconds())
    assert log.prune() == 1
    assert [row["tool"] for row in rows(log)] == ["list_recent"]


def test_open_prunes_old_calls(tmp_path: Path, clock: FakeClock) -> None:
    first = ActivityLog(tmp_path / "activity.db", clock=clock)
    first.open()
    first.begin_call(LOCAL_STDIO, "search", allowed=True, is_write=False)
    first.close()
    clock.advance(timedelta(days=31).total_seconds())
    second = ActivityLog(tmp_path / "activity.db", clock=clock)
    second.open()
    assert rows(second) == []
    second.close()


# Heartbeat rows


def beat(pid: int, **changes: Any) -> HeartbeatRow:
    row = HeartbeatRow(
        pid=pid,
        started_at=timestamp(START),
        version="1.2.3",
        transport="stdio",
        settings_state="ok",
        profile="read_only",
        bridge_reachable=True,
        bridge_checked_at=timestamp(START),
    )
    return replace(row, **changes)


def test_heartbeat_row_is_one_per_process(log: ActivityLog, clock: FakeClock) -> None:
    log.write_heartbeat(beat(os.getpid()))
    clock.advance(2)
    log.write_heartbeat(beat(os.getpid(), settings_state="paused", bridge_reachable=None))
    [row] = rows(log, "heartbeat")
    assert row["last_seen"] == timestamp(START + timedelta(seconds=2))
    assert (row["settings_state"], row["bridge_reachable"]) == ("paused", None)
    log.remove_heartbeat(os.getpid())
    assert rows(log, "heartbeat") == []


def test_prune_heartbeats_removes_dead_processes(
    log: ActivityLog, monkeypatch: pytest.MonkeyPatch
) -> None:
    log.write_heartbeat(beat(os.getpid()))
    log.write_heartbeat(beat(0))
    log.write_heartbeat(beat(999_999))
    log.write_heartbeat(beat(1))  # launchd: exists, owned by root

    def fake_kill(pid: int, signal: int) -> None:
        if pid == 999_999:
            raise ProcessLookupError
        if pid == 1:
            raise PermissionError

    monkeypatch.setattr(os, "kill", fake_kill)
    assert log.prune_heartbeats() == 2
    assert sorted(row["pid"] for row in rows(log, "heartbeat")) == sorted([1, os.getpid()])


# settings_state


@pytest.mark.parametrize(
    ("loaded", "expected"),
    [
        (LoadedSettings(DEFAULT_SETTINGS), "ok"),
        (LoadedSettings(replace(DEFAULT_SETTINGS, kill_switch=True)), "paused"),
        (
            LoadedSettings(replace(DEFAULT_SETTINGS, locked="missing"), "gone", missing=True),
            "missing",
        ),
        (LoadedSettings(replace(DEFAULT_SETTINGS, locked="invalid"), "bad"), "invalid"),
    ],
)
def test_settings_state(loaded: LoadedSettings, expected: str) -> None:
    assert settings_state(loaded) == expected


# Bridge probe


def test_bridge_probe_connects_without_sending_anything() -> None:
    with socket.create_server(("127.0.0.1", 0)) as server:
        port = server.getsockname()[1]
        assert bridge_reachable("127.0.0.1", port) is True
        connection, _ = server.accept()
        with connection:
            connection.settimeout(1)
            assert connection.recv(1) == b""


def test_bridge_probe_reports_closed_port() -> None:
    with socket.create_server(("127.0.0.1", 0)) as server:
        port = server.getsockname()[1]
    assert bridge_reachable("127.0.0.1", port, timeout=0.5) is False


# Heartbeat


class Probe:
    def __init__(self, result: bool = True) -> None:
        self.result = result
        self.calls: list[tuple[str, int]] = []

    def __call__(self, host: str, port: int) -> bool:
        self.calls.append((host, port))
        return self.result


def make_heartbeat(
    log: ActivityLog, settings_file: Path, **kwargs: Any
) -> tuple[Heartbeat, list[frozenset[str]], Probe]:
    changes: list[frozenset[str]] = []
    probe = kwargs.pop("probe", Probe())
    heartbeat = Heartbeat(
        log=log,
        store=SettingsStore(settings_file),
        transport="stdio",
        on_tools_changed=changes.append,
        probe=probe,
        **kwargs,
    )
    return heartbeat, changes, probe


def test_tick_writes_heartbeat_with_state(
    log: ActivityLog, clock: FakeClock, tmp_path: Path
) -> None:
    settings_file = tmp_path / "settings.json"
    save(settings_file, replace(DEFAULT_SETTINGS, profile="organize", account=ACCOUNT))
    heartbeat, _, probe = make_heartbeat(log, settings_file)
    heartbeat.tick()
    [row] = rows(log, "heartbeat")
    assert row["pid"] == os.getpid()
    assert row["version"] == __version__
    assert (row["transport"], row["settings_state"], row["profile"]) == ("stdio", "ok", "organize")
    assert row["bridge_reachable"] == 1
    assert probe.calls == [("127.0.0.1", 1143)]


def test_tools_changed_fires_only_on_change(
    log: ActivityLog, clock: FakeClock, tmp_path: Path
) -> None:
    settings_file = tmp_path / "settings.json"
    save(settings_file, DEFAULT_SETTINGS)
    heartbeat, changes, _ = make_heartbeat(log, settings_file)
    heartbeat.tick()
    heartbeat.tick()
    assert changes == []
    save(settings_file, replace(DEFAULT_SETTINGS, profile="organize"))
    heartbeat.tick()
    assert changes == [SHIPPED_TOOLS]
    save(settings_file, replace(DEFAULT_SETTINGS, profile="organize", kill_switch=True))
    heartbeat.tick()
    settings_file.unlink()
    heartbeat.tick()
    assert changes == [SHIPPED_TOOLS, frozenset()]
    save(settings_file, DEFAULT_SETTINGS)
    heartbeat.tick()
    assert changes[-1] == READ_ONLY_TOOLS


def test_tools_changed_failure_is_logged(
    log: ActivityLog, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    settings_file = tmp_path / "settings.json"
    save(settings_file, DEFAULT_SETTINGS)

    def broken(_allowed: frozenset[str]) -> None:
        raise RuntimeError("client went away")

    heartbeat = Heartbeat(
        log=log, store=SettingsStore(settings_file), transport="stdio", on_tools_changed=broken
    )
    heartbeat.probe = Probe()
    heartbeat.tick()
    save(settings_file, replace(DEFAULT_SETTINGS, profile="organize"))
    with caplog.at_level(logging.ERROR, logger="bridge_mail_mcp"):
        heartbeat.tick()
    assert "tool list changed" in caplog.text
    assert len(rows(log, "heartbeat")) == 1


def test_no_callback_is_fine(log: ActivityLog, tmp_path: Path) -> None:
    settings_file = tmp_path / "settings.json"
    save(settings_file, DEFAULT_SETTINGS)
    heartbeat = Heartbeat(log=log, store=SettingsStore(settings_file), transport="stdio")
    heartbeat.tick()
    save(settings_file, replace(DEFAULT_SETTINGS, profile="organize"))
    heartbeat.tick()


def test_settings_problems_are_logged_once_per_change(
    log: ActivityLog, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    settings_file = tmp_path / "settings.json"
    heartbeat, _, _ = make_heartbeat(log, settings_file)
    with caplog.at_level(logging.INFO, logger="bridge_mail_mcp"):
        heartbeat.tick()
        heartbeat.tick()
        settings_file.write_text("{oops", encoding="utf-8")
        heartbeat.tick()
        save(settings_file, replace(DEFAULT_SETTINGS, kill_switch=True))
        heartbeat.tick()
        save(settings_file, DEFAULT_SETTINGS)
        heartbeat.tick()
    messages = [record.getMessage() for record in caplog.records]
    assert messages == [
        "Every tool refuses because the settings file doesn't exist yet. "
        "Run: bridge-mail-mcp setup",
        "Every tool refuses because the settings file isn't valid JSON: "
        "line 1, column 2: Expecting property name enclosed in double quotes",
        "Paused by the user: every tool refuses",
        "Settings are valid",
    ]
    assert caplog.records[0].levelno == logging.WARNING


def test_bridge_is_checked_every_ten_seconds_not_every_beat(
    log: ActivityLog, clock: FakeClock, tmp_path: Path
) -> None:
    settings_file = tmp_path / "settings.json"
    save(settings_file, replace(DEFAULT_SETTINGS, account=ACCOUNT))
    heartbeat, _, probe = make_heartbeat(log, settings_file)
    for _ in range(5):
        heartbeat.tick()
        clock.advance(2)
    assert len(probe.calls) == 1
    heartbeat.tick()
    assert len(probe.calls) == 2


def test_bridge_isnt_checked_without_account_or_when_locked(
    log: ActivityLog, tmp_path: Path
) -> None:
    settings_file = tmp_path / "settings.json"
    save(settings_file, DEFAULT_SETTINGS)
    heartbeat, _, probe = make_heartbeat(log, settings_file)
    heartbeat.tick()
    settings_file.write_text("{oops", encoding="utf-8")
    heartbeat.tick()
    assert probe.calls == []
    [row] = rows(log, "heartbeat")
    assert (row["bridge_reachable"], row["bridge_checked_at"], row["profile"]) == (
        None,
        None,
        None,
    )


def test_tick_survives_errors(
    log: ActivityLog, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    heartbeat, _, _ = make_heartbeat(log, tmp_path / "settings.json")
    log.close()
    with caplog.at_level(logging.ERROR, logger="bridge_mail_mcp"):
        heartbeat.tick()
    assert "Heartbeat failed" in caplog.text


def test_thread_beats_and_stop_removes_row(log: ActivityLog, tmp_path: Path) -> None:
    settings_file = tmp_path / "settings.json"
    save(settings_file, DEFAULT_SETTINGS)
    heartbeat, _, _ = make_heartbeat(log, settings_file, interval=0.01)
    beats = threading.Event()
    original = heartbeat.tick

    def counting_tick() -> None:
        original()
        beats.set()

    heartbeat.tick = counting_tick  # type: ignore[method-assign]
    heartbeat.start()
    beats.clear()
    assert beats.wait(2)
    assert len(rows(log, "heartbeat")) == 1
    heartbeat.stop()
    assert rows(log, "heartbeat") == []


def test_stop_without_start_and_failed_removal(
    log: ActivityLog, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    heartbeat, _, _ = make_heartbeat(log, tmp_path / "settings.json")
    log.close()
    with caplog.at_level(logging.ERROR, logger="bridge_mail_mcp"):
        heartbeat.stop()
    assert "Couldn't remove the heartbeat row" in caplog.text
