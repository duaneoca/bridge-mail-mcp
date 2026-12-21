import pickle
import sys
from pathlib import Path

import pytest

from bridge_mail_mcp import keychain
from bridge_mail_mcp.keychain import KeychainError, PasswordMissingError, Secret

PASSWORD = "canary-Br1dge-passw0rd"  # gitleaks:allow - synthetic test value


def fake_security(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, body: str) -> Path:
    """Replace /usr/bin/security with a script. Its arguments are recorded, one per line."""
    record = tmp_path / "arguments"
    script = tmp_path / "security"
    script.write_text(
        f'#!/bin/sh\nfor a in "$@"; do echo "$a"; done > {record}\n{body}\n', encoding="utf-8"
    )
    script.chmod(0o700)
    monkeypatch.setattr(keychain, "SECURITY", str(script))
    return record


def test_store_lets_security_prompt_and_never_passes_the_password(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    record = fake_security(tmp_path, monkeypatch, "exit 0")
    keychain.store_password("bridge_mail_mcp", "user@example.test")
    arguments = record.read_text(encoding="utf-8").splitlines()
    assert arguments == [
        "add-generic-password",
        "-U",
        "-s",
        "bridge_mail_mcp",
        "-a",
        "user@example.test",
        "-w",
    ]


def test_store_failure_is_plain(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake_security(tmp_path, monkeypatch, "exit 51")
    with pytest.raises(KeychainError, match=r"couldn.t save the Bridge password .* status 51"):
        keychain.store_password("bridge_mail_mcp", "user@example.test")


def test_missing_security_program(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(keychain, "SECURITY", str(tmp_path / "nowhere"))
    with pytest.raises(KeychainError, match="Couldn't run"):
        keychain.store_password("bridge_mail_mcp", "user@example.test")
    with pytest.raises(KeychainError, match="Couldn't run"):
        keychain.has_password("bridge_mail_mcp", "user@example.test")


@pytest.mark.parametrize(("status", "expected"), [(0, True), (44, False)])
def test_has_password(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, status: int, expected: bool
) -> None:
    record = fake_security(tmp_path, monkeypatch, f"echo attributes; exit {status}")
    assert keychain.has_password("svc", "user@example.test") is expected
    assert "-w" not in record.read_text(encoding="utf-8").splitlines()


def test_has_password_other_failure(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake_security(tmp_path, monkeypatch, "exit 36")
    with pytest.raises(KeychainError, match="couldn't look up"):
        keychain.has_password("svc", "user@example.test")


def test_read_password_returns_a_secret(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake_security(tmp_path, monkeypatch, f"echo '{PASSWORD}'")
    secret = keychain.read_password("svc", "user@example.test")
    assert secret.reveal() == PASSWORD
    assert PASSWORD not in repr(secret)
    assert PASSWORD not in str(secret)
    assert PASSWORD not in f"{secret}"
    with pytest.raises(TypeError):
        pickle.dumps(secret)


def test_read_keeps_trailing_spaces_but_not_the_newline(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_security(tmp_path, monkeypatch, "printf ' pw \\n'")
    assert keychain.read_password("svc", "u").reveal() == " pw "


@pytest.mark.parametrize(
    ("body", "error", "message"),
    [
        ("exit 44", PasswordMissingError, "isn't in the Keychain"),
        ("printf ''", PasswordMissingError, "isn't in the Keychain"),
        (f"echo '{PASSWORD}'; exit 1", KeychainError, "couldn't read"),
        ("printf '\\377\\376'", KeychainError, "isn't readable text"),
    ],
)
def test_read_failures_never_show_the_password(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    body: str,
    error: type[Exception],
    message: str,
) -> None:
    fake_security(tmp_path, monkeypatch, body)
    with pytest.raises(error, match=message) as raised:
        keychain.read_password("svc", "user@example.test")
    assert PASSWORD not in str(raised.value)
    assert raised.value.__cause__ is None or PASSWORD not in repr(raised.value.__cause__)
    assert raised.value.__context__ is None  # a decode error would hold the password bytes


def test_a_hung_keychain_times_out_without_keeping_output(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_security(tmp_path, monkeypatch, f"echo '{PASSWORD}'; sleep 5")
    monkeypatch.setattr(keychain, "TIMEOUT", 0.3)
    with pytest.raises(KeychainError, match="didn't answer in time") as raised:
        keychain.read_password("svc", "user@example.test")
    assert raised.value.__cause__ is None
    assert raised.value.__context__ is None  # the timeout held the captured output


def test_security_gets_only_a_fixed_environment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("DYLD_INSERT_LIBRARIES", "/nonexistent/evil.dylib")
    monkeypatch.setenv("HOME", "/nonexistent/home")
    output = tmp_path / "environment"
    fake_security(tmp_path, monkeypatch, f"env > {output}; echo pw")
    keychain.read_password("svc", "u")
    lines = sorted(output.read_text(encoding="utf-8").splitlines())
    lines = [line for line in lines if not line.startswith(("PWD=", "SHLVL=", "_="))]
    assert lines == ["LANG=C", "PATH=/usr/bin:/bin"]


def test_security_gets_no_terminal_input_when_reading(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_security(tmp_path, monkeypatch, "if read line; then echo got-input; else echo pw; fi")
    assert keychain.read_password("svc", "u").reveal() == "pw"


def test_secret_reveals_only_on_request() -> None:
    assert Secret("x").reveal() == "x"


# store_password_given, for the menu bar app (decision 0024)


# Reads the hex after -X from what `-i` was given and prints the password, as
# `find-generic-password -w` would.
_READ_BACK = (
    "import re, sys; "
    "print(bytes.fromhex(re.search(r'-X ([0-9a-f]+)', open(sys.argv[1]).read())[1]).decode())"
)


def fake_interactive_security(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, interactive: str, find: str = ""
) -> tuple[Path, Path]:
    """A fake security that keeps every call's arguments and what `-i` read on stdin.

    By default `find-generic-password` gives back the password `-i` stored.
    """
    calls, stdin = tmp_path / "calls", tmp_path / "stdin"
    find = find or f'"{sys.executable}" -c "{_READ_BACK}" {stdin}'
    script = tmp_path / "security"
    script.write_text(
        "#!/bin/sh\n"
        f'echo "$*" >> {calls}\n'
        f'if [ "$1" = "-i" ]; then cat > {stdin}; {interactive}; fi\n'
        f"{find}\n",
        encoding="utf-8",
    )
    script.chmod(0o700)
    monkeypatch.setattr(keychain, "SECURITY", str(script))
    return calls, stdin


def test_store_given_writes_hex_to_stdin_and_never_to_arguments(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls, stdin = fake_interactive_security(tmp_path, monkeypatch, interactive="exit 0")
    keychain.store_password_given("bridge_mail_mcp", "user@example.test", Secret(PASSWORD))
    assert calls.read_text(encoding="utf-8").splitlines() == [
        "-i",
        "find-generic-password -s bridge_mail_mcp -a user@example.test -w",
    ]
    hex_password = PASSWORD.encode().hex()
    assert stdin.read_text(encoding="utf-8") == (
        f'add-generic-password -U -s "bridge_mail_mcp" -a "user@example.test" -X {hex_password}\n'
    )
    assert PASSWORD not in calls.read_text(encoding="utf-8")


def test_store_given_quotes_the_account(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _, stdin = fake_interactive_security(tmp_path, monkeypatch, interactive="exit 0")
    keychain.store_password_given("svc", "with space@example.test", Secret("pw"))
    assert stdin.read_text(encoding="utf-8").startswith(
        'add-generic-password -U -s "svc" -a "with space@example.test" -X '
    )


def test_store_given_failure_is_plain(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake_interactive_security(
        tmp_path, monkeypatch, interactive=f"echo '{PASSWORD}'; echo '{PASSWORD}' >&2; exit 2"
    )
    with pytest.raises(KeychainError) as caught:
        keychain.store_password_given("svc", "user@example.test", Secret(PASSWORD))
    assert "status 2" in str(caught.value)
    assert PASSWORD not in str(caught.value)
    assert PASSWORD.encode().hex() not in str(caught.value)


@pytest.mark.parametrize("find", ["exit 44", "echo 'an-older-password'", "echo ''"])
def test_store_given_checks_the_password_was_kept(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, find: str
) -> None:
    """`security -i` can exit 0 without storing, so the password is read back and compared.

    An older password still in the Keychain doesn't count.
    """
    fake_interactive_security(tmp_path, monkeypatch, interactive="exit 0", find=find)
    with pytest.raises(KeychainError, match="didn't keep the Bridge password") as caught:
        keychain.store_password_given("svc", "user@example.test", Secret(PASSWORD))
    assert PASSWORD not in str(caught.value)


@pytest.mark.parametrize(
    ("account", "password"),
    [
        ("user@example.test", ""),
        ("user@example.test", "x" * (keychain.MAX_PASSWORD_BYTES + 1)),
        ("user@example.test\nadd-generic-password", "pw"),
        ("user@example.test\x00", "pw"),
        ('quote"@example.test', "pw"),
        ("back\\slash@example.test", "pw"),
        ("user@example.test", "p\u00e4ssword"),
        ("user@example.test", "tab\there"),
    ],
)
def test_store_given_refuses_before_running_security(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, account: str, password: str
) -> None:
    calls, _ = fake_interactive_security(tmp_path, monkeypatch, interactive="exit 0")
    with pytest.raises(KeychainError):
        keychain.store_password_given("svc", account, Secret(password))
    assert not calls.exists()


def test_store_given_keeps_the_line_short(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """`security -i` runs the rest of a line over about 4096 characters as another command."""
    _, stdin = fake_interactive_security(tmp_path, monkeypatch, interactive="exit 0")
    longest_account = "u" * 320
    keychain.store_password_given(
        "s" * 64, longest_account, Secret("p" * keychain.MAX_PASSWORD_BYTES)
    )
    assert len(stdin.read_bytes()) < 4000  # security reads about 4096 at a time


def test_store_given_timeout_keeps_no_password(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_interactive_security(tmp_path, monkeypatch, interactive="sleep 5")
    monkeypatch.setattr(keychain, "STORE_TIMEOUT", 0.3)
    with pytest.raises(KeychainError, match="didn't answer in time") as caught:
        keychain.store_password_given("svc", "user@example.test", Secret(PASSWORD))
    assert caught.value.__context__ is None
    assert caught.value.__cause__ is None


def test_store_given_gets_only_a_fixed_environment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    output = tmp_path / "env"
    fake_interactive_security(tmp_path, monkeypatch, interactive=f"env > {output}")
    monkeypatch.setenv("BRIDGE_PASSWORD", PASSWORD)
    keychain.store_password_given("svc", "user@example.test", Secret(PASSWORD))
    assert PASSWORD not in output.read_text(encoding="utf-8")


def test_store_given_refuses_a_line_security_would_split(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls, _ = fake_interactive_security(tmp_path, monkeypatch, interactive="exit 0")
    wide_account = "\N{GRINNING FACE}" * 320  # 1280 bytes
    with pytest.raises(KeychainError, match="can't be stored"):
        keychain.store_password_given(
            "svc", wide_account, Secret("p" * keychain.MAX_PASSWORD_BYTES)
        )
    assert not calls.exists()


def test_store_given_without_the_security_program(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(keychain, "SECURITY", str(tmp_path / "nowhere"))
    with pytest.raises(KeychainError, match="Couldn't run") as caught:
        keychain.store_password_given("svc", "user@example.test", Secret(PASSWORD))
    assert PASSWORD not in str(caught.value)


def test_store_given_wipes_the_line_when_security_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """No local variable in the traceback still holds the password, plain or as hex."""
    monkeypatch.setattr(keychain, "SECURITY", str(tmp_path / "nowhere"))
    with pytest.raises(KeychainError) as caught:
        keychain.store_password_given("svc", "user@example.test", Secret(PASSWORD))
    hex_password = PASSWORD.encode().hex().encode()
    assert caught.value.__traceback__ is not None
    traceback = caught.value.__traceback__.tb_next  # skip this test's own frame
    assert traceback is not None
    while traceback is not None:
        for value in traceback.tb_frame.f_locals.values():
            if isinstance(value, bytes | bytearray):
                assert hex_password not in value
                assert PASSWORD.encode() not in value
            if isinstance(value, str):
                assert PASSWORD not in value
        traceback = traceback.tb_next
