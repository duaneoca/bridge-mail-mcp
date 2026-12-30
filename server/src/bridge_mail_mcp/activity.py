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

import hashlib
import ipaddress
import logging
import os
import re
import socket
import sqlite3
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from functools import cache
from importlib import resources
from pathlib import Path
from typing import Final, Literal

from bridge_mail_mcp import __version__, logs, paths, policy, tls
from bridge_mail_mcp.context import LOCAL_STDIO, CallContext, Transport
from bridge_mail_mcp.settings import LoadedSettings, SettingsStore

SCHEMA_VERSION: Final = 3
RETENTION_DAYS: Final = 30
MAX_CALL_ROWS: Final = 100_000
# What goes first when there are more than MAX_CALL_ROWS calls, least useful
# first; within each, oldest first. Calls that read or change mail go last.
# A caller can make the early kinds far faster and more cheaply than reads,
# so without this a flood of them would push out the record of what it read.
PRUNE_ORDER: Final = (
    # Refused for coming too fast or too many at once: the flood itself.
    "allowed = 0 AND reason IN ('calls_too_fast', 'too_many_calls')",
    # Allowed, but touching no mail.
    "allowed = 1 AND tool IN ('get_permissions', 'list_folders')",
    # Other refusals, such as a move to Trash.
    "allowed = 0",
)
DAMAGED_COPIES_KEPT: Final = 3
HEARTBEAT_SECONDS: Final = 2.0
BRIDGE_CHECK_SECONDS: Final = 10.0
BRIDGE_CONNECT_TIMEOUT: Final = 1.0
PIN_RETRY_SECONDS: Final = 60.0
PRUNE_SECONDS: Final = 24 * 60 * 60.0
ERROR_REPEAT_SECONDS: Final = 300.0
BUSY_TIMEOUT_MS: Final = 5000
WAL_ATTEMPTS: Final = 5
WAL_RETRY_SECONDS: Final = 0.2
OPEN_LOCK_SECONDS: Final = 10.0
PRUNE_RETRY_SECONDS: Final = 300.0
MAX_PENDING_CALLS: Final = 10_000

MAX_CALLER: Final = 200
MAX_TOOL: Final = 100
MAX_FOLDER: Final = 512
MAX_SUBJECT: Final = 200
MAX_SUMMARY: Final = 200
MAX_INTEGER: Final = 2**63 - 1
_REASON_CODE: Final = re.compile(r"[a-z][a-z_]{0,39}")


def _is_reason_code(reason: object) -> bool:
    """A refusal code such as trash_or_spam: never free text."""
    return isinstance(reason, str) and _REASON_CODE.fullmatch(reason) is not None


_DAMAGE_CODES: Final = frozenset({sqlite3.SQLITE_CORRUPT, sqlite3.SQLITE_NOTADB})
_DAMAGED_MARK: Final = ".damaged-"
_DAMAGED_STAMP: Final = re.compile(r"\d{8}T\d{12}Z")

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
    is cut between escapes, never inside one, and "..." marks the cut. The
    result, marker included, is at most `limit` characters. Work stops at the
    limit however long the input is.
    """
    if text is None:
        return None
    pieces: list[str] = []
    length = 0
    fits_with_marker = 0
    for char in text:
        piece = _escape(char)
        if length + len(piece) > limit:
            return "".join(pieces[:fits_with_marker]) + "..."
        pieces.append(piece)
        length += len(piece)
        if length <= limit - len("..."):
            fits_with_marker = len(pieces)
    return "".join(pieces)


def _count(value: int | None) -> int | None:
    """Clamp a count to what SQLite can store, so a huge number can't break a write."""
    if value is None:
        return None
    return min(max(int(value), 0), MAX_INTEGER)


def _schema_sql() -> str:
    return resources.files("bridge_mail_mcp").joinpath("activity.sql").read_text("utf-8")


def _table_shapes(connection: sqlite3.Connection) -> dict[str, list[tuple[object, ...]]]:
    """Both tables' columns, hidden and generated ones included, and every
    object in the file, so an extra trigger, view, index, or table counts as
    damage and is never upgraded or written to."""
    shapes: dict[str, list[tuple[object, ...]]] = {
        table: [tuple(row[1:]) for row in connection.execute(f"PRAGMA table_xinfo({table})")]
        for table in ("calls", "heartbeat")
    }
    shapes["objects"] = sorted(
        tuple(row) for row in connection.execute("SELECT type, name, tbl_name FROM sqlite_master")
    )
    return shapes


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
        raise _DamagedError("it failed its integrity check")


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
        f"it was made by a different version of bridge-mail-mcp "
        f"(format {version}, expected {SCHEMA_VERSION})"
    )


# The heartbeat columns each format added, in order: format 2 (decision
# 0013), then format 3 (decision 0020). Each definition is the one in
# activity.sql, so an upgraded file has exactly the shape of a new one.
_ADDED_COLUMNS: Final[dict[int, tuple[tuple[str, str], ...]]] = {
    2: (
        ("pin_ok", "INTEGER CHECK (pin_ok IS NULL OR pin_ok IN (0, 1))"),
        ("pin_checked_at", "TEXT"),
    ),
    3: (
        (
            "remote_rejected_count",
            "INTEGER CHECK (remote_rejected_count IS NULL OR remote_rejected_count >= 0)",
        ),
        ("remote_rejected_at", "TEXT"),
    ),
}


def _shapes_of_format(version: int) -> dict[str, list[tuple[object, ...]]]:
    """The tables a file of an older format has: today's, without later columns."""
    shapes = dict(_expected_shapes())
    later = {
        name
        for added_in, columns in _ADDED_COLUMNS.items()
        if added_in > version
        for name, _ in columns
    }
    shapes["heartbeat"] = [column for column in shapes["heartbeat"] if column[0] not in later]
    return shapes


def _upgrade(connection: sqlite3.Connection, version: int) -> None:
    """Add every column newer than `version`. Runs inside _apply_schema's
    transaction, so a crash part way leaves the file as it was."""
    if _table_shapes(connection) != _shapes_of_format(version):
        raise _DamagedError("its tables aren't the expected ones")
    for added_in in sorted(_ADDED_COLUMNS):
        if added_in > version:
            for name, definition in _ADDED_COLUMNS[added_in]:
                connection.execute(f"ALTER TABLE heartbeat ADD COLUMN {name} {definition}")
    connection.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")


def _create_or_check(connection: sqlite3.Connection) -> None:
    version = connection.execute("PRAGMA user_version").fetchone()[0]
    if version == 0:
        for statement in _statements(_schema_sql()):
            connection.execute(statement)
    elif 1 <= version < SCHEMA_VERSION:
        _upgrade(connection, version)
    elif version != SCHEMA_VERSION:
        raise _wrong_version(version)
    if _table_shapes(connection) != _expected_shapes():
        raise _DamagedError("its tables aren't the expected ones")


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


def _identity(path: Path) -> tuple[int, int]:
    info = os.lstat(path)
    return (info.st_dev, info.st_ino)


def _current_identity(path: Path) -> tuple[int, int] | None:
    try:
        return _identity(path)
    except FileNotFoundError:
        return None


def _check_same_file(path: Path, before: tuple[int, int]) -> None:
    if _current_identity(path) != before:
        raise paths.UnsafeFileError(f"{path} changed while it was being opened")


def _companions(path: Path) -> list[Path]:
    return [path.with_name(path.name + suffix) for suffix in ("-wal", "-shm")]


@dataclass
class ActivityLog:
    """Writes calls and heartbeats to activity.db. Safe to use from several threads."""

    path: Path
    clock: Clock = _utc_now
    _connection: sqlite3.Connection | None = field(default=None, init=False)
    _identity: tuple[int, int] | None = field(default=None, init=False)
    _lock: threading.Lock = field(default_factory=threading.Lock, init=False)
    _reopen_lock: threading.Lock = field(default_factory=threading.Lock, init=False)
    # True from open() until close(): a failed or replaced log is reopened on the next write.
    _wanted: bool = field(default=False, init=False)
    # Counts successful opens, so a row begun in a log that was since replaced
    # is never completed in the new one, where its id means another call.
    _generation: int = field(default=0, init=False)
    _pending: dict[int, int] = field(default_factory=dict, init=False)

    # Opening

    def open(self) -> None:
        """Open or create the database, then prune. Raises only ActivityError.

        Every failure reads "the activity log can't be opened (...)", with the cause.
        After a failure, the next write tries to open it again.
        """
        self._wanted = True
        try:
            self._open()
        except (ActivityError, sqlite3.Error, OSError, OverflowError, ValueError) as exc:
            self._disconnect()
            raise ActivityError(f"the activity log can't be opened ({exc})") from exc

    def _open(self) -> None:
        """Open under a lock file, so only one server at a time checks, sets aside, or creates.

        Without it, a server that found damage could set aside the healthy log
        another server had just created.
        """
        paths.ensure_private_dir(self.path.parent)
        lock_fd = paths.open_lock_file(self.path.with_name(f".{self.path.name}.lock"))
        try:
            if not paths.lock_exclusive(lock_fd, OPEN_LOCK_SECONDS):
                raise ActivityError("another server kept it busy; it will be tried again")
            try:
                connection = self._connect()
            except (sqlite3.DatabaseError, _DamagedError) as exc:
                if isinstance(exc, sqlite3.DatabaseError) and not _is_damage(exc):
                    raise
                self._set_aside_damaged_database()
                connection = self._connect()
            with self._lock:
                self._connection = connection
                self._identity = _identity(self.path)
                self._generation += 1
            self.prune()
            self.prune_heartbeats()
            self._remove_old_damaged_copies()
        finally:
            os.close(lock_fd)  # closing releases the lock

    def _connect(self) -> sqlite3.Connection:
        paths.make_private_file(self.path)
        for companion in _companions(self.path):
            paths.tighten_if_present(companion)
        before = _identity(self.path)
        connection = sqlite3.connect(
            self.path, timeout=BUSY_TIMEOUT_MS / 1000, isolation_level=None, check_same_thread=False
        )
        try:
            # SQLite follows symlinks, and Python can't ask it not to. Check that
            # the file it opened is still the plain file checked above.
            _check_same_file(self.path, before)
            connection.execute(f"PRAGMA busy_timeout = {BUSY_TIMEOUT_MS}")
            _check_integrity(connection)
            _use_wal(connection)
            _apply_schema(connection)
        except BaseException:
            connection.close()
            raise
        # SQLite creates new -wal and -shm files with the database file's mode.
        return connection

    def _needs_reopen(self) -> bool:
        return self._wanted and (
            self._connection is None or _current_identity(self.path) != self._identity
        )

    def _follow_replacement(self) -> None:
        """Reopen if an earlier open failed, or another server replaced the database.

        Otherwise this server would refuse every call until restarted, or keep
        writing into a set-aside copy the menu bar app no longer reads.
        Raises ActivityError or OSError.
        """
        if not self._needs_reopen():
            return
        with self._reopen_lock:
            if not self._needs_reopen():
                return  # another thread just did it
            if self._connection is not None:
                _log.warning("The activity log was replaced by another server; opening the new one")
            self._disconnect()
            self.open()

    def _set_aside_damaged_database(self) -> None:
        stamp = self.clock().strftime("%Y%m%dT%H%M%S%fZ")
        for source in (self.path, *_companions(self.path)):
            if source.exists() or source.is_symlink():
                source.replace(source.with_name(f"{source.name}{_DAMAGED_MARK}{stamp}"))
        _log.warning("The activity log was damaged. It was set aside and a new one started.")

    def _remove_old_damaged_copies(self) -> None:
        """Keep the newest few damaged copies. Files whose names this server didn't make stay."""
        copies = [
            item
            for item in self.path.parent.glob(f"{self.path.name}*{_DAMAGED_MARK}*")
            if (item.is_symlink() or item.is_file())
            and _DAMAGED_STAMP.fullmatch(item.name.rpartition(_DAMAGED_MARK)[2])
        ]
        stamps = sorted({item.name.rpartition(_DAMAGED_MARK)[2] for item in copies}, reverse=True)
        keep = set(stamps[:DAMAGED_COPIES_KEPT])
        for item in copies:
            if item.name.rpartition(_DAMAGED_MARK)[2] not in keep:
                item.unlink(missing_ok=True)

    def close(self) -> None:
        self._wanted = False
        self._disconnect()

    def _disconnect(self) -> None:
        with self._lock:
            if self._connection is not None:
                self._connection.close()
                self._connection = None
                self._identity = None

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
        if reason is not None and not _is_reason_code(reason):
            raise ValueError("reason must be a refusal code, not free text")
        if allowed == (reason is not None):
            raise ValueError("a refused call needs a reason code, and an allowed call has none")
        try:
            self._follow_replacement()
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
            with self._lock:
                cursor = self._db().execute(
                    "INSERT INTO calls (started_at, transport, caller, tool, allowed, reason, "
                    "is_write, folder, message_count, outcome, duration_ms) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    values,
                )
                call_id = cursor.lastrowid
                assert call_id is not None  # noqa: S101 - sqlite always sets it after INSERT
                if allowed:
                    self._remember(call_id)
        except (sqlite3.Error, OSError, OverflowError, ValueError, TypeError) as exc:
            raise ActivityError(f"the activity log can't be written ({exc})") from exc
        return call_id

    def _remember(self, call_id: int) -> None:
        """Note which open of the log this call's row is in. Call with _lock held."""
        self._pending[call_id] = self._generation
        if len(self._pending) > MAX_PENDING_CALLS:  # calls that never finished
            del self._pending[next(iter(self._pending))]

    def finish_call(
        self,
        call_id: int,
        *,
        outcome: Outcome,
        duration_ms: int,
        summary: str | None = None,
        message_count: int | None = None,
        folder: str | None = None,
        subject: str | None = None,
        include_subjects: bool,
        reason: str | None = None,
    ) -> None:
        """Complete a call's row. Never raises: the tool has already run.

        `folder` and `message_count` replace the values given to begin_call
        only when they are given. A call the tool itself refused, such as a
        move into Trash, ends with outcome "refused", its reason code, and
        allowed set to 0. A refusal without a valid code is stored as "error".
        """
        try:
            if outcome == "refused" and not _is_reason_code(reason):
                _log.warning("Activity log row %s: a refusal had no valid reason code", call_id)
                outcome = "error"
            if outcome != "refused":
                reason = None
            stored_subject = clean(subject, MAX_SUBJECT) if include_subjects else None
            with self._lock:
                if self._pending.pop(call_id, None) != self._generation:
                    _log.warning(
                        "Activity log row %s was begun before the log was reopened, "
                        "so it can't be completed",
                        call_id,
                    )
                    return
                self._db().execute(
                    "UPDATE calls SET outcome = ?, duration_ms = ?, summary = ?, "
                    "message_count = COALESCE(?, message_count), "
                    "folder = COALESCE(?, folder), subject = ?, "
                    "allowed = CASE WHEN ? IS NULL THEN allowed ELSE 0 END, "
                    "reason = COALESCE(?, reason) WHERE id = ?",
                    (
                        outcome,
                        _count(duration_ms),
                        clean(summary, MAX_SUMMARY),
                        _count(message_count),
                        clean(folder, MAX_FOLDER),
                        stored_subject,
                        reason,
                        reason,
                        call_id,
                    ),
                )
        except Exception as exc:  # noqa: BLE001 - must never raise, see above
            _log.error("Couldn't complete activity log row %s (%s)", call_id, type(exc).__name__)
            _log.error("Details: %s", exc, extra=logs.FILE_ONLY)

    def prune(self, days: int = RETENTION_DAYS, max_rows: int = MAX_CALL_ROWS) -> int:
        """Remove calls older than `days`, then keep at most `max_rows`.

        Over `max_rows`, calls go in PRUNE_ORDER, then the oldest of the rest.
        Returns how many were removed.
        """
        cutoff = timestamp(self.clock() - timedelta(days=days))
        with self._lock:
            database = self._db()
            old = database.execute("DELETE FROM calls WHERE started_at < ?", (cutoff,)).rowcount
            (count,) = database.execute("SELECT COUNT(*) FROM calls").fetchone()
            first = 0
            for kind in PRUNE_ORDER:
                if count - first <= max_rows:
                    break
                first += database.execute(
                    f"DELETE FROM calls WHERE id IN "  # noqa: S608 - fixed text from PRUNE_ORDER
                    f"(SELECT id FROM calls WHERE {kind} ORDER BY id LIMIT ?)",
                    (count - first - max_rows,),
                ).rowcount
            extra = database.execute(
                "DELETE FROM calls WHERE id <= "
                "(SELECT id FROM calls ORDER BY id DESC LIMIT 1 OFFSET ?)",
                (max_rows,),
            ).rowcount
        return old + first + extra

    # Heartbeat rows

    def write_heartbeat(self, beat: "HeartbeatRow") -> None:
        self._follow_replacement()
        with self._lock:
            self._db().execute(
                "INSERT INTO heartbeat (pid, started_at, last_seen, version, transport, "
                "settings_state, profile, bridge_reachable, bridge_checked_at, pin_ok, "
                "pin_checked_at, remote_rejected_count, remote_rejected_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT (pid) DO UPDATE SET started_at = excluded.started_at, "
                "last_seen = excluded.last_seen, "
                "version = excluded.version, transport = excluded.transport, "
                "settings_state = excluded.settings_state, profile = excluded.profile, "
                "bridge_reachable = excluded.bridge_reachable, "
                "bridge_checked_at = excluded.bridge_checked_at, "
                "pin_ok = excluded.pin_ok, pin_checked_at = excluded.pin_checked_at, "
                "remote_rejected_count = excluded.remote_rejected_count, "
                "remote_rejected_at = excluded.remote_rejected_at",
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
                    None if beat.pin_ok is None else int(beat.pin_ok),
                    beat.pin_checked_at,
                    beat.remote_rejected_count,
                    beat.remote_rejected_at,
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
    pin_ok: bool | None = None
    pin_checked_at: str | None = None
    # HTTP servers only; None for stdio.
    remote_rejected_count: int | None = None
    remote_rejected_at: str | None = None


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
PinChecks = Callable[[], tls.PinCheck | None]
PinChecker = Callable[[str, int, tls.Security, bytes], None]

# What a new Heartbeat checks the certificate with, looked up when it's made
# so the test suite can make sure no unit test ever contacts a real Bridge.
DEFAULT_PIN_CHECKER: PinChecker = tls.check_pin
ToolsChanged = Callable[[frozenset[str]], None]


@dataclass
class Heartbeat:
    """Background thread: every 2 seconds, re-read settings and write a heartbeat row.

    When the set of allowed tools changes, `on_tools_changed` is called, on the
    heartbeat thread, so the server can send `tools/list_changed`. When what
    the settings file means changes (valid, paused, missing, invalid), that
    goes to server.log. Old calls are pruned once a day.

    The certificate status comes from the last real connection's pin check
    (`tls.last_pin_check`), counted only if it was against the pin saved now
    and the Bridge address in the settings now, so a repin or a new port shows
    as not checked yet. A pin file that is missing or
    unusable shows as a failure straight away. Reading the pin is a local file
    read.

    While that status is unknown (or Bridge has just become reachable, or the
    server has just been resumed), the settings are usable and not paused, and
    the last probe found Bridge reachable, the heartbeat checks the
    certificate itself with `pin_checker` (`tls.check_pin`: TLS, compare,
    close; no login, and the password is never read). It runs on its own
    thread, one at a time, at most once every `pin_retry_interval` seconds
    for the same pin and address, apart from once each time Bridge comes back
    or the server is resumed (decision 0021). Its result reaches the row
    through `pin_checks` like a tool call's. Tools still check the pin
    themselves on every connection; this check only tells the app sooner.
    """

    log: ActivityLog
    store: SettingsStore
    transport: Transport
    on_tools_changed: ToolsChanged | None = None
    probe: Probe = bridge_reachable
    pin_path: Path | None = None
    pin_checks: PinChecks = tls.last_pin_check
    pin_checker: PinChecker = field(default_factory=lambda: DEFAULT_PIN_CHECKER)
    pin_retry_interval: float = PIN_RETRY_SECONDS
    interval: float = HEARTBEAT_SECONDS
    bridge_interval: float = BRIDGE_CHECK_SECONDS
    prune_interval: float = PRUNE_SECONDS
    monotonic: Monotonic = time.monotonic
    pid: int = field(default_factory=os.getpid)
    # Whether the menu bar app runs, as the guard asks it (decision 0032), so
    # opening or closing the app tells the client its tools changed.
    app_running: Callable[[], bool] = field(
        default=lambda: paths.app_is_running()  # noqa: PLW0108 - looked up at each tick
    )
    _started_at: str = field(default="", init=False)
    _allowed: frozenset[str] | None = field(default=None, init=False)
    _last_problem: tuple[SettingsState, str | None] | None = field(default=None, init=False)
    _bridge: bool | None = field(default=None, init=False)
    _bridge_checked: datetime | None = field(default=None, init=False)
    _bridge_checked_at: float | None = field(default=None, init=False)
    _next_prune: float | None = field(default=None, init=False)
    _last_error: str | None = field(default=None, init=False)
    _last_error_logged: float = field(default=0.0, init=False)
    _stop: threading.Event = field(default_factory=threading.Event, init=False)
    _thread: threading.Thread | None = field(default=None, init=False)
    _rejected_count: int = field(default=0, init=False)
    _rejected_at: str | None = field(default=None, init=False)
    _rejected_lock: threading.Lock = field(default_factory=threading.Lock, init=False)
    _pin_attempt: tuple[bytes, tuple[str, int, str]] | None = field(default=None, init=False)
    _pin_attempt_at: float = field(default=0.0, init=False)
    _pin_thread: threading.Thread | None = field(default=None, init=False)
    _pin_last_problem: str | None = field(default=None, init=False)
    _recheck_pin: bool = field(default=False, init=False)
    _last_state: SettingsState | None = field(default=None, init=False)

    def record_rejection(self, _reason: object = None) -> None:
        """Count one remote request refused for authentication.

        Called by the token verifier on the server's event loop, so it only
        counts; the next beat writes it. The reason isn't kept: it went to
        server.log, and nothing about the token is ever stored here. Never
        raises, because the verifier must answer 401, not 500.
        """
        try:
            with self._rejected_lock:
                # The clock is read under the lock, so the time never steps back.
                self._rejected_at = timestamp(self.log.clock())
                self._rejected_count += 1
        except Exception as exc:  # noqa: BLE001 - a lost count must not fail the request
            _log.error("Couldn't count a refused remote request (%s)", type(exc).__name__)

    def _rejections(self) -> tuple[int | None, str | None]:
        if self.transport != "http":
            return None, None
        with self._rejected_lock:
            return self._rejected_count, self._rejected_at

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
        kind = type(exc).__name__
        now = self.monotonic()
        if kind != self._last_error:
            self._last_error, self._last_error_logged = kind, now
            # The message and traceback can quote local paths or files: server.log only.
            _log.error(
                "Heartbeat failed; trying again every %s seconds",
                self.interval,
                exc_info=exc,
                extra=logs.FILE_ONLY,
            )
            _log.error(
                "Heartbeat failed (%s). Details are in server.log", kind, extra=logs.STDERR_ONLY
            )
        elif now - self._last_error_logged >= ERROR_REPEAT_SECONDS:
            self._last_error_logged = now
            _log.error("Heartbeat still failing (%s)", kind)

    def _widest_caller(self, loaded: LoadedSettings) -> CallContext:
        """The caller whose tools the heartbeat reports: any local caller, or an
        allowed remote one whose token grants every scope, so only settings limit it."""
        if self.transport == "stdio":
            return LOCAL_STDIO
        remote = loaded.settings.remote
        subjects = remote.allowed_subjects if remote is not None else ()
        # With no subject on the list no remote caller gets anything; any
        # name that isn't on it shows that.
        caller = subjects[0] if subjects else "nobody"
        return CallContext(transport="http", caller=caller, scopes=frozenset(policy.SCOPES))

    def _tick(self) -> None:
        now = self.log.clock()
        if not self._started_at:
            self._started_at = timestamp(now)
        loaded = self.store.current()
        state = settings_state(loaded)
        self._report_settings(state, loaded.problem)
        shown = loaded.settings
        if shown.locked is None and not self.app_running():
            shown = replace(shown, app_closed=True)
        self._report_tools(policy.allowed_tools(shown, self._widest_caller(loaded)))
        self._check_bridge(loaded, now)
        pin_ok, pin_checked_at = self._pin_status(loaded, now)
        if state == "ok" and self._last_state not in (None, "ok"):
            self._recheck_pin = True  # resumed: whatever answers now may be new
        self._last_state = state
        if state == "ok" and (pin_ok is None or self._recheck_pin):
            self._check_pin_if_due(loaded, again=self._recheck_pin)
        self._prune_if_due()
        if self._stop.is_set():
            return  # stop() removes the row; don't put it back
        rejected_count, rejected_at = self._rejections()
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
                pin_ok=pin_ok,
                pin_checked_at=pin_checked_at,
                remote_rejected_count=rejected_count,
                remote_rejected_at=rejected_at,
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
                "Every tool refuses: the settings file is %s. Run: bridge-mail-mcp %s",
                state,
                "setup" if state == "missing" else "settings show",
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
        except Exception as exc:  # noqa: BLE001 - the notification is best effort
            _log.error("Couldn't tell the client the tool list changed (%s)", type(exc).__name__)
            _log.error("Details:", exc_info=exc, extra=logs.FILE_ONLY)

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
            reachable = self.probe(account.imap_host, account.imap_port)
            if reachable and self._bridge is False:
                # Bridge came (back) up. It may have a new certificate, so an
                # earlier answer no longer counts for the heartbeat's own check.
                self._recheck_pin = True
            self._bridge = reachable
            self._bridge_checked, self._bridge_checked_at = now, elapsed

    def _pin_status(self, loaded: LoadedSettings, now: datetime) -> tuple[bool | None, str | None]:
        account = loaded.settings.account
        if self.pin_path is None or account is None or loaded.settings.locked:
            return None, None
        try:
            pinned = tls.load_pin(self.pin_path)
        except (tls.TlsError, OSError):  # a read error must not stop the beat
            return False, timestamp(now)
        last = self.pin_checks()
        endpoint = (account.imap_host, account.imap_port, account.imap_security)
        if (
            last is None
            or last.pinned_sha256 != hashlib.sha256(pinned).digest()
            or last.endpoint != endpoint
        ):
            return None, None
        return last.ok, timestamp(last.at)

    def _check_pin_if_due(self, loaded: LoadedSettings, *, again: bool = False) -> None:
        """Start a certificate check on its own thread if one is due (decision 0021).

        The caller has found the settings usable and not paused, and either the
        pin status unknown for the pin and address saved now, or (`again`)
        Bridge just became reachable or the server was just resumed, so a
        result already held may be for a certificate Bridge no longer has.
        """
        account = loaded.settings.account
        if account is None or self.pin_path is None or self._bridge is not True:
            return
        if self._stop.is_set() or (self._pin_thread is not None and self._pin_thread.is_alive()):
            return
        try:
            pinned = tls.load_pin(self.pin_path)
        except (tls.TlsError, OSError):
            return  # _pin_status already shows this as a failure
        endpoint = (account.imap_host, account.imap_port, account.imap_security)
        key = (hashlib.sha256(pinned).digest(), endpoint)
        elapsed = self.monotonic()
        recent = (
            key == self._pin_attempt and elapsed - self._pin_attempt_at < self.pin_retry_interval
        )
        if recent and not again:
            return
        self._pin_attempt, self._pin_attempt_at = key, elapsed
        self._recheck_pin = False
        thread = threading.Thread(
            target=self._check_pin,
            args=(account.imap_host, account.imap_port, account.imap_security, pinned),
            name="pin-check",
            daemon=True,
        )
        self._pin_thread = thread
        thread.start()

    def _check_pin(self, host: str, port: int, security: tls.Security, pinned: bytes) -> None:
        """Check Bridge's certificate and log the answer. Never raises."""
        try:
            self.pin_checker(host, port, security, pinned)
        except tls.PinMismatchError as exc:
            self._pin_last_problem = None
            _log.warning(
                "Bridge's certificate changed since you trusted it. Mail tools refuse until "
                "you run: bridge-mail-mcp setup --repin"
            )
            _log.warning(
                "Trusted certificate %s, Bridge presented %s",
                exc.expected,
                exc.actual,
                extra=logs.FILE_ONLY,
            )
        except tls.TlsError as exc:
            # Bridge half started, or the security setting is wrong. Said once
            # until something changes; the heartbeat tries again later.
            problem = str(exc)
            if problem != self._pin_last_problem:
                self._pin_last_problem = problem
                _log.info("Couldn't check Bridge's certificate yet: %s", problem)
        except Exception as exc:  # noqa: BLE001 - a failed check must not stop the server
            _log.error("Couldn't check Bridge's certificate (%s)", type(exc).__name__)
            _log.error("Details:", exc_info=exc, extra=logs.FILE_ONLY)
        else:
            self._pin_last_problem = None
            _log.info("Bridge's certificate matches the one you trusted")

    def _prune_if_due(self) -> None:
        elapsed = self.monotonic()
        if self._next_prune is None:
            self._next_prune = elapsed + self.prune_interval  # open() just pruned
        elif elapsed >= self._next_prune:
            try:
                self.log.prune()
            except Exception as exc:  # noqa: BLE001 - a failed prune must not stop the beat
                self._next_prune = elapsed + PRUNE_RETRY_SECONDS
                _log.error("Couldn't remove old activity log rows (%s)", type(exc).__name__)
                _log.error("Details: %s", exc, extra=logs.FILE_ONLY)
            else:
                self._next_prune = elapsed + self.prune_interval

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
