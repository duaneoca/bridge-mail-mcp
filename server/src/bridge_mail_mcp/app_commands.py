"""`bridge-mail-mcp app ...`: the commands the menu bar app runs (decision 0024).

The app never talks to Bridge or the Keychain itself (hard rule 10). It runs
these from the installed runtime, without a shell, and reads one JSON object
from standard output. Every answer has `ok`. A refusal also has `error`, a
fixed code the app can act on, and `message`, plain text it can show.

- `check`: the same checks as `bridge-mail-mcp check`, one result each.
- `certificate`: the fingerprint of the certificate Bridge presents, whether
  it is already trusted, and, with `--compare`, whether it matches the
  certificate the user exported from Bridge (read from standard input).
- `trust --fingerprint FP`: pin Bridge's certificate, only if Bridge still
  presents the one the user was shown (decision 0025, hard rule 8).
- `store-password`: store the Bridge password read from standard input
  (hard rule 7). It never appears in an answer, an argument, or a log.
- `folders`: every folder Bridge lists, for the app's private folder picker,
  with what each mode does with it (decision 0029). The names go only to
  the app, which shows them to the user; never to the assistant.
- `repair`: what `bridge-mail-mcp pause` does, for the app's Repair button.
  An invalid settings file is backed up and replaced with a paused one that
  keeps only its account; a valid one is just paused.

Only `repair` changes settings.json, and only as `pause` does: the app writes
every other change itself (decision 0012).
"""

import argparse
import json
import re
import ssl
from collections.abc import Callable
from dataclasses import asdict
from pathlib import Path
from typing import BinaryIO, Final, TextIO

from bridge_mail_mcp import imap, keychain, policy, repair, setup_flow, tls
from bridge_mail_mcp.settings import Account, Read, SettingsError, load

EXIT_OK: Final = 0
EXIT_REFUSED: Final = 1
MAX_LISTED_FOLDERS: Final = 2000
# The app reads at most 64 KiB of a command's answer; leave room for the rest of it.
MAX_LISTING_BYTES: Final = 60 * 1024
MAX_EXPORTED_BYTES: Final = 64 * 1024
_FINGERPRINT_HEX: Final = re.compile(r"[0-9A-F]{64}")
_PEM_BLOCK: Final = re.compile(
    rb"-----BEGIN CERTIFICATE-----[A-Za-z0-9+/=\s]+?-----END CERTIFICATE-----"
)
_PRINTABLE_ASCII: Final = re.compile(rb"[\x20-\x7e]+")
_FOR_THE_APP: Final = (
    "This command is for the menu bar app. In Terminal, use: bridge-mail-mcp setup"
)


class AppError(Exception):
    """A refusal, with a fixed code for the app and a message for the user."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def run(action: str, args: argparse.Namespace, out: TextIO, stdin: BinaryIO) -> int:
    """Run one app command. Always writes exactly one JSON object to `out`."""
    settings_path, pin_path = setup_flow.data_paths()
    commands: dict[str, Callable[[], dict[str, object]]] = {
        "check": lambda: check(settings_path, pin_path),
        "certificate": lambda: certificate(
            settings_path, pin_path, stdin if args.compare else None
        ),
        "trust": lambda: trust(settings_path, pin_path, args.fingerprint),
        "store-password": lambda: store_password(settings_path, stdin),
        "folders": lambda: folders(settings_path, pin_path),
        "repair": lambda: repair_settings(settings_path),
    }
    try:
        answer = commands[action]()
    except AppError as exc:
        _write(out, {"ok": False, "error": exc.code, "message": exc.message})
        return EXIT_REFUSED
    except keychain.KeychainError as exc:
        _write(out, {"ok": False, "error": "keychain", "message": str(exc)})
        return EXIT_REFUSED
    except setup_flow.SetupError as exc:
        _write(out, {"ok": False, "error": "pin_not_saved", "message": str(exc)})
        return EXIT_REFUSED
    except OSError as exc:
        _write(
            out,
            {"ok": False, "error": "failed", "message": f"It didn't work ({exc.strerror or exc})."},
        )
        return EXIT_REFUSED
    except Exception:  # noqa: BLE001 - the app always gets one JSON answer
        # The exception's text is never shown: it could hold anything.
        _write(
            out,
            {
                "ok": False,
                "error": "failed",
                "message": "It didn't work, for an unexpected reason.",
            },
        )
        return EXIT_REFUSED
    _write(out, answer)
    return EXIT_OK if answer.get("ok") else EXIT_REFUSED


def _write(out: TextIO, answer: dict[str, object]) -> None:
    out.write(json.dumps(answer, ensure_ascii=False) + "\n")
    out.flush()


def _account(settings_path: Path) -> Account:
    loaded = load(settings_path)
    if loaded.missing:
        raise AppError("settings_missing", "There's no settings file yet. Save the account first.")
    if loaded.problem is not None:
        raise AppError(
            "settings_invalid",
            f"The settings file is invalid, so nothing was done. {loaded.problem}",
        )
    if loaded.settings.account is None:
        raise AppError("no_account", "There are no Bridge account details yet. Save them first.")
    return loaded.settings.account


def _fetch(account: Account) -> bytes:
    try:
        return tls.fetch_certificate(account.imap_host, account.imap_port, account.imap_security)
    except tls.TlsError as exc:
        raise AppError("bridge_unreachable", str(exc)) from exc


# folders


def folders(settings_path: Path, pin_path: Path) -> dict[str, object]:
    """Every folder Bridge lists, and what each read mode does with it.

    Logs in to the pinned Bridge, as `check` does. Pause doesn't stop it:
    the user is choosing folders, and nothing reaches the assistant.

    - `in_all_except`: readable in `all_except` mode unless the user hides it.
      False for All Mail, Starred, and labels, which that mode always hides.
    - `in_only`: readable in `only` mode if the user chooses it. False for
      All Mail, which is never readable when folders are private.
    """
    account = _account(settings_path)
    try:
        listed = setup_flow.all_folders(account, pin_path)
    except (tls.NoPinError, tls.PinUnreadableError, tls.PinMismatchError) as exc:
        raise AppError("not_trusted", str(exc)) from exc
    except tls.TlsError as exc:
        raise AppError("bridge_unreachable", str(exc)) from exc
    except imap.ImapError as exc:
        raise AppError("bridge_refused", str(exc)) from exc
    every = Read(mode="all_except")
    result: list[dict[str, object]] = []
    size = 0
    complete = True
    for folder in listed:
        if not _is_text(folder.name):
            # A name that isn't valid Unicode, such as one UTF-7 decoded to a
            # lone surrogate, can't be written as an answer or saved.
            complete = False
            continue
        entry: dict[str, object] = {
            "name": folder.name,
            "selectable": folder.selectable,
            "in_all_except": policy.can_read(every, folder.name, folder.flags),
            "in_only": policy.can_read(
                Read(mode="only", readable_folders=(folder.name,)), folder.name, folder.flags
            ),
        }
        size += len(json.dumps(entry, ensure_ascii=False).encode()) + 2
        if len(result) >= MAX_LISTED_FOLDERS or size > MAX_LISTING_BYTES:
            complete = False
            break
        result.append(entry)
    return {"ok": True, "folders": result, "more": not complete}


def _is_text(name: str) -> bool:
    try:
        name.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


# repair


def repair_settings(settings_path: Path) -> dict[str, object]:
    """Pause, backing up and replacing an invalid file. Never reports the old file's text."""
    try:
        paused = repair.pause(settings_path)
    except repair.BackupError as exc:
        raise AppError(
            "backup_failed",
            f"The settings file couldn't be backed up ({exc.why}), so it wasn't changed.",
        ) from exc
    except SettingsError as exc:
        raise AppError("not_saved", str(exc)) from exc
    return {
        "ok": True,
        "backup": None if paused.backup is None else paused.backup.name,
        "kept_account": paused.kept_account is not None,
        "nothing_readable": paused.nothing_readable,
    }


# check


def check(settings_path: Path, pin_path: Path) -> dict[str, object]:
    results = setup_flow.check_results(settings_path, pin_path)
    return {
        "ok": all(result.ok for result in results),
        "results": [asdict(result) for result in results],
    }


# certificate


def certificate(
    settings_path: Path, pin_path: Path, exported: BinaryIO | None
) -> dict[str, object]:
    """Describe Bridge's certificate. Never pins anything and never logs in."""
    account = _account(settings_path)
    # Read the exported file first, so a wrong file is reported even if Bridge is closed.
    exported_der = None if exported is None else _exported_certificate(exported)
    der = _fetch(account)
    current = tls.fingerprint(der)
    pinned: str | None = None
    pin_problem: str | None = None
    try:
        pinned = tls.fingerprint(tls.load_pin(pin_path))
    except tls.NoPinError:
        pass
    except tls.PinUnreadableError as exc:
        pin_problem = exc.why
    answer: dict[str, object] = {
        "ok": True,
        "fingerprint": current,
        "trusted": pinned == current,
        "pinned_fingerprint": pinned,
        "pin_problem": pin_problem,
        "exported": None,
    }
    if exported_der is not None:
        exported_fingerprint = tls.fingerprint(exported_der)
        answer["exported"] = {
            "fingerprint": exported_fingerprint,
            "matches": exported_fingerprint == current,
        }
    return answer


def _exported_certificate(stream: BinaryIO) -> bytes:
    """The certificate (DER) in the file the user exported from Bridge.

    Error messages never quote the file, which could be Bridge's private key.
    """
    data = stream.read(MAX_EXPORTED_BYTES + 1)
    wrong = "That file isn't a certificate. Choose the cert.pem file that Bridge exported."
    if len(data) > MAX_EXPORTED_BYTES:
        raise AppError("exported_unreadable", wrong)
    if b"PRIVATE KEY" in data:
        raise AppError(
            "exported_is_key",
            "That file is Bridge's private key, not its certificate. Choose cert.pem instead.",
        )
    blocks = _PEM_BLOCK.findall(data)
    if len(blocks) != 1:
        raise AppError("exported_unreadable", wrong)
    try:
        der = ssl.PEM_cert_to_DER_cert(blocks[0].decode("ascii"))
    except (UnicodeDecodeError, ValueError):
        raise AppError("exported_unreadable", wrong) from None
    if not tls.looks_like_der(der):
        raise AppError("exported_unreadable", wrong)
    return der


# trust


def _normalize_fingerprint(text: str) -> str:
    compact = text.strip().replace(":", "").replace(" ", "").upper()
    if not _FINGERPRINT_HEX.fullmatch(compact):
        raise AppError("fingerprint_invalid", "That isn't a certificate fingerprint.")
    return compact


def trust(settings_path: Path, pin_path: Path, fingerprint: str) -> dict[str, object]:
    """Pin Bridge's certificate if it is still the one the user was shown."""
    expected = _normalize_fingerprint(fingerprint)
    account = _account(settings_path)
    der = _fetch(account)
    current = tls.fingerprint(der)
    if current.replace(":", "") != expected:
        raise AppError(
            "certificate_changed",
            "Bridge now presents a different certificate from the one you were shown, so "
            "nothing was trusted. Check the certificate again.",
        )
    setup_flow.save_trusted_pin(pin_path, der)
    return {"ok": True, "fingerprint": current}


# store-password


def store_password(settings_path: Path, stdin: BinaryIO) -> dict[str, object]:
    """Store the password the app writes to standard input, then forget it."""
    if stdin.isatty():
        raise AppError("needs_app", _FOR_THE_APP)
    account = _account(settings_path)
    password = _password_from(stdin)
    keychain.store_password_given(account.keychain_service, account.bridge_user, password)
    del password
    return {"ok": True}


def _password_from(stdin: BinaryIO) -> keychain.Secret:
    """One password from standard input. A final line break is ignored."""
    data = stdin.read(keychain.MAX_PASSWORD_BYTES + 2)
    if data.endswith(b"\n"):
        data = data[:-1]
    if data.endswith(b"\r"):
        data = data[:-1]
    problem: AppError | None = None
    secret: keychain.Secret | None = None
    if not data:
        problem = AppError("no_password", "Paste the Bridge password first.")
    elif len(data) > keychain.MAX_PASSWORD_BYTES:
        problem = AppError("password_invalid", "That's too long for a Bridge password.")
    elif not _PRINTABLE_ASCII.fullmatch(data):
        # Bridge's passwords are printable ASCII, and the Keychain hands any
        # other password back as hex.
        problem = AppError(
            "password_invalid",
            "That doesn't look like a Bridge password. Copy it from Bridge again.",
        )
    else:
        secret = keychain.Secret(data.decode("ascii"))
    del data  # keep the plaintext out of any traceback's local variables
    if problem is not None:
        raise problem
    assert secret is not None  # noqa: S101 - set whenever there is no problem
    return secret
