"""The diagnostic log, logs/server.log.

Never stdout: in stdio mode, stdout carries the MCP protocol and anything else
written there breaks the client. Warnings also go to stderr, which MCP
clients show in their own logs.

Never logged: the Bridge password, message bodies, attachment contents.
"""

import logging
import os
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Final

from bridge_mail_mcp import paths

LOGGER_NAME: Final = "bridge_mail_mcp"
LOG_FILE_NAME: Final = "server.log"
MAX_LOG_BYTES: Final = 1_000_000
LOG_BACKUPS: Final = 3
_FORMAT: Final = "%(asctime)s %(levelname)s %(name)s: %(message)s"


def _private_file(path: Path) -> None:
    """Create `path` readable only by the user, or tighten it if it exists."""
    os.close(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600))
    path.chmod(0o600)


class _PrivateRotatingFileHandler(RotatingFileHandler):
    """Keeps every rotated log file at mode 0600."""

    def _open(self):  # type: ignore[no-untyped-def]
        _private_file(Path(self.baseFilename))
        return super()._open()


def setup_logging(level: int = logging.INFO) -> logging.Logger:
    """Send the package's log records to server.log and warnings to stderr."""
    folder = paths.log_dir()
    paths.ensure_data_dir()
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    logger = logging.getLogger(LOGGER_NAME)
    logger.setLevel(level)
    logger.propagate = False
    for handler in list(logger.handlers):
        logger.removeHandler(handler)
        handler.close()
    file_handler = _PrivateRotatingFileHandler(
        folder / LOG_FILE_NAME, maxBytes=MAX_LOG_BYTES, backupCount=LOG_BACKUPS, encoding="utf-8"
    )
    file_handler.setFormatter(logging.Formatter(_FORMAT))
    logger.addHandler(file_handler)
    errors = logging.StreamHandler(sys.stderr)
    errors.setLevel(logging.WARNING)
    errors.setFormatter(logging.Formatter(_FORMAT))
    logger.addHandler(errors)
    return logger
