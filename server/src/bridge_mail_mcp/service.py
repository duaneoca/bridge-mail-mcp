"""The launchd agent that runs the remote server. See decisions/0019.

`remote register` writes the agent's plist at a fixed path, naming the
absolute path of the Python that ran the command. Nothing in it comes from
settings, a file, or a request. `remote start` and `remote stop` load and
unload it with /bin/launchctl and fixed arguments, as the menu bar app does.

launchd restarts the server only after a crash. When the server can't start
because of its settings or its port, `serve --http --service` exits 0, so
launchd doesn't start it again every few seconds; the reason is in server.log.
"""

import os
import plistlib
import re
import socket
import subprocess
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from bridge_mail_mcp import paths

LABEL: Final = "io.github.duaneoca.bridge-mail-mcp.remote"
LAUNCHCTL: Final = "/bin/launchctl"
LAUNCHCTL_SECONDS: Final = 15
THROTTLE_SECONDS: Final = 30
STDERR_FILE_NAME: Final = "remote-stderr.log"
LISTEN_HOST: Final = "127.0.0.1"
SERVE_ARGUMENTS: Final = ("-m", "bridge_mail_mcp", "serve", "--http", "--service")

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
    if not python or not os.path.isabs(python) or any(c in python for c in "\n\r\0"):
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
        document["EnvironmentVariables"] = {paths.HOME_ENV_VAR: str(paths.data_dir())}
    return document


def register() -> Path:
    """Write the plist, replacing any earlier one. Doesn't load it."""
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
        fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o644)
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.chmod(temporary, 0o644)  # whatever the umask was
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)
    return path


def registered_program() -> list[str] | None:
    """The command the plist runs, or None if there is no readable plist."""
    try:
        with plist_path().open("rb") as stream:
            document = plistlib.load(stream)
    except (OSError, plistlib.InvalidFileException, ValueError):
        return None
    arguments = document.get("ProgramArguments") if isinstance(document, dict) else None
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


def load(run: Runner = run_launchctl) -> None:
    """Load the agent, which starts the server; if it's loaded, start it if stopped."""
    if not plist_path().exists():
        raise ServiceError(
            "The remote server isn't registered with macOS yet. "
            "Run: bridge-mail-mcp remote register"
        )
    if loaded(run) is not None:
        result = run(["kickstart", target()])
        if result.returncode != 0:
            raise ServiceError(_failed("kickstart", result))
        return
    result = run(["bootstrap", domain(), str(plist_path())])
    if result.returncode != 0:
        raise ServiceError(_failed("bootstrap", result))


def unload(run: Runner = run_launchctl) -> bool:
    """Unload the agent, which stops the server. False if it wasn't loaded."""
    if loaded(run) is None:
        return False
    result = run(["bootout", target()])
    if result.returncode not in {0, *_NOT_LOADED}:
        raise ServiceError(_failed("bootout", result))
    return True


def unregister(run: Runner = run_launchctl) -> bool:
    """Unload the agent and remove its plist. False if there was nothing to remove."""
    unloaded = unload(run)
    path = plist_path()
    if not path.exists():
        return unloaded
    path.unlink()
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
    reason = said[0][:200] if said else f"exit status {result.returncode}"
    return f"launchctl {action} failed: {reason}"
