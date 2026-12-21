"""The Bridge password in the macOS Keychain, through /usr/bin/security.

Hard rule 7: the password is never written to a file, a log, a tool result,
or a command line.

- `store_password` runs `security add-generic-password ... -w` with `-w` last
  and no value, so `security` itself prompts on the terminal. The password
  never passes through this program or any process's arguments.
- `store_password_given` is for the menu bar app, which has no terminal. The
  app sends the password on standard input; this writes it, as hex, into
  `security -i`'s standard input (decision 0024). It still never appears in
  any process's arguments, the environment, a file, or a message.
- `read_password` returns a `Secret`, whose text never appears in repr(),
  str(), or a traceback's local variables. Call `reveal()` only at the moment
  of logging in to Bridge.
- `has_password` checks that the item exists without reading the password.

`security` created the item, so its access list trusts `/usr/bin/security`,
and any process running as the user can read it without a prompt. This keeps
the password off disk; it isn't protection from other programs you run.
"""

import hmac
import re
import subprocess
from typing import Final

SECURITY: Final = "/usr/bin/security"
TIMEOUT: Final = 30.0
STORE_TIMEOUT: Final = 120.0  # macOS may ask the user to unlock the Keychain
MAX_PASSWORD_BYTES: Final = 1024
# `security -i` reads about 4096 characters at a time and runs whatever is left
# over as a separate command. Stay far below that.
_MAX_LINE: Final = 3000
_NOT_FOUND: Final = 44  # security's exit status when no item matches
_ENVIRONMENT: Final = {"PATH": "/usr/bin:/bin", "LANG": "C"}
_UNQUOTABLE: Final = re.compile(r'[\x00-\x1f\x7f"\\]')
_PRINTABLE_ASCII: Final = re.compile(rb"[\x20-\x7e]+")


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


def store_password_given(service: str, account: str, password: Secret) -> None:
    """Store a password the menu bar app passed in, replacing any earlier one.

    No keychain is named, so the item goes to the default keychain, as with
    `store_password`. The password is read back and compared afterwards,
    because `security -i` can exit with status 0 without having stored it.

    Names may not hold quotes, backslashes, or control characters, so wrapping
    them in double quotes is all `security -i`'s splitting needs. The password
    must be printable ASCII, because `find-generic-password -w` prints any
    other password as hex, which would then be sent to Bridge.
    """
    if _UNQUOTABLE.search(service) or _UNQUOTABLE.search(account):
        raise KeychainError(
            "The Bridge username in the settings has a quote, backslash, or control "
            "character, which the Keychain command can't take"
        )
    encoded = password.reveal().encode("utf-8")
    if not _PRINTABLE_ASCII.fullmatch(encoded) or len(encoded) > MAX_PASSWORD_BYTES:
        raise KeychainError("That Bridge password can't be stored. Copy it from Bridge again")
    # A mutable buffer, wiped in `finally`, so the hex password isn't left in
    # a traceback's local variables if running `security` fails.
    command = bytearray(f'add-generic-password -U -s "{service}" -a "{account}" -X '.encode())
    command += encoded.hex().encode()
    command += b"\n"
    del encoded
    try:
        if len(command) > _MAX_LINE:
            raise KeychainError("That Bridge password can't be stored. Copy it from Bridge again")
        code = _run_interactive(command)
    finally:
        command[:] = bytes(len(command))
    if code != 0:
        raise _failed("save", code)
    _check_kept(service, account, password)


def _check_kept(service: str, account: str, password: Secret) -> None:
    kept = False
    try:
        stored = read_password(service, account)
    except PasswordMissingError:
        pass
    else:
        kept = hmac.compare_digest(stored.reveal().encode(), password.reveal().encode())
        del stored
    if not kept:
        raise KeychainError(
            "The Keychain didn't keep the Bridge password. If the Keychain is locked, "
            "unlock it and try again"
        )


def _run_interactive(command: bytearray) -> int:
    """Give `security -i` one command on standard input. Its output is thrown away."""
    timed_out = False
    try:
        result = subprocess.run(  # noqa: S603 - fixed program and option; the password is in stdin
            [SECURITY, "-i"],
            env=_ENVIRONMENT,
            input=command,
            capture_output=True,
            check=False,
            timeout=STORE_TIMEOUT,
        )
    except subprocess.TimeoutExpired:
        timed_out = True
    except OSError as exc:
        raise KeychainError(f"Couldn't run {SECURITY} ({exc.strerror or exc})") from exc
    if timed_out:
        raise KeychainError(
            "The Keychain didn't answer in time. If macOS is asking for permission, "
            "answer it and try again"
        )
    return result.returncode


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
