import email
import email.policy
from email.message import EmailMessage

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from bridge_mail_mcp import drafts
from bridge_mail_mcp.drafts import DraftError
from bridge_mail_mcp.mime import Headers

ME = "me@example.test"


def original(
    sender: str | None = "Sam Example <sam@example.test>",
    reply_to: tuple[str, ...] = (),
    body: str = "Are you free?\n\nSam",
) -> drafts.Original:
    headers = Headers(
        "2026-11-02T09:00:00+00:00",
        sender,
        [ME],
        ["kim@example.test"],
        "Lunch on Friday?",
        "<lunch@example.test>",
        "<earlier@example.test>",
        [f"<r{n}@example.test>" for n in range(25)],
        list(reply_to),
    )
    return drafts.Original(headers, body, has_attachments=True)


def text_of(message: EmailMessage) -> str:
    content = message.get_content()
    assert isinstance(content, str)
    return content.replace("\r\n", "\n")


def parsed(draft: drafts.Draft) -> EmailMessage:
    message = email.message_from_bytes(draft.data, policy=email.policy.default)
    assert isinstance(message, EmailMessage)
    return message


def new_draft(**changes: object) -> drafts.Draft:
    arguments: dict[str, object] = {
        "sender": ME,
        "to": ["sam@example.test"],
        "cc": [],
        "bcc": [],
        "subject_text": "Hello",
        "text": "Hi Sam",
    } | changes
    return drafts.build(**arguments)  # type: ignore[arg-type]


# Addresses


@pytest.mark.parametrize(
    ("given_address", "written"),
    [
        ("sam@example.test", "sam@example.test"),
        ("Sam Example <sam@example.test>", "Sam Example <sam@example.test>"),
        ('"Example, Sam" <sam@example.test>', '"Example, Sam" <sam@example.test>'),
        ("  sam@example.test  ", "sam@example.test"),
    ],
)
def test_good_addresses(given_address: str, written: str) -> None:
    assert drafts.address(given_address) == written


@pytest.mark.parametrize(
    "bad",
    [
        "",
        "   ",
        "sam",
        "sam@",
        "@example.test",
        "a@example.test, b@example.test",
        "a@example.test; b@example.test",
        "Sam <sam@example.test> <other@example.test>",
        "sam@example.test\r\nBcc: spy@example.test",
        "sam@exa mple.test",
        "x" * 321 + "@example.test",
        5,
        None,
    ],
)
def test_bad_addresses(bad: object) -> None:
    with pytest.raises(DraftError, match="one email address"):
        drafts.address(bad)


def test_address_lists() -> None:
    assert drafts.addresses(None, "to") == []
    assert drafts.addresses(["a@example.test", "a@example.test"], "to") == ["a@example.test"]
    with pytest.raises(DraftError, match="cc must be a list"):
        drafts.addresses("a@example.test", "cc")
    with pytest.raises(DraftError, match="at most 100"):
        drafts.addresses(["a@example.test"] * 101, "to")


@settings(max_examples=300, deadline=None)
@given(st.text(max_size=200))
def test_no_text_adds_a_header(text: str) -> None:
    """Whatever the assistant sends as an address, the draft has only the headers built here."""
    try:
        checked = drafts.address(text)
    except DraftError:
        return
    message = parsed(new_draft(to=[checked], subject_text="s"))
    assert message.get_all("Bcc") is None
    assert len(message.get_all("To") or []) == 1


# Subject and body


def test_subject_rules() -> None:
    assert drafts.subject(None) is None
    assert drafts.subject("Plans") == "Plans"
    with pytest.raises(DraftError, match="control"):
        drafts.subject("a\r\nBcc: spy@example.test")
    with pytest.raises(DraftError, match="at most"):
        drafts.subject("x" * 1001)
    with pytest.raises(DraftError, match="must be text"):
        drafts.subject(5)


def test_body_rules() -> None:
    assert drafts.body(None) == ""
    assert drafts.body("a\r\nb\rc\x00d\te") == "a\nb\ncd\te"
    with pytest.raises(DraftError, match="at most"):
        drafts.body("x" * (drafts.MAX_BODY_CHARS + 1))
    with pytest.raises(DraftError, match="must be text"):
        drafts.body(b"bytes")


def test_reply_and_forward_subjects() -> None:
    assert drafts.reply_subject("Lunch") == "Re: Lunch"
    assert drafts.reply_subject("RE: Lunch") == "RE: Lunch"
    assert drafts.reply_subject(" re : Lunch") == " re : Lunch"
    assert drafts.forward_subject("Lunch") == "Fwd: Lunch"
    assert drafts.forward_subject("FW: Lunch") == "FW: Lunch"
    assert drafts.forward_subject("Fwd:Lunch") == "Fwd:Lunch"


# Whole drafts


def test_new_message() -> None:
    message = parsed(new_draft(cc=["kim@example.test"], bcc=["lee@example.test"]))
    assert message["From"] == ME
    assert message["To"] == "sam@example.test"
    assert message["Cc"] == "kim@example.test"
    assert message["Bcc"] == "lee@example.test"
    assert message["Subject"] == "Hello"
    assert message["Message-ID"].endswith("@example.test>")
    assert message["Date"]
    assert message["In-Reply-To"] is None
    assert text_of(message).strip() == "Hi Sam"
    assert (
        b"\r\n"
        in drafts.build(
            sender=ME, to=["a@example.test"], cc=[], bcc=[], subject_text="", text="a\nb"
        ).data
    )


def test_unicode_survives() -> None:
    message = parsed(new_draft(subject_text="Café ☕", text="Grüße"))
    assert message["Subject"] == "Café ☕"
    assert text_of(message).strip() == "Grüße"


def test_message_id_never_uses_the_host_name() -> None:
    assert drafts._domain("me@bad domain") == "bridge-mail-mcp.invalid"
    assert drafts._domain("no-at-sign") == "bridge-mail-mcp.invalid"
    assert drafts._domain("me@example.test") == "example.test"


def test_a_draft_needs_a_recipient() -> None:
    with pytest.raises(DraftError, match="at least one recipient"):
        new_draft(to=[])
    with pytest.raises(DraftError, match="at most 100"):
        new_draft(to=["a@example.test"] * 60, cc=["b@example.test"] * 41)


def test_reply_threads_and_quotes() -> None:
    source = original()
    message = parsed(new_draft(text="Yes!", reply=source))
    assert message["In-Reply-To"] == "<lunch@example.test>"
    references = message["References"].split()
    assert references[-1] == "<lunch@example.test>"
    assert len(references) == drafts.MAX_REFERENCES
    assert references[0] == "<r6@example.test>"  # the oldest are dropped
    content = text_of(message)
    assert content.startswith("Yes!\n\nOn 2026-11-02T09:00:00+00:00, Sam Example")
    assert "> Are you free?\n>\n> Sam" in content


def test_reply_without_text_is_just_the_quote() -> None:
    content = text_of(parsed(new_draft(text="", reply=original())))
    assert content.startswith("On 2026-11-02")


def test_reply_recipients() -> None:
    assert drafts.reply_recipients(original().headers) == ["Sam Example <sam@example.test>"]
    with_reply_to = original(reply_to=("list@example.test", "bad"))
    assert drafts.reply_recipients(with_reply_to.headers) == ["list@example.test"]
    with pytest.raises(DraftError, match="no sender address"):
        drafts.reply_recipients(original(sender=None).headers)
    with pytest.raises(DraftError, match="no sender address"):
        drafts.reply_recipients(original(sender="Sam <sam@exam...").headers)


def test_forward_quotes_headers_and_body() -> None:
    message = parsed(new_draft(text="FYI", forward=original()))
    assert message["In-Reply-To"] is None
    content = text_of(message)
    assert "---------- Forwarded message ----------" in content
    assert "From: Sam Example <sam@example.test>" in content
    assert "Subject: Lunch on Friday?" in content
    assert f"To: {ME}" in content
    assert "Cc: kim@example.test" in content
    assert content.rstrip().endswith("Are you free?\n\nSam")


def test_long_originals_are_cut() -> None:
    long_body = "x" * (drafts.MAX_QUOTED_CHARS + 10)
    content = text_of(parsed(new_draft(forward=original(body=long_body))))
    assert "The rest of the original message was left out" in content
    assert "x" * (drafts.MAX_QUOTED_CHARS + 1) not in content


def test_quoted_email_text_stays_in_the_body() -> None:
    """Header-like text in the original can't become a header of the draft."""
    hostile = original(body="Bcc: spy@example.test\r\n\r\nSubject: changed")
    message = parsed(new_draft(reply=hostile))
    assert message["Bcc"] is None
    assert message["Subject"] == "Hello"
