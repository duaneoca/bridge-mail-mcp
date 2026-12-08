"""Turning raw email bytes into headers, a plain-text body, and an attachment list.

All input here is untrusted: it comes from whoever sent the email. The rules:

- Never raise on bad input. Broken headers, unknown charsets, and malformed
  MIME give a best-effort result, not an error.
- Never fetch anything. HTML is converted to text with the standard library
  (decision 0007); images are dropped and links are shown, never followed.
- Bound the work: part count, nesting depth, header length, and body size are
  all limited, so a hostile message can't hang or exhaust the server.
"""

import contextlib
import datetime as dt
import email
import email.policy
import html.parser
import re
from collections.abc import Iterator
from dataclasses import dataclass, field
from email.headerregistry import Address
from email.message import Message
from email.utils import getaddresses, parsedate_to_datetime
from typing import Final

MAX_PARTS: Final = 500
MAX_DEPTH: Final = 30
MAX_HEADER_CHARS: Final = 2000
MAX_ADDRESSES: Final = 100
MAX_REFERENCES: Final = 100
MAX_HTML_CHARS: Final = 2_000_000
MAX_RAW_HEADER_CHARS: Final = 16_000


class _BoundedPolicy(email.policy.EmailPolicy):
    """The default policy, but long header values are cut before parsing.

    The header registry's parser is slow on huge values (a To header of
    50,000 addresses takes seconds), and nothing shown to the assistant
    needs more than the first few thousand characters.
    """

    def header_fetch_parse(self, name: str, value: str) -> str:
        if len(value) > MAX_RAW_HEADER_CHARS:
            value = value[:MAX_RAW_HEADER_CHARS]
            comma = value.rfind(",")
            if comma > 0:
                value = value[:comma]
        return super().header_fetch_parse(name, value)  # type: ignore[no-any-return]


_POLICY: Final = _BoundedPolicy(raise_on_defect=False)
_CONTROL: Final = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")
_MESSAGE_ID: Final = re.compile(r"<[^<>\s]{1,995}>")


@dataclass(frozen=True)
class Headers:
    date: str | None
    from_: str | None
    to: list[str]
    cc: list[str]
    subject: str
    message_id: str | None
    in_reply_to: str | None
    references: list[str]


@dataclass(frozen=True)
class Attachment:
    index: int
    filename: str | None
    content_type: str
    size: int


@dataclass
class Parsed:
    headers: Headers
    body: str
    attachments: list[Attachment] = field(default_factory=list)


def parse_headers(raw: bytes, received: dt.datetime | None = None) -> Headers:
    """Decode the headers of a message (or of a header-only fetch)."""
    return _headers(_message(raw), received)


def parse_message(raw: bytes, received: dt.datetime | None = None) -> Parsed:
    """Decode a whole message: headers, readable body text, and attachments."""
    message = _message(raw)
    plain, rich, attachments = _walk(message)
    if plain is not None:
        body = plain
    elif rich is not None:
        body = html_to_text(rich)
    else:
        body = ""
    return Parsed(_headers(message, received), _tidy(body), attachments)


def _message(raw: bytes) -> Message:
    return email.message_from_bytes(raw, policy=_POLICY)


# Headers


def _header(message: Message, name: str) -> str | None:
    try:
        value = message.get(name)
    except Exception:  # noqa: BLE001 - a broken header must not stop the read
        value = None
    if value is None:
        return None
    try:
        text = str(value)
    except Exception:  # noqa: BLE001 - as above
        return None
    return _clean(text)


def _clean(text: str) -> str:
    text = _CONTROL.sub(" ", text.replace("\r", " ").replace("\n", " "))
    text = " ".join(text.split())
    if len(text) > MAX_HEADER_CHARS:
        text = text[: MAX_HEADER_CHARS - 3] + "..."
    return text


def _addresses(message: Message, name: str) -> list[str]:
    try:
        values = message.get_all(name) or []
        pairs = getaddresses([str(value) for value in values])
    except Exception:  # noqa: BLE001 - a broken header must not stop the read
        return []
    result = []
    for display, address in pairs[:MAX_ADDRESSES]:
        if not display and not address:
            continue
        result.append(_clean(_format_address(display, address)))
    return result


def _format_address(display: str, address: str) -> str:
    if not display:
        return address
    try:
        return str(Address(display_name=display, addr_spec=address))
    except Exception:  # noqa: BLE001 - odd addresses are shown as they are
        return f"{display} <{address}>"


def _date(message: Message, received: dt.datetime | None) -> str | None:
    text = _header(message, "Date")
    if text:
        try:
            parsed = parsedate_to_datetime(text)
        except (TypeError, ValueError, IndexError, OverflowError):
            parsed = None
        if parsed is not None:
            return parsed.isoformat()
    return received.isoformat() if received is not None else None


def message_ids(text: str | None, limit: int = MAX_REFERENCES) -> list[str]:
    """The `<id@host>` tokens in a Message-ID, In-Reply-To, or References value."""
    if not text:
        return []
    return _MESSAGE_ID.findall(text)[:limit]


def _headers(message: Message, received: dt.datetime | None) -> Headers:
    senders = _addresses(message, "From")
    own_id = message_ids(_header(message, "Message-ID"), 1)
    replied = message_ids(_header(message, "In-Reply-To"), 1)
    return Headers(
        date=_date(message, received),
        from_=senders[0] if senders else None,
        to=_addresses(message, "To"),
        cc=_addresses(message, "Cc"),
        subject=_header(message, "Subject") or "",
        message_id=own_id[0] if own_id else None,
        in_reply_to=replied[0] if replied else None,
        references=message_ids(_header(message, "References")),
    )


# Parts


def _parts(message: Message) -> Iterator[Message]:
    """Leaf parts, depth first, within the part and depth limits."""
    count = 0
    stack: list[tuple[Message, int]] = [(message, 0)]
    while stack and count < MAX_PARTS:
        part, depth = stack.pop()
        count += 1
        if part.is_multipart():
            if depth >= MAX_DEPTH:
                continue
            children = part.get_payload()
            if isinstance(children, list):
                stack.extend(
                    (child, depth + 1) for child in reversed(children) if isinstance(child, Message)
                )
            continue
        yield part


def _walk(message: Message) -> tuple[str | None, str | None, list[Attachment]]:
    plain: str | None = None
    rich: str | None = None
    attachments: list[Attachment] = []
    for part in _parts(message):
        content_type = _content_type(part)
        filename = _filename(part)
        if _is_attachment(part, filename, content_type):
            attachments.append(
                Attachment(len(attachments) + 1, filename, content_type, _size(part))
            )
            continue
        if content_type == "text/plain" and plain is None:
            plain = _text(part)
        elif content_type == "text/html" and rich is None:
            rich = _text(part)
    return plain, rich, attachments


def _content_type(part: Message) -> str:
    try:
        return _clean(part.get_content_type()).lower()
    except Exception:  # noqa: BLE001 - treat a broken type as unknown data
        return "application/octet-stream"


def _filename(part: Message) -> str | None:
    try:
        name = part.get_filename()
    except Exception:  # noqa: BLE001 - a broken file name is just missing
        return None
    return _clean(name) if name else None


def _is_attachment(part: Message, filename: str | None, content_type: str) -> bool:
    try:
        disposition = (part.get_content_disposition() or "").lower()
    except Exception:  # noqa: BLE001 - as above
        disposition = ""
    if disposition == "attachment" or filename:
        return True
    return not content_type.startswith("text/")


def _payload(part: Message) -> bytes:
    try:
        data = part.get_payload(decode=True)
    except Exception:  # noqa: BLE001 - undecodable content is shown as empty
        return b""
    return data if isinstance(data, bytes) else b""


def _size(part: Message) -> int:
    return len(_payload(part))


def _text(part: Message) -> str:
    data = _payload(part)
    charset = "utf-8"
    try:
        charset = part.get_content_charset() or "utf-8"
    except Exception:  # noqa: BLE001 - fall back to UTF-8
        charset = "utf-8"
    try:
        return data.decode(charset, errors="replace")
    except LookupError:  # unknown charset name
        return data.decode("utf-8", errors="replace")


def _tidy(body: str) -> str:
    body = body.replace("\r\n", "\n").replace("\r", "\n")
    body = _CONTROL.sub("", body)
    body = re.sub(r"[ \t]+\n", "\n", body)
    body = re.sub(r"\n{3,}", "\n\n", body)
    return body.strip()


# HTML to text


_BLOCK: Final = frozenset(
    {
        "address", "article", "aside", "blockquote", "div", "dl", "dt", "dd", "fieldset",
        "figcaption", "figure", "footer", "form", "h1", "h2", "h3", "h4", "h5", "h6",
        "header", "hr", "main", "nav", "ol", "p", "pre", "section", "table",
        "tbody", "thead", "tfoot", "tr", "ul",
    }
)  # fmt: skip
_SKIP: Final = frozenset({"script", "style", "head", "title", "template", "noscript", "svg"})
_LINK_SCHEMES: Final = ("http://", "https://", "mailto:")


class _TextExtractor(html.parser.HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.out: list[str] = []
        self.skipping = 0
        self.link: str | None = None
        self.link_text: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in _SKIP:
            self.skipping += 1
            return
        if self.skipping:
            return
        if tag == "br":
            self.out.append("\n")
        elif tag == "li":
            self.out.append("\n- ")
        elif tag in ("td", "th"):
            self.out.append(" ")
        elif tag in _BLOCK:
            self.out.append("\n")
        elif tag == "a":
            href = dict(attrs).get("href") or ""
            self.link = href.strip() if href.strip().lower().startswith(_LINK_SCHEMES) else None
            self.link_text = []

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.handle_starttag(tag, attrs)
        if tag in _SKIP:
            self.skipping -= 1

    def handle_endtag(self, tag: str) -> None:
        if tag in _SKIP:
            self.skipping = max(0, self.skipping - 1)
            return
        if self.skipping:
            return
        if tag in _BLOCK:
            self.out.append("\n")
        elif tag == "a" and self.link is not None:
            shown = " ".join("".join(self.link_text).split())
            target = self.link.removeprefix("mailto:")
            if target and target != shown:
                self.out.append(f" ({_clean(self.link)})")
            self.link = None

    def handle_data(self, data: str) -> None:
        if self.skipping:
            return
        text = re.sub(r"\s+", " ", data)
        self.out.append(text)
        if self.link is not None:
            self.link_text.append(text)


def html_to_text(markup: str) -> str:
    """Readable text from HTML. Drops scripts, styles, and images; never fetches."""
    parser = _TextExtractor()
    with contextlib.suppress(Exception):  # keep whatever was read before a problem
        parser.feed(markup[:MAX_HTML_CHARS])
        parser.close()
    text = "".join(parser.out)
    lines = (" ".join(line.split()) for line in text.split("\n"))
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()
