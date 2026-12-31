"""Connecting and logging in, against the fake Bridge.

Folder and message work is tested against GreenMail in tests/integration.
"""

import imaplib
import logging
import socket
import ssl
import threading
import time
from collections.abc import Callable

import pytest
from imapclient import exceptions as imap_errors
from imapclient.imapclient import literal

from bridge_mail_mcp import imap, tls
from bridge_mail_mcp.imap import Mailbox
from bridge_mail_mcp.keychain import Secret
from bridge_mail_mcp.settings import Account, Read
from tests.fakebridge import BridgeCertificate, FakeBridge

PASSWORD = "fake-bridge-pw"  # gitleaks:allow - synthetic test value


def account(port: int, security: str) -> Account:
    return Account("user@example.test", "127.0.0.1", port, security)  # type: ignore[arg-type]


@pytest.mark.parametrize(("mode", "security"), [("starttls", "starttls"), ("ssl", "ssl")])
def test_logs_in_over_the_pinned_connection(
    bridge_cert: BridgeCertificate, mode: str, security: str
) -> None:
    with FakeBridge(bridge_cert, mode, imap=True) as bridge:  # type: ignore[arg-type]
        with Mailbox.connect(
            account(bridge.port, security), bridge_cert.der, Secret(PASSWORD), read=None
        ):
            pass
        commands = [line.split()[1] for line in bridge.after_tls]
    assert b"LOGIN" in commands
    assert commands[-1] == b"LOGOUT"
    if mode == "starttls":
        assert bridge.received[-1].endswith(b"STARTTLS\r\n")


@pytest.mark.parametrize(("mode", "security"), [("starttls", "starttls"), ("ssl", "ssl")])
def test_login_is_never_sent_when_the_pin_doesnt_match(
    bridge_cert: BridgeCertificate, other_cert: BridgeCertificate, mode: str, security: str
) -> None:
    with (
        FakeBridge(bridge_cert, mode, imap=True) as bridge,  # type: ignore[arg-type]
        pytest.raises(tls.PinMismatchError),
    ):
        Mailbox.connect(account(bridge.port, security), other_cert.der, Secret(PASSWORD), read=None)
    assert bridge.after_tls == []
    assert all(PASSWORD.encode() not in line for line in bridge.received)


def test_a_bridge_that_never_finishes_answering_is_stopped(
    bridge_cert: BridgeCertificate, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Bridge keeps sending "* OK" lines, so the read timeout never fires; the
    # call's own time limit ends it.
    monkeypatch.setattr(imap, "CALL_TIMEOUT", 0.5)
    started = time.monotonic()
    # Opening a folder starts with LIST, to check the folder may be read.
    with FakeBridge(bridge_cert, "ssl", imap=True, stall_on=b"LIST") as bridge:
        mailbox = Mailbox.connect(
            account(bridge.port, "ssl"), bridge_cert.der, Secret(PASSWORD), read=None
        )
        with mailbox, pytest.raises(imap.ConnectionLostError) as raised:
            mailbox.examine("INBOX")
    assert str(raised.value) == imap.CALL_TOO_LONG
    assert time.monotonic() - started < 5


def test_the_time_limit_covers_logging_in(
    bridge_cert: BridgeCertificate, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(imap, "CALL_TIMEOUT", 0.5)
    with (
        FakeBridge(bridge_cert, "ssl", imap=True, stall_on=b"LOGIN") as bridge,
        pytest.raises(imap.ConnectionLostError, match="within 2 minutes") as raised,
    ):
        Mailbox.connect(account(bridge.port, "ssl"), bridge_cert.der, Secret(PASSWORD), read=None)
    assert PASSWORD not in str(raised.value)


def test_the_time_limit_ends_with_the_call(
    bridge_cert: BridgeCertificate, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A call that finishes in time is unaffected, and closing it stops the timer.
    monkeypatch.setattr(imap, "CALL_TIMEOUT", 0.3)
    with FakeBridge(bridge_cert, "ssl", imap=True) as bridge:
        mailbox = Mailbox.connect(
            account(bridge.port, "ssl"), bridge_cert.der, Secret(PASSWORD), read=None
        )
        mailbox.close()
        time.sleep(0.5)
        assert not mailbox._expired()
        commands = [line.split()[1] for line in bridge.after_tls]
    assert commands[-1] == b"LOGOUT"


def test_the_time_limit_matches_its_message() -> None:
    # CALL_TOO_LONG and docs/troubleshooting.md say 2 minutes; change them together.
    assert imap.CALL_TIMEOUT == 120.0
    assert "2 minutes" in imap.CALL_TOO_LONG


def test_a_timer_that_cant_start_leaves_no_socket_open(
    bridge_cert: BridgeCertificate, monkeypatch: pytest.MonkeyPatch
) -> None:
    closed: list[bool] = []

    def failing(sock: socket.socket, _seconds: float) -> None:
        original = sock.close

        def close() -> None:
            closed.append(True)
            original()

        monkeypatch.setattr(sock, "close", close)
        raise OSError("too many open files")

    monkeypatch.setattr(imap, "_CallDeadline", failing)
    with (
        FakeBridge(bridge_cert, "ssl", imap=True) as bridge,
        pytest.raises(imap.ConnectionLostError, match="Lost the connection"),
    ):
        Mailbox.connect(account(bridge.port, "ssl"), bridge_cert.der, Secret(PASSWORD), read=None)
    assert closed == [True]


def test_a_cancelled_timer_never_shuts_anything_down() -> None:
    ours, theirs = socket.socketpair()
    with ours, theirs:
        deadline = imap._CallDeadline(ours, 60)
        deadline.cancel()
        deadline._expire()  # as if the timer fired just after cancel
        assert not deadline.expired.is_set()
        theirs.sendall(b"x")
        assert ours.recv(1) == b"x"


def test_a_login_cut_off_is_never_called_a_rejected_password(
    request: pytest.FixtureRequest,
) -> None:
    class Client:
        def login(self, *_args: object) -> None:
            raise imap_errors.LoginError("whatever the library made of it")

    ours, theirs = socket.socketpair()
    request.addfinalizer(ours.close)
    request.addfinalizer(theirs.close)
    deadline = imap._CallDeadline(ours, 60)
    deadline.expired.set()
    mailbox = Mailbox(Client(), deadline, read=None)
    with pytest.raises(imap.ConnectionLostError, match="within 2 minutes"):
        mailbox._login("user@example.test", Secret(PASSWORD))
    deadline.cancel()


def test_close_stops_the_timer_even_if_logout_is_interrupted(
    request: pytest.FixtureRequest,
) -> None:
    class Client:
        def logout(self) -> None:
            raise KeyboardInterrupt

        def shutdown(self) -> None:
            pass

    ours, theirs = socket.socketpair()
    request.addfinalizer(ours.close)
    request.addfinalizer(theirs.close)
    deadline = imap._CallDeadline(ours, 60)
    with pytest.raises(KeyboardInterrupt):
        Mailbox(Client(), deadline, read=None).close()
    deadline._expire()
    assert not deadline.expired.is_set()


def test_a_timer_thread_that_cant_start_closes_its_copy(
    monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest
) -> None:
    ours, theirs = socket.socketpair()
    request.addfinalizer(ours.close)
    request.addfinalizer(theirs.close)
    copies: list[socket.socket] = []
    real_socket = socket.socket

    def recording(*args: object, **kwargs: object) -> socket.socket:
        made = real_socket(*args, **kwargs)  # type: ignore[arg-type]
        copies.append(made)
        return made

    def no_thread(_self: object) -> None:
        raise RuntimeError("can't start new thread")

    monkeypatch.setattr(socket, "socket", recording)
    monkeypatch.setattr(threading.Timer, "start", no_thread)
    with pytest.raises(RuntimeError):
        imap._CallDeadline(ours, 60)
    assert len(copies) == 1
    assert copies[0].fileno() == -1  # closed


def test_errors_after_the_time_limit_name_it() -> None:
    expired = threading.Event()
    expired.set()
    with (
        pytest.raises(imap.ConnectionLostError, match="within 2 minutes"),
        imap._plain_errors(expired),
    ):
        raise OSError("socket shut down")
    with (
        pytest.raises(imap.ConnectionLostError, match="Lost the connection"),
        imap._plain_errors(threading.Event()),
    ):
        raise OSError("socket shut down")


def test_rejected_login_keeps_no_server_reply(bridge_cert: BridgeCertificate) -> None:
    with (
        FakeBridge(bridge_cert, "ssl", imap=True, accept_login=False) as bridge,
        pytest.raises(imap.LoginRejectedError, match="Bridge rejected") as raised,
    ):
        Mailbox.connect(account(bridge.port, "ssl"), bridge_cert.der, Secret(PASSWORD), read=None)
    assert raised.value.__context__ is None
    assert PASSWORD not in str(raised.value)


def test_imapclient_never_logs_mail() -> None:
    assert logging.getLogger("imapclient").getEffectiveLevel() >= logging.WARNING


@pytest.mark.parametrize(
    ("error", "message"),
    [
        (TimeoutError(), "Bridge stopped answering"),
        (imaplib.IMAP4.abort("gone"), "Lost the connection"),
        (ConnectionResetError(), "Lost the connection"),
        (ssl.SSLError(), "Lost the connection"),
        (imap_errors.IMAPClientError("NO [X] <echoed@example.test>"), "Bridge refused"),
        (ValueError("odd"), "couldn't be read"),
        (RecursionError(), "couldn't be read"),
    ],
)
def test_errors_are_plain(error: Exception, message: str) -> None:
    with pytest.raises(imap.ImapError, match=message) as raised, imap._plain_errors():
        raise error
    # The server's reply text is never repeated.
    assert "echoed" not in str(raised.value)
    assert "odd" not in str(raised.value)


@pytest.mark.parametrize("error", [TimeoutError(), imaplib.IMAP4.abort("gone"), OSError()])
def test_lost_connections_are_their_own_kind(error: Exception) -> None:
    with pytest.raises(imap.ConnectionLostError), imap._plain_errors():
        raise error


def test_imap_errors_pass_through() -> None:
    with pytest.raises(imap.StaleReferenceError), imap._plain_errors():
        raise imap.StaleReferenceError(imap.STALE_REFERENCE)


def test_connection_failure_after_tls_closes_the_socket(
    bridge_cert: BridgeCertificate, monkeypatch: pytest.MonkeyPatch
) -> None:
    closed: list[bool] = []

    ours, _theirs = socket.socketpair()

    class Secure:
        def fileno(self) -> int:
            return ours.fileno()

        def close(self) -> None:
            closed.append(True)

    monkeypatch.setattr(tls, "open_verified", lambda *_a, **_k: Secure())

    def broken(*_args: object) -> None:
        raise OSError("gone")

    monkeypatch.setattr(imap, "_PinnedIMAP4", broken)
    with pytest.raises(imap.ImapError, match="Lost the connection"):
        Mailbox.connect(account(1143, "ssl"), b"pin", Secret(PASSWORD), read=None)
    assert closed == [True]


# Small pieces


def test_search_text_rules() -> None:
    sent = imap._search_text("ok", "subject")
    assert sent == b"ok"
    assert isinstance(sent, literal)  # never sent as a bare atom
    assert imap._search_text("Grüße", "subject") == "Grüße".encode()
    for bad, why in (("", "empty"), ("a\x00", "control"), ("x" * 501, "too long")):
        with pytest.raises(imap.ImapError, match=why):
            imap._search_text(bad, "subject")


def test_criteria() -> None:
    assert imap._criteria(imap.SearchQuery()) == ["ALL"]
    query = imap.SearchQuery(to_address="a", seen=False, flagged=True)
    assert imap._criteria(query) == [
        "OR",
        "TO",
        b"a",
        "OR",
        "CC",
        b"a",
        "BCC",
        b"a",
        "UNSEEN",
        "FLAGGED",
    ]
    assert imap._criteria(imap.SearchQuery(seen=True, flagged=False)) == ["SEEN", "UNFLAGGED"]


def test_header_search_is_one_or_chain(monkeypatch: pytest.MonkeyPatch) -> None:
    sent: list[list[object]] = []
    mailbox = Mailbox(client=None, read=None)

    def record(criteria: list[object]) -> list[int]:
        sent.append(criteria)
        return [3, 1]

    monkeypatch.setattr(mailbox, "_search", record)
    assert mailbox.search_headers([]) == []
    assert mailbox.search_headers([("Message-ID", "<a>")]) == [3, 1]
    mailbox.search_headers([("Message-ID", "<a>"), ("References", "<a>"), ("In-Reply-To", "<b>")])
    assert sent == [
        ["HEADER", "Message-ID", b"<a>"],
        ["OR", "HEADER", "Message-ID", b"<a>", "OR", "HEADER", "References", b"<a>",
         "HEADER", "In-Reply-To", b"<b>"],
    ]  # fmt: skip
    with pytest.raises(ValueError, match="too many"):
        mailbox.search_headers([("References", "<a>")] * (imap.MAX_HEADER_TERMS + 1))


def test_has_attachments_is_bounded() -> None:
    leaf = (b"text", b"plain", (b"charset", b"utf-8"), None, None, b"7bit", 5, 1)
    named = (b"application", b"pdf", (b"name", b"a.pdf"), None, None, b"base64", 5)
    assert not imap._has_attachments(leaf)
    assert imap._has_attachments(named)
    assert imap._has_attachments(([leaf, named], b"mixed"))
    deep: object = leaf
    for _ in range(30):
        deep = ([deep], b"mixed")
    assert not imap._has_attachments(deep)
    assert not imap._has_attachments(None)
    assert not imap._names_a_file(((((((b"filename",),),),),),))


def test_small_helpers() -> None:
    assert imap._int_or_none(5) == 5
    assert imap._int_or_none(b"12") == 12
    assert imap._int_or_none(True) is None
    assert imap._int_or_none(b"x") is None
    assert imap._imap_case("\\junk") == "\\Junk"
    assert imap.Folder("A", "/", ("\\noselect",), None).selectable is False
    assert imap.Folder("A", "/", (), None).selectable is True


def test_too_many_summaries_at_once() -> None:
    mailbox = Mailbox(client=None, read=None)
    assert mailbox.summaries([]) == {}
    with pytest.raises(ValueError, match="too many"):
        mailbox.summaries(list(range(imap.MAX_HEADER_FETCH + 1)))


def test_replayed_greeting_is_an_untagged_ok() -> None:
    assert imap._REPLAYED_GREETING.startswith(b"* OK ")
    assert imap._REPLAYED_GREETING.endswith(b"\r\n")


# Findings from the PR 6 reviews


def test_has_attachments_matches_read_message() -> None:
    leaf = (b"text", b"plain", (b"charset", b"utf-8"), None, None, b"7bit", 5, 1)
    image = (b"image", b"png", None, None, None, b"base64", 5)
    forwarded = (b"message", b"rfc822", None, None, None, b"7bit", 5)
    encoded_name = (b"text", b"plain", (b"name*", b"utf-8''a.txt"), None, None, b"7bit", 5)
    assert imap._has_attachments(([leaf, image], b"related"))
    assert imap._has_attachments(([leaf, forwarded], b"mixed"))
    assert imap._has_attachments(encoded_name)
    assert not imap._has_attachments(([leaf, leaf], b"alternative"))
    assert not imap._has_attachments(())


class LoginClient:
    def __init__(self, error: BaseException) -> None:
        self.error = error

    def login(self, _user: str, _password: str) -> None:
        raise self.error


def wrapped_login_error(cause: BaseException) -> imap_errors.LoginError:
    """What imapclient raises: a LoginError made inside `except cause`."""
    error = imap_errors.LoginError(str(cause))
    error.__context__ = cause
    return error


@pytest.mark.parametrize(
    ("error", "kind", "message"),
    [
        (wrapped_login_error(imaplib.IMAP4.error("NO bad")), imap.LoginRejectedError, "rejected"),
        (wrapped_login_error(imaplib.IMAP4.abort("EOF")), imap.ConnectionLostError, "Lost"),
        (imaplib.IMAP4.abort("EOF"), imap.ConnectionLostError, "Lost"),
        (UnicodeEncodeError("ascii", PASSWORD + "é", 14, 15, "no"), imap.ImapError, "characters"),
        (RecursionError(), imap.ImapError, "couldn't be read"),
    ],
)
def test_login_failures_are_told_apart(
    error: BaseException, kind: type[imap.ImapError], message: str
) -> None:
    mailbox = Mailbox(client=LoginClient(error), read=None)
    with pytest.raises(kind, match=message) as raised:
        mailbox._login("user@example.test", Secret(PASSWORD))
    assert raised.value.__context__ is None
    assert raised.value.__cause__ is None
    assert PASSWORD not in str(raised.value)


def listed(*names: str) -> list[tuple[tuple[bytes, ...], bytes, str]]:
    """Folders as imapclient's list_folders returns them."""
    return [((b"\\HasNoChildren",), b"/", name) for name in names]


class SelectClient:
    def __init__(self, error: BaseException | None = None, exists: int = 0) -> None:
        self.error = error
        self.exists = exists
        self.searched: list[list[object]] = []

    def list_folders(self) -> list[tuple[tuple[bytes, ...], bytes, str]]:
        return listed("INBOX", "All Mail", "Nope")

    def select_folder(self, _folder: str, readonly: bool) -> dict[bytes, int]:
        assert readonly
        if self.error is not None:
            raise self.error
        return {b"UIDVALIDITY": 7, b"EXISTS": self.exists}

    def search(self, criteria: list[object], charset: str | None) -> list[int]:
        self.searched.append(criteria)
        return [12, 11]


def test_a_dropped_connection_is_not_a_missing_folder() -> None:
    mailbox = Mailbox(client=SelectClient(imaplib.IMAP4.abort("EOF")), read=None)
    with pytest.raises(imap.ConnectionLostError):
        mailbox.examine("INBOX")
    missing = Mailbox(client=SelectClient(imaplib.IMAP4.error("NO no such folder")), read=None)
    with pytest.raises(imap.FolderNotFoundError):
        missing.examine("Nope")


def test_newest_uids_search_by_position() -> None:
    client = SelectClient(exists=150_000)
    mailbox = Mailbox(client=client, read=None)
    mailbox.examine("All Mail")
    assert mailbox.newest_uids(20) == [11, 12]
    assert client.searched == [["149981:150000"]]
    assert mailbox.newest_uids(0) == []
    empty = Mailbox(client=SelectClient(exists=0), read=None)
    empty.examine("INBOX")
    assert empty.newest_uids(20) == []


def test_long_reply_lines_are_read_up_to_the_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    class Lines:
        def __init__(self, data: bytes) -> None:
            self.data = data

        def readline(self, size: int) -> bytes:
            return self.data[:size]

    imap4 = imap._PinnedIMAP4.__new__(imap._PinnedIMAP4)
    imap4._replay = b""
    monkeypatch.setattr(imap, "MAX_LINE", 3_000_000)
    imap4.file = Lines(b"* SEARCH" + b" 1234567" * 200_000 + b"\r\n")  # type: ignore[assignment]  # well over imaplib's 1 MB
    assert imap4.readline().endswith(b"\r\n")
    imap4.file = Lines(b"x" * 3_000_001)  # type: ignore[assignment]
    with pytest.raises(imaplib.IMAP4.error, match="too long"):
        imap4.readline()


@pytest.mark.parametrize(
    "name", ["imapclient", "imapclient.imapclient", "imapclient.imaplib", "imapclient.util"]
)
def test_imapclient_debug_lines_are_dropped_even_at_debug(
    name: str, caplog: pytest.LogCaptureFixture
) -> None:
    logger = logging.getLogger(name)
    old = logger.level
    logger.setLevel(logging.DEBUG)
    try:
        with caplog.at_level(logging.DEBUG):
            logger.debug("< * 1 FETCH (BODY[] {9} SECRET BODY)")
            logger.warning("kept")
    finally:
        logger.setLevel(old)
    assert "SECRET BODY" not in caplog.text
    assert "kept" in caplog.text


def test_pinned_client_turns_off_imaplib_tracing(
    bridge_cert: BridgeCertificate,
) -> None:
    with (
        FakeBridge(bridge_cert, "ssl", imap=True) as bridge,
        Mailbox.connect(
            account(bridge.port, "ssl"), bridge_cert.der, Secret(PASSWORD), read=None
        ) as box,
    ):
        client = box._client
        assert client._imap.debug == 0
        assert client._imap._mesg is imap._no_debug_output
        assert client.normalise_times is False


def test_username_is_sent_quoted() -> None:
    assert imap._quoted("user@example.test") == '"user@example.test"'
    assert imap._quoted('a "b" \\c') == '"a \\"b\\" \\\\c"'


# Writing


class WriteClient:
    """Records every command after a folder is opened."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, tuple[object, ...]]] = []

    def list_folders(self) -> list[tuple[tuple[bytes, ...], bytes, str]]:
        return listed("INBOX", "Archive", "Folders/Café", "Folders/Private")

    def select_folder(self, _folder: str, readonly: bool) -> dict[bytes, int]:
        return {b"UIDVALIDITY": 7, b"EXISTS": 1}

    def __getattr__(self, name: str) -> object:
        def record(*args: object, **kwargs: object) -> None:
            self.calls.append((name, args + tuple(kwargs.items())))

        return record


@pytest.mark.parametrize("bad", ["\\Deleted", "\\Draft", "$Junk", "\\seen"])
def test_store_refuses_any_other_flag_before_sending(bad: str) -> None:
    client = WriteClient()
    mailbox = Mailbox(client=client, read=None)
    with pytest.raises(ValueError, match="only seen and flagged"):
        mailbox.store_flags([1], [bad], [])
    with pytest.raises(ValueError, match="only seen and flagged"):
        mailbox.store_flags([1], ["\\Seen"], [bad])
    assert client.calls == []


def opened(client: WriteClient, read: Read | None = None) -> Mailbox:
    mailbox = Mailbox(client=client, read=read)
    mailbox.select_at("INBOX", 7)
    return mailbox


def test_store_sends_seen_and_flagged() -> None:
    client = WriteClient()
    mailbox = opened(client)
    mailbox.store_flags([3, 4], ["\\Seen"], ["\\Flagged"])
    assert client.calls == [
        ("add_flags", ([3, 4], [b"\\Seen"], ("silent", True))),
        ("remove_flags", ([3, 4], [b"\\Flagged"], ("silent", True))),
    ]
    mailbox.store_flags([], ["\\Seen"], [])
    mailbox.move([], imap.Folder("Archive", "/", (), None))
    assert len(client.calls) == 2


def test_move_sends_the_listed_name() -> None:
    client = WriteClient()
    opened(client).move([7], imap.Folder("Folders/Café", "/", ("\\hasnochildren",), None))
    assert client.calls == [("move", ([7], "Folders/Café"))]


def test_drafts_only_go_to_the_drafts_folder() -> None:
    client = WriteClient()
    mailbox = Mailbox(client=client, read=None)
    with pytest.raises(ValueError, match="drafts folder"):
        mailbox.append_draft(imap.Folder("INBOX", "/", (), None), b"x")
    assert client.calls == []
    mailbox.append_draft(imap.Folder("Brouillons", "/", ("\\drafts",), "\\Drafts"), b"x")
    mailbox.append_draft(imap.Folder("Drafts", "/", (), None), b"y")
    assert [call[1][0] for call in client.calls] == ["Brouillons", "Drafts"]
    assert client.calls[0][1][2] == ("flags", (b"\\Draft", b"\\Seen"))


def test_select_at_opens_for_writing_and_checks_validity() -> None:
    opened: list[bool] = []

    class Client(SelectClient):
        def select_folder(self, folder: str, readonly: bool) -> dict[bytes, int]:
            opened.append(readonly)
            return {b"UIDVALIDITY": 7, b"EXISTS": 1}

    mailbox = Mailbox(client=Client(), read=None)
    mailbox.select_at("INBOX", 7)
    with pytest.raises(imap.StaleReferenceError):
        mailbox.select_at("INBOX", 8)
    assert opened == [False, False]


def test_existing_searches_by_uid() -> None:
    client = SelectClient()
    mailbox = Mailbox(client=client, read=None)
    assert mailbox.existing([]) == []
    assert mailbox.existing([5, 3, 5]) == [11, 12]
    assert client.searched == [["UID", "3,5"]]


# Private folders (decision 0029)


class FolderClient:
    """Bridge's folders as a Proton account lists them, recording what is opened."""

    def __init__(self) -> None:
        self.opened: list[str] = []
        self.counted: list[str] = []
        self.written: list[str] = []

    def list_folders(self) -> list[tuple[tuple[bytes, ...], bytes, str]]:
        return [
            ((b"\\HasNoChildren",), b"/", "INBOX"),
            ((b"\\HasNoChildren", b"\\Drafts"), b"/", "Drafts"),
            ((b"\\HasNoChildren", b"\\Sent"), b"/", "Sent"),
            ((b"\\HasNoChildren", b"\\All"), b"/", "All Mail"),
            ((b"\\HasNoChildren", b"\\Flagged"), b"/", "Starred"),
            ((b"\\Noselect", b"\\HasChildren"), b"/", "Folders"),
            ((b"\\HasChildren",), b"/", "Folders/Work"),
            ((b"\\HasNoChildren",), b"/", "Folders/Work/Old"),
            ((b"\\HasNoChildren",), b"/", "Folders/Private"),
            ((b"\\Noselect", b"\\HasChildren"), b"/", "Labels"),
            ((b"\\HasNoChildren",), b"/", "Labels/Receipts"),
        ]

    def select_folder(self, folder: str, readonly: bool) -> dict[bytes, int]:
        self.opened.append(folder)
        return {b"UIDVALIDITY": 7, b"EXISTS": 1}

    def folder_status(self, folder: str, _items: object) -> dict[bytes, int]:
        self.counted.append(folder)
        return {b"MESSAGES": 1, b"UNSEEN": 0}

    def add_flags(self, *_args: object, **_kwargs: object) -> None:
        self.written.append("store")

    def move(self, *_args: object) -> None:
        self.written.append("move")

    def append(self, folder: str, *_args: object, **_kwargs: object) -> None:
        self.written.append(f"append {folder}")


EXCEPT_PRIVATE = Read(mode="all_except", hidden_folders=("Folders/Work",))
ONLY_WORK = Read(mode="only", readable_folders=("Folders/Work", "inbox"))


def test_folders_lists_only_readable_ones() -> None:
    def names(read: Read | None) -> list[str]:
        return [folder.name for folder in Mailbox(client=FolderClient(), read=read).folders()]

    assert "Folders/Work/Old" in names(None)
    assert names(EXCEPT_PRIVATE) == ["INBOX", "Drafts", "Sent", "Folders", "Folders/Private"]
    assert names(ONLY_WORK) == ["INBOX", "Folders/Work"]


@pytest.mark.parametrize(
    ("read", "private"),
    [
        (EXCEPT_PRIVATE, ["Folders/Work", "Folders/Work/Old", "All Mail", "Starred"]),
        (EXCEPT_PRIVATE, ["Labels/Receipts", "folders/work", "FOLDERS/WORK/OLD"]),
        (ONLY_WORK, ["Folders/Work/Old", "Folders/Private", "Sent", "Drafts", "All Mail"]),
        (ONLY_WORK, ["folders/work", "Folders/Work/"]),
    ],
)
def test_a_private_folder_is_never_opened_or_counted(read: Read, private: list[str]) -> None:
    client = FolderClient()
    mailbox = Mailbox(client=client, read=read)
    actions: list[tuple[Callable[..., object], tuple[int, ...]]] = [
        (mailbox.examine, ()),
        (mailbox.examine_at, (7,)),
        (mailbox.select_at, (7,)),
        (mailbox.counts, ()),
        (mailbox.ensure_readable, ()),
    ]
    for name in private:
        for action, more in actions:
            with pytest.raises(imap.FolderNotFoundError) as raised:
                action(name, *more)
            # The same answer as a folder that doesn't exist.
            assert str(raised.value) == imap.FOLDER_NOT_FOUND
    assert client.opened == []
    assert client.counted == []


def test_readable_folders_open_by_their_listed_name() -> None:
    client = FolderClient()
    mailbox = Mailbox(client=client, read=ONLY_WORK)
    mailbox.examine("Inbox")
    mailbox.counts("Folders/Work")
    assert client.opened == ["INBOX"]
    assert client.counted == ["Folders/Work"]


def test_drafts_are_found_even_when_private() -> None:
    client = FolderClient()
    mailbox = Mailbox(client=client, read=ONLY_WORK)
    drafts = mailbox.drafts_folder()
    assert drafts is not None
    assert drafts.name == "Drafts"
    assert "Drafts" not in [folder.name for folder in mailbox.folders()]
    mailbox.append_draft(drafts, b"x")
    assert client.written == ["append Drafts"]
    with pytest.raises(imap.FolderNotFoundError):
        mailbox.examine("Drafts")


def test_a_write_follows_settings_changed_after_the_folder_opened() -> None:
    client = FolderClient()
    mailbox = Mailbox(client=client, read=None)
    mailbox.select_at("Folders/Work", 7)
    destination = next(f for f in mailbox.folders() if f.name == "Folders/Private")
    mailbox.follow(EXCEPT_PRIVATE)
    with pytest.raises(imap.FolderNotFoundError):
        mailbox.store_flags([1], ["\\Seen"], [])
    with pytest.raises(imap.FolderNotFoundError):
        mailbox.move([1], destination)
    assert client.written == []


def test_a_move_into_a_folder_made_private_is_refused() -> None:
    client = FolderClient()
    mailbox = Mailbox(client=client, read=None)
    mailbox.select_at("INBOX", 7)
    destination = next(f for f in mailbox.folders() if f.name == "Folders/Private")
    mailbox.follow(Read(mode="all_except", hidden_folders=("Folders/Private",)))
    with pytest.raises(imap.FolderNotFoundError):
        mailbox.move([1], destination)
    mailbox.follow(None)
    mailbox.move([1], destination)
    assert client.written == ["move"]


def test_nothing_readable_opens_nothing() -> None:
    client = FolderClient()
    mailbox = Mailbox(client=client, read=Read(mode="only"))
    assert mailbox.folders() == []
    with pytest.raises(imap.FolderNotFoundError):
        mailbox.examine("INBOX")
    assert client.opened == []
