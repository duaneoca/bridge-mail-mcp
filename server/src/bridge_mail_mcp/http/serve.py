"""`bridge-mail-mcp serve --http`: the remote server, run by launchd.

It refuses to start unless the settings are valid and the remote section has
an address and an issuer. After that, settings are read on every call, as for
stdio: remote access switched off, a subject removed, or a lower ceiling
applies to the next request without a restart. A new address or port needs a
restart, because the listening socket and the Host check are fixed at start.
"""

import asyncio
import contextlib
import functools
import logging
import signal
import socket
import time
from collections.abc import AsyncIterator, Callable
from typing import Any, Final

import anyio
import h11
import uvicorn
from mcp.server.lowlevel import NotificationOptions, Server
from mcp.server.models import InitializationOptions
from mcp.server.streamable_http_manager import StreamableHTTPSessionManager
from mcp.server.transport_security import TransportSecuritySettings
from starlette.types import ASGIApp
from uvicorn.protocols.http.h11_impl import H11Protocol

from bridge_mail_mcp import __version__, logs, paths
from bridge_mail_mcp.activity import ActivityError, ActivityLog, Heartbeat
from bridge_mail_mcp.auth.verify import RemoteTokenVerifier
from bridge_mail_mcp.http import app as web
from bridge_mail_mcp.server import Guard, McpApp, stop_handler
from bridge_mail_mcp.settings import Remote, SettingsStore

# The only address the remote server ever listens on. Not a setting.
LISTEN_HOST: Final = "127.0.0.1"
SHUTDOWN_SECONDS: Final = 5
# Libraries under the server that log what they send or receive at DEBUG
# (sse_starlette logs every event, tool results included). Never below
# WARNING, whatever the root logger says.
QUIET_LIBRARIES: Final = (
    "sse_starlette",
    "mcp",
    "starlette",
    "uvicorn",
    "httpx2",
    "httpcore2",
    # Its errors can quote a task or a connection; otherwise they'd reach
    # stderr, which launchd writes to a file that never rotates.
    "asyncio",
)

_log = logging.getLogger(__name__)


# A new connection must finish sending its first request's headers within
# FIRST_REQUEST_SECONDS; after that, one idle between requests is closed
# within IDLE_SECONDS to twice that. Short, so connections that send nothing
# can't hold the server's MAX_CONNECTIONS places for long.
FIRST_REQUEST_SECONDS: Final = 3.0
IDLE_SECONDS: Final = 5.0
SWEEP_SECONDS: Final = 5.0
LIBRARY_REPEAT_SECONDS: Final = 60.0

# What a library's own warning means, said in our words. Their text can carry
# request data, so it is never copied; anything not listed gets a generic line.
_LIBRARY_LINES: Final = {
    "Exceeded concurrency limit.": "Too many connections at once; a request got error 503",
    "Invalid HTTP request received.": "Refused a request that isn't valid HTTP",
}
# Said for every websocket request, which the server doesn't offer.
_LIBRARY_DROPPED: Final = ("Unsupported upgrade request.", "No supported WebSocket library")


class LibraryRelay(logging.Handler):
    """Puts the web libraries' warnings and errors in server.log, in fixed words.

    Without it they would go, unformatted and with request text, to stderr,
    which launchd writes to a file that never rotates. A line is written at
    most once a minute per library and wording, so a client can't flood the log.
    """

    def __init__(self, target: logging.Logger, clock: Callable[[], float] = time.monotonic) -> None:
        super().__init__(logging.WARNING)
        self._target = target
        self._clock = clock
        self._last: dict[tuple[str, str], float] = {}

    def emit(self, record: logging.LogRecord) -> None:
        try:
            template = record.msg if isinstance(record.msg, str) else ""
            if template.startswith(_LIBRARY_DROPPED):
                return
            text = _LIBRARY_LINES.get(template)
            if text is None:
                kind = "an error" if record.levelno >= logging.ERROR else "a warning"
                problem = record.exc_info[1] if record.exc_info else None
                detail = "" if problem is None else f", {type(problem).__name__}"
                text = f"A web library logged {kind} ({record.name}{detail}); its text isn't kept"
            now = self._clock()
            key = (record.name, text)
            last = self._last.get(key)
            if last is not None and now - last < LIBRARY_REPEAT_SECONDS:
                return
            self._last[key] = now
            self._target.log(record.levelno, "%s", text)
        except Exception:  # noqa: BLE001 - logging must never break the server
            self.handleError(record)


_relay: LibraryRelay | None = None


def quiet_libraries() -> None:
    """Hold the web libraries at WARNING and send what's left through LibraryRelay."""
    global _relay
    old, _relay = _relay, LibraryRelay(_log)
    for name in QUIET_LIBRARIES:
        library = logging.getLogger(name)
        library.setLevel(logging.WARNING)
        library.propagate = False
        if old is not None:
            library.removeHandler(old)
        library.addHandler(_relay)


class Protocol(H11Protocol):
    """uvicorn's HTTP/1.1, closing connections that sit between requests.

    uvicorn times out an idle connection only after a response. A connection
    that sends nothing, or only part of its headers, would otherwise keep its
    place in the connection limit for good. FIRST_REQUEST_SECONDS after it
    opens, and then every IDLE_SECONDS, this checks: if no request is in
    progress and none has started since the last check, the connection is
    closed. Open event streams are requests in progress.
    """

    def connection_made(self, transport: asyncio.Transport) -> None:  # type: ignore[override]
        super().connection_made(transport)
        self._seen: object = None
        self._idle = self.loop.call_later(FIRST_REQUEST_SECONDS, self._check_idle)

    def _check_idle(self) -> None:
        if self.transport.is_closing():
            return
        cycle = self.cycle
        between = cycle is None or cycle.response_complete
        if between and cycle is self._seen:
            with contextlib.suppress(h11.LocalProtocolError):
                self.conn.send(h11.ConnectionClosed())
            self.transport.close()
            return
        self._seen = cycle
        self._idle = self.loop.call_later(IDLE_SECONDS, self._check_idle)

    def connection_lost(self, exc: Exception | None) -> None:
        self._idle.cancel()
        super().connection_lost(exc)


class StartError(Exception):
    """The server can't start; the message says why in plain words."""


def startup_address(store: SettingsStore) -> web.Address:
    """The address to serve, or StartError if the settings don't allow starting."""
    loaded = store.current()
    if loaded.settings.locked is not None:
        raise StartError(
            f"the settings file is {loaded.settings.locked}. Run: bridge-mail-mcp settings show"
        )
    remote = loaded.settings.remote
    if remote is None or remote.public_url is None or remote.issuer is None:
        raise StartError(
            "remote access isn't set up: the settings need remote.public_url and "
            "remote.issuer. See docs/remote.md"
        )
    return web.Address(public_url=remote.public_url, port=remote.port)


def bind(port: int) -> socket.socket:
    """A listening socket on 127.0.0.1 only. Bound here, not by uvicorn, so the
    address can't come from anywhere else."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind((LISTEN_HOST, port))
        sock.listen(128)
    except OSError as exc:
        sock.close()
        raise StartError(
            f"port {port} on {LISTEN_HOST} can't be used ({exc.strerror or type(exc).__name__}). "
            "Another program may be using it; choose another with: "
            "bridge-mail-mcp settings remote port <number>"
        ) from exc
    sock.setblocking(False)
    return sock


def mcp_server(mcp: McpApp) -> Server[Any]:
    """The MCP server, announcing list changes as the stdio one does.

    The session manager builds each handshake from the server's default
    options, which don't include tools/list_changed.
    """
    server = mcp.build()
    default = server.create_initialization_options

    def with_list_changed(
        notification_options: NotificationOptions | None = None,
        experimental_capabilities: dict[str, dict[str, Any]] | None = None,
        extensions: dict[str, dict[str, Any]] | None = None,
    ) -> InitializationOptions:
        return default(
            notification_options or NotificationOptions(tools_changed=True),
            experimental_capabilities,
            extensions,
        )

    server.create_initialization_options = with_list_changed  # type: ignore[method-assign]
    return server


def session_manager(mcp: McpApp, address: web.Address) -> StreamableHTTPSessionManager:
    return StreamableHTTPSessionManager(
        mcp_server(mcp),
        stateless=False,
        # The SDK's own Host and Origin checks, behind ours, as a second line.
        security_settings=TransportSecuritySettings(
            enable_dns_rebinding_protection=True,
            allowed_hosts=sorted(address.allowed_hosts),
            allowed_origins=[address.origin],
        ),
        session_idle_timeout=web.SESSION_IDLE_SECONDS,
        max_request_body_size=web.MAX_BODY_BYTES,
        max_sessions=web.MAX_SESSIONS,
    )


async def end_sessions(manager: StreamableHTTPSessionManager, allowed: frozenset[str]) -> int:
    """Close every session opened by a caller who no longer has access.

    Ending a caller's requests (Streams.sweep) leaves its sessions, which would
    hold their places among MAX_SESSIONS until they sit idle for
    SESSION_IDLE_SECONDS. The SDK keeps who opened each session in private
    fields; if they change, this raises, the sweep logs it, and a test fails.
    A session with no recorded owner is closed too. One that fails to close
    doesn't stop the others; the first such failure is raised after them.
    Returns how many were closed.
    """
    owners = manager._session_owners
    sessions = manager._server_instances
    closed = 0
    problem: Exception | None = None
    for session_id, transport in list(sessions.items()):
        owner = owners.get(session_id)
        if owner is not None and owner.get("subject") in allowed:
            continue
        if transport.is_terminated:
            continue
        try:
            await transport.terminate()
        except Exception as exc:  # noqa: BLE001 - close the rest first
            problem = problem or exc
            continue
        closed += 1
    if problem is not None:
        raise problem
    return closed


def uvicorn_config(asgi: ASGIApp) -> uvicorn.Config:
    return uvicorn.Config(
        asgi,
        # Unused: serve() is given the socket bound above. Kept equal to it.
        host=LISTEN_HOST,
        http=Protocol,
        ws="none",
        lifespan="on",
        # Logs go through the server's own handlers; no access log, since a
        # request line is the client's text.
        log_config=None,
        access_log=False,
        # Forwarded-for headers are the client's text too; never trusted.
        proxy_headers=False,
        forwarded_allow_ips="",
        server_header=False,
        date_header=False,
        limit_concurrency=web.MAX_CONNECTIONS,
        timeout_keep_alive=web.KEEP_ALIVE_SECONDS,
        timeout_graceful_shutdown=SHUTDOWN_SECONDS,
        h11_max_incomplete_event_size=web.MAX_HEADER_BYTES,
    )


def build_server(
    mcp: McpApp,
    heartbeat: Heartbeat,
    verifier: RemoteTokenVerifier,
    *,
    address: web.Address,
    remote: web.RemoteNow,
) -> uvicorn.Server:
    """The uvicorn server. `serve(sockets=[bind(port)])` runs it until SIGTERM or
    SIGINT, which uvicorn turns into a clean shutdown."""
    quiet_libraries()
    manager = session_manager(mcp, address)
    streams = web.Streams(remote)

    def failed(text: str) -> None:
        # Once a minute: a lasting failure would otherwise fill the log.
        logs.repeats.info(_log, text, logging.ERROR)

    async def sweeping() -> None:
        while True:
            await anyio.sleep(SWEEP_SECONDS)
            logs.repeats.flush()
            try:
                ended = streams.sweep()
            except Exception as exc:  # noqa: BLE001 - try again next time
                failed(f"Checking open requests failed ({type(exc).__name__})")
            else:
                if ended:
                    _log.info("Ended %d open requests whose caller no longer has access", ended)
            try:
                closed = await end_sessions(manager, streams.allowed())
            except Exception as exc:  # noqa: BLE001 - try again next time
                failed(f"Checking open sessions failed ({type(exc).__name__})")
            else:
                if closed:
                    _log.info("Closed %d sessions whose caller no longer has access", closed)

    @contextlib.asynccontextmanager
    async def running() -> AsyncIterator[None]:
        async with anyio.create_task_group() as group, manager.run():
            loop = asyncio.get_running_loop()

            def announce(_allowed: frozenset[str]) -> None:
                # On the heartbeat thread; see serve_stdio.
                loop.call_soon_threadsafe(group.start_soon, mcp.tools_changed)

            heartbeat.on_tools_changed = announce
            heartbeat.start()
            group.start_soon(sweeping)
            try:
                yield
            finally:
                heartbeat.on_tools_changed = None
                logs.repeats.flush(final=True)
                await verifier.close()
                group.cancel_scope.cancel()

    asgi = web.build(address, remote, verifier, manager.handle_request, running, streams=streams)
    return uvicorn.Server(uvicorn_config(asgi))


def _enabled(store: SettingsStore) -> bool:
    remote = store.current().settings.remote
    return remote is not None and remote.enabled


def main(*, service: bool = False) -> int:
    """`bridge-mail-mcp serve --http`. Returns 2 if it can't start.

    With `service` (launchd's `--service`) it returns 0 instead, so launchd,
    which restarts the server only after a failure, doesn't start it again
    every 30 seconds while the settings, the data folder, or the port are
    wrong. Under launchd it also doesn't start while remote access is off:
    launchd loads the agent at every login, including after `remote stop`.
    """
    logs.setup_logging()
    refused = 0 if service else 2
    try:
        paths.ensure_data_dir()
        store = SettingsStore(paths.settings_path())
        address = startup_address(store)
        if service and not _enabled(store):
            _log.info("Remote access is off, so the remote server didn't start")
            return 0
        sock = bind(address.port)
    except StartError as exc:
        _log.error("The remote server can't start: %s", exc)
        return refused
    except OSError as exc:
        _log.error("The remote server can't start: the data folder can't be used (%s)", exc)
        return refused
    log = ActivityLog(paths.activity_db_path())
    try:
        log.open()
    except ActivityError as exc:
        _log.error("Every tool refuses until the activity log can be opened")
        _log.error("Details: %s", exc, extra=logs.FILE_ONLY)
    # No default caller: each call's caller comes from its own request's token.
    guard = Guard(store, log, paths.bridge_cert_path(), context=None)
    heartbeat = Heartbeat(log, store, transport="http", pin_path=paths.bridge_cert_path())

    def current_remote() -> Remote | None:
        return store.current().settings.remote

    verifier = RemoteTokenVerifier(remote=current_remote, on_rejected=heartbeat.record_rejection)
    server = build_server(
        McpApp(guard), heartbeat, verifier, address=address, remote=current_remote
    )
    _log.info(
        "Serving over HTTP on %s:%s for %s, version %s",
        LISTEN_HOST,
        address.port,
        address.public_url,
        __version__,
    )
    done = False

    def cleanup() -> None:
        nonlocal done
        if done:
            return
        done = True
        heartbeat.stop()
        log.close()
        sock.close()
        _log.info("Stopped")

    # uvicorn shuts down cleanly on SIGTERM or SIGINT, then puts the previous
    # handler back and raises the signal again. These handlers make that
    # second delivery clean up and exit, instead of the default, which would
    # end the process before the finally below runs.
    for signum in (signal.SIGTERM, signal.SIGINT):
        signal.signal(signum, stop_handler(cleanup))
    try:
        anyio.run(functools.partial(server.serve, sockets=[sock]))
    finally:
        cleanup()
    return 0
