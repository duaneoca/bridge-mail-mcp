"""`setup`, `setup --repin`, `check`, and `client-config`.

Setup saves each part as soon as it's done (account details, then the
password, then the certificate), so a problem late in setup doesn't lose the
earlier answers, and rerunning setup picks up where it stopped.

The certificate is pinned only when the user types yes (hard rule 8,
decision 0004). The password goes straight from the user to `security` and
never passes through this program (hard rule 7).
"""

import contextlib
import json
import re
import sys
import termios
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Final

from bridge_mail_mcp import fixes, imap, keychain, paths, tls
from bridge_mail_mcp.settings import (
    DEFAULT_KEYCHAIN_SERVICE,
    DEFAULT_SETTINGS,
    NOTHING_READABLE,
    Account,
    ImapSecurity,
    LoadedSettings,
    SettingsError,
    load,
    save,
    settings_lock,
)

DEFAULT_HOST: Final = "127.0.0.1"
DEFAULT_PORT: Final = 1143
DEFAULT_SECURITY: Final = "starttls"
LOOPBACK_HOSTS: Final = ("127.0.0.1", "::1")
MAX_USER_LENGTH: Final = 320
MAX_ATTEMPTS: Final = 5
_CONTROL: Final = re.compile(r"[\x00-\x1f\x7f]")


class SetupError(Exception):
    """Setup or check can't go on. The message is shown to the user."""


def _no_flush() -> None:
    return None


@dataclass(frozen=True)
class Console:
    """How setup talks to the user. `ask` raises EOFError when input ends.

    `flush` throws away anything typed ahead, so an answer meant for an
    earlier question can't answer the certificate question.
    """

    ask: Callable[[str], str]
    say: Callable[[str], None]
    flush: Callable[[], None] = _no_flush


def _flush_terminal() -> None:
    with contextlib.suppress(OSError, termios.error, ValueError, AttributeError):
        termios.tcflush(sys.stdin.fileno(), termios.TCIFLUSH)


def terminal() -> Console:
    return Console(ask=input, say=print, flush=_flush_terminal)


# Questions


def _ask(console: Console, question: str, default: str | None, check: Callable[[str], str]) -> str:
    prompt = f"{question} [{default}]: " if default else f"{question}: "
    for _ in range(MAX_ATTEMPTS):
        try:
            answer = console.ask(prompt).strip()
        except EOFError:
            raise SetupError("Setup was cancelled. Nothing more was changed.") from None
        if not answer and default is not None:
            answer = default
        try:
            return check(answer)
        except ValueError as problem:
            console.say(str(problem))
    raise SetupError("Too many tries. Setup stopped; run it again when you have the details.")


def _check_user(answer: str) -> str:
    if not answer:
        raise ValueError("Enter the username from Bridge's mailbox details.")
    if len(answer) > MAX_USER_LENGTH or _CONTROL.search(answer):
        raise ValueError("That doesn't look like a Bridge username. Copy it from Bridge.")
    return answer


def _check_host(answer: str) -> str:
    if answer not in LOOPBACK_HOSTS:
        raise ValueError(
            "The host must be this Mac: 127.0.0.1 (or ::1). bridge-mail-mcp never sends "
            "your Bridge password to another computer."
        )
    return answer


def _check_port(answer: str) -> str:
    if not (answer.isascii() and answer.isdigit()) or not 1 <= int(answer) <= 65535:  # noqa: PLR2004 - port range
        raise ValueError("Enter the port number Bridge shows, such as 1143.")
    return answer


def _check_security(answer: str) -> str:
    choice = answer.lower()
    if choice not in ("starttls", "ssl"):
        raise ValueError("Enter starttls or ssl, as Bridge's mailbox details show.")
    return choice


def _ask_yes(console: Console, question: str) -> bool:
    try:
        answer = console.ask(question).strip().lower()
    except EOFError:
        raise SetupError("Setup was cancelled. Nothing more was changed.") from None
    return answer in ("y", "yes")


def _ask_trust(console: Console) -> bool:
    """Only the full word yes trusts a certificate."""
    console.flush()
    try:
        answer = console.ask("Trust this certificate? Type yes to trust it: ").strip().lower()
    except EOFError:
        return False
    return answer == "yes"


# Settings


def _load_valid(path: Path) -> LoadedSettings:
    loaded = load(path)
    if loaded.problem is not None and not loaded.missing:
        raise SetupError(
            f"The settings file is invalid, so setup didn't change anything.\n{loaded.problem}\n"
            f"Fix it, or run bridge-mail-mcp pause to replace it with a clean, paused one, "
            f"then run setup again. File: {path}"
        )
    return loaded


def _ask_account(console: Console, current: Account | None) -> Account:
    user = _ask(console, "Bridge username", current.bridge_user if current else None, _check_user)
    host = _ask(console, "IMAP host", current.imap_host if current else DEFAULT_HOST, _check_host)
    port = _ask(
        console, "IMAP port", str(current.imap_port if current else DEFAULT_PORT), _check_port
    )
    security: ImapSecurity = _ask(  # type: ignore[assignment]
        console,
        "Security, starttls or ssl",
        current.imap_security if current else DEFAULT_SECURITY,
        _check_security,
    )
    service = current.keychain_service if current else DEFAULT_KEYCHAIN_SERVICE
    return Account(user, host, int(port), security, service)


def _save_account(console: Console, path: Path, account: Account) -> None:
    with settings_lock(path):
        loaded = _load_valid(path)
        created = loaded.missing
        base = DEFAULT_SETTINGS if created else loaded.settings
        try:
            save(path, replace(base, account=account, locked=None))
        except SettingsError as exc:
            raise SetupError(str(exc)) from exc
        except OSError as exc:
            raise SetupError(
                f"Couldn't write the settings file ({exc.strerror or exc}). File: {path}"
            ) from exc
    if created:
        console.say(
            "Settings saved. New installs start read-only: the assistant can read and "
            "search, but can't write drafts or move anything."
        )
    else:
        console.say("Account details saved. Your other settings were kept.")


# Password


def _store_password(console: Console, account: Account) -> None:
    service, user = account.keychain_service, account.bridge_user
    if keychain.has_password(service, user) and not _ask_yes(
        console, f"A Bridge password for {user} is already in the Keychain. Replace it? [y/N]: "
    ):
        console.say("Kept the stored password.")
        return
    console.say(
        "Now the Bridge password. Copy it from Bridge's mailbox details (it isn't your "
        "Proton password). macOS asks for it twice, and nothing appears as you paste."
    )
    keychain.store_password(service, user)
    console.say("Password saved in the Keychain.")


# Certificate


def _pin(console: Console, account: Account, pin_path: Path) -> bool:
    """Read Bridge's certificate and pin it if the user agrees. True if a pin is in place."""
    console.say(
        f"Connecting to Bridge at {account.imap_host} port {account.imap_port} "
        f"to read its certificate..."
    )
    try:
        der = tls.fetch_certificate(account.imap_host, account.imap_port, account.imap_security)
    except tls.TlsError as exc:
        console.say(str(exc))
        console.say(
            "The certificate wasn't checked. Once Bridge is open, run: "
            "bridge-mail-mcp setup --repin"
        )
        return False
    new = tls.fingerprint(der)
    damaged: str | None = None
    try:
        old: str | None = tls.fingerprint(tls.load_pin(pin_path))
    except tls.NoPinError:
        old = None
    except tls.PinUnreadableError as exc:
        old, damaged = None, exc.why
    if old == new:
        console.say("Bridge's certificate is already trusted.")
        return True
    console.say(f"Bridge's certificate fingerprint (SHA-256):\n  {new}")
    if damaged is not None:
        console.say(
            f"WARNING: a certificate was trusted before, but its file can't be used: "
            f"{damaged}. Unless you changed that file yourself, treat this like a "
            f"changed certificate."
        )
    elif old is not None:
        console.say(
            f"WARNING: this is different from the certificate you trusted before:\n  {old}\n"
            "A new certificate is normal only after Bridge was updated, reinstalled, or "
            "reset. A program pretending to be Bridge would also show a new one."
        )
    console.say(
        "Before you answer, check that this is Bridge's certificate: in Bridge, export "
        "its TLS certificate and compare the fingerprint, as the install guide shows "
        "(step 4). If they don't match, or you aren't sure, type no."
    )
    if not _ask_trust(console):
        console.say(
            "The certificate wasn't trusted, so bridge-mail-mcp won't connect to Bridge. "
            "To try again: bridge-mail-mcp setup --repin"
        )
        return False
    save_trusted_pin(pin_path, der)
    console.say("Certificate trusted and saved.")
    return True


def save_trusted_pin(pin_path: Path, der: bytes) -> None:
    """Pin a certificate the user has just trusted (hard rule 8).

    The only callers are `_pin`, after the user types yes, and
    `app_commands.trust`, after the user clicks Trust in the app and Bridge
    still presents the certificate they were shown.
    """
    try:
        tls.save_pin(pin_path, der)
    except OSError as exc:
        raise SetupError(
            f"Couldn't save the certificate ({exc.strerror or exc}). File: {pin_path}"
        ) from exc


# Commands


def setup(console: Console, settings_path: Path, pin_path: Path) -> bool:
    """Full setup. True when everything is done; False if the certificate isn't pinned."""
    loaded = _load_valid(settings_path)
    console.say(
        "Setting up bridge-mail-mcp. Open Proton Mail Bridge and show your account's "
        "mailbox details (IMAP). Press Return to accept a value in [brackets]."
    )
    account = _ask_account(console, loaded.settings.account)
    _save_account(console, settings_path, account)
    _store_password(console, account)
    pinned = _pin(console, account, pin_path)
    if pinned:
        console.say("Setup is done. Next, run: bridge-mail-mcp check")
    return pinned


def repin(console: Console, settings_path: Path, pin_path: Path) -> bool:
    """Only the certificate step, for after Bridge changes its certificate."""
    loaded = _load_valid(settings_path)
    if loaded.settings.account is None:
        raise SetupError("bridge-mail-mcp isn't set up yet. Run: bridge-mail-mcp setup")
    return _pin(console, loaded.settings.account, pin_path)


@dataclass(frozen=True)
class CheckResult:
    """One line of `check`: a fixed key for the app, what was checked, OK or not, a note or fix."""

    key: str
    name: str
    ok: bool
    note: str | None = None


def check_results(settings_path: Path, pin_path: Path) -> list[CheckResult]:
    """Check each part of the setup. Used by `check` and by `app check`."""
    loaded = load(settings_path)
    account = None if loaded.settings.locked else loaded.settings.account
    if loaded.missing:
        return [CheckResult("settings", "Settings", False, "No settings file yet. " + fixes.SETUP)]
    if loaded.problem is not None:
        return [
            CheckResult(
                "settings",
                "Settings",
                False,
                "The settings file is invalid. " + fixes.SHOW,
            )
        ]
    if account is None:
        return [
            CheckResult("settings", "Settings", False, "No account details yet. " + fixes.SETUP)
        ]
    paused = "paused, so every tool refuses until you " + fixes.RESUME
    return [
        CheckResult("settings", "Settings", True, paused if loaded.settings.kill_switch else None),
        *_check_account(account, pin_path),
    ]


def check(console: Console, settings_path: Path, pin_path: Path) -> bool:
    """Report each part of the setup, one line each: OK, or what to fix. True if all OK."""
    results = check_results(settings_path, pin_path)
    for result in results:
        if result.ok:
            console.say(f"OK    {result.name}" + (f" ({result.note})" if result.note else ""))
        else:
            console.say(f"FIX   {result.name}: {result.note}")
    return all(result.ok for result in results)


def _check_account(account: Account, pin_path: Path) -> list[CheckResult]:
    results: list[CheckResult] = []
    stored = False
    try:
        stored = keychain.has_password(account.keychain_service, account.bridge_user)
    except keychain.KeychainError as exc:
        results.append(CheckResult("password", "Keychain password", False, str(exc)))
    else:
        missing = "The Bridge password isn't in the Keychain. " + fixes.SETUP
        results.append(
            CheckResult("password", "Keychain password", stored, None if stored else missing)
        )
    pinned: bytes | None = None
    try:
        pinned = tls.load_pin(pin_path)
    except tls.TlsError as exc:
        results.append(CheckResult("pin", "Pinned certificate", False, str(exc)))
    else:
        results.append(CheckResult("pin", "Pinned certificate", True))
    try:
        der = tls.fetch_certificate(account.imap_host, account.imap_port, account.imap_security)
    except tls.TlsError as exc:
        results.append(CheckResult("reachable", "Bridge reachable", False, str(exc)))
        return results
    results.append(CheckResult("reachable", "Bridge reachable", True))
    if pinned is None:
        return results
    try:
        tls.verify_pin(der, pinned)
    except tls.PinMismatchError as exc:
        results.append(CheckResult("matches", "Certificate matches the pin", False, str(exc)))
        return results
    results.append(CheckResult("matches", "Certificate matches the pin", True))
    if stored:
        results.append(_check_login(account, pinned))
    return results


def _check_login(account: Account, pinned: bytes) -> CheckResult:
    """Log in and out again. The password goes only to the pinned Bridge."""
    name = "Bridge accepts the login"
    try:
        password = keychain.read_password(account.keychain_service, account.bridge_user)
        # Only logs in and out, so no folder needs to be readable.
        imap.Mailbox.connect(account, pinned, password, read=NOTHING_READABLE).close()
    except (keychain.KeychainError, tls.TlsError, imap.ImapError) as exc:
        return CheckResult("login", name, False, str(exc))
    return CheckResult("login", name, True)


def all_folders(account: Account, pin_path: Path) -> list[imap.Folder]:
    """Every folder Bridge lists, for the user choosing private folders (`app folders`).

    Logs in to the pinned Bridge, as the login check does. The password goes
    only to Bridge. Raises tls.TlsError, keychain.KeychainError, or imap.ImapError.
    """
    pinned = tls.load_pin(pin_path)
    password = keychain.read_password(account.keychain_service, account.bridge_user)
    # Every folder: the user is choosing among them, and nothing reaches the assistant.
    with imap.Mailbox.connect(account, pinned, password, read=None) as mailbox:
        return mailbox.folders()


def command_path() -> Path:
    """The absolute path of the installed bridge-mail-mcp command."""
    return Path(sys.prefix) / "bin" / "bridge-mail-mcp"


def client_config(console: Console) -> bool:
    """Print the MCP client config block for this install."""
    command = command_path()
    if not command.is_file():
        raise SetupError(
            f"Couldn't find the installed command at {command}. Run this from the install "
            f"folder with: uv run bridge-mail-mcp client-config"
        )
    block = {"mcpServers": {"bridge-mail-mcp": {"command": str(command), "args": ["serve"]}}}
    console.say(json.dumps(block, indent=2))
    return True


def data_paths() -> tuple[Path, Path]:
    return paths.settings_path(), paths.bridge_cert_path()
