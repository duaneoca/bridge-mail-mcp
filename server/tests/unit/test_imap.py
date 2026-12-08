"""Connecting and logging in, against the fake Bridge.

Folder and message work is tested against GreenMail in tests/integration.
"""

import imaplib
import logging
import ssl

import pytest
from imapclient import exceptions as imap_errors

from bridge_mail_mcp import imap, tls
from bridge_mail_mcp.imap import Mailbox
from bridge_mail_mcp.keychain import Secret
from bridge_mail_mcp.settings import Account
from tests.fakebridge import BridgeCertificate, FakeBridge

PASSWORD = "fake-bridge-pw"  # gitleaks:allow - synthetic test value


def account(port: int, security: str) -> Account:
    return Account("user@example.test", "127.0.0.1", port, security)  # type: ignore[arg-type]


@pytest.mark.parametrize(("mode", "security"), [("starttls", "starttls"), ("ssl", "ssl")])
def test_logs_in_over_the_pinned_connection(
    bridge_cert: BridgeCertificate, mode: str, security: str
) -> None:
    with FakeBridge(bridge_cert, mode, imap=True) as bridge:  # type: ignore[arg-type]
        with Mailbox.connect(account(bridge.port, security), bridge_cert.der, Secret(PASSWORD)):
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
        Mailbox.connect(account(bridge.port, security), other_cert.der, Secret(PASSWORD))
    assert bridge.after_tls == []
    assert all(PASSWORD.encode() not in line for line in bridge.received)


def test_rejected_login_keeps_no_server_reply(bridge_cert: BridgeCertificate) -> None:
    with (
        FakeBridge(bridge_cert, "ssl", imap=True, accept_login=False) as bridge,
        pytest.raises(imap.LoginRejectedError, match="Bridge rejected") as raised,
    ):
        Mailbox.connect(account(bridge.port, "ssl"), bridge_cert.der, Secret(PASSWORD))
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
        (
            imap_errors.IMAPClientError("NO  [X]\n  odd"),
            "Bridge reported a problem: NO \\[X\\] odd",
        ),
        (ValueError(""), "Bridge reported a problem: ValueError"),
    ],
)
def test_errors_are_plain(error: Exception, message: str) -> None:
    with pytest.raises(imap.ImapError, match=message), imap._plain_errors():
        raise error


def test_imap_errors_pass_through() -> None:
    with pytest.raises(imap.StaleReferenceError), imap._plain_errors():
        raise imap.StaleReferenceError(imap.STALE_REFERENCE)


def test_connection_failure_after_tls_closes_the_socket(
    bridge_cert: BridgeCertificate, monkeypatch: pytest.MonkeyPatch
) -> None:
    closed: list[bool] = []

    class Secure:
        def close(self) -> None:
            closed.append(True)

    monkeypatch.setattr(tls, "open_verified", lambda *_a, **_k: Secure())

    def broken(*_args: object) -> None:
        raise OSError("gone")

    monkeypatch.setattr(imap, "_PinnedIMAP4", broken)
    with pytest.raises(imap.ImapError, match="Lost the connection"):
        Mailbox.connect(account(1143, "ssl"), b"pin", Secret(PASSWORD))
    assert closed == [True]


# Small pieces


def test_search_text_rules() -> None:
    assert imap._search_text("ok", "subject") == "ok"
    for bad, why in (("", "empty"), ("a\x00", "control"), ("x" * 501, "too long")):
        with pytest.raises(imap.ImapError, match=why):
            imap._search_text(bad, "subject")


def test_criteria() -> None:
    assert imap._criteria(imap.SearchQuery()) == ["ALL"]
    query = imap.SearchQuery(to_address="a", seen=False, flagged=True)
    assert imap._criteria(query) == [
        "OR",
        "TO",
        "a",
        "OR",
        "CC",
        "a",
        "BCC",
        "a",
        "UNSEEN",
        "FLAGGED",
    ]
    assert imap._criteria(imap.SearchQuery(seen=True, flagged=False)) == ["SEEN", "UNFLAGGED"]


def test_header_search_is_one_or_chain(monkeypatch: pytest.MonkeyPatch) -> None:
    sent: list[list[object]] = []
    mailbox = Mailbox(client=None)

    def record(criteria: list[object]) -> list[int]:
        sent.append(criteria)
        return [3, 1]

    monkeypatch.setattr(mailbox, "_search", record)
    assert mailbox.search_headers([]) == []
    assert mailbox.search_headers([("Message-ID", "<a>")]) == [3, 1]
    mailbox.search_headers([("Message-ID", "<a>"), ("References", "<a>"), ("In-Reply-To", "<b>")])
    assert sent == [
        ["HEADER", "Message-ID", "<a>"],
        ["OR", "HEADER", "Message-ID", "<a>", "OR", "HEADER", "References", "<a>",
         "HEADER", "In-Reply-To", "<b>"],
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
    mailbox = Mailbox(client=None)
    assert mailbox.summaries([]) == {}
    with pytest.raises(ValueError, match="too many"):
        mailbox.summaries(list(range(imap.MAX_HEADER_FETCH + 1)))


def test_replayed_greeting_is_an_untagged_ok() -> None:
    assert imap._REPLAYED_GREETING.startswith(b"* OK ")
    assert imap._REPLAYED_GREETING.endswith(b"\r\n")
