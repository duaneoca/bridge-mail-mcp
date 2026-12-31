"""`bridge-mail-mcp app ...`, the JSON commands the menu bar app runs (decision 0024)."""

import io
import json
import sys
import time
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from bridge_mail_mcp import (
    app_commands,
    cli,
    fixes,
    imap,
    keychain,
    paths,
    repair,
    setup_flow,
    tls,
)
from bridge_mail_mcp.settings import DEFAULT_SETTINGS, Account, SettingsError, load, save
from tests.fakebridge import BridgeCertificate, FakeBridge

USER = "user@example.test"
PASSWORD = "canary-App-passw0rd"  # gitleaks:allow - synthetic test value


class Terminal(io.BytesIO):
    def isatty(self) -> bool:
        return True


def run(
    monkeypatch: pytest.MonkeyPatch, *argv: str, stdin: bytes | io.BytesIO = b""
) -> tuple[int, dict[str, object], str]:
    """Run the command line as the app does. Returns the exit status, the answer, and stdout."""
    stream = stdin if isinstance(stdin, io.BytesIO) else io.BytesIO(stdin)
    monkeypatch.setattr(sys, "stdin", SimpleNamespace(buffer=stream))
    out = io.StringIO()
    status = cli.main(["app", *argv], out=out)
    text = out.getvalue()
    lines = text.splitlines()
    assert len(lines) == 1, "every app command answers with exactly one JSON line"
    return status, json.loads(lines[0]), text


def write_account(port: int, security: str = "starttls") -> None:
    paths.ensure_data_dir()
    account = Account(USER, "127.0.0.1", port, security)  # type: ignore[arg-type]
    save(paths.settings_path(), replace(DEFAULT_SETTINGS, account=account))


@pytest.fixture(autouse=True)
def home(data_home: Path) -> Path:
    return data_home


# Settings problems


@pytest.mark.parametrize("action", [["certificate"], ["trust", "--fingerprint", "AA" * 32]])
def test_without_settings(monkeypatch: pytest.MonkeyPatch, action: list[str]) -> None:
    status, answer, _ = run(monkeypatch, *action)
    assert status == cli.EXIT_REFUSED
    assert answer["ok"] is False
    assert answer["error"] == "settings_missing"


def test_invalid_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    paths.ensure_data_dir()
    paths.settings_path().write_text("{", encoding="utf-8")
    _, answer, _ = run(monkeypatch, "certificate")
    assert answer["error"] == "settings_invalid"


def test_settings_without_an_account(monkeypatch: pytest.MonkeyPatch) -> None:
    paths.ensure_data_dir()
    save(paths.settings_path(), DEFAULT_SETTINGS)
    _, answer, _ = run(monkeypatch, "certificate")
    assert answer["error"] == "no_account"


# check


def test_check_without_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    status, answer, _ = run(monkeypatch, "check")
    assert status == cli.EXIT_REFUSED
    assert answer == {
        "ok": False,
        "results": [
            {
                "key": "settings",
                "name": "Settings",
                "ok": False,
                "note": "No settings file yet. " + fixes.SETUP,
            }
        ],
    }


def test_check_all_ok(monkeypatch: pytest.MonkeyPatch, bridge_cert: BridgeCertificate) -> None:
    monkeypatch.setattr(keychain, "has_password", lambda *_args: True)
    monkeypatch.setattr(keychain, "read_password", lambda *_args: keychain.Secret("fake-pw"))
    with FakeBridge(bridge_cert, imap=True) as bridge:
        write_account(bridge.port)
        tls.save_pin(paths.bridge_cert_path(), bridge_cert.der)
        status, answer, _ = run(monkeypatch, "check")
    assert status == cli.EXIT_OK
    assert answer["ok"] is True
    results = answer["results"]
    assert isinstance(results, list)
    assert [r["key"] for r in results] == [
        "settings",
        "password",
        "pin",
        "reachable",
        "matches",
        "login",
    ]
    assert all(r["ok"] for r in results)


# certificate


def test_certificate_not_yet_trusted(
    monkeypatch: pytest.MonkeyPatch, bridge_cert: BridgeCertificate
) -> None:
    with FakeBridge(bridge_cert, "ssl") as bridge:
        write_account(bridge.port, "ssl")
        status, answer, _ = run(monkeypatch, "certificate")
    assert status == cli.EXIT_OK
    assert answer == {
        "ok": True,
        "fingerprint": tls.fingerprint(bridge_cert.der),
        "trusted": False,
        "pinned_fingerprint": None,
        "pin_problem": None,
        "exported": None,
    }
    assert not paths.bridge_cert_path().exists()


def test_certificate_already_trusted(
    monkeypatch: pytest.MonkeyPatch, bridge_cert: BridgeCertificate
) -> None:
    with FakeBridge(bridge_cert, "ssl") as bridge:
        write_account(bridge.port, "ssl")
        tls.save_pin(paths.bridge_cert_path(), bridge_cert.der)
        _, answer, _ = run(monkeypatch, "certificate")
    assert answer["trusted"] is True
    assert answer["pinned_fingerprint"] == answer["fingerprint"]


def test_certificate_changed_since_it_was_trusted(
    monkeypatch: pytest.MonkeyPatch, bridge_cert: BridgeCertificate, other_cert: BridgeCertificate
) -> None:
    with FakeBridge(bridge_cert, "ssl") as bridge:
        write_account(bridge.port, "ssl")
        tls.save_pin(paths.bridge_cert_path(), other_cert.der)
        _, answer, _ = run(monkeypatch, "certificate")
    assert answer["trusted"] is False
    assert answer["pinned_fingerprint"] == tls.fingerprint(other_cert.der)
    assert tls.load_pin(paths.bridge_cert_path()) == other_cert.der


def test_certificate_with_a_damaged_pin(
    monkeypatch: pytest.MonkeyPatch, bridge_cert: BridgeCertificate
) -> None:
    with FakeBridge(bridge_cert, "ssl") as bridge:
        write_account(bridge.port, "ssl")
        pin = paths.bridge_cert_path()
        pin.write_text("not a certificate", encoding="utf-8")
        pin.chmod(0o600)
        _, answer, _ = run(monkeypatch, "certificate")
    assert answer["trusted"] is False
    assert answer["pin_problem"] == "it isn't a certificate"


def test_certificate_compares_the_exported_file(
    monkeypatch: pytest.MonkeyPatch, bridge_cert: BridgeCertificate, other_cert: BridgeCertificate
) -> None:
    with FakeBridge(bridge_cert, "ssl") as bridge:
        write_account(bridge.port, "ssl")
        _, same, _ = run(
            monkeypatch, "certificate", "--compare", stdin=bridge_cert.cert.read_bytes()
        )
        _, other, _ = run(
            monkeypatch, "certificate", "--compare", stdin=other_cert.cert.read_bytes()
        )
    assert same["exported"] == {"fingerprint": same["fingerprint"], "matches": True}
    assert other["exported"] == {
        "fingerprint": tls.fingerprint(other_cert.der),
        "matches": False,
    }
    assert not paths.bridge_cert_path().exists()


def test_certificate_refuses_the_private_key_without_quoting_it(
    monkeypatch: pytest.MonkeyPatch, bridge_cert: BridgeCertificate
) -> None:
    key = bridge_cert.key.read_bytes()
    with FakeBridge(bridge_cert, "ssl") as bridge:
        write_account(bridge.port, "ssl")
        status, answer, text = run(monkeypatch, "certificate", "--compare", stdin=key)
    assert status == cli.EXIT_REFUSED
    assert answer["error"] == "exported_is_key"
    body = b"".join(line for line in key.splitlines() if not line.startswith(b"-----"))
    assert body[:20].decode() not in text


@pytest.mark.parametrize(
    "exported",
    [
        b"",
        b"hello",
        b"-----BEGIN CERTIFICATE-----\nbm90IGEgY2VydA==\n-----END CERTIFICATE-----\n",
        b"-----BEGIN CERTIFICATE-----\nabc\n-----END CERTIFICATE-----\n",
        b"\xff\xfe" * 10,
        b"x" * (app_commands.MAX_EXPORTED_BYTES + 1),
    ],
)
def test_certificate_refuses_a_file_that_isnt_one_certificate(
    monkeypatch: pytest.MonkeyPatch, bridge_cert: BridgeCertificate, exported: bytes
) -> None:
    write_account(1, "ssl")  # never reached: the file is read first
    status, answer, _ = run(monkeypatch, "certificate", "--compare", stdin=exported)
    assert status == cli.EXIT_REFUSED
    assert answer["error"] == "exported_unreadable"


def test_certificate_refuses_an_unfinished_block_quickly(monkeypatch: pytest.MonkeyPatch) -> None:
    """A BEGIN line with no END, padded to the limit, mustn't make the pattern backtrack."""
    write_account(1, "ssl")
    padded = b"-----BEGIN CERTIFICATE-----" + b" \n" * (app_commands.MAX_EXPORTED_BYTES // 2 - 20)
    started = time.monotonic()
    _, answer, _ = run(monkeypatch, "certificate", "--compare", stdin=padded)
    assert answer["error"] == "exported_unreadable"
    assert time.monotonic() - started < 2


def test_certificate_refuses_two_certificates(
    monkeypatch: pytest.MonkeyPatch, bridge_cert: BridgeCertificate, other_cert: BridgeCertificate
) -> None:
    write_account(1, "ssl")
    both = bridge_cert.cert.read_bytes() + other_cert.cert.read_bytes()
    _, answer, _ = run(monkeypatch, "certificate", "--compare", stdin=both)
    assert answer["error"] == "exported_unreadable"


def bridge_closed(monkeypatch: pytest.MonkeyPatch) -> None:
    def unreachable(*_args: object) -> bytes:
        raise tls.BridgeUnreachableError(
            "Can't reach Proton Mail Bridge at 127.0.0.1 port 1143 (nothing is listening there)"
        )

    monkeypatch.setattr(tls, "fetch_certificate", unreachable)


def test_certificate_when_bridge_is_closed(monkeypatch: pytest.MonkeyPatch) -> None:
    bridge_closed(monkeypatch)
    write_account(1143)
    status, answer, _ = run(monkeypatch, "certificate")
    assert status == cli.EXIT_REFUSED
    assert answer["error"] == "bridge_unreachable"
    assert "Bridge" in str(answer["message"])


# trust


@pytest.mark.parametrize("form", ["colons", "lower", "spaces"])
def test_trust_pins_the_certificate_the_user_saw(
    monkeypatch: pytest.MonkeyPatch, bridge_cert: BridgeCertificate, form: str
) -> None:
    shown = tls.fingerprint(bridge_cert.der)
    typed = {
        "colons": shown,
        "lower": shown.replace(":", "").lower(),
        "spaces": shown.replace(":", " "),
    }[form]
    with FakeBridge(bridge_cert, "ssl") as bridge:
        write_account(bridge.port, "ssl")
        status, answer, _ = run(monkeypatch, "trust", "--fingerprint", typed)
    assert status == cli.EXIT_OK
    assert answer == {"ok": True, "fingerprint": shown}
    assert tls.load_pin(paths.bridge_cert_path()) == bridge_cert.der


def test_trust_refuses_a_certificate_that_changed(
    monkeypatch: pytest.MonkeyPatch, bridge_cert: BridgeCertificate, other_cert: BridgeCertificate
) -> None:
    """The user was shown one certificate, and Bridge (or something else) now presents another."""
    shown = tls.fingerprint(other_cert.der)
    with FakeBridge(bridge_cert, "ssl") as bridge:
        write_account(bridge.port, "ssl")
        status, answer, _ = run(monkeypatch, "trust", "--fingerprint", shown)
    assert status == cli.EXIT_REFUSED
    assert answer["error"] == "certificate_changed"
    assert not paths.bridge_cert_path().exists()


def test_trust_keeps_the_old_pin_when_refused(
    monkeypatch: pytest.MonkeyPatch, bridge_cert: BridgeCertificate, other_cert: BridgeCertificate
) -> None:
    with FakeBridge(bridge_cert, "ssl") as bridge:
        write_account(bridge.port, "ssl")
        tls.save_pin(paths.bridge_cert_path(), other_cert.der)
        run(monkeypatch, "trust", "--fingerprint", "AB" * 32)
    assert tls.load_pin(paths.bridge_cert_path()) == other_cert.der


@pytest.mark.parametrize("typed", ["", "AB" * 31, "ZZ" * 32, "AB" * 33])
def test_trust_refuses_something_that_isnt_a_fingerprint(
    monkeypatch: pytest.MonkeyPatch, typed: str
) -> None:
    status, answer, _ = run(monkeypatch, "trust", "--fingerprint", typed)
    assert status == cli.EXIT_REFUSED
    assert answer["error"] == "fingerprint_invalid"


def test_trust_when_bridge_is_closed(monkeypatch: pytest.MonkeyPatch) -> None:
    bridge_closed(monkeypatch)
    write_account(1143)
    _, answer, _ = run(monkeypatch, "trust", "--fingerprint", "AB" * 32)
    assert answer["error"] == "bridge_unreachable"
    assert not paths.bridge_cert_path().exists()


def test_trust_reports_a_pin_it_couldnt_save(
    monkeypatch: pytest.MonkeyPatch, bridge_cert: BridgeCertificate
) -> None:
    def full(*_args: object) -> None:
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(tls, "save_pin", full)
    with FakeBridge(bridge_cert, "ssl") as bridge:
        write_account(bridge.port, "ssl")
        _, answer, _ = run(monkeypatch, "trust", "--fingerprint", tls.fingerprint(bridge_cert.der))
    assert answer["error"] == "pin_not_saved"
    assert "No space left on device" in str(answer["message"])


# store-password


@pytest.fixture
def stored(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, str, str]]:
    calls: list[tuple[str, str, str]] = []

    def store(service: str, account: str, password: keychain.Secret) -> None:
        calls.append((service, account, password.reveal()))

    monkeypatch.setattr(keychain, "store_password_given", store)
    return calls


@pytest.mark.parametrize("ending", [b"", b"\n", b"\r\n"])
def test_store_password(
    monkeypatch: pytest.MonkeyPatch, stored: list[tuple[str, str, str]], ending: bytes
) -> None:
    write_account(1143)
    status, answer, text = run(monkeypatch, "store-password", stdin=PASSWORD.encode() + ending)
    assert status == cli.EXIT_OK
    assert answer == {"ok": True}
    assert stored == [("bridge_mail_mcp", USER, PASSWORD)]
    assert PASSWORD not in text


@pytest.mark.parametrize(
    ("given", "code"),
    [
        (b"", "no_password"),
        (b"\n", "no_password"),
        (b"x" * (keychain.MAX_PASSWORD_BYTES + 1), "password_invalid"),
        (b"two\nlines", "password_invalid"),
        (b"tab\there", "password_invalid"),
        (b"\xff\xfe", "password_invalid"),
        ("p\u00e4ssword".encode(), "password_invalid"),
    ],
)
def test_store_password_refuses_odd_input(
    monkeypatch: pytest.MonkeyPatch,
    stored: list[tuple[str, str, str]],
    given: bytes,
    code: str,
) -> None:
    write_account(1143)
    status, answer, text = run(monkeypatch, "store-password", stdin=given)
    assert status == cli.EXIT_REFUSED
    assert answer["error"] == code
    assert stored == []
    message = str(answer["message"])
    for fragment in given.decode(errors="ignore").split():
        assert fragment not in message
        assert fragment not in text


def test_store_password_longest_allowed(
    monkeypatch: pytest.MonkeyPatch, stored: list[tuple[str, str, str]]
) -> None:
    write_account(1143)
    longest = b"p" * keychain.MAX_PASSWORD_BYTES
    status, _, _ = run(monkeypatch, "store-password", stdin=longest + b"\n")
    assert status == cli.EXIT_OK
    assert stored[0][2] == longest.decode()


def test_store_password_refuses_a_terminal(
    monkeypatch: pytest.MonkeyPatch, stored: list[tuple[str, str, str]]
) -> None:
    """In Terminal the password would show as it's typed. `setup` is the way there."""
    write_account(1143)
    status, answer, _ = run(monkeypatch, "store-password", stdin=Terminal(PASSWORD.encode()))
    assert status == cli.EXIT_REFUSED
    assert answer["error"] == "needs_app"
    assert "bridge-mail-mcp setup" in str(answer["message"])
    assert stored == []


def test_store_password_needs_an_account(
    monkeypatch: pytest.MonkeyPatch, stored: list[tuple[str, str, str]]
) -> None:
    _, answer, text = run(monkeypatch, "store-password", stdin=PASSWORD.encode())
    assert answer["error"] == "settings_missing"
    assert stored == []
    assert PASSWORD not in text


def test_store_password_keychain_failure(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A real failure from the fake `security`: no password in the answer, stderr or logs."""
    script = tmp_path / "security"
    script.write_text(f"#!/bin/sh\ncat; echo '{PASSWORD}' >&2; exit 51\n", encoding="utf-8")
    script.chmod(0o700)
    monkeypatch.setattr(keychain, "SECURITY", str(script))
    write_account(1143)
    status, answer, text = run(monkeypatch, "store-password", stdin=PASSWORD.encode())
    assert status == cli.EXIT_REFUSED
    assert answer["error"] == "keychain"
    assert "status 51" in str(answer["message"])
    captured = capsys.readouterr()
    for output in (text, captured.out, captured.err):
        assert PASSWORD not in output
        assert PASSWORD.encode().hex() not in output
    logs = paths.log_dir()
    if logs.exists():
        for log in logs.iterdir():
            assert PASSWORD not in log.read_text(encoding="utf-8", errors="ignore")


def test_store_password_passes_the_password_only_on_stdin(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """End to end with a fake `security`: arguments, environment and stdin, as the app runs it."""
    calls, stdin_copy, environment = tmp_path / "calls", tmp_path / "stdin", tmp_path / "env"
    script = tmp_path / "security"
    script.write_text(
        "#!/bin/sh\n"
        f'echo "$*" >> {calls}\n'
        f'if [ "$1" = "-i" ]; then cat > {stdin_copy}; env > {environment}; fi\n'
        f"if [ \"$1\" = find-generic-password ]; then echo '{PASSWORD}'; fi\n"
        "exit 0\n",
        encoding="utf-8",
    )
    script.chmod(0o700)
    monkeypatch.setattr(keychain, "SECURITY", str(script))
    write_account(1143)
    status, _, _ = run(monkeypatch, "store-password", stdin=PASSWORD.encode() + b"\n")
    assert status == cli.EXIT_OK
    assert PASSWORD not in calls.read_text(encoding="utf-8")
    assert PASSWORD not in environment.read_text(encoding="utf-8")
    assert stdin_copy.read_text(encoding="utf-8").endswith(f"-X {PASSWORD.encode().hex()}\n")


def test_an_unexpected_os_error_still_answers_in_json(monkeypatch: pytest.MonkeyPatch) -> None:
    def broken(*_args: object) -> object:
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(setup_flow, "check_results", broken)
    status, answer, _ = run(monkeypatch, "check")
    assert status == cli.EXIT_REFUSED
    assert answer == {
        "ok": False,
        "error": "failed",
        "message": "It didn't work (Permission denied).",
    }


def test_any_other_error_answers_without_its_text(monkeypatch: pytest.MonkeyPatch) -> None:
    def broken(*_args: object) -> object:
        raise RuntimeError(f"something holding {PASSWORD}")

    monkeypatch.setattr(setup_flow, "check_results", broken)
    status, answer, text = run(monkeypatch, "check")
    assert status == cli.EXIT_REFUSED
    assert answer["error"] == "failed"
    assert PASSWORD not in text


# repair


def test_repair_replaces_an_invalid_file_and_keeps_the_account(
    monkeypatch: pytest.MonkeyPatch, home: Path
) -> None:
    write_account(1143)
    path = paths.settings_path()
    document = json.loads(path.read_text(encoding="utf-8"))
    document["profile"] = "everything"
    broken = json.dumps(document)
    path.write_text(broken, encoding="utf-8")
    status, answer, _ = run(monkeypatch, "repair")
    assert status == cli.EXIT_OK
    assert answer["ok"] is True
    assert answer["kept_account"] is True
    backup = answer["backup"]
    assert isinstance(backup, str)
    assert backup.startswith("settings.json.invalid-")
    assert "/" not in backup
    assert (home / backup).read_text(encoding="utf-8") == broken
    loaded = load(path)
    assert loaded.valid
    assert loaded.settings.kill_switch is True
    assert loaded.settings.profile == "read_only"
    assert loaded.settings.account is not None
    assert loaded.settings.account.bridge_user == USER


def test_repair_of_a_valid_file_only_pauses(monkeypatch: pytest.MonkeyPatch) -> None:
    write_account(1143)
    save(paths.settings_path(), replace(load(paths.settings_path()).settings, profile="organize"))
    status, answer, _ = run(monkeypatch, "repair")
    assert status == cli.EXIT_OK
    assert answer == {"ok": True, "backup": None, "kept_account": False, "nothing_readable": False}
    loaded = load(paths.settings_path())
    assert loaded.settings.kill_switch is True
    assert loaded.settings.profile == "organize"


def test_repair_without_a_file_makes_a_paused_one(monkeypatch: pytest.MonkeyPatch) -> None:
    status, answer, _ = run(monkeypatch, "repair")
    assert status == cli.EXIT_OK
    assert answer["backup"] is None
    assert load(paths.settings_path()).settings.kill_switch is True


def test_repair_that_cant_back_up_changes_nothing(
    monkeypatch: pytest.MonkeyPatch, home: Path
) -> None:
    home.mkdir(parents=True, exist_ok=True)
    paths.settings_path().write_text("{broken", encoding="utf-8")

    def no_space(_path: Path) -> Path:
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(repair, "back_up", no_space)
    status, answer, _ = run(monkeypatch, "repair")
    assert status == cli.EXIT_REFUSED
    assert answer["error"] == "backup_failed"
    assert "No space left on device" in str(answer["message"])
    assert paths.settings_path().read_text(encoding="utf-8") == "{broken"


def test_repair_that_cant_save_says_so(monkeypatch: pytest.MonkeyPatch, home: Path) -> None:
    home.mkdir(parents=True, exist_ok=True)

    def refuse(_path: Path, _settings: object) -> None:
        raise SettingsError("Not saved, because the result would be invalid: test")

    monkeypatch.setattr(repair, "save", refuse)
    status, answer, _ = run(monkeypatch, "repair")
    assert status == cli.EXIT_REFUSED
    assert answer["error"] == "not_saved"
    assert "Not saved" in str(answer["message"])


# folders


class _ListingMailbox:
    def __init__(self, listed: list[imap.Folder]) -> None:
        self.listed = listed

    def __enter__(self) -> "_ListingMailbox":
        return self

    def __exit__(self, *_exc: object) -> None:
        return None

    def folders(self) -> list[imap.Folder]:
        return self.listed


def _folder(name: str, *flags: str) -> imap.Folder:
    return imap.Folder(name=name, delimiter="/", flags=flags, special_use=None)


@pytest.fixture
def listing(monkeypatch: pytest.MonkeyPatch, bridge_cert: BridgeCertificate) -> list[object]:
    """Settings with an account, a trusted certificate, a stored password, and a fake Bridge."""
    write_account(1143)
    paths.ensure_data_dir()
    setup_flow.save_trusted_pin(paths.bridge_cert_path(), bridge_cert.der)
    monkeypatch.setattr(
        keychain, "read_password", lambda _service, _account: keychain.Secret(PASSWORD)
    )
    reads: list[object] = []
    listed = [
        _folder("INBOX", "\\hasnochildren"),
        _folder("Folders", "\\noselect"),
        _folder("Folders/Personal"),
        _folder("All Mail", "\\all"),
        _folder("Starred", "\\flagged"),
        _folder("Labels/Family"),
    ]

    def connect(
        _account: Account, pinned: bytes, password: keychain.Secret, *, read: object
    ) -> _ListingMailbox:
        assert pinned == bridge_cert.der
        assert password.reveal() == PASSWORD
        reads.append(read)
        return _ListingMailbox(listed)

    monkeypatch.setattr(imap.Mailbox, "connect", connect)
    return reads


def test_folders_lists_every_folder_with_what_each_mode_does(
    monkeypatch: pytest.MonkeyPatch, listing: list[object]
) -> None:
    status, answer, text = run(monkeypatch, "folders")
    assert status == cli.EXIT_OK
    assert listing == [None], "the user's own list shows every folder"
    assert answer == {
        "ok": True,
        "more": False,
        "folders": [
            {"name": "INBOX", "selectable": True, "in_all_except": True, "in_only": True},
            {"name": "Folders", "selectable": False, "in_all_except": True, "in_only": True},
            {
                "name": "Folders/Personal",
                "selectable": True,
                "in_all_except": True,
                "in_only": True,
            },
            {"name": "All Mail", "selectable": True, "in_all_except": False, "in_only": False},
            {"name": "Starred", "selectable": True, "in_all_except": False, "in_only": True},
            {"name": "Labels/Family", "selectable": True, "in_all_except": False, "in_only": True},
        ],
    }
    assert PASSWORD not in text


def test_folders_works_while_paused(monkeypatch: pytest.MonkeyPatch, listing: list[object]) -> None:
    settings = load(paths.settings_path()).settings
    save(paths.settings_path(), replace(settings, kill_switch=True))
    status, answer, _ = run(monkeypatch, "folders")
    assert status == cli.EXIT_OK
    assert answer["ok"] is True


def test_folders_stops_at_the_count_limit(
    monkeypatch: pytest.MonkeyPatch, listing: list[object]
) -> None:
    del listing
    monkeypatch.setattr(app_commands, "MAX_LISTED_FOLDERS", 3)
    many = [_folder(f"Folders/F{number}") for number in range(4)]
    monkeypatch.setattr(imap.Mailbox, "connect", lambda *_args, **_kwargs: _ListingMailbox(many))
    _, answer, _ = run(monkeypatch, "folders")
    assert answer["more"] is True
    assert len(answer["folders"]) == 3  # type: ignore[arg-type]


def test_folders_answer_fits_what_the_app_reads(
    monkeypatch: pytest.MonkeyPatch, listing: list[object]
) -> None:
    """The app reads at most 64 KiB of an answer, so a long list stops short of that."""
    del listing
    many = [_folder("Folders/" + "\u00e9" * 200 + str(number)) for number in range(2000)]
    monkeypatch.setattr(imap.Mailbox, "connect", lambda *_args, **_kwargs: _ListingMailbox(many))
    _, answer, text = run(monkeypatch, "folders")
    assert len(text.encode()) < 64 * 1024
    assert answer["more"] is True
    assert answer["folders"]


def test_folders_exactly_at_the_count_limit_is_complete(
    monkeypatch: pytest.MonkeyPatch, listing: list[object]
) -> None:
    del listing
    monkeypatch.setattr(app_commands, "MAX_LISTED_FOLDERS", 2)
    two = [_folder("Folders/A"), _folder("Folders/B")]
    monkeypatch.setattr(imap.Mailbox, "connect", lambda *_args, **_kwargs: _ListingMailbox(two))
    _, answer, _ = run(monkeypatch, "folders")
    assert answer["more"] is False
    assert len(answer["folders"]) == 2  # type: ignore[arg-type]


def test_folders_leaves_out_a_name_that_isnt_text(
    monkeypatch: pytest.MonkeyPatch, listing: list[object]
) -> None:
    del listing
    odd = [_folder("Folders/A\ud83dB"), _folder("Folders/Fine")]
    monkeypatch.setattr(imap.Mailbox, "connect", lambda *_args, **_kwargs: _ListingMailbox(odd))
    status, answer, _ = run(monkeypatch, "folders")
    assert status == cli.EXIT_OK
    assert [folder["name"] for folder in answer["folders"]] == ["Folders/Fine"]  # type: ignore[attr-defined]
    assert answer["more"] is True, "the app is told the list is incomplete"


def test_folders_needs_a_trusted_certificate(monkeypatch: pytest.MonkeyPatch) -> None:
    write_account(1143)
    status, answer, _ = run(monkeypatch, "folders")
    assert status == cli.EXIT_REFUSED
    assert answer["error"] == "not_trusted"


def test_folders_needs_an_account(monkeypatch: pytest.MonkeyPatch) -> None:
    _, answer, _ = run(monkeypatch, "folders")
    assert answer["error"] == "settings_missing"


@pytest.mark.parametrize(
    ("raised", "code"),
    [
        (tls.BridgeUnreachableError("Bridge isn't running."), "bridge_unreachable"),
        (imap.LoginRejectedError(imap.LOGIN_REJECTED), "bridge_refused"),
        (tls.PinMismatchError("AA", "BB"), "not_trusted"),
    ],
)
def test_folders_when_bridge_says_no(
    monkeypatch: pytest.MonkeyPatch, listing: list[object], raised: Exception, code: str
) -> None:
    del listing

    def refuse(*_args: object, **_kwargs: object) -> None:
        raise raised

    monkeypatch.setattr(imap.Mailbox, "connect", refuse)
    status, answer, _ = run(monkeypatch, "folders")
    assert status == cli.EXIT_REFUSED
    assert answer["error"] == code
    assert answer["message"] == str(raised)


def test_folders_when_the_password_is_missing(
    monkeypatch: pytest.MonkeyPatch, listing: list[object]
) -> None:
    del listing

    def missing(_service: str, _account: str) -> keychain.Secret:
        raise keychain.KeychainError("The Bridge password isn't in the Keychain.")

    monkeypatch.setattr(keychain, "read_password", missing)
    _, answer, _ = run(monkeypatch, "folders")
    assert answer["error"] == "keychain"
