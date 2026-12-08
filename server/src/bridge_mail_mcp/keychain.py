"""The Bridge password in the macOS Keychain, through /usr/bin/security.

Hard rule 7: the password is never written to a file, a log, a tool result,
or a command line.

- `store_password` runs `security add-generic-password ... -w` with `-w` last
  and no value, so `security` itself prompts on the terminal. The password
  never passes through this program or any process's arguments.
- `read_password` returns a `Secret`, whose text never appears in repr(),
  str(), or a traceback's local variables. Call `reveal()` only at the moment
  of logging in to Bridge.
- `has_password` checks that the item exists without reading the password.

`security` created the item, so its access list trusts `/usr/bin/security`,
and any process running as the user can read it without a prompt. This keeps
the password off disk; it isn't protection from other programs you run.
"""

import subprocess
from typing import Final

SECURITY: Final = "/usr/bin/security"
TIMEOUT: Final = 30.0
_NOT_FOUND: Final = 44  # security's exit status when no item matches
_ENVIRONMENT: Final = {"PATH": "/usr/bin:/bin", "LANG": "C"}


class KeychainError(Exception):
    """A Keychain operation failed. Messages are plain language and never hold the password."""


class PasswordMissingError(KeychainError):
    """No password is stored for this service and account."""


class Secret:
    """A password that doesn't print itself."""

    __slots__ = ("_value",)

    def __init__(self, value: str) -> None:
        self._value = value

    def reveal(self) -> str:
        return self._value

    def __repr__(self) -> str:
        return "Secret(<hidden>)"

    __str__ = __repr__

    def __reduce__(self) -> tuple[object, ...]:
        raise TypeError("a Secret can't be pickled")


def _missing(service: str, account: str) -> PasswordMissingError:
    return PasswordMissingError(
        f"The Bridge password for {account} isn't in the Keychain (item {service}). "
        f"Run: bridge-mail-mcp setup"
    )


def _failed(action: str, code: int) -> KeychainError:
    return KeychainError(
        f"The Keychain couldn't {action} the Bridge password (security exited with status "
        f"{code}). If the Keychain is locked, unlock it and try again"
    )


def store_password(service: str, account: str) -> None:
    """Ask for the password on the terminal and store it, replacing any earlier one.

    `security` prompts twice and doesn't show what's typed.
    """
    try:
        result = subprocess.run(  # noqa: S603 - fixed program, no password in the arguments
            [SECURITY, "add-generic-password", "-U", "-s", service, "-a", account, "-w"],
            env=_ENVIRONMENT,
            check=False,
            timeout=None,  # the user is typing
        )
    except OSError as exc:
        raise KeychainError(f"Couldn't run {SECURITY} ({exc.strerror or exc})") from exc
    if result.returncode != 0:
        raise _failed("save", result.returncode)


def has_password(service: str, account: str) -> bool:
    """True if a password item exists. Doesn't read the password."""
    result = _run(["find-generic-password", "-s", service, "-a", account])
    if result.returncode == _NOT_FOUND:
        return False
    if result.returncode != 0:
        raise _failed("look up", result.returncode)
    return True


def read_password(service: str, account: str) -> Secret:
    """Read the stored password. Raises PasswordMissingError or KeychainError."""
    result = _run(["find-generic-password", "-s", service, "-a", account, "-w"])
    if result.returncode == _NOT_FOUND:
        raise _missing(service, account)
    if result.returncode != 0:
        raise _failed("read", result.returncode)
    value = result.stdout.removesuffix(b"\n")
    del result
    try:
        secret = Secret(value.decode("utf-8"))
    except UnicodeDecodeError:
        secret = None
    del value  # keep the plaintext out of any traceback's local variables
    if secret is None:
        raise KeychainError(
            "The Bridge password in the Keychain isn't readable text. Run: bridge-mail-mcp setup"
        )
    if not secret.reveal():
        raise _missing(service, account)
    return secret


def _run(arguments: list[str]) -> subprocess.CompletedProcess[bytes]:
    """Run security without a terminal. Output is captured, never shown or logged."""
    timed_out = False
    try:
        return subprocess.run(  # noqa: S603 - fixed program and fixed options
            [SECURITY, *arguments],
            env=_ENVIRONMENT,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            check=False,
            timeout=TIMEOUT,
        )
    except subprocess.TimeoutExpired:
        # The timeout exception carries the captured output, which may be the
        # password. Raise outside this block so it isn't kept as __context__.
        timed_out = True
    except OSError as exc:
        raise KeychainError(f"Couldn't run {SECURITY} ({exc.strerror or exc})") from exc
    assert timed_out  # noqa: S101 - the try returns otherwise
    raise KeychainError(
        "The Keychain didn't answer in time. If macOS is asking for permission, "
        "answer it and try again"
    )
