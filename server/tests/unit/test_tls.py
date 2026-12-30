import contextlib
import hashlib
import os
import socket
import ssl
import stat
import threading
from collections.abc import Iterator
from pathlib import Path

import pytest

from bridge_mail_mcp import fixes, tls
from tests.fakebridge import BridgeCertificate, FakeBridge, Mode


def test_fingerprint_is_colon_separated_sha256() -> None:
    value = tls.fingerprint(b"certificate bytes")
    assert len(value) == 32 * 3 - 1
    assert value == value.upper()
    assert value.count(":") == 31


def test_client_context_needs_the_pin_and_modern_tls() -> None:
    context = tls._client_context()
    assert context.verify_mode == ssl.CERT_NONE
    assert context.check_hostname is False
    assert context.minimum_version == ssl.TLSVersion.TLSv1_2


# Reading Bridge's certificate


@pytest.mark.parametrize(("mode", "security"), [("ssl", "ssl"), ("starttls", "starttls")])
def test_fetch_returns_bridges_certificate(
    bridge_cert: BridgeCertificate, mode: Mode, security: tls.Security
) -> None:
    with FakeBridge(bridge_cert, mode) as bridge:
        der = tls.fetch_certificate(bridge.host, bridge.port, security)
    assert der == bridge_cert.der


def test_fetch_sends_nothing_but_starttls_before_tls(bridge_cert: BridgeCertificate) -> None:
    with FakeBridge(bridge_cert, "starttls") as bridge:
        tls.fetch_certificate(bridge.host, bridge.port, "starttls")
    assert bridge.received == [b"bmm1 STARTTLS\r\n"]


def test_fetch_over_ipv6_loopback(bridge_cert: BridgeCertificate) -> None:
    try:
        bridge = FakeBridge(bridge_cert, "ssl", host="::1").__enter__()
    except OSError:
        pytest.skip("no IPv6 loopback here")
    try:
        assert tls.fetch_certificate("::1", bridge.port, "ssl") == bridge_cert.der
    finally:
        bridge.__exit__(None, None, None)


@pytest.mark.parametrize("host", ["192.0.2.1", "localhost", "example.test", "0.0.0.0"])  # noqa: S104
def test_fetch_only_contacts_this_mac(host: str, monkeypatch: pytest.MonkeyPatch) -> None:
    def no_connect(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("must not connect")

    monkeypatch.setattr("socket.create_connection", no_connect)
    with pytest.raises(tls.BridgeUnreachableError, match="only connects to Bridge on this Mac"):
        tls.fetch_certificate(host, 1143, "ssl")


def test_nothing_listening(monkeypatch: pytest.MonkeyPatch) -> None:
    def refused(*_args: object, **_kwargs: object) -> None:
        raise ConnectionRefusedError(61, "Connection refused")

    monkeypatch.setattr("socket.create_connection", refused)
    with pytest.raises(tls.BridgeUnreachableError, match="nothing is listening there"):
        tls.fetch_certificate("127.0.0.1", 1143, "starttls")


@pytest.mark.parametrize(
    ("mode", "security", "message"),
    [
        ("refuse_starttls", "starttls", "Bridge refused STARTTLS"),
        ("bad_greeting", "starttls", "didn't answer like Bridge"),
        ("inject_after_ok", "starttls", "unexpected data before TLS"),
        ("long_line", "starttls", "too long"),
        ("close_at_once", "starttls", "closed the connection"),
        ("chatty", "starttls", "didn't answer STARTTLS"),
        ("starttls", "ssl", "the secure connection failed"),
        ("ssl", "starttls", "didn't send an IMAP greeting.*choose ssl"),
    ],
)
def test_fetch_failures_are_plain(
    bridge_cert: BridgeCertificate, mode: Mode, security: tls.Security, message: str
) -> None:
    with (
        FakeBridge(bridge_cert, mode) as bridge,
        pytest.raises(tls.BridgeUnreachableError, match=message),
    ):
        tls.fetch_certificate(bridge.host, bridge.port, security, timeout=2)


def test_fetch_gives_up_on_a_silent_port(bridge_cert: BridgeCertificate) -> None:
    with (
        FakeBridge(bridge_cert, "silent") as bridge,
        pytest.raises(tls.BridgeUnreachableError, match="no answer in time"),
    ):
        tls.fetch_certificate(bridge.host, bridge.port, "ssl", timeout=0.3)


def test_starttls_on_a_silent_port_suggests_ssl(bridge_cert: BridgeCertificate) -> None:
    with (
        FakeBridge(bridge_cert, "silent") as bridge,
        pytest.raises(tls.BridgeUnreachableError, match=r"IMAP greeting in time.*reopen"),
    ):
        tls.fetch_certificate(bridge.host, bridge.port, "starttls", timeout=0.3)


def test_fetch_has_an_overall_deadline(bridge_cert: BridgeCertificate) -> None:
    """A peer that keeps sending a byte at a time can't hold setup open."""
    with (
        FakeBridge(bridge_cert, "drip") as bridge,
        pytest.raises(tls.BridgeUnreachableError, match="no answer in time"),
    ):
        tls.fetch_certificate(bridge.host, bridge.port, "starttls", timeout=1, total=0.5)


def test_deadline_passing_as_the_handshake_ends(
    bridge_cert: BridgeCertificate, monkeypatch: pytest.MonkeyPatch
) -> None:
    @contextlib.contextmanager
    def already_expired(*_args: object) -> Iterator[threading.Event]:
        expired = threading.Event()
        yield expired
        expired.set()

    monkeypatch.setattr(tls, "_deadline", already_expired)
    with (
        FakeBridge(bridge_cert, "ssl") as bridge,
        pytest.raises(tls.BridgeUnreachableError, match="no answer in time"),
    ):
        tls.fetch_certificate(bridge.host, bridge.port, "ssl")


def test_open_verified_checks_the_pin(
    bridge_cert: BridgeCertificate, other_cert: BridgeCertificate
) -> None:
    with FakeBridge(bridge_cert, "ssl") as bridge:
        with tls.open_verified(bridge.host, bridge.port, "ssl", bridge_cert.der) as secure:
            assert secure.getpeercert(binary_form=True) == bridge_cert.der
        with pytest.raises(tls.PinMismatchError):
            tls.open_verified(bridge.host, bridge.port, "ssl", other_cert.der)


def test_fetch_reports_other_socket_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    def unreachable(*_args: object, **_kwargs: object) -> None:
        raise OSError(65, "No route to host")

    monkeypatch.setattr("socket.create_connection", unreachable)
    with pytest.raises(tls.BridgeUnreachableError, match="No route to host"):
        tls.fetch_certificate("127.0.0.1", 1143, "ssl")


def test_fetch_without_a_certificate(monkeypatch: pytest.MonkeyPatch) -> None:
    class NoCert:
        def __enter__(self) -> "NoCert":
            return self

        def __exit__(self, *_args: object) -> None:
            pass

        def getpeercert(self, binary_form: bool) -> None:
            return None

    class Context:
        def wrap_socket(self, _sock: object) -> NoCert:
            return NoCert()

    class Plain:
        def __enter__(self) -> "Plain":
            return self

        def __exit__(self, *_args: object) -> None:
            pass

        def close(self) -> None:
            pass

    @contextlib.contextmanager
    def no_deadline(*_args: object) -> Iterator[threading.Event]:
        yield threading.Event()

    monkeypatch.setattr("socket.create_connection", lambda *_a, **_k: Plain())
    monkeypatch.setattr(tls, "_client_context", Context)
    monkeypatch.setattr(tls, "_deadline", no_deadline)
    with pytest.raises(tls.BridgeUnreachableError, match="didn't present a certificate"):
        tls.fetch_certificate("127.0.0.1", 1143, "ssl")


def test_unknown_error_names_its_type() -> None:
    assert tls._reason(OSError()) == "OSError"
    assert tls._reason(ValueError()) == "ValueError"


# The pin file


def test_pin_round_trip_is_private_and_atomic(
    tmp_path: Path, bridge_cert: BridgeCertificate
) -> None:
    pin = tmp_path / "data" / "bridge-cert.pem"
    tls.save_pin(pin, bridge_cert.der)
    assert tls.load_pin(pin) == bridge_cert.der
    assert stat.S_IMODE(pin.stat().st_mode) == 0o600
    assert stat.S_IMODE(pin.parent.stat().st_mode) == 0o700
    tls.save_pin(pin, b"\x30\x03\x02\x01\x01")
    assert tls.load_pin(pin) == b"\x30\x03\x02\x01\x01"
    assert [item.name for item in pin.parent.iterdir()] == ["bridge-cert.pem"]


def test_failed_save_leaves_no_temporary_file(
    tmp_path: Path, bridge_cert: BridgeCertificate, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken_replace(*_args: object) -> None:
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(os, "replace", broken_replace)
    with pytest.raises(OSError, match="No space"):
        tls.save_pin(tmp_path / "bridge-cert.pem", bridge_cert.der)
    assert list(tmp_path.iterdir()) == []


def test_missing_pin(tmp_path: Path) -> None:
    with pytest.raises(tls.NoPinError, match="No pinned certificate"):
        tls.load_pin(tmp_path / "bridge-cert.pem")


@pytest.mark.parametrize(
    ("content", "why"),
    [
        (b"not a certificate", "isn't a certificate"),
        (b"\xff\xfe", "isn't a certificate"),
        (b"x" * (tls.MAX_PIN_BYTES + 1), "too large"),
    ],
)
def test_unusable_pin_files(tmp_path: Path, content: bytes, why: str) -> None:
    pin = tmp_path / "bridge-cert.pem"
    pin.write_bytes(content)
    with pytest.raises(tls.PinUnreadableError, match=why):
        tls.load_pin(pin)


def test_pin_that_isnt_a_plain_file(tmp_path: Path, bridge_cert: BridgeCertificate) -> None:
    (tmp_path / "folder").mkdir()
    with pytest.raises(tls.PinUnreadableError, match="isn't a plain file you own"):
        tls.load_pin(tmp_path / "folder")
    (tmp_path / "link").symlink_to(bridge_cert.cert)
    with pytest.raises(tls.PinUnreadableError, match="setup --repin"):
        tls.load_pin(tmp_path / "link")


def test_pin_owned_by_someone_else(
    tmp_path: Path, bridge_cert: BridgeCertificate, monkeypatch: pytest.MonkeyPatch
) -> None:
    pin = tmp_path / "bridge-cert.pem"
    tls.save_pin(pin, bridge_cert.der)
    monkeypatch.setattr(os, "getuid", lambda: pin.stat().st_uid + 1)
    with pytest.raises(tls.PinUnreadableError, match="isn't a plain file you own"):
        tls.load_pin(pin)


@pytest.mark.parametrize(
    "der",
    [b"\x00\x00\x00", b"\x30", b"\x30\x05ab", b"\x30\x81", b"\x30\x85" + b"\x00" * 8],
)
def test_pin_that_only_looks_like_pem(tmp_path: Path, der: bytes) -> None:
    pin = tmp_path / "bridge-cert.pem"
    pin.write_text(ssl.DER_cert_to_PEM_cert(der), encoding="ascii")
    with pytest.raises(tls.PinUnreadableError, match="isn't a certificate"):
        tls.load_pin(pin)


def test_pin_others_can_change(tmp_path: Path, bridge_cert: BridgeCertificate) -> None:
    pin = tmp_path / "home" / "bridge-cert.pem"
    tls.save_pin(pin, bridge_cert.der)
    pin.chmod(0o666)
    with pytest.raises(tls.PinUnreadableError, match="other accounts on this Mac can change it"):
        tls.load_pin(pin)


def test_pin_in_a_folder_others_can_change(tmp_path: Path, bridge_cert: BridgeCertificate) -> None:
    pin = tmp_path / "home" / "bridge-cert.pem"
    tls.save_pin(pin, bridge_cert.der)
    pin.parent.chmod(0o777)
    try:
        with pytest.raises(tls.PinUnreadableError, match="can change its folder"):
            tls.load_pin(pin)
    finally:
        pin.parent.chmod(0o700)


# Comparing


def test_verify_pin(bridge_cert: BridgeCertificate, other_cert: BridgeCertificate) -> None:
    tls.verify_pin(bridge_cert.der, bridge_cert.der)
    with pytest.raises(tls.PinMismatchError, match="setup --repin") as raised:
        tls.verify_pin(other_cert.der, bridge_cert.der)
    assert raised.value.expected == tls.fingerprint(bridge_cert.der)
    assert raised.value.actual == tls.fingerprint(other_cert.der)


class Chunks:
    """A socket that hands out prepared chunks."""

    def __init__(self, *chunks: bytes) -> None:
        self.chunks = list(chunks)

    def recv(self, _size: int) -> bytes:
        return self.chunks.pop(0) if self.chunks else b""


def test_line_just_over_the_limit_is_refused() -> None:
    reader = tls._LineReader(Chunks(b"x" * tls.MAX_LINE, b"yy\r\n"))  # type: ignore[arg-type]
    with pytest.raises(tls.BridgeUnreachableError, match="too long"):
        reader.line()


def test_lines_split_across_chunks() -> None:
    reader = tls._LineReader(Chunks(b"* O", b"K hi\r\nbmm1 O", b"K\r\n"))  # type: ignore[arg-type]
    assert reader.line() == b"* OK hi"
    assert reader.line() == b"bmm1 OK"
    assert reader.buffer == b""


def test_open_verified_remembers_its_last_pin_check(
    bridge_cert: BridgeCertificate, other_cert: BridgeCertificate, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(tls, "_last_check", None)
    with socket.socket() as closed:  # a port nothing listens on
        closed.bind(("127.0.0.1", 0))
        port = closed.getsockname()[1]
    with pytest.raises(tls.BridgeUnreachableError):
        tls.open_verified("127.0.0.1", port, "ssl", bridge_cert.der, timeout=0.5)
    assert tls.last_pin_check() is None  # never reached the certificate
    with FakeBridge(bridge_cert, "ssl") as bridge:
        tls.open_verified(bridge.host, bridge.port, "ssl", bridge_cert.der).close()
        good = tls.last_pin_check()
        assert good is not None
        assert (good.pinned_sha256, good.ok) == (hashlib.sha256(bridge_cert.der).digest(), True)
        assert good.endpoint == (bridge.host, bridge.port, "ssl")
        with pytest.raises(tls.PinMismatchError):
            tls.open_verified(bridge.host, bridge.port, "ssl", other_cert.der)
        bad = tls.last_pin_check()
        assert bad is not None
        assert (bad.pinned_sha256, bad.ok) == (hashlib.sha256(other_cert.der).digest(), False)
        assert bad.at >= good.at


def test_repin_advice_is_conditional_and_asks_for_a_comparison() -> None:
    assert fixes.REPIN.startswith("Only if Bridge was just updated or reinstalled")
    assert "compare" in fixes.REPIN
    assert "don't trust it" in fixes.REPIN
    assert "Trust it again" not in fixes.REPIN
