import json
import sys
from dataclasses import replace
from pathlib import Path

import pytest

from bridge_mail_mcp import cli, keychain, setup_flow, tls
from bridge_mail_mcp.settings import DEFAULT_SETTINGS, Account, SettingsError, load, save
from bridge_mail_mcp.setup_flow import Console, SetupError
from tests.fakebridge import BridgeCertificate, FakeBridge

USER = "user@example.test"


class Script:
    """Answers questions from a list and keeps everything said."""

    def __init__(self, *answers: str) -> None:
        self.answers = list(answers)
        self.prompts: list[str] = []
        self.said: list[str] = []

    def ask(self, prompt: str) -> str:
        self.prompts.append(prompt)
        if not self.answers:
            raise EOFError
        return self.answers.pop(0)

    @property
    def console(self) -> Console:
        return Console(ask=self.ask, say=self.said.append)

    @property
    def text(self) -> str:
        return "\n".join(self.said)


class FakeKeychain:
    def __init__(self, stored: bool = False) -> None:
        self.stored = stored
        self.store_calls: list[tuple[str, str]] = []

    def has_password(self, service: str, account: str) -> bool:
        return self.stored

    def read_password(self, service: str, account: str) -> keychain.Secret:
        return keychain.Secret("fake-bridge-pw")  # gitleaks:allow - synthetic

    def store_password(self, service: str, account: str) -> None:
        self.store_calls.append((service, account))
        self.stored = True


@pytest.fixture
def keys(monkeypatch: pytest.MonkeyPatch) -> FakeKeychain:
    fake = FakeKeychain()
    monkeypatch.setattr(keychain, "has_password", fake.has_password)
    monkeypatch.setattr(keychain, "read_password", fake.read_password)
    monkeypatch.setattr(keychain, "store_password", fake.store_password)
    return fake


@pytest.fixture
def files(tmp_path: Path) -> tuple[Path, Path]:
    home = tmp_path / "home"
    home.mkdir(mode=0o700)
    return home / "settings.json", home / "bridge-cert.pem"


def account(port: int, security: str = "starttls") -> Account:
    return Account(USER, "127.0.0.1", port, security)  # type: ignore[arg-type]


# setup


def test_fresh_setup_saves_each_part(
    files: tuple[Path, Path], keys: FakeKeychain, bridge_cert: BridgeCertificate
) -> None:
    settings_file, pin = files
    with FakeBridge(bridge_cert, "ssl") as bridge:
        script = Script(USER, "", str(bridge.port), "ssl", "yes")
        assert setup_flow.setup(script.console, settings_file, pin) is True
    loaded = load(settings_file)
    assert loaded.problem is None
    assert loaded.settings.profile == "read_only"
    assert loaded.settings.account == account(bridge.port, "ssl")
    assert keys.store_calls == [("bridge_mail_mcp", USER)]
    assert tls.load_pin(pin) == bridge_cert.der
    assert tls.fingerprint(bridge_cert.der) in script.text
    assert "start read-only" in script.text
    assert "export its TLS certificate" in script.text
    assert script.text.endswith("Next, run: bridge-mail-mcp check")


def test_setup_keeps_other_settings_and_offers_defaults(
    files: tuple[Path, Path], keys: FakeKeychain, bridge_cert: BridgeCertificate
) -> None:
    settings_file, pin = files
    with FakeBridge(bridge_cert, "starttls") as bridge:
        save(
            settings_file,
            replace(DEFAULT_SETTINGS, profile="organize", account=account(bridge.port)),
        )
        keys.stored = True
        script = Script("", "", "", "", "n", "yes")
        assert setup_flow.setup(script.console, settings_file, pin) is True
    assert load(settings_file).settings.profile == "organize"
    assert f"Bridge username [{USER}]: " in script.prompts
    assert f"IMAP port [{bridge.port}]: " in script.prompts
    assert "Account details saved. Your other settings were kept." in script.said
    assert "Kept the stored password." in script.said
    assert keys.store_calls == []


def test_replacing_a_stored_password(
    files: tuple[Path, Path], keys: FakeKeychain, monkeypatch: pytest.MonkeyPatch
) -> None:
    keys.stored = True
    monkeypatch.setattr(setup_flow, "_pin", lambda *_args: True)
    script = Script(USER, "", "", "", "y")
    assert setup_flow.setup(script.console, *files) is True
    assert keys.store_calls == [("bridge_mail_mcp", USER)]
    assert "macOS asks for it twice" in script.text


def test_no_answer_about_replacing_the_password_cancels(
    files: tuple[Path, Path], keys: FakeKeychain
) -> None:
    keys.stored = True
    with pytest.raises(SetupError, match="Setup was cancelled"):
        setup_flow.setup(Script(USER, "", "", "").console, *files)
    assert keys.store_calls == []
    assert not files[1].exists()


def test_invalid_settings_stop_setup_before_any_question(
    files: tuple[Path, Path], keys: FakeKeychain
) -> None:
    settings_file, pin = files
    settings_file.write_text("{oops", encoding="utf-8")
    script = Script()
    with pytest.raises(SetupError, match="settings file is invalid"):
        setup_flow.setup(script.console, settings_file, pin)
    assert script.prompts == []
    assert settings_file.read_text(encoding="utf-8") == "{oops"


@pytest.mark.parametrize(
    ("answers", "complaint"),
    [
        (["", USER], "Enter the username"),
        (["a\nb", USER], "doesn't look like a Bridge username"),
        (["x" * 321, USER], "doesn't look like a Bridge username"),
    ],
)
def test_username_is_checked(
    files: tuple[Path, Path],
    keys: FakeKeychain,
    monkeypatch: pytest.MonkeyPatch,
    answers: list[str],
    complaint: str,
) -> None:
    monkeypatch.setattr(setup_flow, "_pin", lambda *_args: True)
    script = Script(*answers, "", "", "")
    setup_flow.setup(script.console, *files)
    assert any(complaint in line for line in script.said)
    assert load(files[0]).settings.account == account(1143)


def test_host_port_and_security_are_checked(
    files: tuple[Path, Path], keys: FakeKeychain, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(setup_flow, "_pin", lambda *_args: True)
    script = Script(USER, "10.0.0.5", "localhost", "::1", "abc", "70000", "1025", "tls", "SSL")
    setup_flow.setup(script.console, *files)
    assert script.text.count("The host must be this Mac") == 2
    assert script.text.count("Enter the port number") == 2
    assert "Enter starttls or ssl" in script.text
    saved = load(files[0]).settings.account
    assert saved == Account(USER, "::1", 1025, "ssl")


def test_too_many_tries(files: tuple[Path, Path], keys: FakeKeychain) -> None:
    script = Script(*[""] * setup_flow.MAX_ATTEMPTS)
    with pytest.raises(SetupError, match="Too many tries"):
        setup_flow.setup(script.console, *files)
    assert not files[0].exists()


def test_cancelled_setup_changes_nothing(files: tuple[Path, Path], keys: FakeKeychain) -> None:
    with pytest.raises(SetupError, match="cancelled"):
        setup_flow.setup(Script(USER).console, *files)
    assert not files[0].exists()


def test_settings_write_failure(
    files: tuple[Path, Path], keys: FakeKeychain, monkeypatch: pytest.MonkeyPatch
) -> None:
    def full_disk(*_args: object) -> None:
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(setup_flow, "save", full_disk)
    with pytest.raises(SetupError, match="No space left"):
        setup_flow.setup(Script(USER, "", "", "").console, *files)


def test_settings_validation_failure(
    files: tuple[Path, Path], keys: FakeKeychain, monkeypatch: pytest.MonkeyPatch
) -> None:
    def invalid(*_args: object) -> None:
        raise SettingsError("account.bridge_user: too long")

    monkeypatch.setattr(setup_flow, "save", invalid)
    with pytest.raises(SetupError, match="too long"):
        setup_flow.setup(Script(USER, "", "", "").console, *files)


# The certificate step


def test_declining_the_certificate_pins_nothing(
    files: tuple[Path, Path], keys: FakeKeychain, bridge_cert: BridgeCertificate
) -> None:
    settings_file, pin = files
    with FakeBridge(bridge_cert, "starttls") as bridge:
        script = Script(USER, "", str(bridge.port), "", "sure")
        assert setup_flow.setup(script.console, settings_file, pin) is False
    assert not pin.exists()
    assert "wasn't trusted" in script.text
    assert load(settings_file).settings.account is not None  # earlier answers kept


@pytest.mark.parametrize("answer", ["y", "Y", "yes please", "yess", "no", "sure"])
def test_only_the_word_yes_trusts_a_certificate(
    files: tuple[Path, Path],
    bridge_cert: BridgeCertificate,
    other_cert: BridgeCertificate,
    answer: str,
) -> None:
    settings_file, pin = files
    tls.save_pin(pin, other_cert.der)
    with FakeBridge(bridge_cert, "starttls") as bridge:
        save(settings_file, replace(DEFAULT_SETTINGS, account=account(bridge.port)))
        assert setup_flow.repin(Script(answer).console, settings_file, pin) is False
    assert tls.load_pin(pin) == other_cert.der


@pytest.mark.parametrize("answer", ["yes", " YES ", "Yes"])
def test_yes_in_any_case_trusts_a_certificate(
    files: tuple[Path, Path], bridge_cert: BridgeCertificate, answer: str
) -> None:
    settings_file, pin = files
    with FakeBridge(bridge_cert, "starttls") as bridge:
        save(settings_file, replace(DEFAULT_SETTINGS, account=account(bridge.port)))
        assert setup_flow.repin(Script(answer).console, settings_file, pin) is True
    assert tls.load_pin(pin) == bridge_cert.der


def test_typed_ahead_input_is_thrown_away_before_the_certificate_question(
    files: tuple[Path, Path], bridge_cert: BridgeCertificate
) -> None:
    settings_file, pin = files
    events: list[str] = []
    script = Script("yes")

    def ask(prompt: str) -> str:
        events.append("ask")
        return script.ask(prompt)

    console = Console(ask=ask, say=script.said.append, flush=lambda: events.append("flush"))
    with FakeBridge(bridge_cert, "starttls") as bridge:
        save(settings_file, replace(DEFAULT_SETTINGS, account=account(bridge.port)))
        assert setup_flow.repin(console, settings_file, pin) is True
    assert events == ["flush", "ask"]
    assert "export its TLS certificate" in script.text


def test_flushing_a_terminal_that_isnt_there_is_harmless(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(sys, "stdin", None)
    setup_flow._flush_terminal()
    assert setup_flow.terminal().flush is setup_flow._flush_terminal


def test_no_answer_to_the_certificate_question_is_no(
    files: tuple[Path, Path], keys: FakeKeychain, bridge_cert: BridgeCertificate
) -> None:
    with FakeBridge(bridge_cert, "starttls") as bridge:
        script = Script(USER, "", str(bridge.port), "")
        assert setup_flow.setup(script.console, *files) is False
    assert not files[1].exists()


def test_unreachable_bridge_keeps_the_rest(
    files: tuple[Path, Path], keys: FakeKeychain, monkeypatch: pytest.MonkeyPatch
) -> None:
    def unreachable(*_args: object) -> bytes:
        raise tls.BridgeUnreachableError("Can't reach Proton Mail Bridge")

    monkeypatch.setattr(tls, "fetch_certificate", unreachable)
    script = Script(USER, "", "", "")
    assert setup_flow.setup(script.console, *files) is False
    assert "setup --repin" in script.text
    assert load(files[0]).settings.account is not None
    assert keys.store_calls


def test_same_certificate_is_not_asked_again(
    files: tuple[Path, Path], keys: FakeKeychain, bridge_cert: BridgeCertificate
) -> None:
    settings_file, pin = files
    tls.save_pin(pin, bridge_cert.der)
    with FakeBridge(bridge_cert, "starttls") as bridge:
        save(settings_file, replace(DEFAULT_SETTINGS, account=account(bridge.port)))
        script = Script()
        assert setup_flow.repin(script.console, settings_file, pin) is True
    assert "already trusted" in script.text
    assert script.prompts == []


def test_repin_shows_old_and_new(
    files: tuple[Path, Path],
    bridge_cert: BridgeCertificate,
    other_cert: BridgeCertificate,
) -> None:
    settings_file, pin = files
    tls.save_pin(pin, other_cert.der)
    with FakeBridge(bridge_cert, "starttls") as bridge:
        save(settings_file, replace(DEFAULT_SETTINGS, account=account(bridge.port)))
        script = Script("yes")
        assert setup_flow.repin(script.console, settings_file, pin) is True
    assert tls.fingerprint(other_cert.der) in script.text
    assert tls.fingerprint(bridge_cert.der) in script.text
    assert "different from the certificate you trusted before" in script.text
    assert tls.load_pin(pin) == bridge_cert.der


def test_repin_declined_keeps_the_old_pin(
    files: tuple[Path, Path],
    bridge_cert: BridgeCertificate,
    other_cert: BridgeCertificate,
) -> None:
    settings_file, pin = files
    tls.save_pin(pin, other_cert.der)
    with FakeBridge(bridge_cert, "starttls") as bridge:
        save(settings_file, replace(DEFAULT_SETTINGS, account=account(bridge.port)))
        assert setup_flow.repin(Script("no").console, settings_file, pin) is False
    assert tls.load_pin(pin) == other_cert.der


def test_unreadable_pin_is_replaced_after_yes(
    files: tuple[Path, Path], bridge_cert: BridgeCertificate
) -> None:
    settings_file, pin = files
    pin.write_text("garbage", encoding="utf-8")
    with FakeBridge(bridge_cert, "starttls") as bridge:
        save(settings_file, replace(DEFAULT_SETTINGS, account=account(bridge.port)))
        script = Script("yes")
        assert setup_flow.repin(script.console, settings_file, pin) is True
    assert "a certificate was trusted before, but its file can't be used" in script.text
    assert "Run: bridge-mail-mcp setup --repin" not in script.text
    assert tls.load_pin(pin) == bridge_cert.der


def test_pin_write_failure(
    files: tuple[Path, Path], bridge_cert: BridgeCertificate, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings_file, pin = files

    def full_disk(*_args: object) -> None:
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(tls, "save_pin", full_disk)
    with FakeBridge(bridge_cert, "starttls") as bridge:
        save(settings_file, replace(DEFAULT_SETTINGS, account=account(bridge.port)))
        with pytest.raises(SetupError, match="Couldn't save the certificate"):
            setup_flow.repin(Script("yes").console, settings_file, pin)


def test_repin_needs_an_account(files: tuple[Path, Path]) -> None:
    save(files[0], DEFAULT_SETTINGS)
    with pytest.raises(SetupError, match="isn't set up yet"):
        setup_flow.repin(Script().console, *files)


# check


def lines(script: Script) -> list[str]:
    return [line.split(":")[0] for line in script.said]


def test_check_without_settings(files: tuple[Path, Path]) -> None:
    script = Script()
    assert setup_flow.check(script.console, *files) is False
    assert script.said == ["FIX   Settings: No settings file yet. Run: bridge-mail-mcp setup"]


def test_check_with_invalid_settings(files: tuple[Path, Path]) -> None:
    files[0].write_text("{", encoding="utf-8")
    script = Script()
    assert setup_flow.check(script.console, *files) is False
    assert "settings show" in script.text


def test_check_without_account(files: tuple[Path, Path]) -> None:
    save(files[0], DEFAULT_SETTINGS)
    script = Script()
    assert setup_flow.check(script.console, *files) is False
    assert "No account details yet" in script.text


def test_check_all_ok(
    files: tuple[Path, Path], keys: FakeKeychain, bridge_cert: BridgeCertificate
) -> None:
    settings_file, pin = files
    keys.stored = True
    tls.save_pin(pin, bridge_cert.der)
    with FakeBridge(bridge_cert, "starttls", imap=True) as bridge:
        save(settings_file, replace(DEFAULT_SETTINGS, account=account(bridge.port)))
        script = Script()
        assert setup_flow.check(script.console, settings_file, pin) is True
    assert script.said == [
        "OK    Settings",
        "OK    Keychain password",
        "OK    Pinned certificate",
        "OK    Bridge reachable",
        "OK    Certificate matches the pin",
        "OK    Bridge accepts the login",
    ]
    assert [line.split()[1] for line in bridge.after_tls][-1] == b"LOGOUT"


def test_check_without_a_password_skips_the_login(
    files: tuple[Path, Path], keys: FakeKeychain, bridge_cert: BridgeCertificate
) -> None:
    settings_file, pin = files
    tls.save_pin(pin, bridge_cert.der)
    with FakeBridge(bridge_cert, "starttls", imap=True) as bridge:
        save(settings_file, replace(DEFAULT_SETTINGS, account=account(bridge.port)))
        script = Script()
        assert setup_flow.check(script.console, settings_file, pin) is False
    assert script.said[-1] == "OK    Certificate matches the pin"
    assert bridge.after_tls == []


def test_check_reports_a_rejected_login(
    files: tuple[Path, Path], keys: FakeKeychain, bridge_cert: BridgeCertificate
) -> None:
    settings_file, pin = files
    keys.stored = True
    tls.save_pin(pin, bridge_cert.der)
    with FakeBridge(bridge_cert, "starttls", imap=True, accept_login=False) as bridge:
        save(settings_file, replace(DEFAULT_SETTINGS, account=account(bridge.port)))
        script = Script()
        assert setup_flow.check(script.console, settings_file, pin) is False
    assert script.said[-1].startswith("FIX   Bridge accepts the login: Bridge rejected")


def test_check_paused_is_ok_with_a_note(
    files: tuple[Path, Path], keys: FakeKeychain, bridge_cert: BridgeCertificate
) -> None:
    settings_file, pin = files
    keys.stored = True
    tls.save_pin(pin, bridge_cert.der)
    with FakeBridge(bridge_cert, "starttls", imap=True) as bridge:
        save(
            settings_file,
            replace(DEFAULT_SETTINGS, kill_switch=True, account=account(bridge.port)),
        )
        script = Script()
        assert setup_flow.check(script.console, settings_file, pin) is True
    assert script.said[0].startswith("OK    Settings (paused")


def test_check_reports_each_problem(
    files: tuple[Path, Path],
    keys: FakeKeychain,
    bridge_cert: BridgeCertificate,
    other_cert: BridgeCertificate,
) -> None:
    settings_file, pin = files
    tls.save_pin(pin, other_cert.der)
    with FakeBridge(bridge_cert, "starttls") as bridge:
        save(settings_file, replace(DEFAULT_SETTINGS, account=account(bridge.port)))
        script = Script()
        assert setup_flow.check(script.console, settings_file, pin) is False
    assert script.said[1] == (
        "FIX   Keychain password: The Bridge password isn't in the Keychain. "
        "Run: bridge-mail-mcp setup"
    )
    assert script.said[-1].startswith(
        "FIX   Certificate matches the pin: Bridge's certificate changed"
    )


def test_check_without_pin_or_bridge(
    files: tuple[Path, Path], keys: FakeKeychain, monkeypatch: pytest.MonkeyPatch
) -> None:
    def unreachable(*_args: object) -> bytes:
        raise tls.BridgeUnreachableError("Can't reach Proton Mail Bridge")

    def locked(*_args: object) -> bool:
        raise keychain.KeychainError("The Keychain didn't answer in time")

    monkeypatch.setattr(tls, "fetch_certificate", unreachable)
    monkeypatch.setattr(keychain, "has_password", locked)
    save(files[0], replace(DEFAULT_SETTINGS, account=account(1143)))
    script = Script()
    assert setup_flow.check(script.console, *files) is False
    assert script.said == [
        "OK    Settings",
        "FIX   Keychain password: The Keychain didn't answer in time",
        "FIX   Pinned certificate: No pinned certificate for Bridge yet. "
        "Run: bridge-mail-mcp setup",
        "FIX   Bridge reachable: Can't reach Proton Mail Bridge",
    ]


def test_check_without_pin_but_bridge_reachable(
    files: tuple[Path, Path], keys: FakeKeychain, bridge_cert: BridgeCertificate
) -> None:
    settings_file, pin = files
    keys.stored = True
    with FakeBridge(bridge_cert, "starttls") as bridge:
        save(settings_file, replace(DEFAULT_SETTINGS, account=account(bridge.port)))
        script = Script()
        assert setup_flow.check(script.console, settings_file, pin) is False
    assert script.said[-1] == "OK    Bridge reachable"
    assert script.said[-2].startswith("FIX   Pinned certificate")


# client-config


def test_client_config_prints_this_install(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    (tmp_path / "bin").mkdir()
    (tmp_path / "bin" / "bridge-mail-mcp").write_text("", encoding="utf-8")
    monkeypatch.setattr(sys, "prefix", str(tmp_path))
    script = Script()
    setup_flow.client_config(script.console)
    config = json.loads(script.text)
    assert config == {
        "mcpServers": {
            "bridge-mail-mcp": {
                "command": str(tmp_path / "bin" / "bridge-mail-mcp"),
                "args": ["serve"],
            }
        }
    }


@pytest.mark.xfail(strict=True, reason="the serve command arrives in M1 step 8")
def test_client_config_runs_a_real_command(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """The block users paste must start a command that exists. Remove the xfail in step 8."""
    (tmp_path / "bin").mkdir()
    (tmp_path / "bin" / "bridge-mail-mcp").write_text("", encoding="utf-8")
    monkeypatch.setattr(sys, "prefix", str(tmp_path))
    script = Script()
    setup_flow.client_config(script.console)
    args = json.loads(script.text)["mcpServers"]["bridge-mail-mcp"]["args"]
    cli.build_parser().parse_args(args)


def test_client_config_without_an_install(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(sys, "prefix", str(tmp_path))
    with pytest.raises(SetupError, match="Couldn't find the installed command"):
        setup_flow.client_config(Script().console)


# The command line


@pytest.mark.usefixtures("data_home")
def test_cli_setup_needs_a_terminal(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sys.stdin, "isatty", lambda: False)
    assert cli.main(["setup"]) == cli.EXIT_REFUSED
    assert "run it in Terminal" in capsys.readouterr().err


@pytest.mark.usefixtures("data_home")
@pytest.mark.parametrize(("argv", "flow"), [(["setup"], "setup"), (["setup", "--repin"], "repin")])
def test_cli_setup_runs_the_flow(
    monkeypatch: pytest.MonkeyPatch, argv: list[str], flow: str
) -> None:
    calls: list[str] = []

    def done(*_args: object) -> bool:
        calls.append(flow)
        return True

    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(setup_flow, flow, done)
    assert cli.main(argv) == cli.EXIT_OK
    monkeypatch.setattr(setup_flow, flow, lambda *_args: False)
    assert cli.main(argv) == cli.EXIT_REFUSED
    assert calls == [flow]


@pytest.mark.usefixtures("data_home")
def test_cli_check_exit_status(capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["check"]) == cli.EXIT_REFUSED
    assert "FIX   Settings" in capsys.readouterr().out


@pytest.mark.usefixtures("data_home")
def test_cli_check_ok(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(setup_flow, "check", lambda *_args: True)
    assert cli.main(["check"]) == cli.EXIT_OK


def test_cli_client_config(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    (tmp_path / "bin").mkdir()
    (tmp_path / "bin" / "bridge-mail-mcp").write_text("", encoding="utf-8")
    monkeypatch.setattr(sys, "prefix", str(tmp_path))
    assert cli.main(["client-config"]) == cli.EXIT_OK


@pytest.mark.usefixtures("data_home")
def test_cli_stopped_with_control_c(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def interrupted(*_args: object) -> bool:
        raise KeyboardInterrupt

    monkeypatch.setattr(setup_flow, "check", interrupted)
    assert cli.main(["check"]) == cli.EXIT_REFUSED
    assert "Stopped. Anything already saved was kept." in capsys.readouterr().err


@pytest.mark.usefixtures("data_home")
def test_cli_keychain_errors_are_plain(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def broken(*_args: object) -> bool:
        raise keychain.KeychainError("The Keychain couldn't save the Bridge password")

    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(setup_flow, "setup", broken)
    assert cli.main(["setup"]) == cli.EXIT_REFUSED
    assert capsys.readouterr().err.strip() == "The Keychain couldn't save the Bridge password"


def test_terminal_console_uses_input_and_print() -> None:
    console = setup_flow.terminal()
    assert console.ask is input
    assert console.say is print
