import hashlib
import logging
import os
import socket
import sqlite3
import subprocess
import sys
import threading
from collections.abc import Iterator
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, cast

import pytest

from bridge_mail_mcp import __version__, activity, paths, policy, tls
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
    Remote,
    SettingsStore,
    save,
)
from tests.fakebridge import BridgeCertificate, FakeBridge

START = datetime(2026, 12, 7, 14, 3, 22, 125_000, tzinfo=UTC)
ACCOUNT = Account("user@example.test", "127.0.0.1", 1143, "starttls")


class FakeClock:
    """Wall clock and monotonic clock, moved together unless a test says otherwise."""

    def __init__(self, now: datetime = START) -> None:
        self.now = now
        self.elapsed = 1000.0

    def __call__(self) -> datetime:
        return self.now

    def monotonic(self) -> float:
        return self.elapsed

    def advance(self, seconds: float) -> None:
        self.now += timedelta(seconds=seconds)
        self.elapsed += seconds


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
    assert clean("x" * 20, 10) == "x" * 7 + "..."
    assert clean("x" * 10, 10) == "x" * 10


def test_clean_escapes_backslashes_so_text_cant_fake_an_escape() -> None:
    assert clean("a\\nb", 10) == "a\\\\nb"
    assert clean("\\", 10) != clean("\n", 10)


def test_clean_never_cuts_inside_an_escape() -> None:
    assert clean("abc\x1b", 5) == "ab..."
    assert clean("abc\x1b", 7) == "abc\\x1b"


def test_clean_work_is_bounded_by_the_limit() -> None:
    huge = "\x00" * 50_000_000
    assert clean(huge, 8) == "\\x00..."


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


def test_loose_companion_files_are_tightened(tmp_path: Path, clock: FakeClock) -> None:
    path = tmp_path / "activity.db"
    first = ActivityLog(path, clock=clock)
    first.open()
    first.begin_call(LOCAL_STDIO, "search", allowed=True, is_write=False)
    first.close()
    for companion in (path.with_name("activity.db-wal"), path.with_name("activity.db-shm")):
        companion.touch()
        companion.chmod(0o644)
    second = ActivityLog(path, clock=clock)
    second.open()
    for companion in (path.with_name("activity.db-wal"), path.with_name("activity.db-shm")):
        assert companion.stat().st_mode & 0o777 == 0o600
    second.close()


def test_symlinked_database_is_refused(tmp_path: Path, clock: FakeClock) -> None:
    target = tmp_path / "somewhere-else.db"
    target.write_bytes(b"")
    target.chmod(0o644)
    (tmp_path / "activity.db").symlink_to(target)
    with pytest.raises(ActivityError, match="isn't a regular file"):
        ActivityLog(tmp_path / "activity.db", clock=clock).open()
    assert target.stat().st_mode & 0o777 == 0o644
    assert target.read_bytes() == b""


def test_folder_in_place_of_database_is_refused(tmp_path: Path, clock: FakeClock) -> None:
    (tmp_path / "activity.db").mkdir()
    with pytest.raises(ActivityError, match="can't be opened"):
        ActivityLog(tmp_path / "activity.db", clock=clock).open()


def test_newer_format_is_refused(tmp_path: Path, clock: FakeClock) -> None:
    path = tmp_path / "activity.db"
    connection = sqlite3.connect(path)
    connection.execute("PRAGMA user_version = 99")
    connection.close()
    with pytest.raises(ActivityError, match=f"format 99, expected {activity.SCHEMA_VERSION}"):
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


def corrupt_a_page(path: Path) -> None:
    """Keep the header valid but scribble over a table page."""
    data = bytearray(path.read_bytes())
    page_size = int.from_bytes(data[16:18], "big")
    for offset in range(page_size, len(data)):
        data[offset] = 0xA5
    path.write_bytes(bytes(data))


def test_damage_behind_a_valid_header_is_set_aside(tmp_path: Path, clock: FakeClock) -> None:
    path = tmp_path / "activity.db"
    first = ActivityLog(path, clock=clock)
    first.open()
    for _ in range(200):
        first.begin_call(LOCAL_STDIO, "search", allowed=True, is_write=False)
    first.close()
    corrupt_a_page(path)
    second = ActivityLog(path, clock=clock)
    second.open()
    assert len(list(tmp_path.glob("activity.db.damaged-*"))) == 1
    assert rows(second) == []
    second.close()


def test_version_without_tables_is_set_aside(tmp_path: Path, clock: FakeClock) -> None:
    path = tmp_path / "activity.db"
    connection = sqlite3.connect(path)
    connection.execute("PRAGMA user_version = 1")
    connection.close()
    opened = ActivityLog(path, clock=clock)
    opened.open()
    assert len(list(tmp_path.glob("activity.db.damaged-*"))) == 1
    opened.begin_call(LOCAL_STDIO, "search", allowed=True, is_write=False)
    opened.close()


def test_only_three_damaged_copies_are_kept(tmp_path: Path, clock: FakeClock) -> None:
    for day in range(1, 6):
        stamp = f"2026120{day}T000000000000Z"
        (tmp_path / f"activity.db.damaged-{stamp}").write_bytes(b"x")
        (tmp_path / f"activity.db-wal.damaged-{stamp}").write_bytes(b"x")
    (tmp_path / "activity.db.damaged-folder").mkdir()
    (tmp_path / "activity.db.damaged-old").write_bytes(b"the user's own rename")
    opened = ActivityLog(tmp_path / "activity.db", clock=clock)
    opened.open()
    opened.close()
    left = sorted(item.name for item in tmp_path.glob("*.damaged-2026*"))
    assert left == sorted(
        f"activity.db{suffix}.damaged-2026120{day}T000000000000Z"
        for day in (3, 4, 5)
        for suffix in ("", "-wal")
    )
    assert (tmp_path / "activity.db.damaged-folder").is_dir()
    assert (tmp_path / "activity.db.damaged-old").exists()


def test_schema_is_all_or_nothing(
    tmp_path: Path, clock: FakeClock, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "activity.db"
    good = activity._schema_sql()
    monkeypatch.setattr(
        "bridge_mail_mcp.activity._schema_sql",
        lambda: good.replace("PRAGMA user_version = 3;", "CREATE TABLE broken (;"),
    )
    with pytest.raises(ActivityError, match="can't be opened"):
        ActivityLog(path, clock=clock).open()
    connection = sqlite3.connect(path)
    try:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 0
        assert connection.execute("SELECT name FROM sqlite_master").fetchall() == []
    finally:
        connection.close()
    monkeypatch.setattr("bridge_mail_mcp.activity._schema_sql", lambda: good)
    opened = ActivityLog(path, clock=clock)
    opened.open()
    opened.close()


OPEN_AND_WRITE = """
import sys
from pathlib import Path
from bridge_mail_mcp.activity import ActivityLog
from bridge_mail_mcp.context import LOCAL_STDIO
log = ActivityLog(Path(sys.argv[1]))
log.open()
log.begin_call(LOCAL_STDIO, "search", allowed=True, is_write=False)
log.close()
"""


def run_servers(path: Path, count: int) -> list[subprocess.CompletedProcess[str]]:
    servers = [
        subprocess.Popen(  # noqa: S603 - fixed arguments
            [sys.executable, "-c", OPEN_AND_WRITE, str(path)],
            stderr=subprocess.PIPE,
            text=True,
        )
        for _ in range(count)
    ]
    return [
        subprocess.CompletedProcess(server.args, server.wait(timeout=60), "", server.stderr.read())  # type: ignore[union-attr]
        for server in servers
    ]


def test_servers_creating_the_log_at_once(tmp_path: Path) -> None:
    path = tmp_path / "activity.db"
    results = run_servers(path, 6)
    assert [result.returncode for result in results] == [0] * 6, [r.stderr for r in results]
    assert len(rows(ActivityLog(path))) == 6


def test_servers_starting_on_a_damaged_log_set_it_aside_once(tmp_path: Path) -> None:
    path = tmp_path / "activity.db"
    path.write_bytes(b"this is not a database at all" * 100)
    results = run_servers(path, 6)
    assert [result.returncode for result in results] == [0] * 6, [r.stderr for r in results]
    assert len(list(tmp_path.glob("activity.db.damaged-*"))) == 1
    assert len(rows(ActivityLog(path))) == 6


def test_server_follows_a_log_replaced_by_another_server(
    tmp_path: Path, clock: FakeClock, caplog: pytest.LogCaptureFixture
) -> None:
    path = tmp_path / "activity.db"
    running = ActivityLog(path, clock=clock)
    running.open()
    running.begin_call(LOCAL_STDIO, "search", allowed=True, is_write=False)
    for item in (path, *activity._companions(path)):
        if item.exists():
            item.rename(item.with_name(item.name + ".damaged-20261207T000000000000Z"))
    replacement = ActivityLog(path, clock=clock)
    replacement.open()
    with caplog.at_level(logging.WARNING, logger="bridge_mail_mcp"):
        running.begin_call(LOCAL_STDIO, "read_message", allowed=True, is_write=False)
        running.write_heartbeat(beat(os.getpid()))
    assert "replaced by another server" in caplog.text
    assert [row["tool"] for row in rows(replacement)] == ["read_message"]
    assert len(rows(replacement, "heartbeat")) == 1
    running.close()
    replacement.close()


def test_open_gives_up_while_another_server_holds_the_lock(
    tmp_path: Path, clock: FakeClock, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(activity, "OPEN_LOCK_SECONDS", 0.1)
    holder = paths.open_lock_file(tmp_path / ".activity.db.lock")
    try:
        assert paths.lock_exclusive(holder, 1)
        with pytest.raises(ActivityError, match=r"can.t be opened \(another server kept it busy"):
            ActivityLog(tmp_path / "activity.db", clock=clock).open()
    finally:
        os.close(holder)


def test_file_swapped_during_open_is_refused(tmp_path: Path) -> None:
    path = tmp_path / "activity.db"
    path.write_bytes(b"")
    with pytest.raises(paths.UnsafeFileError, match="changed while it was being opened"):
        activity._check_same_file(path, (0, 0))


class BusyConnection:
    def __init__(self, failures: int, code: int = sqlite3.SQLITE_BUSY) -> None:
        self.failures = failures
        self.code = code
        self.calls = 0

    def execute(self, _sql: str) -> None:
        self.calls += 1
        if self.calls <= self.failures:
            error = sqlite3.OperationalError("database is locked")
            error.sqlite_errorcode = self.code
            raise error


def test_wal_switch_retries_while_busy(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("bridge_mail_mcp.activity._sleep", lambda _seconds: None)
    busy_twice = BusyConnection(failures=2)
    activity._use_wal(busy_twice)  # type: ignore[arg-type]
    assert busy_twice.calls == 3
    always_busy = BusyConnection(failures=99)
    with pytest.raises(sqlite3.OperationalError):
        activity._use_wal(always_busy)  # type: ignore[arg-type]
    assert always_busy.calls == activity.WAL_ATTEMPTS
    other = BusyConnection(failures=1, code=sqlite3.SQLITE_IOERR)
    with pytest.raises(sqlite3.OperationalError):
        activity._use_wal(other)  # type: ignore[arg-type]
    assert other.calls == 1


class Answers:
    def __init__(self, row: tuple[str, ...]) -> None:
        self.row = row

    def execute(self, _sql: str) -> "Answers":
        return self

    def fetchone(self) -> tuple[str, ...]:
        return self.row


def test_failed_integrity_check_counts_as_damage() -> None:
    activity._check_integrity(Answers(("ok",)))  # type: ignore[arg-type]
    with pytest.raises(activity._DamagedError, match="integrity check"):
        activity._check_integrity(Answers(("*** in database main ***",)))  # type: ignore[arg-type]


def test_schema_failure_after_sqlite_rolled_back_itself(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def rolled_back(connection: sqlite3.Connection) -> None:
        connection.execute("ROLLBACK")  # as SQLite does itself on some errors
        raise sqlite3.OperationalError("database or disk is full")

    monkeypatch.setattr("bridge_mail_mcp.activity._create_or_check", rolled_back)
    connection = sqlite3.connect(tmp_path / "x.db", isolation_level=None)
    try:
        with pytest.raises(sqlite3.OperationalError, match="disk is full"):
            activity._apply_schema(connection)
        assert not connection.in_transaction
    finally:
        connection.close()


def test_errors_after_connecting_close_the_log(
    tmp_path: Path, clock: FakeClock, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken_prune(self: ActivityLog, *args: object) -> int:
        raise sqlite3.OperationalError("disk I/O error")

    monkeypatch.setattr(ActivityLog, "prune", broken_prune)
    opened = ActivityLog(tmp_path / "activity.db", clock=clock)
    with pytest.raises(ActivityError, match="disk I/O error"):
        opened.open()
    assert opened._connection is None


def test_damaged_database_that_stays_damaged_raises(
    tmp_path: Path, clock: FakeClock, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "activity.db"
    path.write_bytes(b"x" * 4096)

    def always_damaged(self: ActivityLog) -> sqlite3.Connection:
        error = sqlite3.DatabaseError("file is not a database")
        error.sqlite_errorcode = sqlite3.SQLITE_NOTADB
        raise error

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
    "reason", [42, "Moving to Trash is disabled", "x" * 41, "trash-or-spam", "", "Trash", "_", "_x"]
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
    hostile = CallContext(transport="http", caller="sub\n" + "c" * 500, scopes=frozenset())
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
        assert len(value) <= limit, column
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


def test_a_refusal_inside_a_tool_completes_the_row_as_refused(log: ActivityLog) -> None:
    call = log.begin_call(LOCAL_STDIO, "move_message", allowed=True, is_write=True)
    log.finish_call(
        call,
        outcome="refused",
        duration_ms=3,
        folder="Trash",
        reason="trash_or_spam",
        include_subjects=False,
    )
    [row] = rows(log)
    assert (row["allowed"], row["reason"], row["outcome"], row["folder"]) == (
        0,
        "trash_or_spam",
        "refused",
        "Trash",
    )


@pytest.mark.parametrize("reason", [None, "", "Moving to Trash", "x" * 41, 7])
def test_a_refusal_without_a_code_is_stored_as_an_error(
    log: ActivityLog, caplog: pytest.LogCaptureFixture, reason: object
) -> None:
    call = log.begin_call(LOCAL_STDIO, "move_message", allowed=True, is_write=True)
    with caplog.at_level(logging.WARNING, logger="bridge_mail_mcp"):
        log.finish_call(
            call,
            outcome="refused",
            duration_ms=1,
            reason=reason,  # type: ignore[arg-type]
            include_subjects=False,
        )
    [row] = rows(log)
    assert (row["allowed"], row["reason"], row["outcome"]) == (1, None, "error")
    assert f"Activity log row {call}: a refusal had no valid reason code" in caplog.text


@pytest.mark.parametrize("outcome", ["ok", "error"])
def test_a_reason_is_kept_only_for_refusals(log: ActivityLog, outcome: str) -> None:
    call = log.begin_call(LOCAL_STDIO, "move_message", allowed=True, is_write=True)
    log.finish_call(
        call,
        outcome=outcome,  # type: ignore[arg-type]
        duration_ms=1,
        reason="trash_or_spam",
        include_subjects=False,
    )
    [row] = rows(log)
    assert (row["allowed"], row["reason"], row["outcome"]) == (1, None, outcome)


def test_wrong_types_fail_closed(log: ActivityLog, caplog: pytest.LogCaptureFixture) -> None:
    with pytest.raises(ActivityError, match="can't be written"):
        log.begin_call(LOCAL_STDIO, "search", allowed=True, is_write=False, folder=123)  # type: ignore[arg-type]
    call = log.begin_call(LOCAL_STDIO, "search", allowed=True, is_write=False)
    with caplog.at_level(logging.ERROR, logger="bridge_mail_mcp"):
        log.finish_call(
            call,
            outcome="ok",
            duration_ms=1,
            subject=123,  # type: ignore[arg-type]
            include_subjects=True,
        )
    assert f"Couldn't complete activity log row {call} (TypeError)" in caplog.text


def test_huge_numbers_are_clamped(log: ActivityLog) -> None:
    call = log.begin_call(LOCAL_STDIO, "search", allowed=True, is_write=False, message_count=10**30)
    log.finish_call(call, outcome="ok", duration_ms=10**30, include_subjects=False)
    [row] = rows(log)
    assert (row["message_count"], row["duration_ms"]) == (activity.MAX_INTEGER,) * 2


def test_begin_call_failure_raises_activity_error(
    log: ActivityLog, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert log._connection is not None
    log._connection.execute("DROP TABLE calls")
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


def test_prune_keeps_only_the_newest_rows(log: ActivityLog) -> None:
    for tool in ("a", "b", "c", "d", "e"):
        log.begin_call(LOCAL_STDIO, tool, allowed=True, is_write=False)
    assert log.prune(max_rows=2) == 3
    assert [row["tool"] for row in rows(log)] == ["d", "e"]
    assert log.prune(max_rows=2) == 0


def test_prune_removes_the_least_useful_calls_first(log: ActivityLog) -> None:
    """A flood of cheap calls can't push out the record of what was read."""
    remote = CallContext(transport="http", caller="auth0|1", scopes=frozenset({"mail:read"}))

    def call(tool: str, reason: str | None = None) -> None:
        log.begin_call(remote, tool, allowed=reason is None, is_write=False, reason=reason)

    call("read_message")
    call("move_message", "trash_or_spam")
    call("get_permissions")
    call("search", "calls_too_fast")
    call("list_folders")
    call("search", "too_many_calls")
    call("search")

    def tools() -> list[tuple[str, str | None]]:
        return [(row["tool"], row["reason"]) for row in rows(log)]

    assert log.prune(max_rows=5) == 2  # the flood refusals
    assert tools() == [
        ("read_message", None),
        ("move_message", "trash_or_spam"),
        ("get_permissions", None),
        ("list_folders", None),
        ("search", None),
    ]
    assert log.prune(max_rows=3) == 2  # then calls that touch no mail
    assert tools() == [("read_message", None), ("move_message", "trash_or_spam"), ("search", None)]
    assert log.prune(max_rows=2) == 1  # then other refusals
    assert log.prune(max_rows=1) == 1  # only then the oldest read
    assert tools() == [("search", None)]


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


def test_reused_pid_gets_the_new_start_time(log: ActivityLog) -> None:
    log.write_heartbeat(beat(os.getpid()))
    later = timestamp(START + timedelta(hours=1))
    log.write_heartbeat(beat(os.getpid(), started_at=later))
    [row] = rows(log, "heartbeat")
    assert row["started_at"] == later


def test_prune_heartbeats_removes_dead_processes(
    log: ActivityLog, monkeypatch: pytest.MonkeyPatch
) -> None:
    log.write_heartbeat(beat(os.getpid()))
    log.write_heartbeat(beat(0))
    log.write_heartbeat(beat(999_999))
    log.write_heartbeat(beat(1))  # launchd: exists, owned by root
    log.write_heartbeat(beat(2**62))  # too big for the system: can't be running

    original_kill = os.kill

    def fake_kill(pid: int, signal: int) -> None:
        if pid == 999_999:
            raise ProcessLookupError
        if pid == 1:
            raise PermissionError
        if pid == 2**62:
            original_kill(pid, signal)

    monkeypatch.setattr(os, "kill", fake_kill)
    assert log.prune_heartbeats() == 3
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
    # Bound but not listening: the port stays ours, so nothing else can take it.
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as held:
        held.bind(("127.0.0.1", 0))
        port = held.getsockname()[1]
        assert bridge_reachable("127.0.0.1", port, timeout=0.5) is False


@pytest.mark.parametrize("host", ["192.0.2.1", "example.test", "localhost", "0.0.0.0"])  # noqa: S104
def test_bridge_probe_only_tries_loopback(host: str, monkeypatch: pytest.MonkeyPatch) -> None:
    def no_connect(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("must not connect")

    monkeypatch.setattr(socket, "create_connection", no_connect)
    assert bridge_reachable(host, 1143) is False


# Heartbeat


class Probe:
    def __init__(self, result: bool = True) -> None:
        self.result = result
        self.calls: list[tuple[str, int]] = []

    def __call__(self, host: str, port: int) -> bool:
        self.calls.append((host, port))
        return self.result


class Checker:
    """Stands in for tls.check_pin: records each check and answers as told.

    With `checks`, a match or mismatch is recorded there, as open_verified
    records it for the heartbeat.
    """

    def __init__(
        self,
        checks: "PinChecks | None" = None,
        *,
        ok: bool = True,
        error: Exception | None = None,
        gate: threading.Event | None = None,
    ) -> None:
        self.checks, self.ok, self.error, self.gate = checks, ok, error, gate
        self.calls: list[tuple[str, int, str]] = []

    def __call__(self, host: str, port: int, security: tls.Security, pinned: bytes) -> None:
        self.calls.append((host, port, security))
        if self.gate is not None:
            assert self.gate.wait(5)
        if self.error is not None:
            raise self.error
        endpoint = (host, port, security)
        if self.checks is not None:
            digest = hashlib.sha256(pinned).digest()
            self.checks.last = tls.PinCheck(digest, endpoint, self.ok, START)
        if not self.ok:
            raise tls.PinMismatchError(tls.fingerprint(pinned), "AA:BB")


def finish_check(heartbeat: Heartbeat) -> None:
    """Wait for the heartbeat's certificate check thread, if one started."""
    thread = heartbeat._pin_thread
    if thread is not None:
        thread.join(timeout=5)
        assert not thread.is_alive()


def make_heartbeat(
    log: ActivityLog, settings_file: Path, **kwargs: Any
) -> tuple[Heartbeat, list[frozenset[str]], Probe]:
    changes: list[frozenset[str]] = []
    probe = kwargs.pop("probe", Probe())
    kwargs.setdefault("monotonic", cast(FakeClock, log.clock).monotonic)
    kwargs.setdefault("pin_checker", Checker())
    heartbeat = Heartbeat(
        log=log,
        store=SettingsStore(settings_file),
        transport="stdio",
        on_tools_changed=changes.append,
        probe=probe,
        **kwargs,
    )
    return heartbeat, changes, probe


def test_opening_or_closing_the_app_changes_the_tools(
    log: ActivityLog, clock: FakeClock, tmp_path: Path
) -> None:
    settings_file = tmp_path / "settings.json"
    save(settings_file, replace(DEFAULT_SETTINGS, profile="organize"))
    app_open = [False]
    heartbeat, changes, _ = make_heartbeat(log, settings_file, app_running=lambda: app_open[0])
    heartbeat.tick()
    assert changes == []
    app_open[0] = True
    heartbeat.tick()
    assert changes == [SHIPPED_TOOLS]
    app_open[0] = False
    heartbeat.tick()
    assert changes == [SHIPPED_TOOLS, frozenset()]
    # A locked file shows nothing either way, without asking about the app.
    save(settings_file, replace(DEFAULT_SETTINGS, profile="organize"))
    settings_file.write_text("not json")
    heartbeat.app_running = lambda: pytest.fail("asked about the app while locked")
    heartbeat.tick()
    assert changes == [SHIPPED_TOOLS, frozenset()]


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
        "Every tool refuses: the settings file is missing. Run: bridge-mail-mcp setup",
        "Every tool refuses because the settings file isn't valid JSON: "
        "line 1, column 2: Expecting property name enclosed in double quotes",
        "Every tool refuses: the settings file is invalid. Run: bridge-mail-mcp settings show",
        "Paused by the user: every tool refuses",
        "Settings are valid",
    ]
    assert caplog.records[0].levelno == logging.WARNING
    audiences = [getattr(record, "bridge_mail_mcp_audience", None) for record in caplog.records]
    assert audiences == ["file", "stderr", "file", "stderr", None, None]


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


def test_bridge_interval_ignores_wall_clock_jumps(
    log: ActivityLog, clock: FakeClock, tmp_path: Path
) -> None:
    settings_file = tmp_path / "settings.json"
    save(settings_file, replace(DEFAULT_SETTINGS, account=ACCOUNT))
    heartbeat, _, probe = make_heartbeat(log, settings_file)
    heartbeat.tick()
    clock.now -= timedelta(days=1)  # the user set the clock back
    clock.elapsed += 10
    heartbeat.tick()
    assert len(probe.calls) == 2
    clock.now += timedelta(days=2)  # and forward again
    heartbeat.tick()
    assert len(probe.calls) == 2


def test_old_calls_are_pruned_daily(log: ActivityLog, clock: FakeClock, tmp_path: Path) -> None:
    settings_file = tmp_path / "settings.json"
    save(settings_file, DEFAULT_SETTINGS)
    heartbeat, _, _ = make_heartbeat(log, settings_file)
    log.begin_call(LOCAL_STDIO, "search", allowed=True, is_write=False)
    heartbeat.tick()
    clock.advance(timedelta(days=31).total_seconds() - activity.PRUNE_SECONDS)
    heartbeat.tick()
    assert len(rows(log)) == 1  # not a day since the last prune yet
    clock.advance(activity.PRUNE_SECONDS)
    heartbeat.tick()
    assert rows(log) == []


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


def test_tick_survives_errors_and_logs_them_sparingly(
    log: ActivityLog, clock: FakeClock, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    heartbeat, _, _ = make_heartbeat(log, tmp_path / "settings.json")
    log.close()
    with caplog.at_level(logging.INFO, logger="bridge_mail_mcp"):
        for _ in range(10):
            heartbeat.tick()
            clock.advance(2)
        failures = [r for r in caplog.records if r.getMessage().startswith("Heartbeat")]
        assert [r.getMessage() for r in failures] == [
            "Heartbeat failed; trying again every 2.0 seconds",
            "Heartbeat failed (ActivityError). Details are in server.log",
        ]
        assert failures[0].exc_info is not None
        assert [audience(r) for r in failures] == ["file", "stderr"]
        caplog.clear()
        clock.advance(activity.ERROR_REPEAT_SECONDS)
        heartbeat.tick()
        heartbeat.tick()
        assert [r.getMessage() for r in caplog.records if r.levelno >= logging.ERROR] == [
            "Heartbeat still failing (ActivityError)"
        ]
        assert caplog.records[-1].exc_info is None
        caplog.clear()
        log.open()
        heartbeat.tick()
        heartbeat.tick()
        assert "Heartbeat recovered" in [r.getMessage() for r in caplog.records]
    assert len(rows(log, "heartbeat")) == 1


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


def audience(record: logging.LogRecord) -> str | None:
    return getattr(record, "bridge_mail_mcp_audience", None)


class ChangingFailure:
    def __init__(self) -> None:
        self.count = 0

    def current(self) -> LoadedSettings:
        self.count += 1
        raise RuntimeError(f"failure number {self.count}")


def test_changing_error_text_still_logs_one_traceback(
    log: ActivityLog, caplog: pytest.LogCaptureFixture
) -> None:
    heartbeat = Heartbeat(
        log=log,
        store=ChangingFailure(),  # type: ignore[arg-type]
        transport="stdio",
        monotonic=cast(FakeClock, log.clock).monotonic,
    )
    with caplog.at_level(logging.ERROR, logger="bridge_mail_mcp"):
        for _ in range(5):
            heartbeat.tick()
    assert sum(record.exc_info is not None for record in caplog.records) == 1


def test_failed_daily_prune_still_beats_and_retries_later(
    log: ActivityLog,
    clock: FakeClock,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    settings_file = tmp_path / "settings.json"
    save(settings_file, DEFAULT_SETTINGS)
    heartbeat, _, _ = make_heartbeat(log, settings_file)
    heartbeat.tick()
    attempts: list[int] = []
    real_prune = log.prune

    def flaky_prune(*args: Any) -> int:
        attempts.append(1)
        if len(attempts) == 1:
            raise sqlite3.OperationalError("database is locked")
        return real_prune(*args)

    monkeypatch.setattr(log, "prune", flaky_prune)
    clock.advance(activity.PRUNE_SECONDS)
    with caplog.at_level(logging.ERROR, logger="bridge_mail_mcp"):
        heartbeat.tick()
    assert "Couldn't remove old activity log rows (OperationalError)" in caplog.text
    [row] = rows(log, "heartbeat")
    assert row["last_seen"] == timestamp(clock.now)  # the beat was still written
    heartbeat.tick()
    assert len(attempts) == 1  # not retried every beat
    clock.advance(activity.PRUNE_RETRY_SECONDS)
    heartbeat.tick()
    heartbeat.tick()
    assert len(attempts) == 2


def test_tools_changed_failure_detail_stays_in_the_file(
    log: ActivityLog, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    settings_file = tmp_path / "settings.json"
    save(settings_file, DEFAULT_SETTINGS)

    def broken(_allowed: frozenset[str]) -> None:
        raise RuntimeError("detail")

    heartbeat, _, _ = make_heartbeat(log, settings_file)
    heartbeat.on_tools_changed = broken
    heartbeat.tick()
    save(settings_file, replace(DEFAULT_SETTINGS, profile="organize"))
    with caplog.at_level(logging.ERROR, logger="bridge_mail_mcp"):
        heartbeat.tick()
    detailed = [r for r in caplog.records if r.exc_info is not None]
    assert [audience(r) for r in detailed] == ["file"]


def test_no_row_is_written_after_stop(log: ActivityLog, tmp_path: Path) -> None:
    settings_file = tmp_path / "settings.json"
    save(settings_file, DEFAULT_SETTINGS)
    heartbeat, _, _ = make_heartbeat(log, settings_file, interval=60)
    heartbeat.start()
    heartbeat.stop()
    heartbeat.tick()  # a beat that was already under way when stop() ran
    assert rows(log, "heartbeat") == []


def test_start_twice_runs_one_thread_and_restart_works(log: ActivityLog, tmp_path: Path) -> None:
    settings_file = tmp_path / "settings.json"
    save(settings_file, DEFAULT_SETTINGS)
    heartbeat, _, _ = make_heartbeat(log, settings_file, interval=60)
    heartbeat.start()
    first = heartbeat._thread
    heartbeat.start()
    assert heartbeat._thread is first
    heartbeat.stop()
    assert heartbeat._thread is None
    heartbeat.start()
    assert len(rows(log, "heartbeat")) == 1
    heartbeat.stop()
    assert rows(log, "heartbeat") == []


def test_stuck_thread_leaves_its_row(
    log: ActivityLog, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    settings_file = tmp_path / "settings.json"
    save(settings_file, DEFAULT_SETTINGS)
    heartbeat, _, _ = make_heartbeat(log, settings_file)
    heartbeat.tick()

    class StuckThread:
        def join(self, timeout: float) -> None:
            pass

        def is_alive(self) -> bool:
            return True

    heartbeat._thread = StuckThread()  # type: ignore[assignment]
    with caplog.at_level(logging.WARNING, logger="bridge_mail_mcp"):
        heartbeat.stop()
    assert "didn't stop in time" in caplog.text
    assert len(rows(log, "heartbeat")) == 1


def test_stop_without_start_and_failed_removal(
    log: ActivityLog, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    heartbeat, _, _ = make_heartbeat(log, tmp_path / "settings.json")
    log.close()
    with caplog.at_level(logging.ERROR, logger="bridge_mail_mcp"):
        heartbeat.stop()
    assert "Couldn't remove the heartbeat row" in caplog.text


def test_deleted_log_is_recreated_on_the_next_call(tmp_path: Path, clock: FakeClock) -> None:
    path = tmp_path / "activity.db"
    opened = ActivityLog(path, clock=clock)
    opened.open()
    for item in (path, *activity._companions(path)):
        item.unlink(missing_ok=True)
    opened.begin_call(LOCAL_STDIO, "search", allowed=True, is_write=False)
    assert [row["tool"] for row in rows(opened)] == ["search"]
    opened.close()


def test_replacement_already_followed_by_another_thread(
    log: ActivityLog, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Two threads notice the same replacement; only the first reopens."""
    answers = iter([(0, 0), log._identity])
    monkeypatch.setattr("bridge_mail_mcp.activity._current_identity", lambda _path: next(answers))
    connection = log._connection
    log._follow_replacement()
    assert log._connection is connection


def test_row_from_before_a_replacement_isnt_completed_in_the_new_log(
    tmp_path: Path, clock: FakeClock, caplog: pytest.LogCaptureFixture
) -> None:
    path = tmp_path / "activity.db"
    running = ActivityLog(path, clock=clock)
    running.open()
    begun = running.begin_call(LOCAL_STDIO, "move_message", allowed=True, is_write=True)
    for item in (path, *activity._companions(path)):
        if item.exists():
            item.rename(item.with_name(item.name + ".damaged-20261207T000000000000Z"))
    other = ActivityLog(path, clock=clock)
    other.open()
    theirs = other.begin_call(LOCAL_STDIO, "search", allowed=True, is_write=False)
    assert theirs == begun  # same id, different call
    running.write_heartbeat(beat(os.getpid()))  # follows the replacement
    with caplog.at_level(logging.WARNING, logger="bridge_mail_mcp"):
        running.finish_call(begun, outcome="error", duration_ms=5, include_subjects=False)
    assert "can't be completed" in caplog.text
    [row] = rows(other)
    assert (row["tool"], row["outcome"]) == ("search", None)
    running.close()
    other.close()


def test_unknown_call_id_isnt_completed(log: ActivityLog, caplog: pytest.LogCaptureFixture) -> None:
    log.begin_call(
        LOCAL_STDIO, "move_message", allowed=False, is_write=True, reason="trash_or_spam"
    )
    with caplog.at_level(logging.WARNING, logger="bridge_mail_mcp"):
        log.finish_call(1, outcome="ok", duration_ms=1, include_subjects=False)
    assert "can't be completed" in caplog.text
    [row] = rows(log)
    assert row["outcome"] == "refused"


def test_calls_that_never_finish_are_forgotten(
    log: ActivityLog, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(activity, "MAX_PENDING_CALLS", 2)
    first = log.begin_call(LOCAL_STDIO, "search", allowed=True, is_write=False)
    for _ in range(2):
        log.begin_call(LOCAL_STDIO, "search", allowed=True, is_write=False)
    assert first not in log._pending
    assert len(log._pending) == 2


def test_failed_reopen_is_retried_on_the_next_call(
    tmp_path: Path, clock: FakeClock, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(activity, "OPEN_LOCK_SECONDS", 0.05)
    path = tmp_path / "activity.db"
    running = ActivityLog(path, clock=clock)
    running.open()
    path.unlink()
    holder = paths.open_lock_file(tmp_path / ".activity.db.lock")
    try:
        assert paths.lock_exclusive(holder, 1)
        with pytest.raises(ActivityError, match="another server kept it busy"):
            running.begin_call(LOCAL_STDIO, "search", allowed=True, is_write=False)
    finally:
        os.close(holder)
    running.begin_call(LOCAL_STDIO, "read_message", allowed=True, is_write=False)
    assert [row["tool"] for row in rows(running)] == ["read_message"]
    running.close()


def test_failed_first_open_is_retried_on_the_next_call(
    tmp_path: Path, clock: FakeClock, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(activity, "OPEN_LOCK_SECONDS", 0.05)
    holder = paths.open_lock_file(tmp_path / ".activity.db.lock")
    opened = ActivityLog(tmp_path / "activity.db", clock=clock)
    try:
        assert paths.lock_exclusive(holder, 1)
        with pytest.raises(ActivityError):
            opened.open()
    finally:
        os.close(holder)
    opened.begin_call(LOCAL_STDIO, "search", allowed=True, is_write=False)
    assert len(rows(opened)) == 1
    opened.close()


# Older formats: format 2 added the pin columns (decision 0013), format 3
# the rejection counts (decision 0020).

DATA = Path(__file__).parent / "data"
OLD_FORMATS = {
    1: (DATA / "activity-format-1.sql").read_text("utf-8"),
    2: (DATA / "activity-format-2.sql").read_text("utf-8"),
}
FORMAT_1_SQL = OLD_FORMATS[1]


def make_old(path: Path, version: int) -> None:
    """A database as an older release made it, with a call and a heartbeat row in it."""
    connection = sqlite3.connect(path)
    connection.executescript(OLD_FORMATS[version])
    connection.execute(
        "INSERT INTO calls (started_at, transport, caller, tool, allowed, is_write) "
        "VALUES ('2026-12-07T14:03:22.125Z', 'stdio', 'local', 'search', 1, 0)"
    )
    connection.execute(
        "INSERT INTO heartbeat (pid, started_at, last_seen, version, transport, settings_state) "
        "VALUES (1, 'a', 'b', '0.1.0', 'stdio', 'ok')"
    )
    connection.commit()
    connection.close()


def heartbeat_columns(path: Path) -> list[str]:
    connection = sqlite3.connect(path)
    try:
        return [row[1] for row in connection.execute("PRAGMA table_info(heartbeat)")]
    finally:
        connection.close()


def user_version(path: Path) -> int:
    connection = sqlite3.connect(path)
    try:
        return int(connection.execute("PRAGMA user_version").fetchone()[0])
    finally:
        connection.close()


@pytest.mark.parametrize("version", sorted(OLD_FORMATS))
def test_an_old_format_is_upgraded_and_keeps_its_rows(
    tmp_path: Path, clock: FakeClock, version: int
) -> None:
    path = tmp_path / "activity.db"
    make_old(path, version)
    opened = ActivityLog(path, clock=clock)
    opened.open()
    try:
        assert len(rows(opened)) == 1
        [beat] = rows(opened, "heartbeat")
        assert beat["remote_rejected_count"] is None
        assert activity._table_shapes(opened._db()) == activity._expected_shapes()
    finally:
        opened.close()
    assert user_version(path) == activity.SCHEMA_VERSION == 3
    assert list(tmp_path.glob("activity.db.damaged-*")) == []


@pytest.mark.parametrize("version", sorted(OLD_FORMATS))
def test_old_format_shapes_match_the_old_schemas(version: int) -> None:
    reference = sqlite3.connect(":memory:")
    try:
        reference.executescript(OLD_FORMATS[version])
        assert activity._table_shapes(reference) == activity._shapes_of_format(version)
    finally:
        reference.close()


@pytest.mark.parametrize("version", sorted(OLD_FORMATS))
def test_a_failed_upgrade_leaves_the_old_format(
    tmp_path: Path, clock: FakeClock, monkeypatch: pytest.MonkeyPatch, version: int
) -> None:
    path = tmp_path / "activity.db"
    make_old(path, version)
    before = heartbeat_columns(path)
    broken = dict(activity._ADDED_COLUMNS)
    broken[3] = (("remote_rejected_count", "INTEGER"), ("remote_rejected_at", "BROKEN ("))
    monkeypatch.setattr(activity, "_ADDED_COLUMNS", broken)
    with pytest.raises(ActivityError, match="can't be opened"):
        ActivityLog(path, clock=clock).open()
    assert user_version(path) == version
    assert heartbeat_columns(path) == before


@pytest.mark.parametrize("version", sorted(OLD_FORMATS))
def test_an_old_format_with_other_tables_is_set_aside(
    tmp_path: Path, clock: FakeClock, version: int
) -> None:
    path = tmp_path / "activity.db"
    connection = sqlite3.connect(path)
    connection.executescript(OLD_FORMATS[version].replace("bridge_checked_at TEXT", "extra TEXT"))
    connection.close()
    opened = ActivityLog(path, clock=clock)
    opened.open()
    opened.close()
    assert len(list(tmp_path.glob("activity.db.damaged-*"))) == 1
    assert user_version(path) == 3


EXTRA_OBJECTS = {
    "trigger": "CREATE TRIGGER t AFTER UPDATE ON heartbeat BEGIN DELETE FROM calls; END;",
    "view": "CREATE VIEW v AS SELECT * FROM calls;",
    "index": "CREATE INDEX i ON heartbeat (version);",
    "table": "CREATE TABLE extra (x);",
}


@pytest.mark.parametrize("version", [*sorted(OLD_FORMATS), 3])
@pytest.mark.parametrize("extra", sorted(EXTRA_OBJECTS))
def test_a_file_with_extra_objects_is_set_aside(
    tmp_path: Path, clock: FakeClock, version: int, extra: str
) -> None:
    path = tmp_path / "activity.db"
    schema = OLD_FORMATS.get(version) or activity._schema_sql()
    connection = sqlite3.connect(path)
    connection.executescript(schema + EXTRA_OBJECTS[extra])
    connection.close()
    opened = ActivityLog(path, clock=clock)
    opened.open()
    opened.close()
    assert len(list(tmp_path.glob("activity.db.damaged-*"))) == 1
    assert user_version(path) == 3


@pytest.mark.parametrize("version", sorted(OLD_FORMATS))
def test_a_hidden_generated_column_is_set_aside(
    tmp_path: Path, clock: FakeClock, version: int
) -> None:
    """A generated column is hidden from table_info; it must still count."""
    path = tmp_path / "activity.db"
    connection = sqlite3.connect(path)
    connection.executescript(
        OLD_FORMATS[version].replace(
            "bridge_checked_at TEXT",
            "bridge_checked_at TEXT, remote_rejected_count INTEGER AS (1)",
        )
    )
    connection.close()
    opened = ActivityLog(path, clock=clock)
    opened.open()
    opened.close()
    assert len(list(tmp_path.glob("activity.db.damaged-*"))) == 1
    assert user_version(path) == 3


def test_a_format_2_file_with_format_3_columns_is_set_aside(
    tmp_path: Path, clock: FakeClock
) -> None:
    """A file claiming format 2 must have exactly format 2's tables."""
    path = tmp_path / "activity.db"
    connection = sqlite3.connect(path)
    connection.executescript(activity._schema_sql().replace("user_version = 3", "user_version = 2"))
    connection.close()
    opened = ActivityLog(path, clock=clock)
    opened.open()
    opened.close()
    assert len(list(tmp_path.glob("activity.db.damaged-*"))) == 1


def test_a_newer_format_is_refused(tmp_path: Path, clock: FakeClock) -> None:
    path = tmp_path / "activity.db"
    connection = sqlite3.connect(path)
    connection.executescript(activity._schema_sql().replace("user_version = 3", "user_version = 4"))
    connection.close()
    with pytest.raises(ActivityError, match="format 4, expected 3"):
        ActivityLog(path, clock=clock).open()


def test_pin_columns_are_written(log: ActivityLog) -> None:
    beat = HeartbeatRow(1, "a", "0.2.0", "stdio", "ok", "read_only", True, "b", False, "c")
    log.write_heartbeat(beat)
    log.write_heartbeat(replace(beat, pin_ok=True, pin_checked_at="d"))
    [row] = rows(log, "heartbeat")
    assert (row["pin_ok"], row["pin_checked_at"]) == (1, "d")
    log.write_heartbeat(replace(beat, pin_ok=None, pin_checked_at=None))
    [row] = rows(log, "heartbeat")
    assert (row["pin_ok"], row["pin_checked_at"]) == (None, None)


ENDPOINT = ("127.0.0.1", 1143, "starttls")


class PinChecks:
    def __init__(self) -> None:
        self.last: tls.PinCheck | None = None

    def __call__(self) -> tls.PinCheck | None:
        return self.last


def pin_row(log: ActivityLog) -> tuple[object, object]:
    [row] = rows(log, "heartbeat")
    return row["pin_ok"], row["pin_checked_at"]


def test_pin_status_follows_the_last_check_against_the_saved_pin(
    log: ActivityLog,
    clock: FakeClock,
    tmp_path: Path,
    bridge_cert: BridgeCertificate,
    other_cert: BridgeCertificate,
) -> None:
    settings_file = tmp_path / "settings.json"
    save(settings_file, replace(DEFAULT_SETTINGS, account=ACCOUNT))
    pin = tmp_path / "pin" / "bridge-cert.pem"
    checks = PinChecks()
    heartbeat, _, _ = make_heartbeat(log, settings_file, pin_path=pin, pin_checks=checks)

    heartbeat.tick()  # no pin saved: a failure, without connecting
    assert pin_row(log) == (0, timestamp(clock()))

    tls.save_pin(pin, bridge_cert.der)
    heartbeat.tick()  # pinned, but no connection has checked it yet
    assert pin_row(log) == (None, None)

    at = START - timedelta(minutes=1)
    checks.last = tls.PinCheck(hashlib.sha256(bridge_cert.der).digest(), ENDPOINT, True, at)
    heartbeat.tick()
    assert pin_row(log) == (1, timestamp(at))

    checks.last = tls.PinCheck(hashlib.sha256(bridge_cert.der).digest(), ENDPOINT, False, at)
    heartbeat.tick()
    assert pin_row(log) == (0, timestamp(at))

    save(settings_file, replace(DEFAULT_SETTINGS, account=replace(ACCOUNT, imap_port=1144)))
    heartbeat.tick()  # checked at another address: doesn't count for this one
    assert pin_row(log) == (None, None)
    save(settings_file, replace(DEFAULT_SETTINGS, account=ACCOUNT))

    tls.save_pin(pin, other_cert.der)  # the user repinned: the old result no longer counts
    heartbeat.tick()
    assert pin_row(log) == (None, None)

    pin.write_bytes(b"not a certificate")
    heartbeat.tick()
    assert pin_row(log) == (0, timestamp(clock()))


def test_pin_status_is_empty_without_account_pin_path_or_valid_settings(
    log: ActivityLog, tmp_path: Path
) -> None:
    settings_file = tmp_path / "settings.json"
    pin = tmp_path / "missing.pem"
    save(settings_file, DEFAULT_SETTINGS)
    heartbeat, _, _ = make_heartbeat(log, settings_file, pin_path=pin)
    heartbeat.tick()
    assert pin_row(log) == (None, None)
    settings_file.write_text("{oops", encoding="utf-8")
    heartbeat.tick()
    assert pin_row(log) == (None, None)
    save(settings_file, replace(DEFAULT_SETTINGS, account=ACCOUNT))
    heartbeat.pin_path = None
    heartbeat.tick()
    assert pin_row(log) == (None, None)


def test_format_2_with_other_tables_is_set_aside(tmp_path: Path, clock: FakeClock) -> None:
    path = tmp_path / "activity.db"
    connection = sqlite3.connect(path)
    connection.executescript(activity._schema_sql().replace("pin_checked_at TEXT", "extra TEXT"))
    connection.close()
    opened = ActivityLog(path, clock=clock)
    opened.open()
    opened.close()
    assert len(list(tmp_path.glob("activity.db.damaged-*"))) == 1


def test_pin_read_error_is_a_failure_not_a_lost_beat(
    log: ActivityLog, clock: FakeClock, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings_file = tmp_path / "settings.json"
    save(settings_file, replace(DEFAULT_SETTINGS, account=ACCOUNT))

    def unreadable(_path: Path) -> bytes:
        raise OSError(5, "Input/output error")

    monkeypatch.setattr(tls, "load_pin", unreadable)
    heartbeat, _, _ = make_heartbeat(log, settings_file, pin_path=tmp_path / "pin.pem")
    heartbeat.tick()
    assert pin_row(log) == (0, timestamp(clock()))


def test_an_http_heartbeat_reports_the_remote_tools(log: ActivityLog, tmp_path: Path) -> None:
    """The HTTP server announces list changes when the remote ceiling changes."""
    settings_file = tmp_path / "settings.json"
    ready = Remote(
        enabled=True,
        public_url="https://mail.example.com/mcp",
        issuer="https://idp.example.com/",
        allowed_subjects=("auth0|1",),
    )
    organize = replace(DEFAULT_SETTINGS, profile="organize", remote=ready)
    save(settings_file, organize)
    changes: list[frozenset[str]] = []
    heartbeat = Heartbeat(
        log=log,
        store=SettingsStore(settings_file),
        transport="http",
        on_tools_changed=changes.append,
    )
    heartbeat.tick()
    save(settings_file, replace(organize, remote=replace(ready, max_profile="organize")))
    heartbeat.tick()
    assert changes == [policy.SHIPPED_TOOLS]
    save(settings_file, replace(organize, remote=replace(ready, enabled=False)))
    heartbeat.tick()
    assert changes[-1] == frozenset()


def test_rejection_columns_are_written(log: ActivityLog) -> None:
    beat = HeartbeatRow(1, "a", "0.3.0", "http", "ok", "read_only", True, "b")
    log.write_heartbeat(replace(beat, remote_rejected_count=2, remote_rejected_at="c"))
    [row] = rows(log, "heartbeat")
    assert (row["remote_rejected_count"], row["remote_rejected_at"]) == (2, "c")
    log.write_heartbeat(beat)
    [row] = rows(log, "heartbeat")
    assert (row["remote_rejected_count"], row["remote_rejected_at"]) == (None, None)


def test_a_negative_rejection_count_is_refused_by_the_schema(log: ActivityLog) -> None:
    beat = HeartbeatRow(1, "a", "0.3.0", "http", "ok", "read_only", True, "b")
    with pytest.raises(sqlite3.IntegrityError):
        log.write_heartbeat(replace(beat, remote_rejected_count=-1))


def test_an_http_heartbeat_counts_rejections(
    log: ActivityLog, tmp_path: Path, clock: FakeClock
) -> None:
    settings_file = tmp_path / "settings.json"
    save(settings_file, DEFAULT_SETTINGS)
    heartbeat = Heartbeat(log=log, store=SettingsStore(settings_file), transport="http")
    heartbeat.tick()
    [row] = rows(log, "heartbeat")
    assert (row["remote_rejected_count"], row["remote_rejected_at"]) == (0, None)
    heartbeat.record_rejection("wrong_audience")
    clock.advance(5)
    heartbeat.record_rejection("expired")
    heartbeat.tick()
    [row] = rows(log, "heartbeat")
    assert row["remote_rejected_count"] == 2
    assert row["remote_rejected_at"] == timestamp(clock())
    assert "wrong_audience" not in str(row)
    assert "expired" not in str(row)


def test_a_stdio_heartbeat_leaves_rejections_empty(log: ActivityLog, tmp_path: Path) -> None:
    settings_file = tmp_path / "settings.json"
    save(settings_file, DEFAULT_SETTINGS)
    heartbeat = Heartbeat(log=log, store=SettingsStore(settings_file), transport="stdio")
    heartbeat.record_rejection()
    heartbeat.tick()
    [row] = rows(log, "heartbeat")
    assert (row["remote_rejected_count"], row["remote_rejected_at"]) == (None, None)


def test_rejections_from_many_threads_are_all_counted(log: ActivityLog, tmp_path: Path) -> None:
    settings_file = tmp_path / "settings.json"
    save(settings_file, DEFAULT_SETTINGS)
    heartbeat = Heartbeat(log=log, store=SettingsStore(settings_file), transport="http")

    def reject() -> None:
        for _ in range(500):
            heartbeat.record_rejection()

    workers = [threading.Thread(target=reject) for _ in range(8)]
    for worker in workers:
        worker.start()
    for worker in workers:
        worker.join()
    heartbeat.tick()
    [row] = rows(log, "heartbeat")
    assert row["remote_rejected_count"] == 4000


def test_a_failing_clock_doesnt_stop_rejection_counting_from_returning(
    log: ActivityLog, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    settings_file = tmp_path / "settings.json"
    save(settings_file, DEFAULT_SETTINGS)
    heartbeat = Heartbeat(log=log, store=SettingsStore(settings_file), transport="http")

    def broken() -> datetime:
        raise OSError

    log.clock = broken
    heartbeat.record_rejection("expired")
    assert "Couldn't count a refused remote request (OSError)" in caplog.text


def pinned_heartbeat(
    log: ActivityLog, tmp_path: Path, bridge_cert: BridgeCertificate, **kwargs: Any
) -> tuple[Heartbeat, Path, Path, PinChecks]:
    settings_file = tmp_path / "settings.json"
    save(settings_file, replace(DEFAULT_SETTINGS, account=ACCOUNT))
    pin = tmp_path / "pin" / "bridge-cert.pem"
    tls.save_pin(pin, bridge_cert.der)
    checks = kwargs.setdefault("pin_checks", PinChecks())
    kwargs.setdefault("pin_checker", Checker(checks))
    heartbeat, _, _ = make_heartbeat(log, settings_file, pin_path=pin, **kwargs)
    return heartbeat, settings_file, pin, checks


def test_the_certificate_is_checked_without_a_tool_call(
    log: ActivityLog, tmp_path: Path, bridge_cert: BridgeCertificate
) -> None:
    """Decision 0021: an unknown status and a reachable Bridge start one check."""
    heartbeat, _, _, _ = pinned_heartbeat(log, tmp_path, bridge_cert)
    checker = cast(Checker, heartbeat.pin_checker)
    heartbeat.tick()
    finish_check(heartbeat)
    assert checker.calls == [ENDPOINT]
    assert pin_row(log) == (None, None)  # this beat was written before the answer
    heartbeat.tick()
    assert pin_row(log) == (1, timestamp(START))
    heartbeat.tick()
    finish_check(heartbeat)
    assert checker.calls == [ENDPOINT]  # answered: no more connections


def test_a_mismatch_found_at_start_shows_and_is_logged(
    log: ActivityLog,
    tmp_path: Path,
    bridge_cert: BridgeCertificate,
    caplog: pytest.LogCaptureFixture,
) -> None:
    checks = PinChecks()
    heartbeat, _, _, _ = pinned_heartbeat(
        log, tmp_path, bridge_cert, pin_checks=checks, pin_checker=Checker(checks, ok=False)
    )
    with caplog.at_level(logging.INFO, logger="bridge_mail_mcp"):
        heartbeat.tick()
        finish_check(heartbeat)
    heartbeat.tick()
    assert pin_row(log) == (0, timestamp(START))
    warnings = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert "Bridge's certificate changed since you trusted it" in warnings[0].getMessage()
    assert "setup --repin" in warnings[0].getMessage()
    # The fingerprints stay in server.log.
    assert warnings[1].__dict__.get("bridge_mail_mcp_audience") == "file"
    assert "AA:BB" not in warnings[0].getMessage()


@pytest.mark.parametrize(
    ("change", "why"),
    [
        (lambda s: replace(s, kill_switch=True), "paused"),
        (lambda s: replace(s, account=None), "no account"),
    ],
)
def test_no_check_while_paused_or_without_an_account(
    log: ActivityLog,
    tmp_path: Path,
    bridge_cert: BridgeCertificate,
    change: Any,
    why: str,
) -> None:
    heartbeat, settings_file, _, _ = pinned_heartbeat(log, tmp_path, bridge_cert)
    save(settings_file, change(replace(DEFAULT_SETTINGS, account=ACCOUNT)))
    heartbeat.tick()
    finish_check(heartbeat)
    assert cast(Checker, heartbeat.pin_checker).calls == [], why


@pytest.mark.parametrize("content", ["{oops", None])
def test_no_check_with_missing_or_invalid_settings(
    log: ActivityLog, tmp_path: Path, bridge_cert: BridgeCertificate, content: str | None
) -> None:
    heartbeat, settings_file, _, _ = pinned_heartbeat(log, tmp_path, bridge_cert)
    if content is None:
        settings_file.unlink()
    else:
        settings_file.write_text(content, encoding="utf-8")
    heartbeat.tick()
    finish_check(heartbeat)
    assert cast(Checker, heartbeat.pin_checker).calls == []


def test_no_check_without_a_usable_pin_or_a_reachable_bridge(
    log: ActivityLog, tmp_path: Path, bridge_cert: BridgeCertificate
) -> None:
    heartbeat, _, pin, _ = pinned_heartbeat(log, tmp_path, bridge_cert, probe=Probe(False))
    checker = cast(Checker, heartbeat.pin_checker)
    heartbeat.tick()
    finish_check(heartbeat)
    assert checker.calls == []  # Bridge isn't listening

    heartbeat.probe = Probe(True)
    heartbeat._bridge_checked_at = None  # probe again on the next beat
    pin.write_bytes(b"not a certificate")
    heartbeat.tick()
    finish_check(heartbeat)
    assert checker.calls == []  # the pin can't be used, so the status is already a failure
    assert pin_row(log)[0] == 0


def test_no_check_once_a_tool_call_answered(
    log: ActivityLog, tmp_path: Path, bridge_cert: BridgeCertificate
) -> None:
    heartbeat, _, _, checks = pinned_heartbeat(log, tmp_path, bridge_cert)
    checks.last = tls.PinCheck(hashlib.sha256(bridge_cert.der).digest(), ENDPOINT, True, START)
    heartbeat.tick()
    finish_check(heartbeat)
    assert cast(Checker, heartbeat.pin_checker).calls == []


def test_a_failed_check_is_retried_once_a_minute_and_logged_once(
    log: ActivityLog,
    clock: FakeClock,
    tmp_path: Path,
    bridge_cert: BridgeCertificate,
    caplog: pytest.LogCaptureFixture,
) -> None:
    failing = Checker(error=tls.BridgeUnreachableError("Bridge closed the connection"))
    heartbeat, _, _, _ = pinned_heartbeat(log, tmp_path, bridge_cert, pin_checker=failing)
    with caplog.at_level(logging.INFO, logger="bridge_mail_mcp"):
        heartbeat.tick()
        finish_check(heartbeat)
        clock.advance(30)
        heartbeat.tick()
        finish_check(heartbeat)
        assert len(failing.calls) == 1
        clock.advance(31)
        heartbeat.tick()
        finish_check(heartbeat)
        assert len(failing.calls) == 2
    lines = [
        r.getMessage() for r in caplog.records if "check Bridge's certificate" in r.getMessage()
    ]
    assert lines == ["Couldn't check Bridge's certificate yet: Bridge closed the connection"]
    assert pin_row(log) == (None, None)


def test_a_repin_or_new_port_is_checked_at_once(
    log: ActivityLog,
    tmp_path: Path,
    bridge_cert: BridgeCertificate,
    other_cert: BridgeCertificate,
) -> None:
    failing = Checker(error=tls.BridgeUnreachableError("no"))
    heartbeat, settings_file, pin, _ = pinned_heartbeat(
        log, tmp_path, bridge_cert, pin_checker=failing
    )
    heartbeat.tick()
    finish_check(heartbeat)
    tls.save_pin(pin, other_cert.der)
    heartbeat.tick()
    finish_check(heartbeat)
    save(settings_file, replace(DEFAULT_SETTINGS, account=replace(ACCOUNT, imap_port=1144)))
    heartbeat._bridge_checked_at = None
    heartbeat.tick()
    finish_check(heartbeat)
    assert failing.calls == [ENDPOINT, ENDPOINT, ("127.0.0.1", 1144, "starttls")]


def test_one_check_at_a_time(
    log: ActivityLog, clock: FakeClock, tmp_path: Path, bridge_cert: BridgeCertificate
) -> None:
    gate = threading.Event()
    slow = Checker(gate=gate)
    heartbeat, _, _, _ = pinned_heartbeat(log, tmp_path, bridge_cert, pin_checker=slow)
    heartbeat.tick()
    clock.advance(120)
    heartbeat.tick()  # the first check hasn't finished, and the beat isn't held up
    assert len(rows(log, "heartbeat")) == 1
    gate.set()
    finish_check(heartbeat)
    assert slow.calls == [ENDPOINT]


def test_a_broken_check_never_stops_the_server(
    log: ActivityLog,
    tmp_path: Path,
    bridge_cert: BridgeCertificate,
    caplog: pytest.LogCaptureFixture,
) -> None:
    broken = Checker(error=RuntimeError("boom"))
    heartbeat, _, _, _ = pinned_heartbeat(log, tmp_path, bridge_cert, pin_checker=broken)
    with caplog.at_level(logging.ERROR, logger="bridge_mail_mcp"):
        heartbeat.tick()
        finish_check(heartbeat)
        heartbeat.tick()
    assert pin_row(log) == (None, None)
    assert "Couldn't check Bridge's certificate (RuntimeError)" in caplog.text
    assert heartbeat._last_error is None  # the beat itself never failed


def test_no_check_starts_after_stop(
    log: ActivityLog, tmp_path: Path, bridge_cert: BridgeCertificate
) -> None:
    heartbeat, _, _, _ = pinned_heartbeat(log, tmp_path, bridge_cert)
    heartbeat._stop.set()
    heartbeat._check_pin_if_due(heartbeat.store.current())
    assert cast(Checker, heartbeat.pin_checker).calls == []


def test_the_real_check_against_a_fake_bridge_fills_the_row(
    log: ActivityLog,
    tmp_path: Path,
    bridge_cert: BridgeCertificate,
    other_cert: BridgeCertificate,
) -> None:
    """End to end: tls.check_pin, the recorded result, and the heartbeat row."""
    with FakeBridge(bridge_cert, imap=True) as bridge:
        settings_file = tmp_path / "settings.json"
        account = replace(ACCOUNT, imap_port=bridge.port)
        save(settings_file, replace(DEFAULT_SETTINGS, account=account))
        pin = tmp_path / "pin" / "bridge-cert.pem"
        tls.save_pin(pin, bridge_cert.der)
        heartbeat, _, _ = make_heartbeat(
            log, settings_file, pin_path=pin, pin_checker=tls.check_pin
        )
        heartbeat.tick()
        finish_check(heartbeat)
        heartbeat.tick()
        assert pin_row(log)[0] == 1
        tls.save_pin(pin, other_cert.der)
        heartbeat.tick()
        finish_check(heartbeat)
        heartbeat.tick()
        assert pin_row(log)[0] == 0
    assert bridge.after_tls == []  # nothing sent over TLS: no LOGIN, no command


def test_a_match_is_checked_again_when_bridge_comes_back(
    log: ActivityLog, clock: FakeClock, tmp_path: Path, bridge_cert: BridgeCertificate
) -> None:
    """Bridge can restart with a new certificate, so an old match isn't trusted."""
    heartbeat, _, _, _ = pinned_heartbeat(log, tmp_path, bridge_cert)
    checker = cast(Checker, heartbeat.pin_checker)
    heartbeat.tick()
    finish_check(heartbeat)
    heartbeat.tick()
    assert pin_row(log)[0] == 1
    heartbeat.probe = Probe(False)
    clock.advance(10)
    heartbeat.tick()  # Bridge quit
    heartbeat.probe = Probe(True)
    clock.advance(10)
    heartbeat.tick()  # and came back, within the minute: checked again at once
    finish_check(heartbeat)
    clock.advance(10)
    heartbeat.tick()
    finish_check(heartbeat)
    assert checker.calls == [ENDPOINT, ENDPOINT]


def test_a_match_is_checked_again_after_resume(
    log: ActivityLog, tmp_path: Path, bridge_cert: BridgeCertificate
) -> None:
    heartbeat, settings_file, _, _ = pinned_heartbeat(log, tmp_path, bridge_cert)
    checker = cast(Checker, heartbeat.pin_checker)
    heartbeat.tick()
    finish_check(heartbeat)
    save(settings_file, replace(DEFAULT_SETTINGS, account=ACCOUNT, kill_switch=True))
    heartbeat.tick()
    finish_check(heartbeat)
    assert checker.calls == [ENDPOINT]  # paused: left alone
    save(settings_file, replace(DEFAULT_SETTINGS, account=ACCOUNT))
    heartbeat.tick()
    finish_check(heartbeat)
    heartbeat.tick()
    finish_check(heartbeat)
    assert checker.calls == [ENDPOINT, ENDPOINT]
