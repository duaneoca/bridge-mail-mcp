"""Hard rules 7 and 8: the password never passes through argv or this program,
and a certificate is pinned only after the user says yes.
"""

import ast
import inspect
from pathlib import Path

import pytest

from bridge_mail_mcp import keychain, setup_flow, tls
from bridge_mail_mcp.activity import Heartbeat
from tests.fakebridge import BridgeCertificate, FakeBridge

SOURCE = Path(keychain.__file__).parent


def sources() -> dict[str, str]:
    return {
        path.relative_to(SOURCE).as_posix(): path.read_text(encoding="utf-8")
        for path in SOURCE.rglob("*.py")
    }


def test_storing_takes_no_password() -> None:
    assert list(inspect.signature(keychain.store_password).parameters) == ["service", "account"]


def test_only_keychain_runs_security() -> None:
    users = sorted(name for name, text in sources().items() if "add-generic-password" in text)
    assert users == ["keychain.py"]
    users = sorted(name for name, text in sources().items() if "find-generic-password" in text)
    assert users == ["keychain.py"]


def test_only_keychain_and_service_start_programs() -> None:
    """keychain.py runs `security`; service.py runs only /bin/launchctl (decision 0019)."""
    users = sorted(name for name, text in sources().items() if "subprocess" in text)
    assert users == ["keychain.py", "service.py"]


def test_service_runs_only_launchctl_by_its_fixed_path() -> None:
    tree = ast.parse(sources()["service.py"])
    runs = [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and isinstance(node.func.value, ast.Name)
        and node.func.value.id == "subprocess"
    ]
    assert len(runs) == 1
    (call,) = runs
    assert call.func.attr == "run"  # type: ignore[attr-defined]
    command = call.args[0]
    assert isinstance(command, ast.List)
    assert isinstance(command.elts[0], ast.Name)
    assert command.elts[0].id == "LAUNCHCTL"
    assert not any(k.arg == "shell" for k in call.keywords)
    from bridge_mail_mcp import service  # noqa: PLC0415

    assert service.LAUNCHCTL == "/bin/launchctl"


def test_no_module_passes_a_password_option_with_a_value() -> None:
    """`-w` must be the last argument, so security prompts for it."""
    for text in sources().values():
        _check_w_is_last(ast.parse(text))


def _check_w_is_last(tree: ast.AST) -> None:
    for node in ast.walk(tree):
        if isinstance(node, ast.List):
            items = [item.value for item in node.elts if isinstance(item, ast.Constant)]
            if "-w" in items:
                last = node.elts[-1]
                assert isinstance(last, ast.Constant), "nothing may follow -w"
                assert last.value == "-w"


def test_setup_never_reads_the_password() -> None:
    """Setup stores the password through security's own prompt and never reads it back.

    Only `check` reads it, to log in, and hands it straight to the pinned connection.
    """
    for step in (setup_flow.setup, setup_flow.repin, setup_flow._store_password, setup_flow._pin):
        assert "read_password" not in inspect.getsource(step)
    assert "reveal" not in sources()["setup_flow.py"]
    login = inspect.getsource(setup_flow._check_login)
    assert "imap.Mailbox.connect(account, pinned, password)" in login
    assert "say(" not in login
    assert sources()["setup_flow.py"].count("read_password") == 1


def test_only_setup_saves_a_pin() -> None:
    """Behavior (only the word yes saves a pin) is tested in test_setup_flow.py."""
    users = sorted(name for name, text in sources().items() if "save_pin(" in text)
    assert sorted(users) == ["setup_flow.py", "tls.py"]
    assert inspect.getsource(setup_flow).count("tls.save_pin(") == 1
    assert "tls.save_pin(" in inspect.getsource(setup_flow._pin)


def test_reading_the_certificate_never_logs_in() -> None:
    text = inspect.getsource(tls)
    for word in ("LOGIN", "AUTHENTICATE", "reveal", "keychain"):
        assert word not in text


def test_only_tls_wraps_sockets() -> None:
    users = sorted(name for name, text in sources().items() if "wrap_socket" in text)
    assert users == ["tls.py"]


def test_unverified_context_is_made_in_one_place() -> None:
    users = sorted(name for name, text in sources().items() if "CERT_NONE" in text)
    assert users == ["tls.py"]
    assert inspect.getsource(tls).count("CERT_NONE") == 1


def test_the_startup_check_never_logs_in_or_reads_the_password(
    bridge_cert: BridgeCertificate, other_cert: BridgeCertificate
) -> None:
    """Decision 0021: the heartbeat's own check is TLS, compare, close. Hard rules 7 and 8."""
    for pinned, error in ((bridge_cert.der, None), (other_cert.der, tls.PinMismatchError)):
        with FakeBridge(bridge_cert, imap=True) as bridge:
            if error is None:
                tls.check_pin("127.0.0.1", bridge.port, "starttls", pinned)
            else:
                with pytest.raises(error):
                    tls.check_pin("127.0.0.1", bridge.port, "starttls", pinned)
        assert bridge.received == [b"bmm1 STARTTLS\r\n"]
        assert bridge.after_tls == []  # no CAPABILITY, no LOGIN
    for code in (inspect.getsource(tls.check_pin), inspect.getsource(Heartbeat._check_pin)):
        assert "keychain" not in code
        assert "password" not in code.lower()
        assert "open_verified" in code or "pin_checker" in code
    assert "keychain" not in sources()["activity.py"]


def test_the_startup_check_only_reaches_loopback() -> None:
    with pytest.raises(tls.BridgeUnreachableError, match="only connects to Bridge on this Mac"):
        tls.check_pin("192.0.2.1", 1143, "starttls", b"\x30\x00")
