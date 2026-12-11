"""A stand-in for Proton Mail Bridge's IMAP port, for TLS tests.

It speaks just enough IMAP to greet and answer STARTTLS, then completes a TLS
handshake with a throwaway self-signed certificate made by `openssl` at test
time, so no private key is ever committed. It records every plaintext byte
it receives, so tests can prove nothing but STARTTLS was sent before TLS.

With `imap=True` it also answers CAPABILITY, LOGIN, and LOGOUT over TLS and
records each line in `after_tls`, so tests can prove LOGIN is never sent to a
server whose certificate doesn't match the pin. With `stall_on` set to a
command, such as `b"EXAMINE"`, it answers that command with an endless
stream of untagged `* OK` lines and never finishes it, like a Bridge that keeps
the connection alive but has stopped answering.
"""

import contextlib
import socket
import ssl
import subprocess
import threading
from dataclasses import dataclass, field
from pathlib import Path
from types import TracebackType
from typing import Literal, Self

Mode = Literal[
    "ssl",
    "starttls",
    "refuse_starttls",
    "bad_greeting",
    "inject_after_ok",
    "long_line",
    "silent",
    "close_at_once",
    "chatty",
    "drip",
]


@dataclass(frozen=True)
class BridgeCertificate:
    cert: Path
    key: Path

    @property
    def der(self) -> bytes:
        return ssl.PEM_cert_to_DER_cert(self.cert.read_text(encoding="ascii"))


def make_certificate(folder: Path, name: str) -> BridgeCertificate:
    cert, key = folder / f"{name}.pem", folder / f"{name}.key"
    subprocess.run(  # noqa: S603 - fixed arguments
        [  # noqa: S607 - openssl from PATH, tests only
            "openssl",
            "req",
            "-x509",
            "-newkey",
            "ec",
            "-pkeyopt",
            "ec_paramgen_curve:prime256v1",
            "-nodes",
            "-days",
            "2",
            "-subj",
            "/CN=127.0.0.1",
            "-keyout",
            str(key),
            "-out",
            str(cert),
        ],
        check=True,
        capture_output=True,
        timeout=60,
    )
    return BridgeCertificate(cert, key)


@dataclass
class FakeBridge:
    certificate: BridgeCertificate
    mode: Mode = "starttls"
    host: str = "127.0.0.1"
    received: list[bytes] = field(default_factory=list)
    imap: bool = False
    accept_login: bool = True
    stall_on: bytes = b""
    after_tls: list[bytes] = field(default_factory=list)
    _server: socket.socket | None = None
    _thread: threading.Thread | None = None
    _stop: threading.Event = field(default_factory=threading.Event)

    port: int = 0

    def __enter__(self) -> Self:
        family = socket.AF_INET6 if ":" in self.host else socket.AF_INET
        self._server = socket.create_server((self.host, 0), family=family)
        self._server.settimeout(0.2)
        self.port = int(self._server.getsockname()[1])
        self._thread = threading.Thread(target=self._serve, daemon=True)
        self._thread.start()
        return self

    def __exit__(
        self,
        _type: type[BaseException] | None,
        _value: BaseException | None,
        _traceback: TracebackType | None,
    ) -> None:
        self._stop.set()
        assert self._thread is not None
        assert self._server is not None
        self._thread.join(timeout=5)
        self._server.close()

    def _serve(self) -> None:
        assert self._server is not None
        while not self._stop.is_set():
            try:
                connection, _ = self._server.accept()
            except TimeoutError:
                continue
            except OSError:
                return
            with connection:
                connection.settimeout(5)
                with contextlib.suppress(OSError, ssl.SSLError):
                    self._handle(connection)

    def _context(self) -> ssl.SSLContext:
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.minimum_version = ssl.TLSVersion.TLSv1_2
        context.load_cert_chain(self.certificate.cert, self.certificate.key)
        return context

    def _read_line(self, connection: socket.socket) -> bytes:
        data = b""
        while not data.endswith(b"\r\n"):
            chunk = connection.recv(1)
            if not chunk:
                break
            data += chunk
        self.received.append(data)
        return data

    def _handshake(self, connection: socket.socket) -> None:
        with self._context().wrap_socket(connection, server_side=True) as secure:
            if self.imap:
                self._imap_session(secure)
            else:
                secure.recv(1)  # wait for the client to close

    def _imap_session(self, secure: ssl.SSLSocket) -> None:
        if self.mode == "ssl":
            secure.sendall(b"* OK Fake Bridge ready\r\n")
        reader = secure.makefile("rb")
        while line := reader.readline(65536):
            self.after_tls.append(line)
            tag, _, rest = line.rstrip(b"\r\n").partition(b" ")
            command = rest.split(b" ", 1)[0].upper()
            if self.stall_on and command == self.stall_on:
                # Never finishes; ends when the client shuts the connection.
                while not self._stop.wait(0.02):
                    secure.sendall(b"* OK still working\r\n")
                return
            if command == b"CAPABILITY":
                secure.sendall(b"* CAPABILITY IMAP4rev1\r\n" + tag + b" OK done\r\n")
            elif command == b"LOGIN" and self.accept_login:
                secure.sendall(tag + b" OK logged in\r\n")
            elif command == b"LOGIN":
                secure.sendall(tag + b" NO [AUTHENTICATIONFAILED] bad credentials\r\n")
            elif command == b"LOGOUT":
                secure.sendall(b"* BYE\r\n" + tag + b" OK bye\r\n")
                return
            else:
                secure.sendall(tag + b" BAD unknown\r\n")

    def _handle(self, connection: socket.socket) -> None:  # noqa: PLR0911 - one branch per mode
        mode = self.mode
        if mode == "ssl":
            self._handshake(connection)
            return
        if mode == "close_at_once":
            return
        if mode == "drip":
            # One byte at a time, each well inside the client's read timeout.
            while not self._stop.wait(0.05):
                connection.sendall(b"*")
            return
        if mode == "silent":
            self._stop.wait(3)
            return
        if mode == "bad_greeting":
            connection.sendall(b"220 smtp.example.test ESMTP\r\n")
            self._read_line(connection)
            return
        if mode == "long_line":
            connection.sendall(b"* OK " + b"x" * 20_000 + b"\r\n")
            return
        connection.sendall(b"* OK [CAPABILITY IMAP4rev1 STARTTLS] Fake Bridge ready\r\n")
        line = self._read_line(connection)
        tag = line.split(b" ", 1)[0]
        if mode == "refuse_starttls":
            connection.sendall(tag + b" BAD STARTTLS not supported\r\n")
            return
        if mode == "chatty":
            connection.sendall(b"* OK still here\r\n" * 50)
            return
        if mode == "inject_after_ok":
            connection.sendall(tag + b" OK Begin TLS\r\n* injected line\r\n")
            return
        connection.sendall(tag + b" OK Begin TLS negotiation now\r\n")
        self._handshake(connection)
