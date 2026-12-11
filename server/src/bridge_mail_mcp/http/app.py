"""The web side of the remote server. See docs/internal/SPEC.md, "HTTP server".

Every request passes, in order:

1. The Host check: the Host header must be the public URL's host or
   127.0.0.1:<port>, exactly; anything else gets 421. A request carrying an
   Origin other than the public URL's gets 403. There is no CORS.
2. The route: the protected resource metadata, or the MCP endpoint, matched
   exactly as sent. Every other path gets 404, before any token is looked at.
3. For the MCP endpoint only: the bearer token check. A request without a
   valid token gets 401 with WWW-Authenticate before any MCP processing.
4. Tracking: the request ends when its token expires, or when its caller
   loses access (Streams.sweep).
5. The body read within its size and time limits, then the SDK's session
   manager, which binds each session to the token that opened it.

Every error response closes its connection (CloseOnRefusal).
"""

import json
import logging
import math
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Final
from urllib.parse import urlsplit

import anyio
from mcp.server.auth.middleware.auth_context import AuthContextMiddleware
from mcp.server.auth.middleware.bearer_auth import BearerAuthBackend, RequireAuthMiddleware
from mcp.server.auth.provider import TokenVerifier
from pydantic import AnyHttpUrl
from starlette.middleware.authentication import AuthenticationMiddleware
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from bridge_mail_mcp import logs, policy
from bridge_mail_mcp.settings import Remote

# Limits. Headers are capped by the server (MAX_HEADER_BYTES), the body by
# the session manager (MAX_BODY_BYTES) and here (BODY_SECONDS).
MAX_BODY_BYTES: Final = 1024 * 1024
MAX_HEADER_BYTES: Final = 16 * 1024
BODY_SECONDS: Final = 10.0
# Before an error response, at most this much of the body left is read and
# dropped, for at most this long, so the close doesn't reset the connection.
DRAIN_BYTES: Final = 64 * 1024
DRAIN_SECONDS: Final = 1.0
MAX_CONNECTIONS: Final = 64
MAX_SESSIONS: Final = 20
SESSION_IDLE_SECONDS: Final = 30 * 60
KEEP_ALIVE_SECONDS: Final = 5

METADATA_PREFIX: Final = "/.well-known/oauth-protected-resource"
RESOURCE_NAME: Final = "bridge-mail-mcp"

_log = logging.getLogger(__name__)

RemoteNow = Callable[[], Remote | None]


@dataclass(frozen=True)
class Address:
    """Where the server answers, fixed when it starts. Changing remote.public_url
    or remote.port needs a restart. Until then the Host check refuses requests
    for the new address, and the token checks, which use the current settings,
    refuse tokens for the old one."""

    public_url: str
    port: int

    @property
    def path(self) -> str:
        return urlsplit(self.public_url).path or "/"

    @property
    def host(self) -> str:
        return urlsplit(self.public_url).netloc

    @property
    def origin(self) -> str:
        parts = urlsplit(self.public_url)
        return f"{parts.scheme}://{parts.netloc}"

    @property
    def local_host(self) -> str:
        return f"127.0.0.1:{self.port}"

    @property
    def metadata_path(self) -> str:
        return METADATA_PREFIX + ("" if self.path == "/" else self.path)

    @property
    def metadata_url(self) -> str:
        return self.origin + self.metadata_path

    @property
    def allowed_hosts(self) -> frozenset[str]:
        return frozenset({self.host, self.local_host})


def _header(scope: Scope, name: bytes) -> list[bytes]:
    return [value for key, value in scope.get("headers", ()) if key.lower() == name]


async def _plain(send: Send, status: int, text: str, extra: list[tuple[bytes, bytes]] = []) -> None:  # noqa: B006 - never mutated
    body = text.encode()
    await send(
        {
            "type": "http.response.start",
            "status": status,
            "headers": [
                (b"content-type", b"text/plain; charset=utf-8"),
                (b"content-length", str(len(body)).encode()),
                *extra,
            ],
        }
    )
    await send({"type": "http.response.body", "body": body})


@dataclass(frozen=True)
class HostCheck:
    """Step 1. Exact text comparison, as for every other address in the settings."""

    app: ASGIApp
    address: Address

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        hosts = _header(scope, b"host")
        if len(hosts) != 1 or hosts[0].decode("latin-1") not in self.address.allowed_hosts:
            logs.repeats.info(_log, "Refused a request for another host name")
            await _plain(send, 421, "Wrong host name")
            return
        origins = _header(scope, b"origin")
        if origins and (len(origins) != 1 or origins[0].decode("latin-1") != self.address.origin):
            logs.repeats.info(_log, "Refused a request from another web origin")
            await _plain(send, 403, "Cross-origin requests aren't allowed")
            return
        await self.app(scope, receive, send)


@dataclass(frozen=True)
class BodyDeadline:
    """Step 4: the whole request body must arrive within BODY_SECONDS and be at
    most MAX_BODY_BYTES. It is read in full first, then handed on.

    A GET is passed straight through: it has no body, and on an event stream
    it waits on receive for the client to leave, which is left alone.
    """

    app: ASGIApp

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope.get("method") == "GET":
            await self.app(scope, receive, send)
            return
        seconds = BODY_SECONDS
        body = bytearray()
        try:
            with anyio.fail_after(seconds):
                while True:
                    message = await receive()
                    if message["type"] != "http.request":
                        return  # the client left
                    body += message.get("body", b"")
                    if len(body) > MAX_BODY_BYTES:
                        await _plain(send, 413, "Request too large")
                        return
                    if not message.get("more_body", False):
                        break
        except TimeoutError:
            logs.repeats.info(_log, f"A request body took longer than {seconds:g} seconds; dropped")
            await _plain(send, 408, "Request took too long", [(b"connection", b"close")])
            return
        sent = False

        async def replay() -> Message:
            nonlocal sent
            if not sent:
                sent = True
                return {"type": "http.request", "body": bytes(body), "more_body": False}
            return await receive()  # after the body: only the client leaving

        await self.app(scope, replay, send)


@dataclass(frozen=True)
class Metadata:
    """Protected resource metadata (RFC 9728), from the settings as they are now.

    Answers 404 while remote access is off, incomplete, or set to another
    address than this server started with, so it never advertises a resource
    the token checks would refuse.
    """

    address: Address
    remote: RemoteNow

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope.get("method") not in ("GET", "HEAD"):
            await _plain(send, 405, "Method not allowed", [(b"allow", b"GET, HEAD")])
            return
        try:
            remote = self.remote()
        except Exception as exc:  # noqa: BLE001 - nothing to advertise
            _log.warning("Couldn't read the remote settings (%s)", type(exc).__name__)
            remote = None
        if (
            remote is None
            or not remote.enabled
            or remote.missing_for_start
            or remote.public_url != self.address.public_url
        ):
            await _plain(send, 404, "Not found")
            return
        document = {
            "resource": remote.public_url,
            "authorization_servers": [remote.issuer],
            "scopes_supported": sorted(policy.SCOPES),
            "bearer_methods_supported": ["header"],
            "resource_name": RESOURCE_NAME,
        }
        body = json.dumps(document).encode()
        await send(
            {
                "type": "http.response.start",
                "status": 200,
                "headers": [
                    (b"content-type", b"application/json"),
                    (b"content-length", str(len(body)).encode()),
                    (b"cache-control", b"no-store"),
                ],
            }
        )
        await send(
            {"type": "http.response.body", "body": b"" if scope["method"] == "HEAD" else body}
        )


@dataclass
class Streams:
    """Requests in progress behind the token check, each ended when its caller
    loses access.

    A request ends by itself when its token expires. `sweep` ends every request
    whose subject is no longer allowed, or all of them when remote access is
    off; the server runs it every few seconds. Without this, an open event
    stream would outlive the caller's access, holding a connection and a session.

    `sweep` also ends requests whose token has expired by the wall clock. The
    event loop's clock stops while the Mac sleeps, so the deadline alone would
    let a stream outlive its token by the time spent asleep.
    """

    remote: RemoteNow
    clock: Callable[[], float] = time.time
    # Each open request: its caller, and when its token expires (wall clock).
    _open: dict[anyio.CancelScope, tuple[str, float]] = field(default_factory=dict)

    def wrap(self, app: ASGIApp) -> ASGIApp:
        async def tracked(scope: Scope, receive: Receive, send: Send) -> None:
            token = getattr(scope.get("user"), "access_token", None)
            subject = getattr(token, "subject", None)
            expires = getattr(token, "expires_at", None)
            if not isinstance(subject, str):
                # The bearer middleware lets nothing through without a subject.
                await _plain(send, 401, "Unauthorized")
                return
            ends = math.inf if not isinstance(expires, int) else float(expires)
            left = max(0.0, ends - self.clock())
            with anyio.CancelScope(deadline=anyio.current_time() + left) as cancel:
                self._open[cancel] = (subject, ends)
                try:
                    await app(scope, receive, send)
                finally:
                    self._open.pop(cancel, None)

        return tracked

    def allowed(self) -> frozenset[str]:
        """The subjects that have access now; none when remote access is off."""
        remote = self.remote()
        if remote is None or not remote.enabled or remote.missing_for_start:
            return frozenset()
        return frozenset(remote.allowed_subjects)

    def sweep(self) -> int:
        """End the requests of callers who no longer have access, or whose token
        has expired. Returns how many."""
        allowed = self.allowed()
        now = self.clock()
        ended = 0
        for cancel, (subject, ends) in list(self._open.items()):
            if subject not in allowed or now >= ends:
                cancel.cancel()
                ended += 1
        return ended

    def __len__(self) -> int:
        return len(self._open)


def protected(
    endpoint: ASGIApp, address: Address, verifier: TokenVerifier, streams: Streams
) -> ASGIApp:
    """Step 3: no request reaches `endpoint` without a token the verifier accepted.

    The verifier checks the audience against the current remote.public_url, so
    the SDK's own resource check isn't needed. Scopes aren't required here:
    a token without mail:read gets through to the guard, which refuses and logs
    each call (no_read_scope), as the policy's refusal order says.
    """
    required = RequireAuthMiddleware(
        AuthContextMiddleware(streams.wrap(BodyDeadline(endpoint))),
        required_scopes=[],
        resource_metadata_url=AnyHttpUrl(address.metadata_url),
    )
    return AuthenticationMiddleware(required, backend=BearerAuthBackend(verifier))


@dataclass(frozen=True)
class Routes:
    """Step 2: two exact paths; everything else is 404, slashes and case included.

    The path is compared as the client sent it (`raw_path`, before
    percent-decoding), so `/mc%70` is not `/mcp`. The query string is ignored.
    """

    address: Address
    mcp: ASGIApp
    metadata: ASGIApp

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        raw = scope.get("raw_path")
        path = raw.decode("latin-1") if isinstance(raw, bytes) else scope.get("path")
        if path == self.address.path:
            await self.mcp(scope, receive, send)
        elif path == self.address.metadata_path:
            await self.metadata(scope, receive, send)
        else:
            await _plain(send, 404, "Not found")


async def _drain(receive: Receive) -> None:
    """Read and drop what is left of a request body, up to DRAIN_BYTES and
    DRAIN_SECONDS."""
    read = 0
    with anyio.move_on_after(DRAIN_SECONDS):
        while read <= DRAIN_BYTES:
            message = await receive()
            if message["type"] != "http.request":
                return
            read += len(message.get("body", b""))
            if not message.get("more_body", False):
                return


@dataclass(frozen=True)
class CloseOnRefusal:
    """Every error response closes its connection.

    Otherwise a refused client keeps its connection, and its place in the
    connection limit, for the keep-alive time, so cheap refused requests could
    keep the real agent out.

    The rest of the request body is read first (a little, briefly): closing a
    connection with unread data makes the kernel send a reset, which can
    reach the client before the response and lose it. A 401 that is lost
    leaves the client without the address of the protected resource metadata.
    """

    app: ASGIApp

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        # A GET has no body, and on an event stream receive waits for the
        # client to leave.
        done = scope.get("method") == "GET"

        async def watched() -> Message:
            nonlocal done
            message = await receive()
            if message["type"] != "http.request" or not message.get("more_body", False):
                done = True
            return message

        async def closing(message: Message) -> None:
            if message["type"] == "http.response.start" and message["status"] >= 400:  # noqa: PLR2004
                if not done:
                    await _drain(watched)
                headers = [h for h in message.get("headers", []) if h[0].lower() != b"connection"]
                message = {**message, "headers": [*headers, (b"connection", b"close")]}
            await send(message)

        await self.app(scope, watched, closing)


@dataclass(frozen=True)
class Lifespan:
    """Runs `startup` for the server's lifetime; passes requests to `app`."""

    app: ASGIApp
    startup: Callable[[], Any]  # an async context manager factory

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "lifespan":
            await self.app(scope, receive, send)
            return
        message = await receive()
        if message["type"] != "lifespan.startup":
            return
        started = False
        try:
            async with self.startup():
                await send({"type": "lifespan.startup.complete"})
                started = True
                message = await receive()  # waits for lifespan.shutdown
        except Exception as exc:  # noqa: BLE001 - uvicorn reports it and stops
            kind = type(exc).__name__
            if not started:
                _log.error("The remote server couldn't start (%s)", kind)
                await send({"type": "lifespan.startup.failed", "message": kind})
            else:
                _log.error("The remote server didn't shut down cleanly (%s)", kind)
                await send({"type": "lifespan.shutdown.failed", "message": kind})
            return
        await send({"type": "lifespan.shutdown.complete"})


def build(
    address: Address,
    remote: RemoteNow,
    verifier: TokenVerifier,
    endpoint: ASGIApp,
    startup: Callable[[], Any],
    *,
    streams: Streams | None = None,
) -> ASGIApp:
    """The whole web app: Host check, routes, token check, MCP endpoint."""
    routes = Routes(
        address,
        mcp=protected(endpoint, address, verifier, Streams(remote) if streams is None else streams),
        metadata=Metadata(address, remote),
    )
    return Lifespan(CloseOnRefusal(HostCheck(routes, address)), startup)
