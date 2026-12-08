"""The only code in bridge-mail-mcp that talks IMAP.

Hard rules 1 and 8:

- There is no delete and no expunge here, and nothing sets the deleted flag.
  A test scans this file for those words.
- Every connection comes from `tls.open_verified`, so Bridge's certificate is
  checked against the pin before LOGIN sends the password.
- Folders are opened with EXAMINE (read-only) and bodies are fetched with
  BODY.PEEK, so reading never changes the mailbox.

Everything an IMAP server sends is untrusted. This module returns raw header
and message bytes; `mime.py` decodes them.
"""

import contextlib
import datetime as dt
import imaplib
import logging
import socket
import ssl
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from types import TracebackType
from typing import Any, Final, Self

import imapclient
from imapclient import exceptions as imap_errors
from imapclient.util import to_unicode

from bridge_mail_mcp import tls
from bridge_mail_mcp.keychain import Secret
from bridge_mail_mcp.settings import Account

READ_TIMEOUT: Final = 60.0
MAX_MESSAGE_BYTES: Final = 32 * 1024 * 1024
MAX_SEARCH_TEXT: Final = 500
MAX_HEADER_FETCH: Final = 200
MAX_HEADER_TERMS: Final = 100

# For STARTTLS, tls.py has already read Bridge's greeting in plain text. The
# IMAP library expects to read one, so it gets this instead of the original.
_REPLAYED_GREETING: Final = b"* OK [bridge-mail-mcp] greeting read before STARTTLS\r\n"
_SPECIAL_USE: Final = frozenset({"\\all", "\\archive", "\\drafts", "\\junk", "\\sent", "\\trash"})

# imapclient logs every IMAP line, message bodies included, at DEBUG. Mail
# content must never reach a log, whatever level the host app sets.
logging.getLogger("imapclient").setLevel(logging.WARNING)


class ImapError(Exception):
    """An IMAP operation failed. The message is plain language and safe to show."""


class LoginRejectedError(ImapError):
    """Bridge refused the username or password."""


class FolderNotFoundError(ImapError):
    """No folder has that name."""


class StaleReferenceError(ImapError):
    """The folder's UIDVALIDITY changed, so the message number can't be trusted."""


class MessageNotFoundError(ImapError):
    """No message has that UID in the folder."""


LOGIN_REJECTED: Final = (
    "Bridge rejected the username or password. Copy both from Bridge's mailbox details "
    "and run: bridge-mail-mcp setup"
)
STALE_REFERENCE: Final = (
    "This message reference is out of date. List or search the folder again to get a new one."
)


@dataclass(frozen=True)
class Folder:
    name: str
    delimiter: str | None
    flags: tuple[str, ...]  # lowercase, such as "\\noselect"
    special_use: str | None  # such as "\\Trash", as IMAP writes it

    @property
    def selectable(self) -> bool:
        return "\\noselect" not in self.flags and "\\nonexistent" not in self.flags


@dataclass(frozen=True)
class FolderCounts:
    messages: int | None
    unseen: int | None


@dataclass(frozen=True)
class Summary:
    """What a message list needs: no body."""

    uid: int
    flags: tuple[str, ...]
    received: dt.datetime | None
    size: int
    header: bytes
    has_attachments: bool


@dataclass(frozen=True)
class SearchQuery:
    """Search terms. Every field is optional; the ones given must all match."""

    from_address: str | None = None
    to_address: str | None = None
    subject: str | None = None
    body: str | None = None
    since: dt.date | None = None
    before: dt.date | None = None
    seen: bool | None = None
    flagged: bool | None = None


class _PinnedIMAP4(imaplib.IMAP4):
    """imaplib over a socket that `tls.open_verified` already checked."""

    def __init__(self, sock: ssl.SSLSocket, host: str, port: int, replay: bytes) -> None:
        self._pinned_socket = sock
        self._replay = replay
        super().__init__(host, port)

    def _create_socket(self, timeout: float | None) -> socket.socket:
        return self._pinned_socket

    def readline(self) -> bytes:
        if self._replay:
            line, self._replay = self._replay, b""
            return line
        return super().readline()


class _PinnedClient(imapclient.IMAPClient):  # type: ignore[misc]  # untyped library
    """imapclient over `_PinnedIMAP4`. It never opens a connection of its own."""

    def __init__(self, imap4: imaplib.IMAP4, host: str, port: int) -> None:
        self._pinned_imap4 = imap4
        super().__init__(host, port, ssl=False, timeout=READ_TIMEOUT)

    def _create_IMAP4(self) -> imaplib.IMAP4:  # noqa: N802 - imapclient's name
        return self._pinned_imap4


@contextlib.contextmanager
def _plain_errors() -> Iterator[None]:
    """Turn library and socket errors into ImapError with a plain message."""
    try:
        yield
    except ImapError:
        raise
    except TimeoutError as exc:
        raise ImapError(
            "Bridge stopped answering. Make sure Bridge is open, then try again"
        ) from exc
    except (imaplib.IMAP4.abort, OSError, ssl.SSLError) as exc:
        raise ImapError(
            "Lost the connection to Bridge. Make sure Bridge is open, then try again"
        ) from exc
    except (imap_errors.IMAPClientError, imaplib.IMAP4.error, ValueError) as exc:
        raise ImapError(f"Bridge reported a problem: {_short(exc)}") from exc


def _short(exc: BaseException) -> str:
    text = " ".join(str(exc).split())
    return text[:200] or type(exc).__name__


class Mailbox:
    """A logged-in, read-only session with Bridge. Use as a context manager."""

    def __init__(self, client: imapclient.IMAPClient) -> None:
        self._client = client

    @classmethod
    def connect(cls, account: Account, pinned: bytes, password: Secret) -> Self:
        """Connect, check the pin, then log in. Raises TlsError or ImapError."""
        sock = tls.open_verified(
            account.imap_host, account.imap_port, account.imap_security, pinned
        )
        replay = _REPLAYED_GREETING if account.imap_security == "starttls" else b""
        try:
            with _plain_errors():
                client = _PinnedClient(
                    _PinnedIMAP4(sock, account.imap_host, account.imap_port, replay),
                    account.imap_host,
                    account.imap_port,
                )
        except BaseException:
            sock.close()
            raise
        mailbox = cls(client)
        try:
            mailbox._login(account.bridge_user, password)
        except BaseException:
            mailbox.close()
            raise
        return mailbox

    def _login(self, user: str, password: Secret) -> None:
        rejected = False
        with _plain_errors():
            try:
                self._client.login(user, password.reveal())
            except imap_errors.LoginError:
                # Raised outside this block so the server's reply isn't kept
                # as context; it can echo what was sent.
                rejected = True
        if rejected:
            raise LoginRejectedError(LOGIN_REJECTED)

    def close(self) -> None:
        with contextlib.suppress(Exception):
            self._client.logout()
        with contextlib.suppress(Exception):
            self._client.shutdown()

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        _type: type[BaseException] | None,
        _value: BaseException | None,
        _traceback: TracebackType | None,
    ) -> None:
        self.close()

    # Folders

    def folders(self) -> list[Folder]:
        with _plain_errors():
            listed = self._client.list_folders()
        result = []
        for raw_flags, delimiter, name in listed:
            flags = tuple(to_unicode(flag).lower() for flag in raw_flags)
            special = next((flag for flag in flags if flag in _SPECIAL_USE), None)
            result.append(
                Folder(
                    name=name,
                    delimiter=to_unicode(delimiter) if delimiter else None,
                    flags=flags,
                    special_use=_imap_case(special) if special else None,
                )
            )
        return result

    def counts(self, folder: str) -> FolderCounts:
        with _plain_errors():
            status = self._client.folder_status(folder, [b"MESSAGES", b"UNSEEN"])
        return FolderCounts(
            messages=_int_or_none(status.get(b"MESSAGES")),
            unseen=_int_or_none(status.get(b"UNSEEN")),
        )

    def examine(self, folder: str) -> int:
        """Open a folder read-only. Returns its UIDVALIDITY."""
        missing = False
        with _plain_errors():
            try:
                status = self._client.select_folder(folder, readonly=True)
            except imap_errors.IMAPClientError:
                missing = True
        if missing:
            raise FolderNotFoundError(
                f"Folder not found: {folder!r}. Use list_folders to see the folder names"
            )
        validity = _int_or_none(status.get(b"UIDVALIDITY"))
        if validity is None:
            raise ImapError("Bridge didn't say which version of the folder this is")
        return validity

    def examine_at(self, folder: str, uidvalidity: int) -> None:
        """Open a folder read-only, refusing if its UIDVALIDITY changed."""
        if self.examine(folder) != uidvalidity:
            raise StaleReferenceError(STALE_REFERENCE)

    # Searching (after examine)

    def search(self, query: SearchQuery) -> list[int]:
        """UIDs that match, in ascending order."""
        criteria = _criteria(query)
        return self._search(criteria)

    def search_headers(self, terms: Sequence[tuple[str, str]]) -> list[int]:
        """UIDs where any (header, value) pair matches, as one SEARCH: OR a OR b c."""
        if not terms:
            return []
        if len(terms) > MAX_HEADER_TERMS:
            raise ValueError("too many header terms for one search")
        criteria: list[Any] = []
        for position, (name, value) in enumerate(terms):
            if position < len(terms) - 1:
                criteria.append("OR")
            criteria += ["HEADER", name, _search_text(value, "header value")]
        return self._search(criteria)

    def _search(self, criteria: list[Any]) -> list[int]:
        charset = None if all(_is_ascii(item) for item in criteria) else "UTF-8"
        with _plain_errors():
            found = self._client.search(criteria, charset=charset)
        return sorted(int(uid) for uid in found)

    # Fetching (after examine)

    def summaries(self, uids: Sequence[int]) -> dict[int, Summary]:
        """Flags, date, size, and header bytes. Never marks anything read."""
        if not uids:
            return {}
        if len(uids) > MAX_HEADER_FETCH:
            raise ValueError("too many messages for one fetch")
        with _plain_errors():
            data = self._client.fetch(
                list(uids),
                [b"FLAGS", b"INTERNALDATE", b"RFC822.SIZE", b"BODY.PEEK[HEADER]", b"BODYSTRUCTURE"],
            )
        result = {}
        for uid, item in data.items():
            header = item.get(b"BODY[HEADER]")
            if not isinstance(header, bytes):
                continue
            received = item.get(b"INTERNALDATE")
            result[int(uid)] = Summary(
                uid=int(uid),
                flags=tuple(to_unicode(flag) for flag in item.get(b"FLAGS", ())),
                received=received if isinstance(received, dt.datetime) else None,
                size=_int_or_none(item.get(b"RFC822.SIZE")) or 0,
                header=header,
                has_attachments=_has_attachments(item.get(b"BODYSTRUCTURE")),
            )
        return result

    def message(self, uid: int) -> tuple[bytes, bool]:
        """The whole message, up to MAX_MESSAGE_BYTES. Returns (bytes, cut_short).

        Uses BODY.PEEK, so the message isn't marked read.
        """
        with _plain_errors():
            sizes = self._client.fetch([uid], [b"RFC822.SIZE"])
        if uid not in sizes:
            raise MessageNotFoundError(
                "Message not found. It may have been moved or deleted; search again"
            )
        size = _int_or_none(sizes[uid].get(b"RFC822.SIZE")) or 0
        cut_short = size > MAX_MESSAGE_BYTES
        part = f"BODY.PEEK[]<0.{MAX_MESSAGE_BYTES}>" if cut_short else "BODY.PEEK[]"
        with _plain_errors():
            data = self._client.fetch([uid], [part.encode("ascii")])
        item = data.get(uid, {})
        body = next((value for key, value in item.items() if key.startswith(b"BODY[]")), None)
        if not isinstance(body, bytes):
            raise MessageNotFoundError(
                "Message not found. It may have been moved or deleted; search again"
            )
        return body, cut_short


def _imap_case(flag: str) -> str:
    return "\\" + flag[1:].capitalize()


def _int_or_none(value: object) -> int | None:
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    if isinstance(value, bytes) and value.isdigit():
        return int(value)
    return None


def _is_ascii(item: object) -> bool:
    return not isinstance(item, str) or item.isascii()


def _search_text(value: str, what: str) -> str:
    if len(value) > MAX_SEARCH_TEXT:
        raise ImapError(f"The {what} is too long to search for (at most {MAX_SEARCH_TEXT})")
    if any(ord(character) < 0x20 or ord(character) == 0x7F for character in value):  # noqa: PLR2004 - control characters
        raise ImapError(f"The {what} can't contain control characters, such as line breaks")
    if not value:
        raise ImapError(f"The {what} is empty")
    return value


def _criteria(query: SearchQuery) -> list[Any]:
    criteria: list[Any] = []
    if query.from_address is not None:
        criteria += ["FROM", _search_text(query.from_address, "sender")]
    if query.to_address is not None:
        text = _search_text(query.to_address, "recipient")
        criteria += ["OR", "TO", text, "OR", "CC", text, "BCC", text]
    if query.subject is not None:
        criteria += ["SUBJECT", _search_text(query.subject, "subject")]
    if query.body is not None:
        criteria += ["BODY", _search_text(query.body, "body text")]
    if query.since is not None:
        criteria += ["SINCE", query.since]
    if query.before is not None:
        criteria += ["BEFORE", query.before]
    if query.seen is not None:
        criteria.append("SEEN" if query.seen else "UNSEEN")
    if query.flagged is not None:
        criteria.append("FLAGGED" if query.flagged else "UNFLAGGED")
    return criteria or ["ALL"]


def _has_attachments(structure: object, depth: int = 0) -> bool:
    """True if any part has an attachment disposition or a file name.

    `structure` is imapclient's parsed BODYSTRUCTURE. Depth is limited so a
    hostile structure can't recurse forever.
    """
    if depth > 20 or not isinstance(structure, tuple | list):  # noqa: PLR2004 - nesting limit
        return False
    if structure and isinstance(structure[0], list | tuple):  # multipart: children first
        return any(_has_attachments(part, depth + 1) for part in structure[0])
    return any(_names_a_file(item) for item in structure)


def _names_a_file(item: object, depth: int = 0) -> bool:
    if depth > 4:  # noqa: PLR2004 - parameters nest only a little
        return False
    if isinstance(item, bytes):
        return item.lower() in (b"attachment", b"filename", b"name")
    if isinstance(item, tuple | list):
        return any(_names_a_file(child, depth + 1) for child in item)
    return False
