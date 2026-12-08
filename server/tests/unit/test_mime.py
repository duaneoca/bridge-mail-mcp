import datetime as dt
import time
from email.message import EmailMessage, Message

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from bridge_mail_mcp import mime


def build(**headers: str) -> EmailMessage:
    message = EmailMessage()
    for name, value in headers.items():
        message[name.replace("_", "-")] = value
    return message


# Headers


def test_encoded_headers_are_decoded() -> None:
    raw = (
        b"From: =?utf-8?q?Zo=C3=AB?= <zoe@example.com>\r\n"
        b"To: a@example.com, B <b@example.com>\r\n"
        b"Subject: =?utf-8?b?Q2Fmw6kg4piV?=\r\n\r\n"
    )
    headers = mime.parse_headers(raw)
    assert headers.from_ == "Zoë <zoe@example.com>"
    assert headers.to == ["a@example.com", "B <b@example.com>"]
    assert headers.subject == "Café ☕"
    assert headers.cc == []


def test_control_characters_and_folding_are_flattened() -> None:
    raw = b"Subject: one\r\n two\x07three\r\n\r\n"
    assert mime.parse_headers(raw).subject == "one two three"


def test_long_headers_are_cut() -> None:
    raw = b"Subject: " + b"x" * 5000 + b"\r\n\r\n"
    subject = mime.parse_headers(raw).subject
    assert len(subject) == mime.MAX_HEADER_CHARS
    assert subject.endswith("...")


def test_missing_headers() -> None:
    headers = mime.parse_headers(b"\r\n")
    assert headers == mime.Headers(None, None, [], [], "", None, None, [])


def test_date_from_header_or_internal_date() -> None:
    received = dt.datetime(2026, 1, 2, 3, 4, tzinfo=dt.UTC)
    dated = mime.parse_headers(b"Date: Tue, 01 Dec 2026 09:30:00 -0500\r\n\r\n", received)
    assert dated.date == "2026-12-01T09:30:00-05:00"
    assert mime.parse_headers(b"Date: not a date\r\n\r\n", received).date == received.isoformat()
    assert mime.parse_headers(b"Date: not a date\r\n\r\n").date is None


def test_message_ids() -> None:
    raw = (
        b"Message-ID: junk <own@example.test> <second@example.test>\r\n"
        b"In-Reply-To: <parent@example.test>\r\n"
        b"References: <a@x> bogus <b@x>\r\n\r\n"
    )
    headers = mime.parse_headers(raw)
    assert headers.message_id == "<own@example.test>"
    assert headers.in_reply_to == "<parent@example.test>"
    assert headers.references == ["<a@x>", "<b@x>"]
    assert mime.message_ids(None) == []
    assert len(mime.message_ids(" ".join(f"<{n}@x>" for n in range(500)))) == mime.MAX_REFERENCES


def test_too_many_addresses_are_capped() -> None:
    raw = b"To: " + b", ".join(b"u%d@example.com" % n for n in range(300)) + b"\r\n\r\n"
    assert len(mime.parse_headers(raw).to) == mime.MAX_ADDRESSES


def test_odd_address_falls_back_to_plain_text() -> None:
    assert mime._format_address("Name", "not an address@@") == "Name <not an address@@>"
    assert mime._format_address("", "a@example.com") == "a@example.com"


def test_broken_header_values_are_skipped() -> None:
    class Broken:
        def get(self, _name: str) -> str:
            raise ValueError("broken")

        def get_all(self, _name: str) -> list[str]:
            raise ValueError("broken")

    class Unprintable:
        def __str__(self) -> str:
            raise ValueError("broken")

    class Odd:
        def get(self, _name: str) -> Unprintable:
            return Unprintable()

    assert mime._header(Broken(), "Subject") is None  # type: ignore[arg-type]
    assert mime._addresses(Broken(), "To") == []  # type: ignore[arg-type]
    assert mime._header(Odd(), "Subject") is None  # type: ignore[arg-type]


# Bodies


def test_plain_text_is_preferred_over_html() -> None:
    message = build(Subject="s")
    message.set_content("plain words")
    message.add_alternative("<p>html words</p>", subtype="html")
    assert mime.parse_message(message.as_bytes()).body == "plain words"


def test_html_only_is_converted() -> None:
    message = build()
    message.set_content("<p>Hello<br>there</p>", subtype="html")
    assert mime.parse_message(message.as_bytes()).body == "Hello\nthere"


def test_no_text_part_gives_an_empty_body() -> None:
    message = build()
    message.set_content(b"\x00\x01", maintype="application", subtype="octet-stream")
    parsed = mime.parse_message(message.as_bytes())
    assert parsed.body == ""
    assert [item.content_type for item in parsed.attachments] == ["application/octet-stream"]


def test_attachments_are_listed_in_order() -> None:
    message = build()
    message.set_content("see files")
    message.add_attachment(b"abc", maintype="application", subtype="pdf", filename="a.pdf")
    message.add_attachment("notes", filename="b.txt")
    message.add_attachment(b"\x89PNG", maintype="image", subtype="png")
    parsed = mime.parse_message(message.as_bytes())
    assert parsed.body == "see files"
    assert [(a.index, a.filename, a.content_type, a.size) for a in parsed.attachments] == [
        (1, "a.pdf", "application/pdf", 3),
        (2, "b.txt", "text/plain", 6),
        (3, None, "image/png", 4),
    ]


def test_unknown_charset_falls_back_to_utf8() -> None:
    raw = b'Content-Type: text/plain; charset="x-made-up"\r\n\r\ncaf\xc3\xa9'
    assert mime.parse_message(raw).body == "café"


def test_bad_bytes_are_replaced() -> None:
    raw = b'Content-Type: text/plain; charset="utf-8"\r\n\r\nbad \xff byte'
    assert mime.parse_message(raw).body == "bad � byte"


def test_broken_base64_still_reads() -> None:
    raw = (
        b"Content-Type: text/plain\r\nContent-Transfer-Encoding: base64\r\n\r\n"
        b"aGVsbG8gd29ybGQ!!!==\r\n"
    )
    assert mime.parse_message(raw).body.startswith("hello")


def test_control_characters_and_blank_runs_are_tidied() -> None:
    raw = b"Content-Type: text/plain\r\n\r\none\x00\x1b  \r\n\r\n\r\n\r\ntwo\ttab"
    assert mime.parse_message(raw).body == "one\n\ntwo\ttab"


def nested(depth: int) -> bytes:
    body = b"Content-Type: text/plain\r\n\r\ndeep text\r\n"
    for level in range(depth):
        boundary = b"b%d" % level
        body = (
            b'Content-Type: multipart/mixed; boundary="' + boundary + b'"\r\n\r\n--'
            + boundary + b"\r\n" + body + b"--" + boundary + b"--\r\n"
        )  # fmt: skip
    return body


def test_deep_nesting_stops_at_the_limit() -> None:
    assert mime.parse_message(nested(5)).body == "deep text"
    assert mime.parse_message(nested(mime.MAX_DEPTH + 5)).body == ""


def test_part_count_is_limited() -> None:
    parts = b"".join(
        b"--b\r\nContent-Type: text/plain\r\nContent-Disposition: attachment\r\n\r\nx\r\n"
        for _ in range(mime.MAX_PARTS + 50)
    )
    raw = b'Content-Type: multipart/mixed; boundary="b"\r\n\r\n' + parts + b"--b--\r\n"
    assert len(mime.parse_message(raw).attachments) < mime.MAX_PARTS


def test_broken_part_details_are_tolerated() -> None:
    class Broken:
        def get_content_type(self) -> str:
            raise ValueError("broken")

        def get_filename(self) -> str:
            raise ValueError("broken")

        def get_content_disposition(self) -> str:
            raise ValueError("broken")

        def get_payload(self, decode: bool = False) -> bytes:
            raise ValueError("broken")

        def get_content_charset(self) -> str:
            raise ValueError("broken")

    part = Broken()
    assert mime._content_type(part) == "application/octet-stream"  # type: ignore[arg-type]
    assert mime._filename(part) is None  # type: ignore[arg-type]
    assert mime._is_attachment(part, None, "text/plain") is False  # type: ignore[arg-type]
    assert mime._payload(part) == b""  # type: ignore[arg-type]
    assert mime._text(part) == ""  # type: ignore[arg-type]


# HTML


def test_html_structure() -> None:
    markup = (
        "<h1>Title</h1><ul><li>one</li><li>two</li></ul>"
        "<table><tr><td>a</td><td>b</td></tr></table>line<br/>break<hr>"
    )
    assert mime.html_to_text(markup) == "Title\n\n- one\n- two\n\na b\n\nline\nbreak"


def test_html_drops_hidden_content() -> None:
    markup = (
        "<head><title>T</title></head><script>evil()</script><style>p{}</style>"
        "<svg/><svg><text>logo</text></svg><noscript>no</noscript>shown"
    )
    assert mime.html_to_text(markup) == "shown"


def test_html_links() -> None:
    markup = (
        '<a href="https://example.com/x">Read</a> '
        '<a href="https://example.com/y">https://example.com/y</a> '
        '<a href="mailto:a@example.com">a@example.com</a> '
        '<a href="javascript:evil()">Click</a> '
        '<a href="mailto:b@example.com">Write</a>'
    )
    assert mime.html_to_text(markup) == (
        "Read (https://example.com/x) https://example.com/y a@example.com Click "
        "Write (mailto:b@example.com)"
    )


def test_html_images_are_never_shown_as_links() -> None:
    assert mime.html_to_text('<img src="https://example.com/p.gif" alt="x">text') == "text"


def test_html_entities_and_spacing() -> None:
    assert mime.html_to_text("a&nbsp;&amp;&nbsp;b\n\n\n  c") == "a & b c"


def test_broken_html_keeps_what_was_read() -> None:
    assert mime.html_to_text("<p>ok</p><a href='x") == "ok"
    assert mime.html_to_text("</div></script>after") == "after"


def test_huge_html_is_cut() -> None:
    text = mime.html_to_text("<p>" + "word " * (mime.MAX_HTML_CHARS // 2))
    assert len(text) <= mime.MAX_HTML_CHARS


# Hostile input


@settings(max_examples=300, deadline=None)
@given(st.binary(max_size=4000))
def test_any_bytes_parse_without_error(raw: bytes) -> None:
    parsed = mime.parse_message(raw)
    assert isinstance(parsed.body, str)


@settings(max_examples=200, deadline=None)
@given(st.text(max_size=3000))
def test_any_html_converts_without_error(markup: str) -> None:
    assert isinstance(mime.html_to_text(markup), str)


def test_hostile_message_is_fast() -> None:
    raw = (
        b"Subject: " + b"=?utf-8?q?" + b"=41" * 50_000 + b"?=\r\n"
        + b"To: " + b"a@b, " * 50_000 + b"\r\n"
        + nested(200)
    )  # fmt: skip
    started = time.perf_counter()
    mime.parse_message(raw)
    assert time.perf_counter() - started < 10


def test_huge_header_is_cut_at_an_address_boundary() -> None:
    raw = b"To: " + b"someone@example.test, " * 5_000 + b"\r\n\r\nbody"
    parsed = mime.parse_message(raw)
    assert len(parsed.headers.to) == mime.MAX_ADDRESSES
    assert all(address == "someone@example.test" for address in parsed.headers.to)


def test_huge_header_without_commas_is_cut() -> None:
    raw = b"Subject: " + b"x" * (mime.MAX_RAW_HEADER_CHARS * 3) + b"\r\n\r\nbody"
    parsed = mime.parse_message(raw)
    assert len(parsed.headers.subject) <= mime.MAX_HEADER_CHARS


# Findings from the PR 6 reviews


def part_message(*parts: bytes, outer: bytes = b"multipart/mixed") -> bytes:
    body = b""
    for part in parts:
        body += b"--sep\r\n" + part + b"\r\n"
    return b"Content-Type: " + outer + b'; boundary="sep"\r\n\r\n' + body + b"--sep--\r\n"


@pytest.mark.parametrize("charset", [b"undefined", b"idna", b"x-no-such-charset"])
def test_unusable_charsets_fall_back_to_utf8(charset: bytes) -> None:
    raw = b"Content-Type: text/plain; charset=" + charset + b"\r\n\r\nplain words"
    assert mime.parse_message(raw).body == "plain words"


def test_too_many_boundaries_keeps_the_headers() -> None:
    raw = b"Subject: deep\r\n" + nested(mime.MAX_BOUNDARIES + 1)
    parsed = mime.parse_message(raw)
    assert parsed.body == mime.TOO_COMPLEX
    assert parsed.headers.subject == "deep"


def test_parser_failure_gives_a_note(monkeypatch: pytest.MonkeyPatch) -> None:
    def explode(_raw: bytes) -> Message:
        raise RecursionError

    monkeypatch.setattr(mime, "_message", explode)
    parsed = mime.parse_message(b"Subject: x\r\n\r\nbody")
    assert parsed.body == mime.UNREADABLE
    assert parsed.headers == mime.parse_headers(b"")


def test_long_runs_of_spaces_are_fast() -> None:
    raw = b"Content-Type: text/plain\r\n\r\nstart" + b" " * 1_000_000 + b"end"
    started = time.perf_counter()
    body = mime.parse_message(raw).body
    assert time.perf_counter() - started < 5
    assert body.startswith("start")
    assert body.endswith("end")


def test_trailing_spaces_are_removed_per_line() -> None:
    assert mime._tidy("a  \t\nb \n\n\n\nc") == "a\nb\n\nc"


def test_an_attached_email_is_one_attachment() -> None:
    inner = (
        b'Subject: inner\r\nContent-Type: multipart/mixed; boundary="in"\r\n\r\n'
        b"--in\r\nContent-Type: text/plain\r\n\r\nINNER TEXT\r\n"
        b"--in\r\nContent-Type: application/pdf\r\n"
        b'Content-Disposition: attachment; filename="inner.pdf"\r\n\r\n%PDF\r\n--in--\r\n'
    )
    raw = part_message(
        b"Content-Type: text/html\r\n\r\n<p>OUTER HTML</p>",
        b"Content-Type: message/rfc822\r\nContent-Disposition: attachment\r\n\r\n" + inner,
    )
    parsed = mime.parse_message(raw)
    assert parsed.body == "OUTER HTML"
    assert [(a.content_type, a.filename) for a in parsed.attachments] == [("message/rfc822", None)]
    assert parsed.attachments[0].size > 0


def test_every_inline_text_part_is_kept() -> None:
    raw = part_message(
        b"Content-Type: text/plain\r\n\r\nPART ONE",
        b"Content-Type: image/png\r\nContent-Disposition: inline\r\n\r\nPNG",
        b"Content-Type: text/plain\r\n\r\nPART TWO",
    )
    parsed = mime.parse_message(raw)
    assert parsed.body == "PART ONE\n\nPART TWO"
    assert len(parsed.attachments) == 1


def test_references_keep_the_newest() -> None:
    ids = [f"<{n}.{'x' * 60}@example.test>" for n in range(400)]
    raw = b"References: " + " ".join(ids).encode() + b"\r\n\r\n"
    references = mime.parse_headers(raw).references
    assert references == ids[-mime.MAX_REFERENCES :]


def test_ids_too_long_or_not_ascii_are_ignored() -> None:
    longest = "<" + "a" * (mime.MAX_MESSAGE_ID_CHARS - 2) + ">"
    assert mime.message_ids(longest) == [longest]
    assert mime.message_ids("<" + "a" * (mime.MAX_MESSAGE_ID_CHARS - 1) + ">") == []
    assert mime.message_ids("<grüße@example.test>") == []
    assert mime.message_ids("<a> <b> <c>", 2, newest=True) == ["<b>", "<c>"]


def test_header_fields_are_capped() -> None:
    long_name = "n" * 400
    raw = b"To: " + f"{long_name} <a@example.test>, ".encode() * 30 + b"\r\n\r\n"
    to = mime.parse_headers(raw).to
    assert len(to) == 30
    assert all(len(address) <= mime.MAX_ADDRESS_CHARS for address in to)
    many = b"To: " + b"a@example.test, " * 80 + b"\r\n\r\n"
    assert len(mime.parse_headers(many).to) == mime.MAX_ADDRESSES


def test_attachment_list_is_capped() -> None:
    attachment = (
        b"Content-Type: application/octet-stream\r\n"
        b'Content-Disposition: attachment; filename="' + b"f" * 400 + b'.bin"\r\n\r\nx'
    )
    raw = part_message(*([attachment] * (mime.MAX_ATTACHMENTS + 3)))
    parsed = mime.parse_message(raw)
    assert len(parsed.attachments) == mime.MAX_ATTACHMENTS
    assert parsed.attachments_omitted == 3
    assert all(len(a.filename or "") <= mime.MAX_FILENAME_CHARS for a in parsed.attachments)


def test_headers_never_raise(monkeypatch: pytest.MonkeyPatch) -> None:
    def explode(_raw: bytes) -> Message:
        raise RecursionError

    monkeypatch.setattr(mime, "_message", explode)
    assert mime.parse_headers(b"Subject: x\r\n\r\n").subject == ""


def test_large_and_nested_is_too_complex(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(mime, "MAX_BOUNDARY_WORK", 5 * 1000)
    small = nested(5)
    assert mime.parse_message(small).body == "deep text"
    padded = small.replace(b"deep text", b"deep text " + b"x" * 1000)
    assert mime.parse_message(padded).body == mime.TOO_COMPLEX
