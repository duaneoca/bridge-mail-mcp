"""The launchd agent that runs the remote server. See decisions/0019.

`remote register` writes the agent's plist at a fixed path, naming the
absolute path of the Python that ran the command. Nothing in it comes from
settings, a file, or a request. `remote start` and `remote stop` load and
unload it with /bin/launchctl and fixed arguments, as the menu bar app does.

launchd restarts the server after any exit but 0. `serve --http --service`
exits 0 when it can't start (settings, data folder, or port) and while remote
access is off, so a stopped server stays stopped at the next login and a
configuration problem doesn't restart every 30 seconds. The reason is in
server.log.
"""

import os
import plistlib
import re
import socket
import stat
import subprocess
import sys
import sysconfig
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from bridge_mail_mcp import paths

LABEL: Final = "io.github.duaneoca.bridge-mail-mcp.remote"
LAUNCHCTL: Final = "/bin/launchctl"
LAUNCHCTL_SECONDS: Final = 15
UNLOAD_SECONDS: Final = 10.0
UNLOAD_POLL_SECONDS: Final = 0.1
THROTTLE_SECONDS: Final = 30
STDERR_FILE_NAME: Final = "remote-stderr.log"
LISTEN_HOST: Final = "127.0.0.1"
# -I: ignore PYTHON* variables and the user's site folder, and don't put the
# working folder (`/` under launchd) first on the import path. -B: write no
# .pyc files, so the runtime the app installed stays as it was checked.
SERVE_ARGUMENTS: Final = ("-I", "-B", "-m", "bridge_mail_mcp", "serve", "--http", "--service")
# The plist is a few hundred bytes; a bigger one isn't ours.
MAX_PLIST_BYTES: Final = 64 * 1024

# Exit status 113 from launchctl means "not loaded" for print and bootout.
_NOT_LOADED: Final = frozenset({3, 113})
# The service's own fields are one tab deep; nested blocks repeat `state =`.
_FIELD: Final = re.compile(r"^\t(state|pid|last exit code) = (.+)$", re.MULTILINE)

Runner = Callable[[Sequence[str]], subprocess.CompletedProcess[str]]


class ServiceError(Exception):
    """launchd refused. The message is shown to the user."""


def plist_path() -> Path:
    return Path.home() / "Library" / "LaunchAgents" / f"{LABEL}.plist"


def stderr_path() -> Path:
    return paths.log_dir() / STDERR_FILE_NAME


def domain() -> str:
    return f"gui/{os.getuid()}"


def target() -> str:
    return f"{domain()}/{LABEL}"


def run_launchctl(arguments: Sequence[str]) -> subprocess.CompletedProcess[str]:
    """Run /bin/launchctl with fixed arguments. Never through a shell."""
    try:
        return subprocess.run(  # noqa: S603 - a fixed program and arguments we build
            [LAUNCHCTL, *arguments],
            capture_output=True,
            text=True,
            timeout=LAUNCHCTL_SECONDS,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ServiceError(f"launchctl couldn't be run ({type(exc).__name__}).") from exc


def program() -> list[str]:
    """This install's Python, by absolute path, running the remote server."""
    python = sys.executable
    if not python or not os.path.isabs(python) or not python.isprintable():
        raise ServiceError(
            "bridge-mail-mcp couldn't find the absolute path of its own Python, "
            "so the remote server wasn't registered."
        )
    return [python, *SERVE_ARGUMENTS]


def plist_document() -> dict[str, object]:
    document: dict[str, object] = {
        "Label": LABEL,
        "ProgramArguments": program(),
        "RunAtLoad": True,
        "KeepAlive": {"SuccessfulExit": False},
        "ThrottleInterval": THROTTLE_SECONDS,
        "StandardOutPath": os.devnull,
        "StandardErrorPath": str(stderr_path()),
    }
    home = os.environ.get(paths.HOME_ENV_VAR)
    if home:
        if not os.path.isabs(home):
            raise ServiceError(
                f"{paths.HOME_ENV_VAR} must be an absolute path, so the remote server "
                "wasn't registered."
            )
        document["EnvironmentVariables"] = {paths.HOME_ENV_VAR: str(paths.data_dir())}
    return document


def _registered() -> dict[str, object] | None:
    """The plist's contents, or None if it's missing, too big, or unreadable.

    It's read as untrusted: anyone who can write as the user can change it.
    """
    try:
        with plist_path().open("rb") as stream:
            data = stream.read(MAX_PLIST_BYTES + 1)
        if len(data) > MAX_PLIST_BYTES:
            return None
        document = plistlib.loads(data)
    except Exception:  # noqa: BLE001 - expat, recursion, and value errors all mean unreadable
        return None
    return document if isinstance(document, dict) else None


def registered_data_dir() -> str | None:
    """The data folder the plist sets, or None if it uses the default."""
    document = _registered()
    environment = document.get("EnvironmentVariables") if document is not None else None
    value = environment.get(paths.HOME_ENV_VAR) if isinstance(environment, dict) else None
    return value if isinstance(value, str) else None


def refuse_root() -> None:
    """Every file bridge-mail-mcp writes belongs to the logged-in user. Under
    sudo they'd become root's, and the app and later commands couldn't change
    them, including to pause or turn remote access off."""
    if os.geteuid() == 0:
        raise ServiceError("Don't run bridge-mail-mcp with sudo. Run it as yourself, without sudo.")


def writable_by_others(path: Path) -> Path | None:
    """The first folder holding `path`, or `path` itself, that another user
    could change: owned by someone other than root or the user, or writable
    by its group or everyone without the sticky bit, which would let them swap
    in other code. ACLs aren't checked. None if there is none."""
    for folder in (path, *path.parents):
        try:
            info = folder.stat()
        except OSError:
            continue
        mode, owner = info.st_mode, info.st_uid
        if mode & (stat.S_IWGRP | stat.S_IWOTH) and not mode & stat.S_ISVTX:
            return folder
        if owner not in (0, os.getuid()):
            return folder
    return None


def install_warning() -> str | None:
    """A warning if other users could change what the remote server runs."""
    # The venv's bin folder, the Python it links to, its standard library,
    # and this package.
    places = (
        Path(sys.executable).parent,
        Path(sys.executable).resolve().parent,
        Path(os.__file__).resolve().parent,
        Path(sysconfig.get_paths()["purelib"]),  # holds an editable install's .pth
        Path(__file__).resolve().parent,
    )
    for place in places:
        found = writable_by_others(place)
        if found is not None:
            return (
                f"Warning: other users of this Mac can change {found}, which holds what the "
                "remote server runs, so they could change what it does with your mail. "
                "Install bridge-mail-mcp in your own home folder."
            )
    return None


def check_program(run: Callable[..., subprocess.CompletedProcess[bytes]] = subprocess.run) -> None:
    """Refuse to register a command that can't even import bridge-mail-mcp.

    `-I` drops PYTHONPATH and the user's site folder, so an install that
    relies on either would register fine and then fail at every login.
    """
    python = program()[0]
    try:
        result = run(
            [python, "-I", "-B", "-c", "import bridge_mail_mcp"],
            cwd="/",
            capture_output=True,
            timeout=LAUNCHCTL_SECONDS,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ServiceError(
            f"bridge-mail-mcp couldn't check that its Python runs ({type(exc).__name__}), "
            "so the remote server wasn't registered."
        ) from exc
    if result.returncode != 0:
        raise ServiceError(
            "Its Python can't load bridge-mail-mcp without PYTHONPATH or the user's site "
            "folder, which the remote server doesn't use, so it wasn't registered. "
            "Install it with uv as docs/install.md describes, then run this again."
        )


def register(run: Callable[..., subprocess.CompletedProcess[bytes]] = subprocess.run) -> Path:
    """Check the command runs, then write the plist, replacing any earlier one.
    Doesn't load it."""
    check_program(run)
    try:
        return _write_plist()
    except OSError as exc:
        raise ServiceError(
            f"The remote server couldn't be registered ({exc.strerror or type(exc).__name__}). "
            f"Check that you can write to {plist_path().parent} and {paths.log_dir()}"
        ) from exc


def _write_plist() -> Path:
    paths.ensure_data_dir()
    folder = paths.log_dir()
    paths.ensure_private_dir(folder)
    # launchd would create the file readable by everyone; make it private first.
    os.close(paths.open_private_append(stderr_path()))
    path = plist_path()
    path.parent.mkdir(mode=0o755, parents=True, exist_ok=True)
    data = plistlib.dumps(plist_document())
    temporary = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    try:
        fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.chmod(temporary, 0o600)  # private; launchd needs only the owner to read it
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)
    return path


def registered_program() -> list[str] | None:
    """The command the plist runs, or None if there is no readable plist."""
    document = _registered()
    arguments = document.get("ProgramArguments") if document is not None else None
    if not isinstance(arguments, list) or not arguments:
        return None
    if not all(isinstance(a, str) for a in arguments):
        return None
    return arguments


@dataclass(frozen=True)
class Loaded:
    """What launchd says about the agent."""

    running: bool
    pid: int | None
    last_exit: str | None


def loaded(run: Runner = run_launchctl) -> Loaded | None:
    """The agent's state, or None if launchd hasn't loaded it."""
    result = run(["print", target()])
    if result.returncode in _NOT_LOADED:
        return None
    if result.returncode != 0:
        raise ServiceError(_failed("print", result))
    fields: dict[str, str] = {}
    for name, value in _FIELD.findall(result.stdout):
        fields.setdefault(name, value.strip())
    pid = fields.get("pid")
    return Loaded(
        running=fields.get("state") == "running",
        pid=int(pid) if pid is not None and pid.isdigit() else None,
        last_exit=fields.get("last exit code"),
    )


def load(run: Runner = run_launchctl, sleep: Callable[[float], None] = time.sleep) -> bool:
    """Start the server. False if it was already running.

    An agent that is loaded but not running (it exited, for example while
    remote access was off) is unloaded and loaded again: `kickstart` would
    wait for launchd's restart throttle, up to 30 seconds.
    """
    if not plist_path().exists():
        raise ServiceError(
            "The remote server isn't registered with macOS yet. "
            "Run: bridge-mail-mcp remote register"
        )
    state = loaded(run)
    if state is not None and state.running:
        return False
    if state is not None:
        unload(run, sleep)
    result = run(["bootstrap", domain(), str(plist_path())])
    if result.returncode != 0:
        raise ServiceError(_failed("bootstrap", result))
    return True


def unload(run: Runner = run_launchctl, sleep: Callable[[float], None] = time.sleep) -> bool:
    """Stop the server and unload the agent. False if it wasn't loaded.

    Waits until launchd has let it go, so a `load` right after works. If
    launchctl can't say whether it's loaded, bootout is tried anyway.
    """
    try:
        if loaded(run) is None:
            return False
    except ServiceError:
        pass  # can't tell; stopping is what matters
    result = run(["bootout", target()])
    if result.returncode not in {0, *_NOT_LOADED}:
        raise ServiceError(_failed("bootout", result))
    for _ in range(int(UNLOAD_SECONDS / UNLOAD_POLL_SECONDS)):
        if loaded(run) is None:
            return True
        sleep(UNLOAD_POLL_SECONDS)
    raise ServiceError(f"The remote server didn't stop within {UNLOAD_SECONDS:.0f} seconds.")


def unregister(run: Runner = run_launchctl) -> bool:
    """Unload the agent and remove its plist. False if there was nothing to remove.

    The plist goes even if unloading fails, so it can't come back at the next
    login; the unload error is raised after.
    """
    path = plist_path()
    try:
        unloaded = unload(run)
    except ServiceError:
        path.unlink(missing_ok=True)
        raise
    if not path.exists():
        return unloaded
    try:
        path.unlink()
    except OSError as exc:
        raise ServiceError(
            f"The remote server's registration couldn't be removed "
            f"({exc.strerror or type(exc).__name__}). Check that you can write to {path.parent}"
        ) from exc
    return True


def listening(port: int, timeout: float = 1.0) -> bool:
    """True if something accepts connections on 127.0.0.1:port."""
    try:
        with socket.create_connection((LISTEN_HOST, port), timeout=timeout):
            return True
    except OSError:
        return False


def _failed(action: str, result: subprocess.CompletedProcess[str]) -> str:
    # launchctl's own words, first line only; they name the service, not secrets.
    said = (result.stderr or result.stdout).strip().splitlines()
    first = said[0][:200] if said else ""
    reason = (
        "".join(c if c.isprintable() else "?" for c in first)
        if first
        else f"exit status {result.returncode}"
    )
    return f"launchctl {action} failed: {reason}"
