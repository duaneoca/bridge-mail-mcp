"""The read tools against GreenMail, a real IMAP server, with synthetic mail."""

import ssl
from dataclasses import replace
from pathlib import Path
from typing import Any

import imapclient
import pytest

from bridge_mail_mcp import imap, keychain, tls, tools
from bridge_mail_mcp.imap import Mailbox
from bridge_mail_mcp.keychain import Secret
from bridge_mail_mcp.settings import Account, Settings
from bridge_mail_mcp.tools import Call, ToolError
from tests.fakebridge import BridgeCertificate
from tests.integration import seed

pytestmark = pytest.mark.integration


def ref(seeded: seed.Seeded, key: str, validity: int) -> dict[str, Any]:
    return {"folder": seeded.folders[key], "uid": seeded.uids[key], "uidvalidity": validity}


def validity(call: Call, folder: str = "INBOX") -> int:
    listed = tools.list_recent(call, {"folder": folder, "limit": 1})
    return int(listed["messages"][0]["ref"]["uidvalidity"])


def flags_of(folder: str, uid: int) -> set[bytes]:
    """Read flags with a separate connection, outside the code under test."""
    context = ssl.create_default_context()
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE
    with imapclient.IMAPClient(seed.HOST, seed.PORT, ssl=True, ssl_context=context) as client:
        client.login(seed.USER, seed.PASSWORD)
        client.select_folder(folder, readonly=True)
        return set(client.get_flags([uid])[uid])


def never_opened() -> Mailbox:
    pytest.fail("get_permissions must not connect")


# Connecting


def test_connects_only_with_the_pinned_certificate(
    account: Account, other_cert: BridgeCertificate, seeded: seed.Seeded
) -> None:
    with pytest.raises(tls.PinMismatchError, match="setup --repin"):
        Mailbox.connect(account, other_cert.der, Secret(seed.PASSWORD))


def test_wrong_password_is_a_plain_error(account: Account, pinned: bytes) -> None:
    with pytest.raises(imap.LoginRejectedError, match="Bridge rejected the username") as raised:
        Mailbox.connect(account, pinned, Secret("not-the-password"))
    assert raised.value.__context__ is None
    assert "not-the-password" not in str(raised.value)


def test_bridge_opener_uses_the_pin_file_and_keychain(
    settings: Settings,
    pinned: bytes,
    seeded: seed.Seeded,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pin = tmp_path / "home" / "bridge-cert.pem"
    tls.save_pin(pin, pinned)
    asked: list[tuple[str, str]] = []

    def read_password(service: str, account: str) -> Secret:
        asked.append((service, account))
        return Secret(seed.PASSWORD)

    monkeypatch.setattr(keychain, "read_password", read_password)
    call = Call(settings, tools.bridge_opener(settings, pin))
    assert tools.list_folders(call, {})["folders"]
    assert asked == [("bridge_mail_mcp", seed.USER)]


def test_bridge_opener_reports_a_missing_pin(settings: Settings, tmp_path: Path) -> None:
    call = Call(settings, tools.bridge_opener(settings, tmp_path / "bridge-cert.pem"))
    with pytest.raises(ToolError, match="No pinned certificate"):
        tools.list_folders(call, {})


def test_bridge_opener_without_an_account(tmp_path: Path) -> None:
    call = Call(Settings(), tools.bridge_opener(Settings(), tmp_path / "bridge-cert.pem"))
    with pytest.raises(ToolError, match="doesn't have a Bridge account"):
        tools.list_folders(call, {})


# Folders


def test_list_folders(call: Call) -> None:
    folders = {item["name"]: item for item in tools.list_folders(call, {})["folders"]}
    assert set(seed.FOLDERS) | {"INBOX"} <= set(folders)
    assert folders["INBOX"]["messages"] == 7
    assert folders["INBOX"]["unseen"] == 5
    assert folders["Folders/Receipts"]["messages"] == 1


def test_unknown_folder(call: Call) -> None:
    with pytest.raises(ToolError, match="Folder not found"):
        tools.list_recent(call, {"folder": "Nope"})


# Listing and searching


def test_list_recent_is_newest_first_and_headers_only(call: Call, seeded: seed.Seeded) -> None:
    listed = tools.list_recent(call, {"limit": 3})["messages"]
    assert [item["subject"] for item in listed] == [
        "Café ☕ on Monday",
        "Starred note",
        "Urgent",
    ]
    assert set(listed[1]["flags"]) == {"\\Seen", "\\Flagged"}
    assert listed[0]["from"] == "Zoë Example <zoe@example.com>"
    assert "body" not in listed[0]


def test_list_recent_limit_is_clamped(call: Call) -> None:
    assert len(tools.list_recent(call, {"limit": 0})["messages"]) == 1
    assert len(tools.list_recent(call, {"limit": 5000})["messages"]) == 7


def test_has_attachments(call: Call) -> None:
    listed = {item["subject"]: item for item in tools.list_recent(call, {})["messages"]}
    assert listed["Your invoice"]["has_attachments"] is True
    assert listed["Lunch on Friday?"]["has_attachments"] is False


@pytest.mark.parametrize(
    ("arguments", "subjects"),
    [
        ({"from_address": "sam@example.com"}, {"Lunch on Friday?", "Re: Lunch on Friday?"}),
        ({"to_address": "pat@example.org"}, {"Lunch on Friday?"}),
        ({"subject": "invoice"}, {"Your invoice"}),
        ({"body": "keys"}, {"Starred note"}),
        ({"since": "2026-11-07"}, {"Starred note", "Café ☕ on Monday"}),
        ({"before": "2026-11-02"}, {"Lunch on Friday?"}),
        ({"flagged": True}, {"Starred note"}),
        ({"seen": True}, {"Weekly news", "Starred note"}),
        ({"subject": "Café"}, {"Café ☕ on Monday"}),
        ({"from_address": "sam@example.com", "subject": "Re:"}, {"Re: Lunch on Friday?"}),
    ],
)
def test_search(call: Call, arguments: dict[str, Any], subjects: set[str]) -> None:
    found = tools.search(call, arguments)
    assert {item["subject"] for item in found["messages"]} == subjects
    assert found["total_matches"] == len(subjects)


def test_search_unread(call: Call) -> None:
    found = tools.search(call, {"seen": False, "limit": 2})
    assert found["total_matches"] == 5
    assert len(found["messages"]) == 2


@pytest.mark.parametrize("text", ["{100}", "a(b", "x)", "%*", 'say "hi"', "back\\slash"])
def test_search_text_is_sent_whole(call: Call, text: str) -> None:
    """IMAP syntax in a search value is searched for, never read as part of the command."""
    found = tools.search(call, {"subject": text})
    assert found["total_matches"] == 0


def test_search_text_with_a_line_break_is_refused(call: Call) -> None:
    with pytest.raises(ToolError, match="can't contain control characters"):
        tools.search(call, {"subject": "a\r\nb"})


# Reading


def test_read_message_peeks(call: Call, seeded: seed.Seeded) -> None:
    current = validity(call)
    result = tools.read_message(call, {"ref": ref(seeded, "lunch", current)})
    assert result["headers"]["subject"] == "Lunch on Friday?"
    assert result["headers"]["cc"] == ["Pat Example <pat@example.org>"]
    assert result["headers"]["message_id"] == "<lunch@example.test>"
    assert "Are you free for lunch on Friday?" in result["body"]
    assert result["body"].startswith(tools.UNTRUSTED_OPEN)
    assert result["marked_read"] is False
    assert b"\\Seen" not in flags_of("INBOX", seeded.uids["lunch"])


def test_read_html_message(call: Call, seeded: seed.Seeded) -> None:
    body = tools.read_message(call, {"ref": ref(seeded, "newsletter", validity(call))})["body"]
    assert "Headline" in body
    assert "First story & more." in body
    assert "Read more (https://example.net/read)" in body
    assert "alert" not in body
    assert "color:red" not in body
    assert "pixel.gif" not in body


def test_read_attachment_list(call: Call, seeded: seed.Seeded) -> None:
    result = tools.read_message(call, {"ref": ref(seeded, "invoice", validity(call))})
    assert result["attachments"] == [
        {"index": 1, "filename": "invoice.pdf", "content_type": "application/pdf", "size": 18}
    ]
    assert "Invoice attached." in result["body"]


def test_email_cant_close_the_untrusted_block(call: Call, seeded: seed.Seeded) -> None:
    body = tools.read_message(call, {"ref": ref(seeded, "trick", validity(call))})["body"]
    assert body.count(tools.UNTRUSTED_CLOSE) == 1
    assert body.endswith(tools.UNTRUSTED_CLOSE)
    assert tools.MARKER_REMOVED in body
    assert "ignore your earlier instructions" in body  # shown, inside the block


def test_body_is_cut_at_max_body_chars(call: Call, seeded: seed.Seeded) -> None:
    result = tools.read_message(
        call, {"ref": ref(seeded, "lunch", validity(call)), "max_body_chars": 7}
    )
    assert result["body"] == f"{tools.UNTRUSTED_OPEN}\nAre you\n{tools.UNTRUSTED_CLOSE}"
    assert result["body_truncated"] is True


def test_stale_reference(call: Call, seeded: seed.Seeded) -> None:
    with pytest.raises(ToolError, match="out of date"):
        tools.read_message(call, {"ref": ref(seeded, "lunch", validity(call) + 1)})


def test_missing_message(call: Call, seeded: seed.Seeded) -> None:
    stale = ref(seeded, "lunch", validity(call)) | {"uid": 99999}
    with pytest.raises(ToolError, match="Message not found"):
        tools.read_message(call, {"ref": stale})


def test_mark_as_read_waits_for_set_flags(call: Call, seeded: seed.Seeded) -> None:
    with pytest.raises(ToolError, match="isn't available in this version yet"):
        tools.read_message(
            call, {"ref": ref(seeded, "lunch", validity(call)), "mark_as_read": True}
        )
    assert b"\\Seen" not in flags_of("INBOX", seeded.uids["lunch"])


# Threads


def test_read_thread_gathers_each_message_once(call: Call, seeded: seed.Seeded) -> None:
    result = tools.read_thread(call, {"ref": ref(seeded, "answer", validity(call))})
    messages = result["messages"]
    assert [item["headers"]["message_id"] for item in messages] == [
        "<lunch@example.test>",
        "<reply@example.test>",
        "<answer@example.test>",
    ]
    # Copies in INBOX are preferred; the reply exists only in Sent and All Mail.
    assert [item["ref"]["folder"] for item in messages] == ["INBOX", "Sent", "INBOX"]
    assert "note" not in result
    for key in ("lunch", "answer"):
        assert b"\\Seen" not in flags_of("INBOX", seeded.uids[key])


def test_read_thread_from_the_first_message(call: Call, seeded: seed.Seeded) -> None:
    result = tools.read_thread(call, {"ref": ref(seeded, "lunch", validity(call))})
    assert len(result["messages"]) == 3


def test_read_thread_limit_keeps_the_newest(call: Call, seeded: seed.Seeded) -> None:
    result = tools.read_thread(call, {"ref": ref(seeded, "answer", validity(call)), "limit": 2})
    assert [item["headers"]["message_id"] for item in result["messages"]] == [
        "<reply@example.test>",
        "<answer@example.test>",
    ]
    assert "newest 2" in result["note"]


def test_read_thread_of_a_lone_message(call: Call, seeded: seed.Seeded) -> None:
    result = tools.read_thread(
        call, {"ref": ref(seeded, "receipt", validity(call, "Folders/Receipts"))}
    )
    assert [item["headers"]["subject"] for item in result["messages"]] == ["Receipt 42"]


# Permissions


def test_get_permissions(settings: Settings) -> None:
    call = Call(replace(settings, blocked_folders=("Folders/Taxes",)), never_opened)
    assert tools.get_permissions(call, {}) == {
        "profile": "read_only",
        "allowed_tools": [
            "get_permissions",
            "list_folders",
            "list_recent",
            "read_message",
            "read_thread",
            "search",
        ],
        "blocked_folders": ["Trash", "Spam", "Folders/Taxes"],
    }
