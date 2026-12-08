"""The diagnostic log, logs/server.log.

Never stdout: in stdio mode, stdout carries the MCP protocol and anything else
written there breaks the client. Warnings also go to stderr, which MCP
clients show in their own logs.

Never logged: the Bridge password, message bodies, attachment contents.
Detail that could quote a local file (such as a settings problem) is marked
FILE_ONLY and stays out of stderr; a fixed STDERR_ONLY line goes there instead.

Several server processes can share server.log. Each write takes a lock file
and reopens the log if another process rotated it, so lines aren't lost and
rotation happens once.
"""

import fcntl
import logging
import os
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Final

from bridge_mail_mcp import paths

LOGGER_NAME: Final = "bridge_mail_mcp"
LOG_FILE_NAME: Final = "server.log"
LOCK_FILE_NAME: Final = ".server.log.lock"
MAX_LOG_BYTES: Final = 1_000_000
LOG_BACKUPS: Final = 3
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
        super().__init__(filename, maxBytes=max_bytes, backupCount=backups, encoding="utf-8")

    def _open(self):  # type: ignore[no-untyped-def]
        paths.make_private_file(Path(self.baseFilename))
        return super()._open()

    def _lock_file(self) -> int:
        if self._lock_fd is None:
            paths.make_private_file(self._lock_path)
            self._lock_fd = os.open(self._lock_path, os.O_RDWR | os.O_NOFOLLOW)
        return self._lock_fd

    def _reopen_if_rotated(self) -> None:
        """Another process may have rotated the file; write to the current one."""
        if self.stream is None:
            return
        try:
            current = os.stat(self.baseFilename).st_ino
        except FileNotFoundError:
            current = None
        if current != os.fstat(self.stream.fileno()).st_ino:
            self.stream.close()
            self.stream = self._open()  # type: ignore[no-untyped-call]

    def emit(self, record: logging.LogRecord) -> None:
        try:
            fd = self._lock_file()
            fcntl.flock(fd, fcntl.LOCK_EX)
            try:
                self._reopen_if_rotated()
                super().emit(record)
            finally:
                fcntl.flock(fd, fcntl.LOCK_UN)
        except Exception:  # noqa: BLE001 - logging must never break the server
            self.handleError(record)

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
    """Send the package's log records to server.log and warnings to stderr."""
    folder = paths.log_dir()
    paths.ensure_data_dir()
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    for number in range(1, LOG_BACKUPS + 1):
        paths.tighten_if_present(folder / f"{LOG_FILE_NAME}.{number}")
    logger = logging.getLogger(LOGGER_NAME)
    logger.setLevel(level)
    logger.propagate = False
    for handler in list(logger.handlers):
        logger.removeHandler(handler)
        handler.close()
    file_handler = _SharedRotatingFileHandler(folder / LOG_FILE_NAME, MAX_LOG_BYTES, LOG_BACKUPS)
    file_handler.setFormatter(logging.Formatter(_FORMAT))
    file_handler.addFilter(_not_for("stderr"))
    logger.addHandler(file_handler)
    errors = logging.StreamHandler(sys.stderr)
    errors.setLevel(logging.WARNING)
    errors.setFormatter(logging.Formatter(_FORMAT))
    errors.addFilter(_not_for("file"))
    logger.addHandler(errors)
    return logger
