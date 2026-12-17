"""Bridge's certificate: reading it, pinning it, and checking it.

Bridge uses a self-signed certificate, so ordinary validation doesn't apply.
The pin is the check (decision 0004):

- `setup` reads the certificate with `fetch_certificate`, shows its SHA-256
  fingerprint, and saves it with `save_pin` only after the user types yes.
- At connect time, `open_verified` is the only way to get a connection to
  Bridge. It checks that the certificate Bridge presents equals the pinned one
  byte for byte before returning the socket, so nothing (the password above
  all) can be sent before the check. A missing pin or a mismatch stops the
  connection. Nothing here ever falls back to unverified TLS.

Reading the certificate never logs in and never sends a password. Only
loopback addresses are contacted.

`open_verified` remembers the result of its last pin check, for the
heartbeat to report (decision 0013). `check_pin` is the one connection made
only to find out: the heartbeat uses it while that result is unknown
(decision 0021). It completes TLS, compares the certificate, and closes,
sending nothing over TLS.
"""

import contextlib
import hashlib
import hmac
import ipaddress
import os
import secrets
import socket
import ssl
import stat
import threading
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Final, Literal

from bridge_mail_mcp import paths

Security = Literal["starttls", "ssl"]

CONNECT_TIMEOUT: Final = 5.0
TOTAL_TIMEOUT: Final = 15.0
MAX_LINE: Final = 8192
MAX_GREETING_LINES: Final = 20
MAX_PIN_BYTES: Final = 64 * 1024
_TAG: Final = b"bmm1"
_OTHERS_WRITE: Final = stat.S_IWGRP | stat.S_IWOTH


class TlsError(Exception):
    """Base for certificate problems. Messages are plain language and safe to show."""


class BridgeUnreachableError(TlsError):
    """Nothing answered, or the conversation with Bridge failed before TLS."""


class NoPinError(TlsError):
    """No certificate has been pinned yet."""


class PinUnreadableError(TlsError):
    """The pin file exists but can't be used. `why` says what's wrong with it."""

    def __init__(self, path: Path, why: str) -> None:
        super().__init__(
            f"The pinned certificate at {path} can't be used: {why}. "
            f"Run: bridge-mail-mcp setup --repin"
        )
        self.why = why


class PinMismatchError(TlsError):
    """Bridge presented a different certificate from the pinned one."""

    def __init__(self, expected: str, actual: str) -> None:
        super().__init__(
            "Bridge's certificate changed since you trusted it, so bridge-mail-mcp won't "
            "connect. If you just updated or reinstalled Bridge, run: "
            "bridge-mail-mcp setup --repin"
        )
        self.expected = expected
        self.actual = actual


@dataclass(frozen=True)
class PinCheck:
    """The result of the last time a connection's certificate was checked."""

    pinned_sha256: bytes  # which pin it was checked against
    endpoint: tuple[str, int, str]  # host, port, and security it connected with
    ok: bool
    at: datetime


_last_check: PinCheck | None = None
_last_check_lock = threading.Lock()


def _record_check(pinned: bytes, endpoint: tuple[str, int, str], *, ok: bool) -> None:
    global _last_check  # noqa: PLW0603 - one result per process, read by the heartbeat
    check = PinCheck(hashlib.sha256(pinned).digest(), endpoint, ok, datetime.now(UTC))
    with _last_check_lock:
        _last_check = check


def last_pin_check() -> PinCheck | None:
    """The last pin check in this process, or None if no connection reached one."""
    with _last_check_lock:
        return _last_check


def fingerprint(der: bytes) -> str:
    """SHA-256 of the certificate, as colon-separated uppercase hex pairs."""
    digest = hashlib.sha256(der).hexdigest().upper()
    return ":".join(digest[i : i + 2] for i in range(0, len(digest), 2))


def _client_context() -> ssl.SSLContext:
    """A TLS context for talking to Bridge.

    It doesn't validate the certificate chain or host name, because Bridge's
    certificate is self-signed for 127.0.0.1. `open_verified` checks the pin
    before anyone can send on the connection.
    """
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    return context


def _require_loopback(host: str) -> None:
    try:
        loopback = ipaddress.ip_address(host).is_loopback
    except ValueError:
        loopback = False
    if not loopback:
        raise BridgeUnreachableError(
            f"bridge-mail-mcp only connects to Bridge on this Mac (127.0.0.1 or ::1), not {host}"
        )


class _LineReader:
    """Reads CRLF lines from a plain socket, keeping track of unread bytes."""

    def __init__(self, sock: socket.socket) -> None:
        self.sock = sock
        self.buffer = b""

    def line(self) -> bytes:
        while b"\r\n" not in self.buffer:
            if len(self.buffer) > MAX_LINE:
                raise BridgeUnreachableError("Bridge sent a line that was too long")
            chunk = self.sock.recv(4096)
            if not chunk:
                raise BridgeUnreachableError("Bridge closed the connection")
            self.buffer += chunk
        line, _, self.buffer = self.buffer.partition(b"\r\n")
        if len(line) > MAX_LINE:
            raise BridgeUnreachableError("Bridge sent a line that was too long")
        return line


def _start_tls(sock: socket.socket) -> None:
    """Run IMAP STARTTLS on a fresh connection. Sends nothing else."""
    reader = _LineReader(sock)
    try:
        greeting = reader.line()
    except TimeoutError:
        # A port set to SSL waits silently for the TLS handshake.
        raise BridgeUnreachableError(
            "Bridge didn't send an IMAP greeting in time. If Bridge's mailbox details show "
            "SSL as the security, run setup again and choose ssl. Otherwise quit and "
            "reopen Bridge"
        ) from None
    if not greeting.startswith(b"* OK"):
        raise BridgeUnreachableError("the program on Bridge's port didn't answer like Bridge")
    sock.sendall(_TAG + b" STARTTLS\r\n")
    for _ in range(MAX_GREETING_LINES):
        line = reader.line()
        if line.startswith(_TAG + b" "):
            if not line.startswith(_TAG + b" OK"):
                raise BridgeUnreachableError(
                    "Bridge refused STARTTLS. In Bridge's mailbox details, check whether the "
                    "security setting is SSL, and run setup again with that"
                )
            if reader.buffer:
                # Anything sent before the TLS handshake could be injected by a
                # third party and read later as if it came over TLS.
                raise BridgeUnreachableError("Bridge sent unexpected data before TLS started")
            return
    raise BridgeUnreachableError("Bridge didn't answer STARTTLS")


@contextlib.contextmanager
def _deadline(sock: socket.socket, seconds: float) -> Iterator[threading.Event]:
    """Shut the connection down if the whole exchange takes longer than `seconds`.

    Socket timeouts apply to each read, so a peer sending one byte at a time
    could otherwise hold the connection open for hours. Shutdown acts on the
    socket itself, so it also ends a TLS handshake on the same connection.
    """
    expired = threading.Event()
    watch = socket.socket(fileno=os.dup(sock.fileno()))

    def expire() -> None:
        expired.set()
        with contextlib.suppress(OSError):
            watch.shutdown(socket.SHUT_RDWR)

    timer = threading.Timer(seconds, expire)
    timer.daemon = True
    timer.start()
    try:
        yield expired
    finally:
        timer.cancel()
        watch.close()


def _handshake(
    host: str, port: int, security: Security, timeout: float, total: float
) -> ssl.SSLSocket:
    """Connect to a loopback address and complete TLS. The caller closes the socket.

    Sends nothing but STARTTLS (when asked for) before TLS. Raises
    BridgeUnreachableError, with the whole exchange limited to `total` seconds.
    """
    _require_loopback(host)
    expired = threading.Event()
    plain: socket.socket | None = None
    try:
        plain = socket.create_connection((host, port), timeout=timeout)
        with _deadline(plain, total) as expired:
            if security == "starttls":
                _start_tls(plain)
            secure = _client_context().wrap_socket(plain)
    except (TlsError, OSError, ssl.SSLError) as exc:
        if plain is not None:
            plain.close()
        if expired.is_set():
            raise _unreachable(host, port, "no answer in time") from exc
        if isinstance(exc, TlsError):
            raise
        raise _unreachable(host, port, _reason(exc)) from exc
    if expired.is_set():  # the deadline passed just as the handshake finished
        secure.close()
        raise _unreachable(host, port, "no answer in time")
    return secure


def _peer_certificate(secure: ssl.SSLSocket) -> bytes:
    der = secure.getpeercert(binary_form=True)
    if not der:
        raise BridgeUnreachableError("Bridge didn't present a certificate")
    return der


def fetch_certificate(
    host: str,
    port: int,
    security: Security,
    timeout: float = CONNECT_TIMEOUT,
    total: float = TOTAL_TIMEOUT,
) -> bytes:
    """Connect to Bridge, complete the TLS handshake, and return its certificate (DER).

    Never logs in. Gives up after `total` seconds. Raises BridgeUnreachableError.
    """
    with _handshake(host, port, security, timeout, total) as secure:
        return _peer_certificate(secure)


def open_verified(
    host: str,
    port: int,
    security: Security,
    pinned: bytes,
    *,
    timeout: float = CONNECT_TIMEOUT,
    total: float = TOTAL_TIMEOUT,
) -> ssl.SSLSocket:
    """A TLS connection to Bridge whose certificate matches the pin.

    The certificate is checked before the socket is returned, so nothing can
    be sent to an unverified peer. For STARTTLS, Bridge's plain-text greeting
    has already been read. Raises BridgeUnreachableError or PinMismatchError.
    """
    secure = _handshake(host, port, security, timeout, total)
    try:
        der = _peer_certificate(secure)
        try:
            verify_pin(der, pinned)
        except PinMismatchError:
            _record_check(pinned, (host, port, security), ok=False)
            raise
        _record_check(pinned, (host, port, security), ok=True)
    except BaseException:
        secure.close()
        raise
    return secure


def check_pin(
    host: str,
    port: int,
    security: Security,
    pinned: bytes,
    *,
    timeout: float = CONNECT_TIMEOUT,
    total: float = TOTAL_TIMEOUT,
) -> None:
    """Check Bridge's certificate against the pin, then disconnect.

    Never logs in and sends nothing over TLS: the socket is closed as soon as
    `open_verified` returns it. The result is recorded for the heartbeat like
    any other connection's. Raises BridgeUnreachableError or PinMismatchError.
    """
    secure = open_verified(host, port, security, pinned, timeout=timeout, total=total)
    secure.close()


def _unreachable(host: str, port: int, reason: str) -> BridgeUnreachableError:
    return BridgeUnreachableError(
        f"Can't reach Proton Mail Bridge at {host} port {port} ({reason}). "
        f"Make sure Bridge is open and signed in, and that the port and security "
        f"match Bridge's mailbox details"
    )


def _reason(exc: BaseException) -> str:
    if isinstance(exc, ConnectionRefusedError):
        return "nothing is listening there"
    if isinstance(exc, TimeoutError | socket.timeout):
        return "no answer in time"
    if isinstance(exc, ssl.SSLError):
        return "the secure connection failed; the security setting may be wrong"
    if isinstance(exc, OSError) and exc.strerror:
        return exc.strerror
    return type(exc).__name__


def save_pin(path: Path, der: bytes) -> None:
    """Save the certificate as PEM, mode 0600, replacing any earlier pin atomically."""
    paths.ensure_private_dir(path.parent)
    pem = ssl.DER_cert_to_PEM_cert(der).encode("ascii")
    temporary = path.with_name(f".{path.name}.{secrets.token_hex(8)}.tmp")
    fd = os.open(
        temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, paths.PRIVATE_FILE_MODE
    )
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(pem)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise


def load_pin(path: Path) -> bytes:
    """Read the pinned certificate (DER). Raises NoPinError or PinUnreadableError."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError as exc:
        raise NoPinError(
            "No pinned certificate for Bridge yet. Run: bridge-mail-mcp setup"
        ) from exc
    except OSError as exc:
        raise PinUnreadableError(path, exc.strerror or "it can't be opened") from exc
    info = os.fstat(fd)
    if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid():
        os.close(fd)
        raise PinUnreadableError(path, "it isn't a plain file you own")
    if info.st_mode & _OTHERS_WRITE:
        os.close(fd)
        raise PinUnreadableError(path, "other accounts on this Mac can change it")
    try:
        folder = os.stat(path.parent)
    except OSError as exc:  # pragma: no cover - the file was just opened inside it
        os.close(fd)
        raise PinUnreadableError(path, exc.strerror or "its folder is missing") from exc
    if folder.st_uid != os.getuid() or folder.st_mode & _OTHERS_WRITE:
        os.close(fd)
        raise PinUnreadableError(path, "other accounts on this Mac can change its folder")
    with os.fdopen(fd, "rb") as handle:
        data = handle.read(MAX_PIN_BYTES + 1)
    if len(data) > MAX_PIN_BYTES:
        raise PinUnreadableError(path, "it's too large")
    try:
        der = ssl.PEM_cert_to_DER_cert(data.decode("ascii"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise PinUnreadableError(path, "it isn't a certificate") from exc
    if not _looks_like_der(der):
        raise PinUnreadableError(path, "it isn't a certificate")
    return der


def _looks_like_der(der: bytes) -> bool:
    """True if `der` is one complete DER SEQUENCE, as every certificate is.

    PEM decoding only undoes base64, so this catches a damaged pin file before
    it's mistaken for a changed certificate.
    """
    if len(der) < 2 or der[0] != 0x30:  # noqa: PLR2004 - tag and length bytes
        return False
    first = der[1]
    if first < 0x80:  # noqa: PLR2004 - short-form length
        return len(der) == 2 + first
    count = first & 0x7F
    if not 1 <= count <= 4 or len(der) < 2 + count:  # noqa: PLR2004 - long-form length
        return False
    length = int.from_bytes(der[2 : 2 + count], "big")
    return len(der) == 2 + count + length


def verify_pin(der: bytes, pinned: bytes) -> None:
    """Raise PinMismatchError unless `der` is exactly the pinned certificate."""
    if not hmac.compare_digest(hashlib.sha256(der).digest(), hashlib.sha256(pinned).digest()):
        raise PinMismatchError(fingerprint(pinned), fingerprint(der))
