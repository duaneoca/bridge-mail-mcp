"""The activity log (activity.db) and the heartbeat.

The menu bar app reads this database to show what the assistant did and
whether the server is alive. The server is the only writer.

Rules:
- A call's row is written before the tool runs. If that write fails, the
  guard refuses the call, so nothing happens that isn't logged.
- Only short, bounded, escaped text is stored. Never message bodies,
  attachment contents, passwords, or the text of settings problems. Refusals
  are stored as codes. Subjects only when the user turned them on.
- Rows older than 30 days are removed when the server starts.
"""

import logging
import os
import re
import socket
import sqlite3
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from importlib import resources
from pathlib import Path
from typing import Final, Literal

from bridge_mail_mcp import __version__, policy
from bridge_mail_mcp.context import CallContext, Transport
from bridge_mail_mcp.settings import LoadedSettings, SettingsStore

SCHEMA_VERSION: Final = 1
RETENTION_DAYS: Final = 30
HEARTBEAT_SECONDS: Final = 2.0
BRIDGE_CHECK_SECONDS: Final = 10.0
BRIDGE_CONNECT_TIMEOUT: Final = 1.0
BUSY_TIMEOUT_MS: Final = 5000

MAX_CALLER: Final = 200
MAX_TOOL: Final = 100
MAX_FOLDER: Final = 512
MAX_SUBJECT: Final = 200
MAX_SUMMARY: Final = 200
_REASON_CODE: Final = re.compile(r"[a-z_]{1,40}")

Outcome = Literal["ok", "refused", "error"]
SettingsState = Literal["ok", "paused", "missing", "invalid"]
Clock = Callable[[], datetime]

_log = logging.getLogger("bridge_mail_mcp.activity")


class ActivityError(Exception):
    """The activity log couldn't be written. The guard refuses the call."""


def _utc_now() -> datetime:
    return datetime.now(UTC)


def timestamp(moment: datetime) -> str:
    """UTC time as text that sorts correctly, such as 2026-12-07T14:03:22.125Z."""
    utc = moment.astimezone(UTC)
    return utc.strftime("%Y-%m-%dT%H:%M:%S.") + f"{utc.microsecond // 1000:03d}Z"


def clean(text: str | None, limit: int) -> str | None:
    """Escape anything unprintable and cap the length, for text from outside the server."""
    if text is None:
        return None
    escaped = "".join(
        char if char.isprintable() else char.encode("unicode_escape").decode("ascii")
        for char in text
    )
    if len(escaped) > limit:
        return escaped[:limit] + "..."
    return escaped


def _schema_sql() -> str:
    return resources.files("bridge_mail_mcp").joinpath("activity.sql").read_text("utf-8")


def _apply_schema(connection: sqlite3.Connection) -> None:
    version = connection.execute("PRAGMA user_version").fetchone()[0]
    if version == 0:
        connection.executescript(_schema_sql())
    elif version != SCHEMA_VERSION:
        raise ActivityError(
            f"the activity log was made by a different version of bridge-mail-mcp "
            f"(format {version}, expected {SCHEMA_VERSION})"
        )


def _private_file(path: Path) -> None:
    os.close(os.open(path, os.O_RDWR | os.O_CREAT, 0o600))
    path.chmod(0o600)


@dataclass
class ActivityLog:
    """Writes calls and heartbeats to activity.db. Safe to use from several threads."""

    path: Path
    clock: Clock = _utc_now
    _connection: sqlite3.Connection | None = field(default=None, init=False)
    _lock: threading.Lock = field(default_factory=threading.Lock, init=False)

    # Opening

    def open(self) -> None:
        """Open or create the database, then prune old rows. Raises ActivityError."""
        try:
            self._connection = self._connect()
        except sqlite3.DatabaseError as exc:
            if not self.path.exists() or "not a database" not in str(exc):
                raise ActivityError(f"the activity log can't be opened ({exc})") from exc
            self._set_aside_damaged_database()
            try:
                self._connection = self._connect()
            except sqlite3.DatabaseError as again:
                raise ActivityError(f"the activity log can't be opened ({again})") from again
        self.prune()
        self.prune_heartbeats()

    def _connect(self) -> sqlite3.Connection:
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        _private_file(self.path)
        connection = sqlite3.connect(
            self.path, timeout=BUSY_TIMEOUT_MS / 1000, isolation_level=None, check_same_thread=False
        )
        try:
            connection.execute(f"PRAGMA busy_timeout = {BUSY_TIMEOUT_MS}")
            connection.execute("PRAGMA journal_mode = WAL")
            _apply_schema(connection)
        except BaseException:
            connection.close()
            raise
        # SQLite creates the -wal and -shm files with the database file's mode.
        return connection

    def _set_aside_damaged_database(self) -> None:
        stamp = self.clock().strftime("%Y%m%dT%H%M%S%fZ")
        for suffix in ("", "-wal", "-shm"):
            source = self.path.with_name(self.path.name + suffix)
            if source.exists():
                source.replace(source.with_name(f"{source.name}.damaged-{stamp}"))
        _log.warning("The activity log was damaged. It was set aside and a new one started.")

    def close(self) -> None:
        with self._lock:
            if self._connection is not None:
                self._connection.close()
                self._connection = None

    def _db(self) -> sqlite3.Connection:
        if self._connection is None:
            raise ActivityError("the activity log isn't open")
        return self._connection

    # Calls

    def begin_call(
        self,
        context: CallContext,
        tool: str,
        *,
        allowed: bool,
        is_write: bool,
        reason: str | None = None,
        folder: str | None = None,
        message_count: int | None = None,
    ) -> int:
        """Record a call before it runs and return its id. Raises ActivityError.

        A refused call is recorded complete, with outcome "refused".
        """
        if reason is not None and not _REASON_CODE.fullmatch(reason):
            raise ValueError("reason must be a refusal code, not free text")
        if allowed == (reason is not None):
            raise ValueError("a refused call needs a reason code, and an allowed call has none")
        values = (
            timestamp(self.clock()),
            context.transport,
            clean(context.caller, MAX_CALLER),
            clean(tool, MAX_TOOL),
            int(allowed),
            reason,
            int(is_write),
            clean(folder, MAX_FOLDER),
            message_count,
            None if allowed else "refused",
            None if allowed else 0,
        )
        try:
            with self._lock:
                cursor = self._db().execute(
                    "INSERT INTO calls (started_at, transport, caller, tool, allowed, reason, "
                    "is_write, folder, message_count, outcome, duration_ms) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    values,
                )
        except sqlite3.Error as exc:
            raise ActivityError(f"the activity log can't be written ({exc})") from exc
        assert cursor.lastrowid is not None  # noqa: S101 - sqlite always sets it after INSERT
        return cursor.lastrowid

    def finish_call(
        self,
        call_id: int,
        *,
        outcome: Outcome,
        duration_ms: int,
        summary: str | None = None,
        message_count: int | None = None,
        subject: str | None = None,
        include_subjects: bool,
    ) -> None:
        """Complete a call's row. Never raises: the tool has already run."""
        stored_subject = clean(subject, MAX_SUBJECT) if include_subjects else None
        try:
            with self._lock:
                self._db().execute(
                    "UPDATE calls SET outcome = ?, duration_ms = ?, summary = ?, "
                    "message_count = COALESCE(?, message_count), subject = ? WHERE id = ?",
                    (
                        outcome,
                        max(0, duration_ms),
                        clean(summary, MAX_SUMMARY),
                        message_count,
                        stored_subject,
                        call_id,
                    ),
                )
        except (sqlite3.Error, ActivityError) as exc:
            _log.error("Couldn't complete activity log row %s: %s", call_id, exc)

    def prune(self, days: int = RETENTION_DAYS) -> int:
        """Remove calls older than `days`. Returns how many were removed."""
        cutoff = timestamp(self.clock() - timedelta(days=days))
        with self._lock:
            cursor = self._db().execute("DELETE FROM calls WHERE started_at < ?", (cutoff,))
        return cursor.rowcount

    # Heartbeat rows

    def write_heartbeat(self, beat: "HeartbeatRow") -> None:
        with self._lock:
            self._db().execute(
                "INSERT INTO heartbeat (pid, started_at, last_seen, version, transport, "
                "settings_state, profile, bridge_reachable, bridge_checked_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT (pid) DO UPDATE SET last_seen = excluded.last_seen, "
                "version = excluded.version, transport = excluded.transport, "
                "settings_state = excluded.settings_state, profile = excluded.profile, "
                "bridge_reachable = excluded.bridge_reachable, "
                "bridge_checked_at = excluded.bridge_checked_at",
                (
                    beat.pid,
                    beat.started_at,
                    timestamp(self.clock()),
                    beat.version,
                    beat.transport,
                    beat.settings_state,
                    beat.profile,
                    None if beat.bridge_reachable is None else int(beat.bridge_reachable),
                    beat.bridge_checked_at,
                ),
            )

    def remove_heartbeat(self, pid: int) -> None:
        with self._lock:
            self._db().execute("DELETE FROM heartbeat WHERE pid = ?", (pid,))

    def prune_heartbeats(self) -> int:
        """Remove rows left by server processes that are no longer running."""
        with self._lock:
            pids = [row[0] for row in self._db().execute("SELECT pid FROM heartbeat")]
        gone = [pid for pid in pids if not _process_running(pid)]
        with self._lock:
            self._db().executemany("DELETE FROM heartbeat WHERE pid = ?", [(pid,) for pid in gone])
        return len(gone)


def _process_running(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True  # it exists, owned by someone else
    return True


@dataclass(frozen=True)
class HeartbeatRow:
    pid: int
    started_at: str
    version: str
    transport: Transport
    settings_state: SettingsState
    profile: str | None
    bridge_reachable: bool | None
    bridge_checked_at: str | None


def settings_state(loaded: LoadedSettings) -> SettingsState:
    if loaded.settings.locked is not None:
        return loaded.settings.locked
    return "paused" if loaded.settings.kill_switch else "ok"


def bridge_reachable(host: str, port: int, timeout: float = BRIDGE_CONNECT_TIMEOUT) -> bool:
    """True if something accepts a TCP connection on Bridge's IMAP port. No login."""
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


Probe = Callable[[str, int], bool]
ToolsChanged = Callable[[frozenset[str]], None]


@dataclass
class Heartbeat:
    """Background thread: every 2 seconds, re-read settings and write a heartbeat row.

    When the set of allowed tools changes, `on_tools_changed` is called so the
    server can send `tools/list_changed`. When what the settings file means
    changes (valid, paused, missing, invalid), the reason goes to server.log.
    """

    log: ActivityLog
    store: SettingsStore
    transport: Transport
    on_tools_changed: ToolsChanged | None = None
    probe: Probe = bridge_reachable
    interval: float = HEARTBEAT_SECONDS
    bridge_interval: float = BRIDGE_CHECK_SECONDS
    pid: int = field(default_factory=os.getpid)
    _started_at: str = field(default="", init=False)
    _allowed: frozenset[str] | None = field(default=None, init=False)
    _last_problem: tuple[SettingsState, str | None] | None = field(default=None, init=False)
    _bridge: bool | None = field(default=None, init=False)
    _bridge_checked: datetime | None = field(default=None, init=False)
    _stop: threading.Event = field(default_factory=threading.Event, init=False)
    _thread: threading.Thread | None = field(default=None, init=False)

    def tick(self) -> None:
        """One heartbeat. Never raises, so the thread never dies."""
        try:
            self._tick()
        except Exception:  # noqa: BLE001 - a failed beat must not stop the next one
            _log.exception("Heartbeat failed; trying again in %s seconds", self.interval)

    def _tick(self) -> None:
        now = self.log.clock()
        if not self._started_at:
            self._started_at = timestamp(now)
        loaded = self.store.current()
        state = settings_state(loaded)
        self._report_settings(state, loaded.problem)
        self._report_tools(policy.allowed_tools(loaded.settings))
        self._check_bridge(loaded, now)
        self.log.write_heartbeat(
            HeartbeatRow(
                pid=self.pid,
                started_at=self._started_at,
                version=__version__,
                transport=self.transport,
                settings_state=state,
                profile=None if loaded.settings.locked else loaded.settings.profile,
                bridge_reachable=self._bridge,
                bridge_checked_at=timestamp(self._bridge_checked) if self._bridge_checked else None,
            )
        )

    def _report_settings(self, state: SettingsState, problem: str | None) -> None:
        current = (state, problem)
        if current == self._last_problem:
            return
        self._last_problem = current
        if state in ("missing", "invalid"):
            _log.warning("Every tool refuses because %s", problem)
        elif state == "paused":
            _log.info("Paused by the user: every tool refuses")
        else:
            _log.info("Settings are valid")

    def _report_tools(self, allowed: frozenset[str]) -> None:
        previous, self._allowed = self._allowed, allowed
        if previous is None or previous == allowed or self.on_tools_changed is None:
            return
        try:
            self.on_tools_changed(allowed)
        except Exception:  # noqa: BLE001 - the notification is best effort
            _log.exception("Couldn't tell the client the tool list changed")

    def _check_bridge(self, loaded: LoadedSettings, now: datetime) -> None:
        account = loaded.settings.account
        if account is None or loaded.settings.locked is not None:
            self._bridge, self._bridge_checked = None, None
            return
        due = self._bridge_checked is None or (
            (now - self._bridge_checked).total_seconds() >= self.bridge_interval
        )
        if due:
            self._bridge = self.probe(account.imap_host, account.imap_port)
            self._bridge_checked = now

    def _run(self) -> None:
        while not self._stop.wait(self.interval):
            self.tick()

    def start(self) -> None:
        self.tick()
        self._thread = threading.Thread(target=self._run, name="heartbeat", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        """Stop the thread and remove this server's heartbeat row."""
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=self.interval + BRIDGE_CONNECT_TIMEOUT + 1)
        try:
            self.log.remove_heartbeat(self.pid)
        except (sqlite3.Error, ActivityError) as exc:
            _log.error("Couldn't remove the heartbeat row: %s", exc)
