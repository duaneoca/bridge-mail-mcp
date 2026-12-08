import pickle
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
