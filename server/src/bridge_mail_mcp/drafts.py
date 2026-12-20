"""Building draft messages. Pure functions, no I/O.

A draft does nothing until a person sends it (hard rule 2), so any recipient
is allowed. What matters here is that the assistant's text can't add headers
or recipients it didn't name: every header value is checked for control
characters, and every address must parse as exactly one address.

Replies and forwards quote the original's text. That text comes from an
email, so it is only ever placed in the body, never in a header.
"""

import email.policy
import re
from dataclasses import dataclass
from datetime import datetime
from email.headerregistry import Address
from email.message import EmailMessage
from email.utils import format_datetime, make_msgid
from typing import Any, Final

from bridge_mail_mcp.mime import Headers

MAX_RECIPIENTS: Final = 100
MAX_ADDRESS_CHARS: Final = 320
MAX_SUBJECT_CHARS: Final = 1000
MAX_BODY_CHARS: Final = 1_000_000
MAX_QUOTED_CHARS: Final = 100_000
MAX_REFERENCES: Final = 20

# The domain for the draft's own Message-ID when the sender's can't be used.
# Never the Mac's host name, which make_msgid would use by default.
_FALLBACK_DOMAIN: Final = "bridge-mail-mcp.invalid"
# Lines may be as long as RFC 5322 allows. At 78, the email package writes a
# Message-ID too long for one line as an encoded word, which breaks threading.
_OUTPUT_POLICY: Final = email.policy.SMTP.clone(max_line_length=998)
# C0 and C1 controls and the Unicode line and paragraph separators: anything
# that could break a header line.
_CONTROL: Final = re.compile(r"[\x00-\x1f\x7f-\x9f\u2028\u2029]")
# A display name can't look like an address, or fold so that one starts a line.
_NAME_LOOKS_LIKE_ADDRESS: Final = re.compile(r"[@<>]")
_USERNAME: Final = re.compile(r"[^\s@]+")
# ASCII only. The email package would write a non-ASCII domain as an encoded
# word, which no mail system reads as an address.
_DOMAIN: Final = re.compile(r"[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)+")
_BODY_CONTROL: Final = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")
_REPLY_PREFIX: Final = re.compile(r"\s*re\s*:", re.IGNORECASE)
_FORWARD_PREFIX: Final = re.compile(r"\s*(fwd?|fw)\s*:", re.IGNORECASE)

BAD_ADDRESS: Final = (
    "Each address must be one email address, such as sam@example.com or "
    "Sam Example <sam@example.com>."
)
TOO_MANY_RECIPIENTS: Final = f"A draft can have at most {MAX_RECIPIENTS} recipients."
NO_RECIPIENTS: Final = "A draft needs at least one recipient in to, cc, or bcc."
NO_REPLY_ADDRESS: Final = (
    "The original message has no sender address that can be replied to. Give the address in to."
)
SUBJECT_CONTROL: Final = "subject can't contain control characters, such as line breaks."
UNUSABLE_TEXT: Final = (
    "The draft couldn't be built from that text. Check the addresses and subject for "
    "unusual characters."
)
SUBJECT_TOO_LONG: Final = f"subject can be at most {MAX_SUBJECT_CHARS} characters."
BODY_TOO_LONG: Final = f"body can be at most {MAX_BODY_CHARS} characters."


class DraftError(ValueError):
    """The draft can't be built. The message is plain language and safe to show."""


@dataclass(frozen=True)
class Original:
    """The message being replied to or forwarded."""

    headers: Headers
    body: str
    has_attachments: bool


def _parse_one(value: str) -> Address | None:
    """The single address in `value`, or None if the strict parser objects to anything."""
    try:
        header = email.policy.default.header_factory("To", value)
        found = header.addresses
        clean = not header.defects
    except Exception:  # noqa: BLE001 - the parser raises several kinds on odd input
        return None
    if not clean or len(found) != 1:
        return None
    one: Address = found[0]
    return one


def address(value: Any) -> str:
    """One address, checked and written out the standard way.

    Parsed with the email package's strict header parser; anything it flags,
    anything that isn't exactly one address, and any space or missing dot in
    the domain is refused.
    """
    if not isinstance(value, str) or not value.strip() or len(value) > MAX_ADDRESS_CHARS:
        raise DraftError(BAD_ADDRESS)
    if _CONTROL.search(value):
        raise DraftError(BAD_ADDRESS)
    one = _parse_one(value)
    if one is None or not _USERNAME.fullmatch(one.username) or not _DOMAIN.fullmatch(one.domain):
        raise DraftError(BAD_ADDRESS)
    if _NAME_LOOKS_LIKE_ADDRESS.search(one.display_name):
        raise DraftError(BAD_ADDRESS)
    try:
        return str(Address(display_name=one.display_name, username=one.username, domain=one.domain))
    except Exception as exc:
        raise DraftError(BAD_ADDRESS) from exc


def addresses(value: Any, name: str) -> list[str]:
    """A list of addresses, each checked, without repeats."""
    if value is None:
        return []
    if not isinstance(value, list):
        raise DraftError(f"{name} must be a list of email addresses.")
    if len(value) > MAX_RECIPIENTS:
        raise DraftError(TOO_MANY_RECIPIENTS)
    result: list[str] = []
    for item in value:
        checked = address(item)
        if checked not in result:
            result.append(checked)
    return result


def subject(value: Any) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise DraftError("subject must be text.")
    if _CONTROL.search(value):
        raise DraftError(SUBJECT_CONTROL)
    if len(value) > MAX_SUBJECT_CHARS:
        raise DraftError(SUBJECT_TOO_LONG)
    return value


def body(value: Any) -> str:
    """Plain text. Line breaks are kept; other control characters are dropped."""
    if value is None:
        return ""
    if not isinstance(value, str):
        raise DraftError("body must be text.")
    if len(value) > MAX_BODY_CHARS:
        raise DraftError(BODY_TOO_LONG)
    text = value.replace("\r\n", "\n").replace("\r", "\n")
    return _BODY_CONTROL.sub("", text)


def reply_subject(original: str) -> str:
    return original if _REPLY_PREFIX.match(original) else f"Re: {original}"


def forward_subject(original: str) -> str:
    return original if _FORWARD_PREFIX.match(original) else f"Fwd: {original}"


def bare_address(text: str) -> str | None:
    """Just the address part of a header address, or None if it isn't one."""
    one = _parse_one(text)
    if one is None or not _USERNAME.fullmatch(one.username) or not _DOMAIN.fullmatch(one.domain):
        return None
    return f"{one.username}@{one.domain}"


def reply_recipients(original: Headers) -> list[str]:
    """Who a reply goes to: the Reply-To addresses, or else the sender.

    Bare addresses only: a display name written by the sender is not copied.
    """
    candidates = original.reply_to or ([original.from_] if original.from_ else [])
    result: list[str] = []
    for candidate in candidates:
        bare = bare_address(candidate)
        if bare is not None and bare not in result:
            result.append(bare)
    if not result:
        raise DraftError(NO_REPLY_ADDRESS)
    return result


def reply_goes_elsewhere(original: Headers) -> bool:
    """True when Reply-To sends the reply somewhere other than the sender."""
    if not original.reply_to or not original.from_:
        return bool(original.reply_to)
    sender = bare_address(original.from_)
    return any(bare_address(item) != sender for item in original.reply_to)


def _quoted_text(text: str) -> str:
    cut = text[:MAX_QUOTED_CHARS]
    if len(text) > MAX_QUOTED_CHARS:
        cut += "\n[The rest of the original message was left out.]"
    return cut


def quote_reply(original: Original) -> str:
    sender = original.headers.from_ or "The sender"
    when = original.headers.date
    intro = f"On {when}, {sender} wrote:" if when else f"{sender} wrote:"
    lines = _quoted_text(original.body).split("\n")
    quoted = "\n".join(f"> {line}" if line else ">" for line in lines)
    return f"{intro}\n{quoted}"


def quote_forward(original: Original) -> str:
    headers = original.headers
    block = ["---------- Forwarded message ----------"]
    if headers.from_:
        block.append(f"From: {headers.from_}")
    if headers.date:
        block.append(f"Date: {headers.date}")
    block.append(f"Subject: {headers.subject}")
    if headers.to:
        block.append(f"To: {', '.join(headers.to)}")
    if headers.cc:
        block.append(f"Cc: {', '.join(headers.cc)}")
    return "\n".join(block) + "\n\n" + _quoted_text(original.body)


def _domain(sender: str) -> str:
    _local, at, domain = sender.rpartition("@")
    if at and domain and re.fullmatch(r"[A-Za-z0-9.-]{1,253}", domain):
        return domain
    return _FALLBACK_DOMAIN


def _references(original: Headers, parent: str) -> list[str]:
    """The original's References (or its In-Reply-To) plus its own ID.

    When there are too many, the first one, the thread's root, is kept with
    the newest.
    """
    earlier = original.references or ([original.in_reply_to] if original.in_reply_to else [])
    chain = [*earlier, parent]
    if len(chain) > MAX_REFERENCES:
        chain = [chain[0], *chain[-(MAX_REFERENCES - 1) :]]
    return chain


@dataclass(frozen=True)
class Draft:
    data: bytes
    subject: str
    saved_at: str  # the Date header, as ISO 8601 with the local offset


def build(
    *,
    sender: str,
    to: list[str],
    cc: list[str],
    bcc: list[str],
    subject_text: str,
    text: str,
    reply: Original | None = None,
    forward: Original | None = None,
) -> Draft:
    """The draft as bytes ready to APPEND. Addresses must come from `addresses()`."""
    if len(to) + len(cc) + len(bcc) > MAX_RECIPIENTS:
        raise DraftError(TOO_MANY_RECIPIENTS)
    if not (to or cc or bcc):
        raise DraftError(NO_RECIPIENTS)
    if _CONTROL.search(subject_text):
        raise DraftError(SUBJECT_CONTROL)
    message = EmailMessage(policy=email.policy.default)
    try:
        message["From"] = address(sender)
        if to:
            message["To"] = ", ".join(to)
        if cc:
            message["Cc"] = ", ".join(cc)
        if bcc:
            message["Bcc"] = ", ".join(bcc)
        message["Subject"] = subject_text
    except ValueError as exc:  # the email package refused a header value
        if isinstance(exc, DraftError):
            raise
        raise DraftError(UNUSABLE_TEXT) from exc
    now = datetime.now().astimezone().replace(microsecond=0)
    message["Date"] = format_datetime(now)
    message["Message-ID"] = make_msgid(domain=_domain(sender))
    content = text
    if reply is not None:
        parent = reply.headers.message_id
        if parent:
            message["In-Reply-To"] = parent
            message["References"] = " ".join(_references(reply.headers, parent))
        content = f"{text}\n\n{quote_reply(reply)}" if text else quote_reply(reply)
    elif forward is not None:
        content = f"{text}\n\n{quote_forward(forward)}" if text else quote_forward(forward)
    message.set_content(content, charset="utf-8")
    return Draft(message.as_bytes(policy=_OUTPUT_POLICY), subject_text, now.isoformat())
