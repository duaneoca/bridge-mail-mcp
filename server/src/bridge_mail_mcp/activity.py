"""The activity log (activity.db) and the heartbeat.

The menu bar app reads this database to show what the assistant did and
whether the server is alive. The server is the only writer.

Rules:
- A call's row is written before the tool runs. If that write fails, the
  guard refuses the call, so nothing happens that isn't logged.
- Only short, bounded, escaped text is stored. Never message bodies,
  attachment contents, passwords, or the text of settings problems. Refusals
  are stored as codes. Subjects only when the user turned them on.
- Rows older than 30 days are removed when the server starts and once a day
  after that, and only the newest 100,000 calls are kept.
- A damaged database is set aside and a new one started. Only the newest
  three damaged copies are kept.
"""

import ipaddress
import logging
import os
import re
import socket
import sqlite3
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from functools import cache
from importlib import resources
from pathlib import Path
from typing import Final, Literal

from bridge_mail_mcp import __version__, logs, paths, policy
from bridge_mail_mcp.context import CallContext, Transport
from bridge_mail_mcp.settings import LoadedSettings, SettingsStore

SCHEMA_VERSION: Final = 1
RETENTION_DAYS: Final = 30
MAX_CALL_ROWS: Final = 100_000
DAMAGED_COPIES_KEPT: Final = 3
HEARTBEAT_SECONDS: Final = 2.0
BRIDGE_CHECK_SECONDS: Final = 10.0
BRIDGE_CONNECT_TIMEOUT: Final = 1.0
PRUNE_SECONDS: Final = 24 * 60 * 60.0
ERROR_REPEAT_SECONDS: Final = 300.0
BUSY_TIMEOUT_MS: Final = 5000
WAL_ATTEMPTS: Final = 5
WAL_RETRY_SECONDS: Final = 0.2

MAX_CALLER: Final = 200
MAX_TOOL: Final = 100
MAX_FOLDER: Final = 512
MAX_SUBJECT: Final = 200
MAX_SUMMARY: Final = 200
MAX_INTEGER: Final = 2**63 - 1
_REASON_CODE: Final = re.compile(r"[a-z_]{1,40}")
_DAMAGE_CODES: Final = frozenset({sqlite3.SQLITE_CORRUPT, sqlite3.SQLITE_NOTADB})
_DAMAGED_MARK: Final = ".damaged-"

Outcome = Literal["ok", "refused", "error"]
SettingsState = Literal["ok", "paused", "missing", "invalid"]
Clock = Callable[[], datetime]
Monotonic = Callable[[], float]

_log = logging.getLogger("bridge_mail_mcp.activity")
_sleep = time.sleep


class ActivityError(Exception):
    """The activity log couldn't be opened or written. The guard refuses the call."""


class _DamagedError(ActivityError):
    """The database file is damaged and should be set aside."""


def _utc_now() -> datetime:
    return datetime.now(UTC)


def timestamp(moment: datetime) -> str:
    """UTC time as text that sorts correctly, such as 2026-12-07T14:03:22.125Z."""
    utc = moment.astimezone(UTC)
    return utc.strftime("%Y-%m-%dT%H:%M:%S.") + f"{utc.microsecond // 1000:03d}Z"


def _escape(char: str) -> str:
    if char == "\\":
        return "\\\\"
    if char.isprintable():
        return char
    return char.encode("unicode_escape").decode("ascii")


def clean(text: str | None, limit: int) -> str | None:
    """Escape anything unprintable and cap the length, for text from outside the server.

    Backslashes are escaped too, so stored text can't imitate an escape. Text
    is cut between escapes, never inside one, and "..." marks the cut. Work
    stops at the limit however long the input is.
    """
    if text is None:
        return None
    pieces: list[str] = []
    length = 0
    for char in text:
        piece = _escape(char)
        if length + len(piece) > limit:
            return "".join(pieces) + "..."
        pieces.append(piece)
        length += len(piece)
    return "".join(pieces)


def _count(value: int | None) -> int | None:
    """Clamp a count to what SQLite can store, so a huge number can't break a write."""
    if value is None:
        return None
    return min(max(int(value), 0), MAX_INTEGER)


def _schema_sql() -> str:
    return resources.files("bridge_mail_mcp").joinpath("activity.sql").read_text("utf-8")


def _table_shapes(connection: sqlite3.Connection) -> dict[str, list[tuple[object, ...]]]:
    return {
        table: [tuple(row[1:]) for row in connection.execute(f"PRAGMA table_info({table})")]
        for table in ("calls", "heartbeat")
    }


@cache
def _expected_shapes() -> dict[str, list[tuple[object, ...]]]:
    reference = sqlite3.connect(":memory:")
    try:
        reference.executescript(_schema_sql())
        return _table_shapes(reference)
    finally:
        reference.close()


def _is_damage(exc: sqlite3.Error) -> bool:
    code = getattr(exc, "sqlite_errorcode", None)
    return code is not None and code & 0xFF in _DAMAGE_CODES


def _is_busy(exc: sqlite3.Error) -> bool:
    code = getattr(exc, "sqlite_errorcode", None)
    return code is not None and code & 0xFF == sqlite3.SQLITE_BUSY


def _check_integrity(connection: sqlite3.Connection) -> None:
    if connection.execute("PRAGMA quick_check").fetchone() != ("ok",):
        raise _DamagedError("the activity log failed its integrity check")


def _use_wal(connection: sqlite3.Connection) -> None:
    """Switch to WAL, retrying while another process holds the database."""
    attempt = 1
    while True:
        try:
            connection.execute("PRAGMA journal_mode = WAL")
        except sqlite3.OperationalError as exc:
            if not _is_busy(exc) or attempt >= WAL_ATTEMPTS:
                raise
            attempt += 1
            _sleep(WAL_RETRY_SECONDS)
        else:
            return


def _statements(script: str) -> list[str]:
    """Split a SQL script into statements, so they can run inside one transaction.

    executescript() commits first, which would break the transaction.
    """
    statements: list[str] = []
    buffer = ""
    for line in script.splitlines(keepends=True):
        buffer += line
        if sqlite3.complete_statement(buffer):
            statements.append(buffer.strip())
            buffer = ""
    return statements


def _wrong_version(version: int) -> ActivityError:
    return ActivityError(
        f"the activity log was made by a different version of bridge-mail-mcp "
        f"(format {version}, expected {SCHEMA_VERSION})"
    )


def _create_or_check(connection: sqlite3.Connection) -> None:
    version = connection.execute("PRAGMA user_version").fetchone()[0]
    if version == 0:
        for statement in _statements(_schema_sql()):
            connection.execute(statement)
    elif version != SCHEMA_VERSION:
        raise _wrong_version(version)
    if _table_shapes(connection) != _expected_shapes():
        raise _DamagedError("the activity log's tables aren't the expected ones")


def _apply_schema(connection: sqlite3.Connection) -> None:
    """Create the tables, or check them, in one transaction.

    user_version is set last in activity.sql, so a crash part way leaves an
    empty database rather than one that claims to be complete. Another
    process opening the log at the same moment waits for this one.
    """
    connection.execute("BEGIN IMMEDIATE")
    try:
        _create_or_check(connection)
        connection.execute("COMMIT")
    except BaseException:
        if connection.in_transaction:
            connection.execute("ROLLBACK")
        raise


def _companions(path: Path) -> list[Path]:
    return [path.with_name(path.name + suffix) for suffix in ("-wal", "-shm")]


@dataclass
class ActivityLog:
    """Writes calls and heartbeats to activity.db. Safe to use from several threads."""

    path: Path
    clock: Clock = _utc_now
    _connection: sqlite3.Connection | None = field(default=None, init=False)
    _lock: threading.Lock = field(default_factory=threading.Lock, init=False)

    # Opening

    def open(self) -> None:
        """Open or create the database, then prune. Raises only ActivityError."""
        try:
            self._open()
        except ActivityError:
            self.close()
            raise
        except (sqlite3.Error, OSError, OverflowError, ValueError) as exc:
            self.close()
            raise ActivityError(f"the activity log can't be opened ({exc})") from exc

    def _open(self) -> None:
        try:
            connection = self._connect()
        except (sqlite3.DatabaseError, _DamagedError) as exc:
            if isinstance(exc, sqlite3.DatabaseError) and not _is_damage(exc):
                raise
            self._set_aside_damaged_database()
            connection = self._connect()
        with self._lock:
            self._connection = connection
        self.prune()
        self.prune_heartbeats()
        self._remove_old_damaged_copies()

    def _connect(self) -> sqlite3.Connection:
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        paths.make_private_file(self.path)
        for companion in _companions(self.path):
            paths.tighten_if_present(companion)
        connection = sqlite3.connect(
            self.path, timeout=BUSY_TIMEOUT_MS / 1000, isolation_level=None, check_same_thread=False
        )
        try:
            connection.execute(f"PRAGMA busy_timeout = {BUSY_TIMEOUT_MS}")
            _check_integrity(connection)
            _use_wal(connection)
            _apply_schema(connection)
        except BaseException:
            connection.close()
            raise
        # SQLite creates new -wal and -shm files with the database file's mode.
        return connection

    def _set_aside_damaged_database(self) -> None:
        stamp = self.clock().strftime("%Y%m%dT%H%M%S%fZ")
        for source in (self.path, *_companions(self.path)):
            if source.exists() or source.is_symlink():
                source.replace(source.with_name(f"{source.name}{_DAMAGED_MARK}{stamp}"))
        _log.warning("The activity log was damaged. It was set aside and a new one started.")

    def _remove_old_damaged_copies(self) -> None:
        copies = [
            item
            for item in self.path.parent.glob(f"{self.path.name}*{_DAMAGED_MARK}*")
            if item.is_symlink() or item.is_file()
        ]
        stamps = sorted({item.name.rpartition(_DAMAGED_MARK)[2] for item in copies}, reverse=True)
        keep = set(stamps[:DAMAGED_COPIES_KEPT])
        for item in copies:
            if item.name.rpartition(_DAMAGED_MARK)[2] not in keep:
                item.unlink(missing_ok=True)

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
            _count(message_count),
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
        except (sqlite3.Error, OverflowError, ValueError) as exc:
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
                        _count(duration_ms),
                        clean(summary, MAX_SUMMARY),
                        _count(message_count),
                        stored_subject,
                        call_id,
                    ),
                )
        except (sqlite3.Error, ActivityError, OverflowError, ValueError) as exc:
            _log.error("Couldn't complete activity log row %s: %s", call_id, exc)

    def prune(self, days: int = RETENTION_DAYS, max_rows: int = MAX_CALL_ROWS) -> int:
        """Remove calls older than `days`, then all but the newest `max_rows`.

        Returns how many were removed.
        """
        cutoff = timestamp(self.clock() - timedelta(days=days))
        with self._lock:
            database = self._db()
            old = database.execute("DELETE FROM calls WHERE started_at < ?", (cutoff,)).rowcount
            extra = database.execute(
                "DELETE FROM calls WHERE id <= "
                "(SELECT id FROM calls ORDER BY id DESC LIMIT 1 OFFSET ?)",
                (max_rows,),
            ).rowcount
        return old + extra

    # Heartbeat rows

    def write_heartbeat(self, beat: "HeartbeatRow") -> None:
        with self._lock:
            self._db().execute(
                "INSERT INTO heartbeat (pid, started_at, last_seen, version, transport, "
                "settings_state, profile, bridge_reachable, bridge_checked_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT (pid) DO UPDATE SET started_at = excluded.started_at, "
                "last_seen = excluded.last_seen, "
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
    except (ProcessLookupError, OverflowError):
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


def _is_loopback(host: str) -> bool:
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def bridge_reachable(host: str, port: int, timeout: float = BRIDGE_CONNECT_TIMEOUT) -> bool:
    """True if something accepts a TCP connection on Bridge's IMAP port. No login.

    Only loopback addresses are tried, so the probe never reaches another machine.
    """
    if not _is_loopback(host):
        return False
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

    When the set of allowed tools changes, `on_tools_changed` is called, on the
    heartbeat thread, so the server can send `tools/list_changed`. When what
    the settings file means changes (valid, paused, missing, invalid), that
    goes to server.log. Old calls are pruned once a day.
    """

    log: ActivityLog
    store: SettingsStore
    transport: Transport
    on_tools_changed: ToolsChanged | None = None
    probe: Probe = bridge_reachable
    interval: float = HEARTBEAT_SECONDS
    bridge_interval: float = BRIDGE_CHECK_SECONDS
    prune_interval: float = PRUNE_SECONDS
    monotonic: Monotonic = time.monotonic
    pid: int = field(default_factory=os.getpid)
    _started_at: str = field(default="", init=False)
    _allowed: frozenset[str] | None = field(default=None, init=False)
    _last_problem: tuple[SettingsState, str | None] | None = field(default=None, init=False)
    _bridge: bool | None = field(default=None, init=False)
    _bridge_checked: datetime | None = field(default=None, init=False)
    _bridge_checked_at: float | None = field(default=None, init=False)
    _next_prune: float | None = field(default=None, init=False)
    _last_error: tuple[str, str] | None = field(default=None, init=False)
    _last_error_logged: float = field(default=0.0, init=False)
    _stop: threading.Event = field(default_factory=threading.Event, init=False)
    _thread: threading.Thread | None = field(default=None, init=False)

    def tick(self) -> None:
        """One heartbeat. Never raises, so the thread never dies."""
        try:
            self._tick()
        except Exception as exc:  # noqa: BLE001 - a failed beat must not stop the next one
            self._report_error(exc)
        else:
            if self._last_error is not None:
                self._last_error = None
                _log.info("Heartbeat recovered")

    def _report_error(self, exc: Exception) -> None:
        """Log a new failure with its traceback; repeats only every few minutes, briefly."""
        key = (type(exc).__name__, str(exc))
        now = self.monotonic()
        if key != self._last_error:
            self._last_error, self._last_error_logged = key, now
            _log.error(
                "Heartbeat failed; trying again every %s seconds", self.interval, exc_info=exc
            )
        elif now - self._last_error_logged >= ERROR_REPEAT_SECONDS:
            self._last_error_logged = now
            _log.error("Heartbeat still failing (%s)", key[0])

    def _tick(self) -> None:
        now = self.log.clock()
        if not self._started_at:
            self._started_at = timestamp(now)
        loaded = self.store.current()
        state = settings_state(loaded)
        self._report_settings(state, loaded.problem)
        self._report_tools(policy.allowed_tools(loaded.settings))
        self._check_bridge(loaded, now)
        self._prune_if_due()
        if self._stop.is_set():
            return  # stop() removes the row; don't put it back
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
            # The detail can quote the settings file, so it stays in server.log.
            # The MCP client's log gets a fixed line.
            _log.warning("Every tool refuses because %s", problem, extra=logs.FILE_ONLY)
            _log.warning(
                "Every tool refuses: the settings file is %s. Run: bridge-mail-mcp settings show",
                state,
                extra=logs.STDERR_ONLY,
            )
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
            self._bridge, self._bridge_checked, self._bridge_checked_at = None, None, None
            return
        elapsed = self.monotonic()
        if (
            self._bridge_checked_at is None
            or elapsed - self._bridge_checked_at >= self.bridge_interval
        ):
            self._bridge = self.probe(account.imap_host, account.imap_port)
            self._bridge_checked, self._bridge_checked_at = now, elapsed

    def _prune_if_due(self) -> None:
        elapsed = self.monotonic()
        if self._next_prune is None:
            self._next_prune = elapsed + self.prune_interval  # open() just pruned
        elif elapsed >= self._next_prune:
            self._next_prune = elapsed + self.prune_interval
            self.log.prune()

    def _run(self) -> None:
        while not self._stop.wait(self.interval):
            self.tick()

    def start(self) -> None:
        """Beat once, then every `interval` seconds on a background thread."""
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self.tick()
        self._thread = threading.Thread(target=self._run, name="heartbeat", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        """Stop the thread and remove this server's heartbeat row."""
        self._stop.set()
        thread = self._thread
        if thread is not None:
            thread.join(timeout=self.interval + BRIDGE_CONNECT_TIMEOUT + 1)
            if thread.is_alive():
                _log.warning("The heartbeat didn't stop in time; its row will be cleaned up later")
                return
            self._thread = None
        try:
            self.log.remove_heartbeat(self.pid)
        except (sqlite3.Error, ActivityError) as exc:
            _log.error("Couldn't remove the heartbeat row: %s", exc)
