"""Where bridge-mail-mcp keeps its files.

Everything lives in one folder, `~/Library/Application Support/BridgeMailMCP/`.
The environment variable BRIDGE_MAIL_MCP_HOME moves it, for tests only.
"""

import errno
import fcntl
import os
import stat
import time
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
    ensure_private_dir(folder)
    return folder


def settings_path() -> Path:
    return data_dir() / "settings.json"


def activity_db_path() -> Path:
    return data_dir() / "activity.db"


def bridge_cert_path() -> Path:
    return data_dir() / "bridge-cert.pem"


def app_lock_path() -> Path:
    """The file the menu bar app holds a lock on while it runs (decision 0032)."""
    return data_dir() / "app.lock"


def app_lock_held(path: Path) -> bool:
    """Whether another process holds an exclusive lock on `path`.

    Fails closed: a missing file, one that isn't a regular file, or any
    error means no. Never creates the file or waits.
    """
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    except OSError:
        return False
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            return False
        try:
            fcntl.flock(fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
        except BlockingIOError:
            return True  # the app holds it
        fcntl.flock(fd, fcntl.LOCK_UN)
    except OSError:
        return False
    else:
        return False
    finally:
        os.close(fd)


def app_is_running() -> bool:
    """Whether the menu bar app is running, for this data folder."""
    return app_lock_held(app_lock_path())


def log_dir() -> Path:
    return data_dir() / "logs"


PRIVATE_FILE_MODE = 0o600
PRIVATE_DIR_MODE = 0o700
LOCK_POLL_SECONDS = 0.05


class UnsafeFileError(OSError):
    """A path in the data folder isn't a plain file or folder owned by this user."""


def _check(path: Path, info: os.stat_result, *, folder: bool = False) -> None:
    kind_ok = stat.S_ISDIR(info.st_mode) if folder else stat.S_ISREG(info.st_mode)
    if not kind_ok:
        raise UnsafeFileError(f"{path} isn't a regular {'folder' if folder else 'file'}")
    if info.st_uid != os.getuid():
        raise UnsafeFileError(f"{path} belongs to another user")
    if not folder and info.st_nlink > 1:
        raise UnsafeFileError(f"{path} has another name (a hard link)")


def _tighten(path: Path, info: os.stat_result, mode: int) -> None:
    if stat.S_IMODE(info.st_mode) != mode:
        os.chmod(path, mode, follow_symlinks=False)


def tighten_if_present(path: Path) -> None:
    """Make an existing file 0600. Missing is fine; anything not a plain file is refused.

    The file is never opened, only examined with lstat. Opening and closing a
    file that SQLite has open would drop SQLite's locks on it.
    """
    try:
        info = os.lstat(path)
    except FileNotFoundError:
        return
    _check(path, info)
    _tighten(path, info, PRIVATE_FILE_MODE)


def make_private_file(path: Path) -> None:
    """Create `path` with mode 0600, or tighten it if it exists.

    Refuses symlinks, FIFOs, devices, folders, hard links, and files owned by
    someone else, so nothing planted at the path is followed or changed. An
    existing file is never opened (see tighten_if_present).
    """
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, PRIVATE_FILE_MODE)
    except FileExistsError:
        tighten_if_present(path)
        if not os.path.lexists(path):  # removed between the two calls
            make_private_file(path)
        return
    os.close(fd)


def ensure_private_dir(path: Path) -> None:
    """Create a 0700 folder, or check an existing one: a real folder, owned by this user."""
    path.mkdir(mode=PRIVATE_DIR_MODE, parents=True, exist_ok=True)
    info = os.lstat(path)
    _check(path, info, folder=True)
    _tighten(path, info, PRIVATE_DIR_MODE)


def open_private_append(path: Path) -> int:
    """Open a log file for appending without following a symlink. Returns the descriptor.

    The checks run on the open descriptor, so nothing can be swapped in between.
    """
    try:
        fd = os.open(
            path,
            os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK,
            PRIVATE_FILE_MODE,
        )
    except OSError as exc:
        if exc.errno in (errno.ELOOP, errno.EISDIR, errno.ENXIO):
            raise UnsafeFileError(f"{path} isn't a regular file") from exc
        raise
    try:
        info = os.fstat(fd)
        _check(path, info)
        if stat.S_IMODE(info.st_mode) != PRIVATE_FILE_MODE:
            os.fchmod(fd, PRIVATE_FILE_MODE)
        os.set_blocking(fd, True)
    except BaseException:
        os.close(fd)
        raise
    return fd


def open_lock_file(path: Path) -> int:
    """Open (creating if needed) a private lock file and return its descriptor."""
    return open_private_append(path)


def lock_exclusive(fd: int, timeout: float) -> bool:
    """Take an exclusive flock, waiting at most `timeout` seconds. True if taken."""
    deadline = time.monotonic() + timeout
    while True:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            if time.monotonic() >= deadline:
                return False
            time.sleep(LOCK_POLL_SECONDS)
        else:
            return True


def unlock(fd: int) -> None:
    fcntl.flock(fd, fcntl.LOCK_UN)
