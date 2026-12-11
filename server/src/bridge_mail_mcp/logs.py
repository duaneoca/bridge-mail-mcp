"""The diagnostic log, logs/server.log.

Never stdout: in stdio mode, stdout carries the MCP protocol and anything else
written there breaks the client. Warnings also go to stderr, which MCP
clients show in their own logs.

Never logged: the Bridge password, message bodies, attachment contents.
Detail that could quote a local file (such as a settings problem) is marked
FILE_ONLY and stays out of stderr; a fixed STDERR_ONLY line goes there instead.

Several server processes can share server.log. Each write takes a lock file
(waiting at most half a second) and reopens the log if another process
rotated it, so lines aren't lost and rotation happens once. A failed write
puts one fixed line on stderr, never the record itself.
"""

import logging
import os
import sys
import threading
import time
from collections.abc import Callable
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Final

from bridge_mail_mcp import paths

LOGGER_NAME: Final = "bridge_mail_mcp"
LOG_FILE_NAME: Final = "server.log"
LOCK_FILE_NAME: Final = ".server.log.lock"
MAX_LOG_BYTES: Final = 1_000_000
LOG_BACKUPS: Final = 3
LOG_LOCK_SECONDS: Final = 0.5
_FORMAT: Final = "%(asctime)s %(levelname)s %(name)s: %(message)s"

_AUDIENCE: Final = "bridge_mail_mcp_audience"
FILE_ONLY: Final = {_AUDIENCE: "file"}
STDERR_ONLY: Final = {_AUDIENCE: "stderr"}


def _not_for(audience: str) -> logging.Filter:
    class _Filter(logging.Filter):
        def filter(self, record: logging.LogRecord) -> bool:
            return getattr(record, _AUDIENCE, None) != audience

    return _Filter()


class _SharedRotatingFileHandler(RotatingFileHandler):
    """A rotating log that stays 0600 and is safe to share between processes."""

    def __init__(self, filename: Path, max_bytes: int, backups: int) -> None:
        self._lock_path = filename.with_name(LOCK_FILE_NAME)
        self._lock_fd: int | None = None
        self._failures = 0
        self._reported = False
        super().__init__(filename, maxBytes=max_bytes, backupCount=backups, encoding="utf-8")

    def _open(self):  # type: ignore[no-untyped-def]
        """Open without following a symlink, checking the open file itself."""
        fd = paths.open_private_append(Path(self.baseFilename))
        return os.fdopen(fd, "a", encoding=self.encoding, errors=self.errors)

    def _lock_file(self) -> int:
        if self._lock_fd is None:
            self._lock_fd = paths.open_lock_file(self._lock_path)
        return self._lock_fd

    def _follow_rotation(self) -> None:
        """Another process may have rotated or appended to the file since our last write."""
        if self.stream is None:
            return
        try:
            current = os.lstat(self.baseFilename).st_ino
        except FileNotFoundError:
            current = None
        if current != os.fstat(self.stream.fileno()).st_ino:
            stream, self.stream = self.stream, None
            stream.close()
            # If this fails, stream stays None and the next write opens it again.
            self.stream = self._open()  # type: ignore[no-untyped-call]
        # tell() decides rotation; without this it misses other processes' lines.
        self.stream.seek(0, os.SEEK_END)

    def emit(self, record: logging.LogRecord) -> None:
        failures = self._failures
        try:
            fd = self._lock_file()
            if paths.lock_exclusive(fd, LOG_LOCK_SECONDS):
                try:
                    self._follow_rotation()
                    super().emit(record)
                finally:
                    paths.unlock(fd)
            else:
                # Someone is holding the lock too long. Write anyway, but don't rotate.
                self._follow_rotation()
                logging.FileHandler.emit(self, record)
        except Exception:  # noqa: BLE001 - logging must never break the server
            self.handleError(record)
        if self._failures == failures:
            self._reported = False

    def handleError(self, record: logging.LogRecord) -> None:  # noqa: N802 - logging's name
        """Report a failed write with a fixed line.

        logging's default prints the record itself to stderr, which is the MCP
        client's log, and FILE_ONLY records must never go there.
        """
        self._failures += 1
        if self._reported:
            return
        self._reported = True
        try:
            sys.stderr.write("bridge-mail-mcp couldn't write to server.log; some lines are lost\n")
            sys.stderr.flush()
        except Exception:  # noqa: BLE001, S110 - nowhere left to report it
            pass

    def close(self) -> None:
        self.acquire()
        try:
            if self._lock_fd is not None:
                os.close(self._lock_fd)
                self._lock_fd = None
        finally:
            self.release()
        super().close()


def setup_logging(level: int = logging.INFO) -> logging.Logger:
    """Send the package's log records to server.log and warnings to stderr.

    If server.log can't be used safely (for example it's a symlink), the server
    still starts, logging only to stderr, and says why there.
    """
    logger = keep_quiet()
    logger.setLevel(level)
    errors = logging.StreamHandler(sys.stderr)
    errors.setLevel(logging.WARNING)
    errors.setFormatter(logging.Formatter(_FORMAT))
    errors.addFilter(_not_for("file"))
    problem: OSError | None = None
    try:
        new: list[logging.Handler] = [_file_handler(), errors]
    except OSError as exc:
        new, problem = [errors], exc
    # Add the new handlers before removing the old, so no record goes unhandled.
    old = [h for h in logger.handlers if not isinstance(h, logging.NullHandler)]
    for handler in new:
        logger.addHandler(handler)
    for handler in old:
        logger.removeHandler(handler)
        handler.close()
    if problem is not None:
        logger.warning(
            "server.log can't be used (%s). Log lines go only here until that's fixed", problem
        )
    return logger


def keep_quiet() -> logging.Logger:
    """Stop Python printing the package's records to stderr before logging is set up.

    With no handler at all, logging's last resort prints warnings, tracebacks
    and FILE_ONLY detail to stderr, which is the MCP client's log.
    """
    logger = logging.getLogger(LOGGER_NAME)
    logger.propagate = False
    if not any(isinstance(h, logging.NullHandler) for h in logger.handlers):
        logger.addHandler(logging.NullHandler())
    return logger


def _file_handler() -> logging.Handler:
    paths.ensure_data_dir()
    folder = paths.log_dir()
    paths.ensure_private_dir(folder)
    for number in range(1, LOG_BACKUPS + 1):
        paths.tighten_if_present(folder / f"{LOG_FILE_NAME}.{number}")
    handler = _SharedRotatingFileHandler(folder / LOG_FILE_NAME, MAX_LOG_BYTES, LOG_BACKUPS)
    handler.setFormatter(logging.Formatter(_FORMAT))
    handler.addFilter(_not_for("stderr"))
    return handler


REPEAT_SECONDS: Final = 60.0


class Repeats:
    """Writes each kind of line at most once a minute, then says how many more.

    For lines anyone on the internet can cause, such as a refused remote
    request: without it a flood of them would rotate everything else out of
    server.log. The first line of a kind is written at once; repeats within
    REPEAT_SECONDS are counted, and `flush` (or the next line of that kind
    after the minute) writes one line with the count.

    Used from the server's event loop; the lock makes it safe from threads too.
    """

    def __init__(
        self, seconds: float = REPEAT_SECONDS, clock: Callable[[], float] = time.monotonic
    ) -> None:
        self._seconds = seconds
        self._clock = clock
        self._lock = threading.Lock()
        # key -> (logger, text, time of the last line written, repeats since, level)
        self._seen: dict[str, tuple[logging.Logger, str, float, int, int]] = {}

    def info(self, log: logging.Logger, text: str, level: int = logging.INFO) -> None:
        """Write `text` unless a line like it went out in the last minute."""
        with self._lock:
            now = self._clock()
            seen = self._seen.get(text)
            if seen is not None and now - seen[2] < self._seconds:
                self._seen[text] = (*seen[:3], seen[3] + 1, seen[4])
                return
            if seen is not None and seen[3]:
                _write_repeats(seen)
            self._seen[text] = (log, text, now, 0, level)
        log.log(level, "%s", text)

    def flush(self, final: bool = False) -> None:
        """Write the counts for kinds whose minute is up, or all of them when
        `final` (the server is stopping)."""
        with self._lock:
            now = self._clock()
            for key, seen in list(self._seen.items()):
                if not final and now - seen[2] < self._seconds:
                    continue
                if seen[3]:
                    _write_repeats(seen)
                del self._seen[key]


def _write_repeats(seen: tuple[logging.Logger, str, float, int, int]) -> None:
    log, text, _, count, level = seen
    log.log(level, "%s (%d more times in the minute after)", text, count)


# Shared by everything that logs what a remote client caused.
repeats = Repeats()
