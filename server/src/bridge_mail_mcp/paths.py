"""Where bridge-mail-mcp keeps its files.

Everything lives in one folder, `~/Library/Application Support/BridgeMailMCP/`.
The environment variable BRIDGE_MAIL_MCP_HOME moves it, for tests only.
"""

import errno
import os
import stat
from pathlib import Path

HOME_ENV_VAR = "BRIDGE_MAIL_MCP_HOME"
_DEFAULT_DATA_DIR = Path("~/Library/Application Support/BridgeMailMCP")


def data_dir() -> Path:
    """Return the data folder. Does not create it."""
    override = os.environ.get(HOME_ENV_VAR)
    if override:
        return Path(override).expanduser()
    return _DEFAULT_DATA_DIR.expanduser()


def ensure_data_dir() -> Path:
    """Create the data folder if needed, readable only by the user, and return it."""
    folder = data_dir()
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    return folder


def settings_path() -> Path:
    return data_dir() / "settings.json"


def activity_db_path() -> Path:
    return data_dir() / "activity.db"


def bridge_cert_path() -> Path:
    return data_dir() / "bridge-cert.pem"


def log_dir() -> Path:
    return data_dir() / "logs"


PRIVATE_FILE_MODE = 0o600


class UnsafeFileError(OSError):
    """A path in the data folder isn't a plain file owned by this user."""


def _check_and_tighten(fd: int, path: Path) -> None:
    info = os.fstat(fd)
    if not stat.S_ISREG(info.st_mode):
        raise UnsafeFileError(f"{path} isn't a regular file")
    if info.st_uid != os.getuid():
        raise UnsafeFileError(f"{path} belongs to another user")
    if stat.S_IMODE(info.st_mode) != PRIVATE_FILE_MODE:
        os.fchmod(fd, PRIVATE_FILE_MODE)


def make_private_file(path: Path) -> None:
    """Create `path` with mode 0600, or tighten it if it exists.

    Refuses symlinks, FIFOs, devices, folders, and files owned by someone
    else, so nothing planted at the path is followed or changed.
    """
    flags = os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK
    try:
        fd = os.open(path, flags, PRIVATE_FILE_MODE)
    except OSError as exc:
        if exc.errno in (errno.ELOOP, errno.EISDIR, errno.ENXIO):
            raise UnsafeFileError(f"{path} isn't a regular file") from exc
        raise
    try:
        _check_and_tighten(fd, path)
    finally:
        os.close(fd)


def tighten_if_present(path: Path) -> None:
    """Make an existing file 0600. Missing is fine; anything not a plain file is refused."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return
    except OSError as exc:
        if exc.errno in (errno.ELOOP, errno.ENXIO):
            raise UnsafeFileError(f"{path} isn't a regular file") from exc
        raise
    try:
        _check_and_tighten(fd, path)
    finally:
        os.close(fd)
