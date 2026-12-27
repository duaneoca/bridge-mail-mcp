"""The remote server (SPEC section 6, "HTTP server").

Each test runs the real server under uvicorn on a free 127.0.0.1 port, with
the token checks pointed at a fake identity provider and the mail tools
replaced by a spy. Requests go over real HTTP.
"""

import sqlite3
import time
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager, closing
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

import anyio
import anyio.to_thread
import httpx2
import mcp_types as types
import pytest
from mcp import Client
from mcp.client.streamable_http import streamable_http_client

from bridge_mail_mcp import paths, policy, server
from bridge_mail_mcp.activity import ActivityLog, Heartbeat
from bridge_mail_mcp.auth.verify import Reason, RemoteTokenVerifier
from bridge_mail_mcp.context import LOCAL_STDIO, CallContext
from bridge_mail_mcp.http import app as web
from bridge_mail_mcp.http import serve
from bridge_mail_mcp.settings import (
    DEFAULT_SETTINGS,
    Remote,
    Settings,
    SettingsStore,
    save,
)
from tests.unit.test_auth import (
    AUDIENCE,
    ISSUER,
    SUBJECT,
    Provider,
    claims,
    token,
)
from tests.unit.test_server import ACCOUNT, Spy, no_mailbox

AUDIENCE_HOST = web.Address(AUDIENCE, 1).host
REMOTE = Remote(enabled=True, public_url=AUDIENCE, issuer=ISSUER, allowed_subjects=(SUBJECT,))
PUBLIC_HOST = "mail.example.com"


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture(autouse=True)
def _keep_signal_handlers() -> Iterator[None]:
    """`serve.main()` installs its own SIGTERM and SIGINT handlers; put pytest's back."""
    import signal  # noqa: PLC0415

    saved = {signum: signal.getsignal(signum) for signum in (signal.SIGTERM, signal.SIGINT)}
    yield
    for signum, handler in saved.items():
        signal.signal(signum, handler)


@dataclass
class Running:
    home: Path
    port: int
    spy: Spy
    provider: Provider
    rejected: list[Reason]
    heartbeat: Heartbeat
    mcp: server.McpApp

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}/mcp"

    @property
    def address(self) -> web.Address:
        return web.Address(AUDIENCE, self.port)

    def write(self, settings: Settings) -> None:
        save(self.home / "settings.json", settings)

    def rows(self) -> list[dict[str, Any]]:
        with closing(sqlite3.connect(self.home / "activity.db")) as connection:
            connection.row_factory = sqlite3.Row
            return [dict(row) for row in connection.execute("SELECT * FROM calls ORDER BY id")]

    def client(self, bearer: str | None = None, **headers: str) -> httpx2.AsyncClient:
        if bearer is not None:
            headers["Authorization"] = f"Bearer {bearer}"
        return httpx2.AsyncClient(headers=headers, trust_env=False, timeout=10)


def settings_with(remote: Remote | None = REMOTE, **changes: Any) -> Settings:
    return replace(DEFAULT_SETTINGS, account=ACCOUNT, remote=remote, **changes)


@asynccontextmanager
async def running(tmp_path: Path) -> AsyncIterator[Running]:
    store = SettingsStore(tmp_path / "settings.json")
    save(tmp_path / "settings.json", settings_with())
    log = ActivityLog(tmp_path / "activity.db")
    log.open()
    spy = Spy()
    guard = server.Guard(
        store, log, tmp_path / "cert.pem", handlers=spy.handlers(), opener=no_mailbox, context=None
    )
    heartbeat = Heartbeat(log, store, transport="http", pin_path=tmp_path / "cert.pem")
    provider = Provider()
    rejected: list[Reason] = []

    def remote() -> Remote | None:
        return store.current().settings.remote

    def record(reason: Reason) -> None:
        rejected.append(reason)
        heartbeat.record_rejection(reason)

    verifier = RemoteTokenVerifier(
        remote=remote, on_rejected=record, transport=httpx2.MockTransport(provider.handle)
    )
    sock = serve.bind(0)
    port = sock.getsockname()[1]
    mcp = server.McpApp(guard)
    uvicorn_server = serve.build_server(
        mcp, heartbeat, verifier, address=web.Address(AUDIENCE, port), remote=remote
    )
    async with anyio.create_task_group() as group:
        group.start_soon(lambda: uvicorn_server.serve(sockets=[sock]))
        with anyio.fail_after(10):
            while not uvicorn_server.started:
                await anyio.sleep(0.01)
        try:
            yield Running(tmp_path, port, spy, provider, rejected, heartbeat, mcp)
        finally:
            uvicorn_server.should_exit = True
    heartbeat.stop()
    log.close()
    sock.close()


@pytest.fixture
async def live(tmp_path: Path) -> AsyncIterator[Running]:
    async with running(tmp_path) as found:
        yield found


def good_token(**changes: Any) -> str:
    return token(claims(**changes))


@asynccontextmanager
async def mcp_client(live: Running, bearer: str, mode: str = "legacy") -> AsyncIterator[Client]:
    http = live.client(bearer)
    async with (
        http,
        Client(streamable_http_client(live.url, http_client=http), mode=mode) as client,
    ):
        yield client


# The address


def test_the_address_is_always_127_0_0_1() -> None:
    sock = serve.bind(0)
    try:
        assert sock.getsockname()[0] == "127.0.0.1"
    finally:
        sock.close()
    assert serve.LISTEN_HOST == "127.0.0.1"
    assert serve.uvicorn_config(lambda *_: None).host == "127.0.0.1"  # type: ignore[arg-type]


def test_a_port_in_use_is_a_plain_start_error() -> None:
    first = serve.bind(0)
    try:
        port = first.getsockname()[1]
        # SO_REUSEADDR doesn't allow two listeners on macOS or Linux.
        with pytest.raises(serve.StartError, match=f"port {port} on 127.0.0.1 can't be used"):
            serve.bind(port)
    finally:
        first.close()


def test_uvicorn_trusts_no_forwarded_headers_and_logs_no_requests() -> None:
    config = serve.uvicorn_config(lambda *_: None)  # type: ignore[arg-type]
    assert config.proxy_headers is False
    assert config.access_log is False
    assert config.limit_concurrency == web.MAX_CONNECTIONS
    assert config.h11_max_incomplete_event_size == web.MAX_HEADER_BYTES


def test_address_parts() -> None:
    address = web.Address("https://mail.example.com/mcp", 8765)
    assert address.host == PUBLIC_HOST
    assert address.origin == "https://mail.example.com"
    assert address.metadata_path == "/.well-known/oauth-protected-resource/mcp"
    assert (
        address.metadata_url == "https://mail.example.com/.well-known/oauth-protected-resource/mcp"
    )
    assert address.allowed_hosts == {PUBLIC_HOST, "127.0.0.1:8765"}
    root = web.Address("https://mail.example.com", 8765)
    assert root.path == "/"
    assert root.metadata_path == "/.well-known/oauth-protected-resource"


# Starting


@pytest.mark.parametrize(
    ("settings", "message"),
    [
        (None, "settings file is missing"),
        (settings_with(remote=None), "remote access isn't set up"),
        (settings_with(remote=Remote(issuer=ISSUER)), "remote access isn't set up"),
        (settings_with(remote=Remote(public_url=AUDIENCE)), "remote access isn't set up"),
    ],
)
def test_it_refuses_to_start_without_remote_settings(
    tmp_path: Path, settings: Settings | None, message: str
) -> None:
    if settings is not None:
        save(tmp_path / "settings.json", settings)
    with pytest.raises(serve.StartError, match=message):
        serve.startup_address(SettingsStore(tmp_path / "settings.json"))


def test_it_starts_with_remote_access_off(tmp_path: Path) -> None:
    """Calls refuse while it's off, so the app's switch needs no restart."""
    save(tmp_path / "settings.json", settings_with(remote=replace(REMOTE, enabled=False)))
    address = serve.startup_address(SettingsStore(tmp_path / "settings.json"))
    assert address == web.Address(AUDIENCE, REMOTE.port)


def test_main_returns_2_when_it_cant_start(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setenv("BRIDGE_MAIL_MCP_HOME", str(tmp_path / "home"))
    monkeypatch.setattr("bridge_mail_mcp.logs.setup_logging", lambda: None)
    assert serve.main() == 2
    assert "The remote server can't start: the settings file is missing" in caplog.text
    assert not paths.activity_db_path().exists()


# Host, Origin, and routes


@pytest.mark.anyio
@pytest.mark.parametrize(
    "host", ["evil.example", "localhost:1", "127.0.0.1", "MAIL.EXAMPLE.COM", ""]
)
async def test_other_host_names_get_421(live: Running, host: str) -> None:
    async with live.client(good_token()) as http:
        for path in ("/mcp", "/.well-known/oauth-protected-resource/mcp", "/other"):
            response = await http.get(f"http://127.0.0.1:{live.port}{path}", headers={"Host": host})
            assert response.status_code == 421
    assert live.rejected == []  # the token was never looked at


@pytest.mark.anyio
async def test_the_public_host_name_is_accepted(live: Running) -> None:
    async with live.client(Host=PUBLIC_HOST) as http:
        response = await http.post(live.url, json={})
    assert response.status_code == 401


@pytest.mark.anyio
async def test_another_origin_gets_403(live: Running) -> None:
    async with live.client(good_token(), Origin="https://evil.example") as http:
        response = await http.post(live.url, json={})
    assert response.status_code == 403
    assert "access-control-allow-origin" not in response.headers


@pytest.mark.anyio
@pytest.mark.parametrize(
    "path", ["/", "/mcp/", "/MCP", "/mcp/x", "/.well-known/oauth-protected-resource", "/docs"]
)
async def test_other_paths_get_404_without_a_token_check(live: Running, path: str) -> None:
    async with live.client(good_token()) as http:
        response = await http.post(f"http://127.0.0.1:{live.port}{path}", json={})
    assert response.status_code == 404
    assert live.rejected == []


# Metadata


@pytest.mark.anyio
async def test_metadata_describes_the_resource(live: Running) -> None:
    async with live.client() as http:
        response = await http.get(
            f"http://127.0.0.1:{live.port}/.well-known/oauth-protected-resource/mcp"
        )
    assert response.status_code == 200
    assert response.json() == {
        "resource": AUDIENCE,
        "authorization_servers": [ISSUER],
        "scopes_supported": sorted(policy.SCOPES),
        "bearer_methods_supported": ["header"],
        "resource_name": "bridge-mail-mcp",
    }


@pytest.mark.anyio
@pytest.mark.parametrize(
    "remote",
    [
        replace(REMOTE, enabled=False),
        replace(REMOTE, public_url="https://other.example.com/mcp"),
        None,
    ],
)
async def test_metadata_is_404_unless_this_address_is_on(
    live: Running, remote: Remote | None
) -> None:
    live.write(settings_with(remote=remote))
    async with live.client() as http:
        response = await http.get(
            f"http://127.0.0.1:{live.port}/.well-known/oauth-protected-resource/mcp"
        )
    assert response.status_code == 404


@pytest.mark.anyio
async def test_metadata_answers_only_get(live: Running) -> None:
    async with live.client() as http:
        response = await http.post(
            f"http://127.0.0.1:{live.port}/.well-known/oauth-protected-resource/mcp"
        )
    assert response.status_code == 405


# Tokens


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("authorization", "token_sent"),
    [
        (None, False),
        ("Bearer", False),
        ("Basic dXNlcjpwYXNz", False),
        ("bearer not.a.token", True),
        ("Bearer x.y.z", True),
    ],
)
async def test_requests_without_a_valid_token_get_401(
    live: Running, authorization: str | None, token_sent: bool
) -> None:
    headers = {} if authorization is None else {"Authorization": authorization}
    async with live.client(**headers) as http:
        response = await http.post(live.url, json={"jsonrpc": "2.0", "id": 1, "method": "ping"})
    assert response.status_code == 401
    challenge = response.headers["www-authenticate"]
    assert challenge.startswith("Bearer ")
    # RFC 6750 section 3.1: the challenge names an error only when a token was sent.
    assert ('error="invalid_token"' in challenge) is token_sent
    assert (
        'resource_metadata="https://mail.example.com/.well-known/oauth-protected-resource/mcp"'
        in challenge
    )
    assert live.spy.calls == []
    assert live.rows() == []


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("bad", "reason"),
    [
        (lambda: good_token(sub="someone-else"), "subject_not_allowed"),
        (lambda: good_token(aud="https://other.example.com/mcp"), "wrong_audience"),
        (lambda: good_token(exp=1), "expired"),
        (lambda: good_token(iss="https://evil.example.com/"), "wrong_issuer"),
    ],
)
async def test_bad_tokens_are_refused_and_counted(live: Running, bad: Any, reason: Reason) -> None:
    async with live.client(bad()) as http:
        response = await http.post(live.url, json={})
    assert response.status_code == 401
    assert live.rejected == [reason]
    live.heartbeat.tick()
    with closing(sqlite3.connect(live.home / "activity.db")) as connection:
        [(count,)] = connection.execute("SELECT remote_rejected_count FROM heartbeat")
    assert count == 1


@pytest.mark.anyio
async def test_a_request_without_a_token_isnt_counted(live: Running) -> None:
    """Clients ask once without a token to find the metadata; that's not an attack."""
    async with live.client() as http:
        await http.post(live.url, json={})
    assert live.rejected == []


@pytest.mark.anyio
async def test_a_huge_header_is_refused(live: Running) -> None:
    async with live.client(good_token(), Junk="x" * (web.MAX_HEADER_BYTES + 1)) as http:
        try:
            response = await http.post(live.url, json={})
        except httpx2.HTTPError:
            pass  # the connection was closed
        else:
            assert response.status_code >= 400
    assert live.rejected == []


@pytest.mark.anyio
async def test_a_huge_body_is_refused(live: Running) -> None:
    async with live.client(good_token()) as http:
        response = await http.post(
            live.url,
            content=b"[" + b" " * web.MAX_BODY_BYTES + b"]",
            headers={
                "Content-Type": "application/json",
                "Accept": "application/json, text/event-stream",
            },
        )
    assert response.status_code == 413
    assert live.spy.calls == []


@pytest.mark.anyio
async def test_a_slow_body_is_dropped(live: Running, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(web, "BODY_SECONDS", 0.3)
    head = (
        f"POST /mcp HTTP/1.1\r\nHost: 127.0.0.1:{live.port}\r\n"
        f"Authorization: Bearer {good_token()}\r\nContent-Type: application/json\r\n"
        "Accept: application/json, text/event-stream\r\nContent-Length: 100\r\n\r\n{"
    )
    with anyio.fail_after(5):
        async with await anyio.connect_tcp("127.0.0.1", live.port) as stream:
            await stream.send(head.encode())
            answer = b""
            try:
                while chunk := await stream.receive():
                    answer += chunk
            except (anyio.EndOfStream, anyio.BrokenResourceError, ConnectionError):
                pass
    # Dropped: closed without an answer, or answered with an error.
    assert answer == b"" or int(answer.split()[1]) >= 400
    assert live.spy.calls == []


# Calls


@pytest.mark.anyio
@pytest.mark.parametrize("mode", ["legacy", "2026-07-28"])
async def test_a_call_runs_as_the_tokens_subject(live: Running, mode: str) -> None:
    async with mcp_client(live, good_token(), mode) as client:
        result = await client.call_tool("search", {"folder": "INBOX"})
        assert not result.is_error
        names = {tool.name for tool in (await client.list_tools()).tools}
    assert names == set(policy.READ_ONLY_TOOLS)
    [(name, call, _args)] = live.spy.calls
    assert name == "search"
    assert call.context.transport == "http"
    assert call.context.caller == SUBJECT
    assert call.context.scopes == frozenset({"mail:read"})
    [row] = live.rows()
    assert (row["transport"], row["caller"], row["tool"], row["outcome"]) == (
        "http",
        SUBJECT,
        "search",
        "ok",
    )


@pytest.mark.anyio
async def test_a_write_is_refused_under_the_remote_ceiling(live: Running) -> None:
    live.write(settings_with(profile="organize"))
    bearer = good_token(scope="mail:read mail:organize")
    async with mcp_client(live, bearer) as client:
        result = await client.call_tool(
            "create_draft", {"to": ["a@example.test"], "subject": "s", "body": "b"}
        )
    assert result.is_error
    assert live.spy.calls == []
    [row] = live.rows()
    assert (row["caller"], row["reason"]) == (SUBJECT, "remote_not_allowed")


@pytest.mark.anyio
async def test_turning_remote_access_off_refuses_the_next_request(live: Running) -> None:
    """The token checks refuse first, so the request never reaches the guard."""
    async with live.client(good_token()) as http:
        await http.post(live.url, json={})
        live.write(settings_with(remote=replace(REMOTE, enabled=False)))
        response = await http.post(live.url, json={})
    assert response.status_code == 401
    assert live.rejected == ["remote_off"]


@pytest.mark.anyio
async def test_the_guard_refuses_too_when_remote_access_is_off(live: Running) -> None:
    """A request that passed the token checks just before the switch still
    meets the guard, which reads the settings again for every call."""
    async with mcp_client(live, good_token()) as client:
        assert not (await client.call_tool("search", {"folder": "INBOX"})).is_error
    caller = live.spy.calls[0][1].context
    off = settings_with(remote=replace(REMOTE, enabled=False))
    refusal = policy.check_call(off, "search", {}, caller)
    assert refusal is not None
    assert refusal.code == "remote_off"


@pytest.mark.anyio
async def test_a_token_without_mail_read_reaches_only_refusals(live: Running) -> None:
    async with mcp_client(live, good_token(scope="openid")) as client:
        result = await client.call_tool("search", {"folder": "INBOX"})
        names = [tool.name for tool in (await client.list_tools()).tools]
    assert result.is_error
    assert names == ["get_permissions"]
    assert live.rows()[-1]["reason"] == "no_read_scope"


@pytest.mark.anyio
async def test_another_subjects_token_cant_use_a_session(live: Running) -> None:
    live.write(settings_with(remote=replace(REMOTE, allowed_subjects=(SUBJECT, "auth0|2"))))
    accept = {"Accept": "application/json, text/event-stream"}
    initialize = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "initialize",
        "params": {
            "protocolVersion": "2025-11-25",
            "capabilities": {},
            "clientInfo": {"name": "test", "version": "1"},
        },
    }
    async with live.client(good_token(), **accept) as owner:
        opened = await owner.post(live.url, json=initialize)
        session = opened.headers["mcp-session-id"]
    other = good_token(sub="auth0|2")
    async with live.client(other, **accept) as intruder:
        response = await intruder.post(
            live.url,
            json={"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
            headers={"Mcp-Session-Id": session, "Mcp-Protocol-Version": "2025-11-25"},
        )
    assert response.status_code == 404


@pytest.mark.anyio
async def test_tool_list_changes_reach_http_clients(live: Running) -> None:
    async with mcp_client(live, good_token()) as client:
        await client.list_tools()
        assert len(live.mcp._sessions) == 1
        await live.mcp.tools_changed()  # what the heartbeat triggers


def test_remote_caller_needs_a_verified_token() -> None:
    @dataclass
    class Request:
        scope: dict[str, Any]

    @dataclass
    class Ctx:
        request: Any

    assert server.remote_caller(Ctx(None)) is None  # type: ignore[arg-type]
    assert server.remote_caller(Ctx(Request({}))) is None  # type: ignore[arg-type]
    assert server.remote_caller(Ctx(Request({"user": "someone"}))) is None  # type: ignore[arg-type]


# Edges, driven directly


class Sent:
    def __init__(self) -> None:
        self.messages: list[dict[str, Any]] = []

    async def __call__(self, message: Any) -> None:
        self.messages.append(message)

    @property
    def status(self) -> int | None:
        return next((m["status"] for m in self.messages if "status" in m), None)


async def _nothing(*_args: Any) -> None:
    raise AssertionError("must not be reached")


nothing: Any = _nothing


@pytest.mark.anyio
async def test_host_check_passes_other_scope_types_through() -> None:
    seen: list[str] = []

    async def app(scope: Any, _receive: Any, _send: Any) -> None:
        seen.append(scope["type"])

    check = web.HostCheck(app, web.Address(AUDIENCE, 1))
    await check({"type": "websocket", "headers": []}, nothing, Sent())
    assert seen == ["websocket"]


@pytest.mark.anyio
async def test_two_host_headers_get_421() -> None:
    sent = Sent()
    check = web.HostCheck(nothing, web.Address(AUDIENCE, 1))
    headers = [(b"host", b"mail.example.com"), (b"host", b"mail.example.com")]
    await check({"type": "http", "headers": headers}, nothing, sent)
    assert sent.status == 421


@pytest.mark.anyio
async def test_a_client_that_leaves_mid_body_gets_nothing() -> None:
    sent = Sent()

    async def leave() -> Any:
        return {"type": "http.disconnect"}

    await web.BodyDeadline(nothing)({"type": "http", "method": "POST"}, leave, sent)
    assert sent.messages == []


@pytest.mark.anyio
async def test_the_body_is_handed_on_once_then_only_disconnects() -> None:
    parts = iter(
        [
            {"type": "http.request", "body": b"ab", "more_body": True},
            {"type": "http.request", "body": b"c", "more_body": False},
            {"type": "http.disconnect"},
        ]
    )
    seen: list[Any] = []

    async def receive() -> Any:
        return next(parts)

    async def app(_scope: Any, inner: Any, _send: Any) -> None:
        seen.append(await inner())
        seen.append(await inner())

    await web.BodyDeadline(app)({"type": "http", "method": "POST"}, receive, Sent())
    assert seen == [
        {"type": "http.request", "body": b"abc", "more_body": False},
        {"type": "http.disconnect"},
    ]


@pytest.mark.anyio
async def test_metadata_is_404_when_the_settings_cant_be_read() -> None:
    def broken() -> Remote | None:
        raise OSError

    sent = Sent()
    await web.Metadata(web.Address(AUDIENCE, 1), broken)({"method": "GET"}, nothing, sent)
    assert sent.status == 404


@pytest.mark.anyio
async def test_metadata_head_has_no_body() -> None:
    sent = Sent()
    await web.Metadata(web.Address(AUDIENCE, 1), lambda: REMOTE)({"method": "HEAD"}, nothing, sent)
    assert sent.status == 200
    assert sent.messages[-1]["body"] == b""


@pytest.mark.anyio
async def test_lifespan_reports_a_failed_start() -> None:
    @asynccontextmanager
    async def broken() -> AsyncIterator[None]:
        raise RuntimeError
        yield  # pragma: no cover

    sent = Sent()

    async def startup() -> Any:
        return {"type": "lifespan.startup"}

    await web.Lifespan(nothing, broken)({"type": "lifespan"}, startup, sent)
    assert sent.messages == [{"type": "lifespan.startup.failed", "message": "RuntimeError"}]


@pytest.mark.anyio
async def test_lifespan_ignores_anything_but_startup() -> None:
    sent = Sent()

    async def shutdown() -> Any:
        return {"type": "lifespan.shutdown"}

    await web.Lifespan(nothing, nothing)({"type": "lifespan"}, shutdown, sent)
    assert sent.messages == []


def test_remote_caller_refuses_a_token_without_a_subject_or_a_broken_request() -> None:
    from mcp.server.auth.middleware.bearer_auth import AuthenticatedUser  # noqa: PLC0415
    from mcp.server.auth.provider import AccessToken  # noqa: PLC0415

    @dataclass
    class Request:
        scope: dict[str, Any]

    @dataclass
    class Ctx:
        request: Any

    user = AuthenticatedUser(AccessToken(token="t", client_id="c", scopes=["mail:read"]))
    assert server.remote_caller(Ctx(Request({"user": user}))) is None  # type: ignore[arg-type]

    class Broken:
        @property
        def scope(self) -> dict[str, Any]:
            raise RuntimeError

    assert server.remote_caller(Ctx(Broken())) is None  # type: ignore[arg-type]


def test_only_sessions_with_an_id_are_remembered_and_only_so_many(tmp_path: Path) -> None:
    store = SettingsStore(tmp_path / "settings.json")
    guard = server.Guard(store, ActivityLog(tmp_path / "a.db"), tmp_path / "c", context=None)
    app = server.McpApp(guard)

    @dataclass
    class Request:
        headers: dict[str, str]

    @dataclass
    class Ctx:
        request: Any
        session: Any

    app._remember(Ctx(Request({}), "modern"))  # type: ignore[arg-type]
    assert app._sessions == {}
    for number in range(server.MAX_LISTENERS + 5):
        app._remember(Ctx(Request({"mcp-session-id": str(number)}), number))  # type: ignore[arg-type]
    assert len(app._sessions) == server.MAX_LISTENERS
    assert "0" not in app._sessions
    app._remember(Ctx(Request({"mcp-session-id": "5"}), "newer"))  # type: ignore[arg-type]
    assert list(app._sessions)[-1] == "5"
    assert str(app._sessions["5"]) == "newer"


@pytest.mark.anyio
async def test_the_heartbeat_announces_list_changes(live: Running) -> None:
    told = anyio.Event()

    async def changed() -> None:
        told.set()

    live.mcp.tools_changed = changed  # type: ignore[method-assign]
    announce = live.heartbeat.on_tools_changed
    assert announce is not None
    await anyio.to_thread.run_sync(announce, frozenset())
    with anyio.fail_after(5):
        await told.wait()


def test_main_serves_and_cleans_up(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setenv("BRIDGE_MAIL_MCP_HOME", str(tmp_path / "home"))
    monkeypatch.setattr("bridge_mail_mcp.logs.setup_logging", lambda: None)
    paths.ensure_data_dir()
    save(paths.settings_path(), settings_with())
    real_bind = serve.bind
    monkeypatch.setattr(serve, "bind", lambda _port: real_bind(0))
    served: list[Any] = []

    async def serve_once(self: Any, sockets: Any) -> None:
        served.append(sockets[0].getsockname())

    monkeypatch.setattr("uvicorn.Server.serve", serve_once)
    caplog.set_level("INFO")
    assert serve.main() == 0
    assert served[0][0] == "127.0.0.1"
    assert "Serving over HTTP on 127.0.0.1" in caplog.text
    assert "Stopped" in caplog.text


def test_main_still_serves_when_the_activity_log_cant_open(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """Like stdio: it runs, and every call refuses until the log opens."""
    monkeypatch.setenv("BRIDGE_MAIL_MCP_HOME", str(tmp_path / "home"))
    monkeypatch.setattr("bridge_mail_mcp.logs.setup_logging", lambda: None)
    paths.ensure_data_dir()
    save(paths.settings_path(), settings_with())
    paths.activity_db_path().mkdir()
    real_bind, real_build = serve.bind, serve.build_server
    monkeypatch.setattr(serve, "bind", lambda _port: real_bind(0))
    seen: list[Remote | None] = []

    def build(*args: Any, **kwargs: Any) -> Any:
        seen.append(kwargs["remote"]())
        return real_build(*args, **kwargs)

    async def serve_once(_self: Any, sockets: Any) -> None:
        del sockets

    monkeypatch.setattr(serve, "build_server", build)
    monkeypatch.setattr("uvicorn.Server.serve", serve_once)
    assert serve.main() == 0
    assert "Every tool refuses until the activity log can be opened" in caplog.text
    assert seen == [REMOTE]


def test_libraries_never_log_below_warning(tmp_path: Path) -> None:
    """sse_starlette logs every event it sends at DEBUG, mail included."""
    import logging  # noqa: PLC0415

    logging.getLogger("sse_starlette").setLevel(logging.DEBUG)
    store = SettingsStore(tmp_path / "settings.json")
    log = ActivityLog(tmp_path / "a.db")
    guard = server.Guard(store, log, tmp_path / "c", context=None)
    heartbeat = Heartbeat(log, store, transport="http")
    verifier = RemoteTokenVerifier(remote=lambda: REMOTE)
    serve.build_server(
        server.McpApp(guard),
        heartbeat,
        verifier,
        address=web.Address(AUDIENCE, 1),
        remote=lambda: REMOTE,
    )
    for name in serve.QUIET_LIBRARIES:
        assert logging.getLogger(name).getEffectiveLevel() >= logging.WARNING, name


def free_port() -> int:
    sock = serve.bind(0)
    try:
        port: int = sock.getsockname()[1]
        return port
    finally:
        sock.close()


def test_sigterm_stops_cleanly(tmp_path: Path) -> None:
    """uvicorn shuts down, raises SIGTERM again, and the server's own handler
    removes its heartbeat row and logs that it stopped."""
    import os  # noqa: PLC0415
    import signal  # noqa: PLC0415
    import subprocess  # noqa: PLC0415
    import sys  # noqa: PLC0415
    import time  # noqa: PLC0415

    home = tmp_path / "home"
    home.mkdir(mode=0o700)
    save(home / "settings.json", settings_with(remote=replace(REMOTE, port=free_port())))
    process = subprocess.Popen(
        [sys.executable, "-m", "bridge_mail_mcp", "serve", "--http"],
        env={**os.environ, "BRIDGE_MAIL_MCP_HOME": str(home)},
        stderr=subprocess.PIPE,
    )
    try:
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            log = home / "logs" / "server.log"
            if log.exists() and b"Settings are valid" in log.read_bytes():
                break
            time.sleep(0.1)
        process.send_signal(signal.SIGTERM)
        assert process.wait(timeout=20) == 128 + signal.SIGTERM
    finally:
        if process.poll() is None:
            process.kill()
    assert b"Stopped" in (home / "logs" / "server.log").read_bytes()
    with closing(sqlite3.connect(home / "activity.db")) as connection:
        assert connection.execute("SELECT count(*) FROM heartbeat").fetchone() == (0,)


def test_main_returns_2_when_the_port_is_taken(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setenv("BRIDGE_MAIL_MCP_HOME", str(tmp_path / "home"))
    monkeypatch.setattr("bridge_mail_mcp.logs.setup_logging", lambda: None)
    paths.ensure_data_dir()
    taken = serve.bind(0)
    try:
        port = taken.getsockname()[1]
        save(paths.settings_path(), settings_with(remote=replace(REMOTE, port=port)))
        assert serve.main() == 2
    finally:
        taken.close()
    assert f"port {port} on 127.0.0.1 can't be used" in caplog.text


@pytest.mark.anyio
async def test_lifespan_reports_a_failed_shutdown_as_such() -> None:
    @asynccontextmanager
    async def fails_on_exit() -> AsyncIterator[None]:
        yield
        raise RuntimeError

    messages = iter([{"type": "lifespan.startup"}, {"type": "lifespan.shutdown"}])

    async def receive() -> Any:
        return next(messages)

    sent = Sent()
    await web.Lifespan(nothing, fails_on_exit)({"type": "lifespan"}, receive, sent)
    assert [m["type"] for m in sent.messages] == [
        "lifespan.startup.complete",
        "lifespan.shutdown.failed",
    ]


# Fable review fixes: connections, library logs, revocation, sessions, waiting calls.


def raw_request(port: int, data: bytes, wait: float = 5.0) -> bytes:
    """Send bytes on a fresh connection; return all the server sent before closing."""
    import socket  # noqa: PLC0415

    with socket.create_connection(("127.0.0.1", port), timeout=wait) as sock:
        sock.sendall(data)
        received = b""
        while chunk := sock.recv(65536):
            received += chunk
    return received


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("request_line", "host", "status"),
    [
        (b"GET /elsewhere", AUDIENCE_HOST, b"404"),
        (b"POST /mcp", AUDIENCE_HOST, b"401"),
        (b"POST /mcp", "evil.example", b"421"),
    ],
)
async def test_every_refusal_closes_its_connection(
    live: Running, request_line: bytes, host: str, status: bytes
) -> None:
    data = request_line + b" HTTP/1.1\r\nHost: " + host.encode() + b"\r\nContent-Length: 0\r\n\r\n"
    received = await anyio.to_thread.run_sync(raw_request, live.port, data)
    assert received.split(b" ")[1] == status
    assert b"connection: close" in received.lower()


@pytest.mark.anyio
async def test_paths_are_matched_as_sent(live: Running) -> None:
    async with live.client() as http:
        encoded = await http.post(f"http://127.0.0.1:{live.port}/mc%70")
        query = await http.post(f"http://127.0.0.1:{live.port}/mcp?x=1")
    assert encoded.status_code == 404
    assert query.status_code == 401


@pytest.mark.anyio
@pytest.mark.parametrize("data", [b"", b"POST /mcp HTTP/1.1\r\nHost: 127.0"])
async def test_a_connection_that_sends_no_whole_request_is_closed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, data: bytes
) -> None:
    monkeypatch.setattr(serve, "IDLE_SECONDS", 0.2)
    monkeypatch.setattr(serve, "FIRST_REQUEST_SECONDS", 0.2)
    async with running(tmp_path) as live:
        started = anyio.current_time()
        received = await anyio.to_thread.run_sync(raw_request, live.port, data)
        assert received == b""
        assert anyio.current_time() - started < 3


@pytest.mark.anyio
async def test_an_idle_kept_alive_connection_is_closed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """After a response, partial headers stop uvicorn's own keep-alive timer."""
    monkeypatch.setattr(serve, "IDLE_SECONDS", 0.2)
    monkeypatch.setattr(serve, "FIRST_REQUEST_SECONDS", 0.2)
    first = b"GET /.well-known/oauth-protected-resource/mcp HTTP/1.1\r\nHost: 127.0.0.1:%d\r\n\r\n"
    async with running(tmp_path) as live:
        data = (first % live.port) + b"GET /mcp HTTP/1.1\r\nHo"
        started = anyio.current_time()
        received = await anyio.to_thread.run_sync(raw_request, live.port, data)
        assert received.startswith(b"HTTP/1.1 200")
        assert anyio.current_time() - started < 3


@pytest.mark.anyio
async def test_a_request_ends_when_its_caller_loses_access(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A slow request (here, a body still arriving) is ended by the sweep."""
    monkeypatch.setattr(serve, "SWEEP_SECONDS", 0.05)
    async with running(tmp_path) as live:
        data = (
            b"POST /mcp HTTP/1.1\r\nHost: 127.0.0.1:%d\r\nAuthorization: Bearer %s\r\n"
            b"Content-Type: application/json\r\nContent-Length: 100\r\n\r\n{"
        ) % (live.port, good_token().encode())

        async def remove_subject() -> None:
            await anyio.sleep(0.5)
            live.write(settings_with(remote=replace(REMOTE, allowed_subjects=("someone-else",))))

        async with anyio.create_task_group() as group:
            group.start_soon(remove_subject)
            started = anyio.current_time()
            received = await anyio.to_thread.run_sync(raw_request, live.port, data)
        assert anyio.current_time() - started < web.BODY_SECONDS - 2
        assert not received.startswith(b"HTTP/1.1 2")


@pytest.mark.anyio
async def test_streams_end_at_expiry_and_on_sweep() -> None:
    remote = replace(REMOTE, allowed_subjects=(SUBJECT, "auth0|kept"))

    class Token:
        def __init__(self, subject: str, expires_at: int | None) -> None:
            self.subject, self.expires_at = subject, expires_at

    class User:
        def __init__(self, token: Token) -> None:
            self.access_token = token

    streams = web.Streams(lambda: remote)
    ended: list[str] = []

    async def forever(scope: Any, _receive: Any, _send: Any) -> None:
        try:
            await anyio.sleep_forever()
        finally:
            ended.append(scope["name"])

    tracked = streams.wrap(forever)
    import time  # noqa: PLC0415

    async with anyio.create_task_group() as group:
        for name, subject, expires in [
            # At least a full second away: `+ 1` can be a few ms off near a
            # second's end, and the stream would end before it is counted.
            ("expires", SUBJECT, int(time.time()) + 2),
            ("removed", SUBJECT, None),
            ("kept", "auth0|kept", None),
        ]:
            start: Any = tracked
            group.start_soon(
                start, {"user": User(Token(subject, expires)), "name": name}, None, None
            )
        await anyio.sleep(0.1)
        assert len(streams) == 3
        assert streams.sweep() == 0
        with anyio.fail_after(4):
            while "expires" not in ended:
                await anyio.sleep(0.05)
        remote = replace(REMOTE, allowed_subjects=("auth0|kept",))
        assert streams.sweep() == 1
        await anyio.sleep(0.05)
        assert sorted(ended) == ["expires", "removed"]
        remote = replace(REMOTE, enabled=False)
        assert streams.sweep() == 1
    assert sorted(ended) == ["expires", "kept", "removed"]
    assert len(streams) == 0


@pytest.mark.anyio
async def test_a_stream_ends_by_the_wall_clock_after_the_mac_slept() -> None:
    """The event loop's clock stops during sleep; the token's expiry doesn't."""
    now = [time.time()]
    streams = web.Streams(lambda: REMOTE, clock=lambda: now[0])
    ended: list[bool] = []

    class Token:
        subject, expires_at = SUBJECT, int(now[0]) + 600

    class User:
        access_token = Token()

    async def forever(_scope: Any, _receive: Any, _send: Any) -> None:
        try:
            await anyio.sleep_forever()
        finally:
            ended.append(True)

    async with anyio.create_task_group() as group:
        start: Any = streams.wrap(forever)
        group.start_soon(start, {"user": User()}, None, None)
        await anyio.sleep(0.05)
        assert streams.sweep() == 0
        now[0] += 601  # an hour asleep, as the loop's clock sees no time pass
        assert streams.sweep() == 1
    assert ended == [True]
    assert len(streams) == 0


class FakeTransport:
    def __init__(self, broken: bool = False) -> None:
        self.is_terminated = False
        self.broken = broken

    async def terminate(self) -> None:
        if self.broken:
            raise RuntimeError("stuck")
        self.is_terminated = True


@pytest.mark.anyio
async def test_sessions_of_a_removed_caller_are_closed(tmp_path: Path) -> None:
    """Uses the SDK's own session manager, so a change to its fields fails here."""
    guard = server.Guard(
        SettingsStore(tmp_path / "settings.json"),
        ActivityLog(tmp_path / "activity.db"),
        tmp_path / "cert.pem",
        opener=no_mailbox,
        context=None,
    )
    manager = serve.session_manager(server.McpApp(guard), web.Address(AUDIENCE, 8765))
    kept, removed, done = FakeTransport(), FakeTransport(), FakeTransport()
    done.is_terminated = True
    for session_id, subject, transport in [
        ("kept", SUBJECT, kept),
        ("removed", "auth0|gone", removed),
        ("done", "auth0|gone", done),
    ]:
        manager._session_owners[session_id] = {
            "client_id": "c",
            "issuer": ISSUER,
            "subject": subject,
        }
        manager._server_instances[session_id] = transport  # type: ignore[assignment]
    assert await serve.end_sessions(manager, frozenset({SUBJECT})) == 1
    assert removed.is_terminated
    assert not kept.is_terminated
    # Remote access off: nobody is allowed.
    assert await serve.end_sessions(manager, frozenset()) == 1
    assert kept.is_terminated


@pytest.mark.anyio
async def test_one_session_that_wont_close_doesnt_keep_the_others_open(tmp_path: Path) -> None:
    guard = server.Guard(
        SettingsStore(tmp_path / "settings.json"),
        ActivityLog(tmp_path / "activity.db"),
        tmp_path / "cert.pem",
        opener=no_mailbox,
        context=None,
    )
    manager = serve.session_manager(server.McpApp(guard), web.Address(AUDIENCE, 8765))
    broken, ownerless, other = FakeTransport(broken=True), FakeTransport(), FakeTransport()
    manager._session_owners["broken"] = {"client_id": "c", "issuer": ISSUER, "subject": "gone"}
    manager._session_owners["other"] = {"client_id": "c", "issuer": ISSUER, "subject": "gone"}
    for session_id, transport in [("broken", broken), ("ownerless", ownerless), ("other", other)]:
        manager._server_instances[session_id] = transport  # type: ignore[assignment]
    with pytest.raises(RuntimeError):
        await serve.end_sessions(manager, frozenset({SUBJECT}))
    # The session without a recorded owner is closed: nobody vouches for it.
    assert ownerless.is_terminated
    assert other.is_terminated


@pytest.mark.anyio
async def test_streams_refuse_a_request_without_a_subject() -> None:
    sent = Sent()
    await web.Streams(lambda: REMOTE).wrap(_nothing)({"user": None}, None, sent)  # type: ignore[arg-type]
    assert sent.messages[0]["status"] == 401


def test_library_warnings_go_to_server_log_in_fixed_words(
    caplog: pytest.LogCaptureFixture, capsys: pytest.CaptureFixture[str]
) -> None:
    import logging  # noqa: PLC0415

    serve.quiet_libraries()
    serve.quiet_libraries()  # a second start replaces the relay, not adds one
    for name in serve.QUIET_LIBRARIES:
        library = logging.getLogger(name)
        assert not library.propagate
        assert sum(isinstance(h, serve.LibraryRelay) for h in library.handlers) == 1
    with caplog.at_level(logging.INFO, logger="bridge_mail_mcp"):
        logging.getLogger("uvicorn.error").warning("Bad thing: %s", "SECRET-REQUEST-TEXT")
        logging.getLogger("uvicorn.error").warning("Exceeded concurrency limit.")
        logging.getLogger("uvicorn.error").warning("Unsupported upgrade request.")
        try:
            raise ValueError("SECRET-IN-EXCEPTION")  # noqa: TRY301
        except ValueError:
            logging.getLogger("mcp.server.streamable_http").exception("Error %s", "SECRET")
    ours = [r for r in caplog.records if r.name.startswith("bridge_mail_mcp")]
    assert [r.getMessage() for r in ours] == [
        "A web library logged a warning (uvicorn.error); its text isn't kept",
        "Too many connections at once; a request got error 503",
        "A web library logged an error (mcp.server.streamable_http, ValueError); "
        "its text isn't kept",
    ]
    assert all(r.exc_info is None for r in ours)
    assert "SECRET" not in capsys.readouterr().err


def test_library_lines_repeat_at_most_once_a_minute() -> None:
    import logging  # noqa: PLC0415

    now = [0.0]
    target = logging.getLogger("bridge_mail_mcp.test_relay")
    written: list[str] = []

    class Catch(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            written.append(record.getMessage())

    target.addHandler(Catch())
    relay = serve.LibraryRelay(target, clock=lambda: now[0])
    record = logging.LogRecord("uvicorn.error", logging.WARNING, "", 0, "x %s", ("y",), None)
    relay.emit(record)
    now[0] = 59.0
    relay.emit(record)
    now[0] = 61.0
    relay.emit(record)
    assert len(written) == 2


def test_a_broken_library_record_doesnt_break_logging(monkeypatch: pytest.MonkeyPatch) -> None:
    import logging  # noqa: PLC0415

    relay = serve.LibraryRelay(logging.getLogger("bridge_mail_mcp.test_relay"), clock=_raise)
    failed: list[logging.LogRecord] = []
    monkeypatch.setattr(relay, "handleError", failed.append)
    record = logging.LogRecord("mcp", logging.WARNING, "", 0, "x", None, None)
    relay.emit(record)
    assert failed == [record]


def _raise() -> float:
    raise RuntimeError


def test_modern_requests_are_never_remembered_as_sessions(tmp_path: Path) -> None:
    """On 2026-07-28 the session header is the client's own text; it mustn't
    replace or push out a real session."""
    store = SettingsStore(tmp_path / "settings.json")
    guard = server.Guard(store, ActivityLog(tmp_path / "a.db"), tmp_path / "c", context=None)
    app = server.McpApp(guard)

    @dataclass
    class Request:
        headers: dict[str, str]

    @dataclass
    class Ctx:
        request: Any
        session: Any

    app._remember(Ctx(Request({"mcp-session-id": "real"}), "victim"))  # type: ignore[arg-type]
    modern = {"mcp-session-id": "real", "mcp-protocol-version": "2026-07-28"}
    app._remember(Ctx(Request(modern), "attacker"))  # type: ignore[arg-type]
    for number in range(server.MAX_LISTENERS + 5):
        junk = {"mcp-session-id": str(number), "mcp-protocol-version": "2026-07-28"}
        app._remember(Ctx(Request(junk), number))  # type: ignore[arg-type]
    assert {k: str(v) for k, v in app._sessions.items()} == {"real": "victim"}
    handshake = {"mcp-session-id": "old", "mcp-protocol-version": "2025-06-18"}
    app._remember(Ctx(Request(handshake), "kept"))  # type: ignore[arg-type]
    assert "old" in app._sessions


@pytest.mark.anyio
async def test_calls_past_the_waiting_limit_are_refused_and_logged(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(server, "MAX_WAITING", 2)
    store = SettingsStore(tmp_path / "settings.json")
    save(tmp_path / "settings.json", settings_with())
    log = ActivityLog(tmp_path / "activity.db")
    log.open()
    started = 0

    import threading  # noqa: PLC0415

    gate = threading.Event()

    def slow(_call: Any, _args: Any) -> dict[str, Any]:
        nonlocal started
        started += 1
        gate.wait(5)
        return {"folders": []}

    guard = server.Guard(
        store,
        log,
        tmp_path / "cert.pem",
        handlers={"list_folders": slow},
        opener=no_mailbox,
        context=None,
    )
    app = server.McpApp(guard)
    caller = CallContext("http", SUBJECT, frozenset({"mail:read"}))
    monkeypatch.setattr(app, "caller", lambda _ctx: caller)
    monkeypatch.setattr(app, "_remember", lambda _ctx: None)
    params = types.CallToolRequestParams(name="list_folders", arguments={})
    results: list[Any] = []

    async def call() -> None:
        results.append(await app.call_tool(None, params))  # type: ignore[arg-type]

    async with anyio.create_task_group() as group:
        group.start_soon(call)
        group.start_soon(call)
        with anyio.fail_after(5):
            while started < 2:
                await anyio.sleep(0.01)
        await call()  # the third is refused at once
        assert results[0].is_error
        gate.set()
    assert sorted(bool(r.is_error) for r in results) == [False, False, True]
    assert app._waiting == {}
    with closing(sqlite3.connect(tmp_path / "activity.db")) as connection:
        reasons = [r for (r,) in connection.execute("SELECT reason FROM calls ORDER BY id")]
    assert reasons.count("too_many_calls") == 1
    log.close()


@pytest.mark.anyio
async def test_close_on_refusal_passes_other_scope_types_through() -> None:
    seen: list[str] = []

    async def app(scope: Any, _receive: Any, _send: Any) -> None:
        seen.append(scope["type"])

    nothing: Any = _nothing
    await web.CloseOnRefusal(app)({"type": "lifespan"}, nothing, nothing)
    assert seen == ["lifespan"]


@pytest.mark.anyio
async def test_a_failed_sweep_is_logged_and_tried_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr(serve, "SWEEP_SECONDS", 0.02)
    calls = 0

    def broken(_self: Any) -> int:
        nonlocal calls
        calls += 1
        raise RuntimeError

    monkeypatch.setattr(web.Streams, "sweep", broken)
    async with running(tmp_path):
        with anyio.fail_after(5):
            while calls < 2:
                await anyio.sleep(0.02)
    assert "Checking open requests failed (RuntimeError)" in caplog.text


def test_the_idle_check_stops_on_a_closing_connection() -> None:
    class Transport:
        def is_closing(self) -> bool:
            return True

    protocol = serve.Protocol.__new__(serve.Protocol)
    protocol.transport = Transport()  # type: ignore[assignment]
    protocol._check_idle()  # returns without rescheduling or closing


def test_a_refusal_that_cant_be_logged_is_still_a_refusal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = SettingsStore(tmp_path / "settings.json")
    guard = server.Guard(store, ActivityLog(tmp_path / "a.db"), tmp_path / "c", context=None)

    def broken(*_args: Any) -> None:
        raise RuntimeError

    monkeypatch.setattr(guard, "_record_refusal", broken)
    caller = CallContext("http", SUBJECT, frozenset({"mail:read"}))
    outcome = guard.refuse("list_folders", {}, caller, server.TOO_MANY_CALLS)
    assert outcome.error == server.TOO_MANY_CALLS.message


class Ticks:
    def __init__(self) -> None:
        self.now = 100.0

    def __call__(self) -> float:
        return self.now


def test_a_remote_caller_gets_a_burst_then_a_call_a_second() -> None:
    clock = Ticks()
    rate = server.CallRate(burst=3, per_minute=60, clock=clock)
    who, other = ("http", "a"), ("http", "b")
    assert [rate.take(who) for _ in range(4)] == [True, True, True, False]
    assert rate.take(other)  # each caller has its own
    clock.now += 1
    assert rate.take(who)
    assert not rate.take(who)
    clock.now += 3600  # never more than the burst saved up
    assert [rate.take(who) for _ in range(4)] == [True, True, True, False]


def test_only_the_first_refusal_a_minute_is_written(caplog: pytest.LogCaptureFixture) -> None:
    clock = Ticks()
    rate = server.CallRate(clock=clock)
    who = ("http", "a")
    assert rate.record(who)
    assert not any(rate.record(who) for _ in range(500))
    clock.now += 60
    with caplog.at_level("INFO"):
        assert rate.record(who)
    assert "Refused 500 more calls from one remote caller" in caplog.text


@pytest.mark.anyio
async def test_remote_calls_past_the_rate_are_refused_before_the_guard(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = SettingsStore(tmp_path / "settings.json")
    save(tmp_path / "settings.json", settings_with())
    log = ActivityLog(tmp_path / "activity.db")
    log.open()
    ran = 0

    def counted(_call: Any, _args: Any) -> dict[str, Any]:
        nonlocal ran
        ran += 1
        return {"folders": []}

    guard = server.Guard(
        store,
        log,
        tmp_path / "cert.pem",
        handlers={"list_folders": counted},
        opener=no_mailbox,
        context=None,
    )
    app = server.McpApp(guard, rate=server.CallRate(burst=5, clock=Ticks()))
    caller = CallContext("http", SUBJECT, frozenset({"mail:read"}))
    monkeypatch.setattr(app, "caller", lambda _ctx: caller)
    monkeypatch.setattr(app, "_remember", lambda _ctx: None)
    params = types.CallToolRequestParams(name="list_folders", arguments={})
    results = [await app.call_tool(None, params) for _ in range(50)]  # type: ignore[arg-type]
    assert ran == 5
    assert [bool(r.is_error) for r in results].count(True) == 45
    with closing(sqlite3.connect(tmp_path / "activity.db")) as connection:
        reasons = [r for (r,) in connection.execute("SELECT reason FROM calls ORDER BY id")]
    # Five calls, and one row for the 45 refused: a flood can't fill the log.
    assert reasons.count("calls_too_fast") == 1
    assert len(reasons) == 6
    log.close()


@pytest.mark.anyio
async def test_local_calls_have_no_rate_limit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    save(tmp_path / "settings.json", settings_with())
    log = ActivityLog(tmp_path / "activity.db")
    log.open()
    guard = server.Guard(
        SettingsStore(tmp_path / "settings.json"),
        log,
        tmp_path / "cert.pem",
        handlers={"list_folders": lambda _c, _a: {"folders": []}},
        opener=no_mailbox,
        context=None,
    )
    app = server.McpApp(guard, rate=server.CallRate(burst=1, clock=Ticks()))
    monkeypatch.setattr(app, "caller", lambda _ctx: LOCAL_STDIO)
    monkeypatch.setattr(app, "_remember", lambda _ctx: None)
    params = types.CallToolRequestParams(name="list_folders", arguments={})
    results = [await app.call_tool(None, params) for _ in range(5)]  # type: ignore[arg-type]
    assert not any(r.is_error for r in results)
    log.close()


@pytest.mark.anyio
async def test_calls_without_a_caller_are_rate_limited_too(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    save(tmp_path / "settings.json", settings_with())
    log = ActivityLog(tmp_path / "activity.db")
    log.open()
    guard = server.Guard(
        SettingsStore(tmp_path / "settings.json"),
        log,
        tmp_path / "cert.pem",
        opener=no_mailbox,
        context=None,
    )
    app = server.McpApp(guard, rate=server.CallRate(burst=3, clock=Ticks()))
    monkeypatch.setattr(app, "caller", lambda _ctx: None)
    monkeypatch.setattr(app, "_remember", lambda _ctx: None)
    params = types.CallToolRequestParams(name="list_folders", arguments={})
    results = [await app.call_tool(None, params) for _ in range(40)]  # type: ignore[arg-type]
    assert all(r.is_error for r in results)
    with closing(sqlite3.connect(tmp_path / "activity.db")) as connection:
        (count,) = connection.execute("SELECT COUNT(*) FROM calls").fetchone()
    assert count == 4  # three within the burst, then one a minute
    log.close()


@pytest.mark.anyio
async def test_a_refusal_reads_the_rest_of_the_body_before_closing(live: Running) -> None:
    # Closing with unread data makes the kernel send a reset, which can reach
    # the client before the 401 and lose it, so the client never learns where
    # to get a token.
    body = b'{"jsonrpc": "2.0", "id": 1, "method": "ping"}'
    stream = await anyio.connect_tcp("127.0.0.1", live.port)
    async with stream:
        await stream.send(
            b"POST /mcp HTTP/1.1\r\nHost: 127.0.0.1:%d\r\nContent-Type: application/json\r\n"
            b"Content-Length: %d\r\n\r\n" % (live.port, len(body))
        )
        await anyio.sleep(0.3)  # the body arrives after the headers were handled
        await stream.send(body)
        answer = b""
        with anyio.fail_after(5):
            while True:
                try:
                    chunk = await stream.receive()
                except anyio.EndOfStream:
                    break
                answer += chunk
    assert answer.startswith(b"HTTP/1.1 401")


@pytest.mark.anyio
async def test_a_refusal_waits_only_briefly_for_a_slow_body(live: Running) -> None:
    stream = await anyio.connect_tcp("127.0.0.1", live.port)
    async with stream:
        await stream.send(
            b"POST /mcp HTTP/1.1\r\nHost: 127.0.0.1:%d\r\nContent-Length: 100000\r\n\r\n{"
            % live.port
        )
        started = time.monotonic()
        with anyio.fail_after(5):
            answer = await stream.receive()
    assert answer.startswith(b"HTTP/1.1 401")
    assert time.monotonic() - started < web.DRAIN_SECONDS + 1
