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
from collections.abc import AsyncIterator
from typing import Any, Final

import anyio
import uvicorn
from mcp.server.lowlevel import NotificationOptions, Server
from mcp.server.models import InitializationOptions
from mcp.server.streamable_http_manager import StreamableHTTPSessionManager
from mcp.server.transport_security import TransportSecuritySettings
from starlette.types import ASGIApp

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
QUIET_LIBRARIES: Final = ("sse_starlette", "mcp", "starlette", "uvicorn", "httpx2", "httpcore2")

_log = logging.getLogger(__name__)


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


def uvicorn_config(asgi: ASGIApp) -> uvicorn.Config:
    return uvicorn.Config(
        asgi,
        # Unused: serve() is given the socket bound above. Kept equal to it.
        host=LISTEN_HOST,
        http="h11",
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
    for name in QUIET_LIBRARIES:
        logging.getLogger(name).setLevel(logging.WARNING)
    manager = session_manager(mcp, address)

    @contextlib.asynccontextmanager
    async def running() -> AsyncIterator[None]:
        async with anyio.create_task_group() as group, manager.run():
            loop = asyncio.get_running_loop()

            def announce(_allowed: frozenset[str]) -> None:
                # On the heartbeat thread; see serve_stdio.
                loop.call_soon_threadsafe(group.start_soon, mcp.tools_changed)

            heartbeat.on_tools_changed = announce
            heartbeat.start()
            try:
                yield
            finally:
                heartbeat.on_tools_changed = None
                await verifier.close()
                group.cancel_scope.cancel()

    asgi = web.build(address, remote, verifier, manager.handle_request, running)
    return uvicorn.Server(uvicorn_config(asgi))


def main() -> int:
    """`bridge-mail-mcp serve --http`. Returns 2 if it can't start."""
    logs.setup_logging()
    paths.ensure_data_dir()
    store = SettingsStore(paths.settings_path())
    try:
        address = startup_address(store)
        sock = bind(address.port)
    except StartError as exc:
        _log.error("The remote server can't start: %s", exc)
        return 2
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
