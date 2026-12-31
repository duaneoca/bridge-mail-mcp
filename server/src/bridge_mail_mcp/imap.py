"""The only code in bridge-mail-mcp that talks IMAP.

Hard rules 1, 3, and 8:

- There is no delete and no expunge here, and nothing sets the deleted flag.
  A test scans this file for those words. CLOSE, which expunges in a folder
  opened for writing, is never sent; LOGOUT doesn't expunge.
- Every connection comes from `tls.open_verified`, so Bridge's certificate is
  checked against the pin before LOGIN sends the password.
- Reading opens folders with EXAMINE (read-only) and fetches bodies with
  BODY.PEEK, so reading never changes the mailbox.
- Every folder opened, counted, listed, or written to passes one check,
  `policy.can_read`, against that folder's own entry in Bridge's LIST, so the
  folders the user keeps private are never opened (decision 0029). A private
  folder and one that doesn't exist get the same answer. Saving a draft needs
  no read access, so `drafts_folder` alone sees every folder.
- Only three methods change anything, each with one IMAP command:
  `store_flags` (UID STORE of seen or flagged only), `move` (UID MOVE, never
  copy and delete), and `append_draft` (APPEND to the drafts folder). Which
  folders and flags are allowed is decided by `policy.py` before they run;
  these methods check the flags again.

Everything an IMAP server sends is untrusted. This module returns raw header
and message bytes; `mime.py` decodes them.
"""

import contextlib
import datetime as dt
import imaplib
import logging
import os
import socket
import ssl
import threading
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from types import TracebackType
from typing import Any, Final, Self

import imapclient
from imapclient import exceptions as imap_errors
from imapclient.imapclient import literal as bytes_literal
from imapclient.util import to_unicode

from bridge_mail_mcp import fixes, policy, tls
from bridge_mail_mcp.keychain import Secret
from bridge_mail_mcp.settings import Account, Read

READ_TIMEOUT: Final = 60.0
# The longest one tool call may use its connection to Bridge. READ_TIMEOUT
# restarts whenever Bridge sends anything, so a Bridge that keeps the
# connection alive without ever answering would otherwise hold a call open
# for good. It starts once TLS is set up, after the Keychain read and the
# handshake, which have limits of their own.
CALL_TIMEOUT: Final = 120.0
MAX_MESSAGE_BYTES: Final = 32 * 1024 * 1024
MAX_SEARCH_TEXT: Final = 500
MAX_HEADER_FETCH: Final = 200
MAX_HEADER_TERMS: Final = 100
# The longest reply line read, such as the UID list for a large folder.
# imaplib's own limit (1 MB) is too small for a folder of 150,000 messages.
MAX_LINE: Final = 32 * 1024 * 1024

# For STARTTLS, tls.py has already read Bridge's greeting in plain text. The
# IMAP library expects to read one, so it gets this instead of the original.
_REPLAYED_GREETING: Final = b"* OK [bridge-mail-mcp] greeting read before STARTTLS\r\n"
_SPECIAL_USE: Final = frozenset({"\\all", "\\archive", "\\drafts", "\\junk", "\\sent", "\\trash"})


class _WarningsOnly(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        return record.levelno >= logging.WARNING


# imapclient logs every IMAP line, message bodies included, at DEBUG. Mail
# content must never reach a log, whatever level the host app sets, so each
# of its loggers gets a filter that a level change doesn't undo. _PinnedClient
# also turns off imaplib's own debug output.
logging.getLogger("imapclient").setLevel(logging.WARNING)
for _name in ("imapclient", "imapclient.imapclient", "imapclient.imaplib", "imapclient.util"):
    logging.getLogger(_name).addFilter(_WarningsOnly())


class ImapError(Exception):
    """An IMAP operation failed. The message is plain language and safe to show."""


class ConnectionLostError(ImapError):
    """Bridge closed the connection or stopped answering."""


class LoginRejectedError(ImapError):
    """Bridge refused the username or password."""


class FolderNotFoundError(ImapError):
    """No folder has that name."""


class StaleReferenceError(ImapError):
    """The folder's UIDVALIDITY changed, so the message number can't be trusted."""


class MessageNotFoundError(ImapError):
    """No message has that UID in the folder."""


LOGIN_REJECTED: Final = (
    "Bridge rejected the username or password. Copy both again from Bridge's mailbox "
    "details. " + fixes.SETUP
)
LOST_CONNECTION: Final = "Lost the connection to Bridge. Make sure Bridge is open, then try again"
CALL_TOO_LONG: Final = (
    "Bridge didn't finish answering within 2 minutes, so the call was stopped. If it "
    "keeps happening, quit and reopen Bridge, then try again"
)
BRIDGE_REFUSED: Final = (
    "Bridge refused the request. Try again; if it keeps happening, quit and reopen Bridge"
)
UNREADABLE_REPLY: Final = (
    "Bridge sent a reply that couldn't be read. Try again; if it keeps happening, "
    "quit and reopen Bridge"
)
UNUSABLE_LOGIN_TEXT: Final = (
    "The stored password has characters Bridge passwords never contain. Copy it again "
    "from Bridge's mailbox details. " + fixes.SETUP
)
FOLDER_NOT_FOUND: Final = "Folder not found. Use list_folders to see the folder names"
_DRAFT_FLAGS: Final = (b"\\Draft", b"\\Seen")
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
            replayed, self._replay = self._replay, b""
            return replayed
        line: bytes = self.file.readline(MAX_LINE + 1)  # type: ignore[assignment]  # a binary file
        if len(line) > MAX_LINE:
            raise self.error("Bridge sent a reply too long to read")
        return line


def _no_debug_output(*_args: object, **_kwargs: object) -> None:
    return None


class _PinnedClient(imapclient.IMAPClient):  # type: ignore[misc]  # untyped library
    """imapclient over `_PinnedIMAP4`. It never opens a connection of its own."""

    def __init__(self, imap4: imaplib.IMAP4, host: str, port: int) -> None:
        self._pinned_imap4 = imap4
        super().__init__(host, port, ssl=False, timeout=READ_TIMEOUT)
        # imapclient routes imaplib's wire trace to a DEBUG logger; turn it off.
        self._imap.debug = 0
        self._imap._mesg = _no_debug_output
        # Dates come back with their time zone, not as naive local time.
        self.normalise_times = False

    def _create_IMAP4(self) -> imaplib.IMAP4:  # noqa: N802 - imapclient's name
        return self._pinned_imap4


class _CallDeadline:
    """Shut the connection down once one tool call has used it for CALL_TIMEOUT.

    Shutdown acts on the socket itself, so a read that is waiting returns at
    once and the call ends with CALL_TOO_LONG instead of waiting for Bridge.
    """

    def __init__(self, sock: socket.socket, seconds: float) -> None:
        self.expired = threading.Event()
        # The lock keeps a shutdown from running after the copy is closed,
        # when its descriptor number may already belong to another socket.
        self._lock = threading.Lock()
        self._closed = False
        self._watch = socket.socket(fileno=os.dup(sock.fileno()))
        try:
            self._timer = threading.Timer(seconds, self._expire)
            self._timer.daemon = True
            self._timer.start()
        except BaseException:
            self._watch.close()
            raise

    def _expire(self) -> None:
        with self._lock:
            if self._closed:
                return
            self.expired.set()
            with contextlib.suppress(OSError):
                self._watch.shutdown(socket.SHUT_RDWR)

    def cancel(self) -> None:
        self._timer.cancel()
        with self._lock:
            self._closed = True
            with contextlib.suppress(OSError):
                self._watch.close()


@contextlib.contextmanager
def _plain_errors(expired: threading.Event | None = None) -> Iterator[None]:
    """Turn library and socket errors into ImapError with a plain message.

    `expired` is set when the call's time limit shut the connection down, which
    is what made the library fail.
    """
    try:
        yield
    except ImapError:
        raise
    except Exception as exc:
        if expired is not None and expired.is_set():
            raise ConnectionLostError(CALL_TOO_LONG) from exc
        raise _plain(exc) from exc


def _plain(exc: Exception) -> ImapError:
    """The plain ImapError for a library or socket error."""
    if isinstance(exc, TimeoutError):  # before OSError, which it is a kind of
        return ConnectionLostError(
            "Bridge stopped answering. Make sure Bridge is open, then try again"
        )
    if isinstance(exc, imaplib.IMAP4.abort | OSError | ssl.SSLError):
        return ConnectionLostError(LOST_CONNECTION)
    if isinstance(exc, imap_errors.IMAPClientError | imaplib.IMAP4.error):
        # The server's reply text is not repeated: it can echo search terms
        # or header values taken from an email.
        return ImapError(BRIDGE_REFUSED)
    # Anything else, such as a reply too deeply nested to parse.
    return ImapError(UNREADABLE_REPLY)


class Mailbox:
    """A logged-in, read-only session with Bridge. Use as a context manager."""

    def __init__(
        self,
        client: imapclient.IMAPClient,
        deadline: _CallDeadline | None = None,
        *,
        read: Read | None,
    ) -> None:
        self._client = client
        self._exists = 0
        self._deadline = deadline
        # Which folders may be opened. Required, so no caller forgets it.
        self._read = read
        # Bridge's LIST, read once per call and again after `follow`.
        self._listed: list[Folder] | None = None
        # The LIST entry of the folder now open.
        self._open_folder: Folder | None = None

    @classmethod
    def connect(
        cls, account: Account, pinned: bytes, password: Secret, *, read: Read | None
    ) -> Self:
        """Connect, check the pin, then log in. Raises TlsError or ImapError.

        `read` is the settings' read section: which folders may be opened.
        """
        sock = tls.open_verified(
            account.imap_host, account.imap_port, account.imap_security, pinned
        )
        replay = _REPLAYED_GREETING if account.imap_security == "starttls" else b""
        deadline: _CallDeadline | None = None
        try:
            with _plain_errors():  # a timer that can't start is a plain lost connection
                deadline = _CallDeadline(sock, CALL_TIMEOUT)
            with _plain_errors(deadline.expired):
                client = _PinnedClient(
                    _PinnedIMAP4(sock, account.imap_host, account.imap_port, replay),
                    account.imap_host,
                    account.imap_port,
                )
        except BaseException:
            if deadline is not None:
                deadline.cancel()
            sock.close()
            raise
        mailbox = cls(client, deadline, read=read)
        try:
            mailbox._login(account.bridge_user, password)
        except BaseException:
            mailbox.close()
            raise
        return mailbox

    def _login(self, user: str, password: Secret) -> None:
        # Errors are raised outside the try block so nothing that held the
        # password (the server's reply, an encoding error) is kept as context.
        outcome = "ok"
        try:
            self._client.login(_quoted(user), password.reveal())
        except imap_errors.LoginError as exc:
            # imapclient wraps every failure, a dropped connection included.
            lost = isinstance(exc.__context__, imaplib.IMAP4.abort | OSError)
            outcome = "lost" if lost else "rejected"
        except (imaplib.IMAP4.abort, OSError):
            outcome = "lost"
        except (ValueError, UnicodeError):
            outcome = "bad_text"
        except Exception:  # noqa: BLE001 - see above; never chained
            outcome = "unreadable"
        # Whatever the library made of the shut-down socket, a login the time
        # limit cut off is never reported as a rejected password.
        if outcome != "ok" and self._expired():
            raise ConnectionLostError(CALL_TOO_LONG)
        if outcome == "rejected":
            raise LoginRejectedError(LOGIN_REJECTED)
        if outcome == "lost":
            raise ConnectionLostError(LOST_CONNECTION)
        if outcome == "bad_text":
            raise ImapError(UNUSABLE_LOGIN_TEXT)
        if outcome == "unreadable":
            raise ImapError(UNREADABLE_REPLY)

    def close(self) -> None:
        # The time limit stays on until the connection is closed, so logging
        # out from a Bridge that stopped answering can't hang either.
        try:
            with contextlib.suppress(Exception):
                self._client.logout()
            with contextlib.suppress(Exception):
                self._client.shutdown()
        finally:
            if self._deadline is not None:
                self._deadline.cancel()

    def _expired(self) -> bool:
        return self._deadline is not None and self._deadline.expired.is_set()

    def _errors(self) -> contextlib.AbstractContextManager[None]:
        return _plain_errors(self._deadline.expired if self._deadline is not None else None)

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

    def follow(self, read: Read | None) -> None:
        """Use settings read again just before a change: later opens and writes follow them."""
        self._read = read
        self._listed = None

    def folders(self) -> list[Folder]:
        """The folders the assistant may read, as Bridge lists them."""
        return [folder for folder in self._all_folders() if self._can_read(folder)]

    def drafts_folder(self) -> Folder | None:
        """The folder drafts are saved in, readable or not: saving reads nothing."""
        folders = [folder for folder in self._all_folders() if folder.selectable]
        by_role = next((folder for folder in folders if folder.special_use == "\\Drafts"), None)
        by_name = next((folder for folder in folders if _is_drafts_name(folder.name)), None)
        return by_role or by_name

    def _can_read(self, folder: Folder) -> bool:
        return policy.can_read(self._read, folder.name, folder.flags)

    def _readable(self, name: str) -> Folder:
        """The LIST entry for `name`, if the assistant may read it.

        INBOX matches in any case, as IMAP says it should. A private folder
        raises the same error as one that doesn't exist, so its name isn't
        confirmed.
        """
        folders = self._all_folders()
        entry = next((folder for folder in folders if folder.name == name), None)
        if entry is None and name.upper() == "INBOX":
            entry = next((folder for folder in folders if folder.name.upper() == "INBOX"), None)
        if entry is None or not self._can_read(entry):
            raise FolderNotFoundError(FOLDER_NOT_FOUND)
        return entry

    def ensure_readable(self, folder: str) -> None:
        """Refuse, as for a missing folder, if the assistant may not read `folder`."""
        self._readable(folder)

    def _still_readable(self, folder: Folder | None) -> None:
        """Before a write: the folder must still be readable under the newest settings."""
        if folder is None or self._readable(folder.name) != folder:
            raise FolderNotFoundError(FOLDER_NOT_FOUND)

    def _all_folders(self) -> list[Folder]:
        if self._listed is None:
            self._listed = self._list()
        return self._listed

    def _list(self) -> list[Folder]:
        with self._errors():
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
        entry = self._readable(folder)
        with self._errors():
            status = self._client.folder_status(entry.name, [b"MESSAGES", b"UNSEEN"])
        return FolderCounts(
            messages=_int_or_none(status.get(b"MESSAGES")),
            unseen=_int_or_none(status.get(b"UNSEEN")),
        )

    def examine(self, folder: str) -> int:
        """Open a folder read-only. Returns its UIDVALIDITY."""
        return self._open(folder, readonly=True)

    def _open(self, folder: str, *, readonly: bool) -> int:
        entry = self._readable(folder)
        self._open_folder = None
        missing = False
        with self._errors():
            try:
                status = self._client.select_folder(entry.name, readonly=readonly)
            except imaplib.IMAP4.abort:
                raise  # a dropped connection, not a missing folder
            except imap_errors.IMAPClientError:
                missing = True
        if missing:
            raise FolderNotFoundError(FOLDER_NOT_FOUND)
        validity = _int_or_none(status.get(b"UIDVALIDITY"))
        if validity is None:
            raise ImapError("Bridge didn't say which version of the folder this is")
        self._exists = _int_or_none(status.get(b"EXISTS")) or 0
        self._open_folder = entry
        return validity

    def examine_at(self, folder: str, uidvalidity: int) -> None:
        """Open a folder read-only, refusing if its UIDVALIDITY changed."""
        if self.examine(folder) != uidvalidity:
            raise StaleReferenceError(STALE_REFERENCE)

    def select_at(self, folder: str, uidvalidity: int) -> None:
        """Open a folder for changes, refusing if its UIDVALIDITY changed."""
        if self._open(folder, readonly=False) != uidvalidity:
            raise StaleReferenceError(STALE_REFERENCE)

    def can_move(self) -> bool:
        """True if Bridge offers MOVE. Without it, nothing is moved (no copy and delete)."""
        with self._errors():
            return bool(self._client.has_capability("MOVE"))

    # Searching (after examine)

    def newest_uids(self, count: int) -> list[int]:
        """UIDs of the newest `count` messages, in ascending order.

        Searches by position rather than SEARCH ALL, so the reply stays short
        in a folder of any size.
        """
        if self._exists <= 0 or count <= 0:
            return []
        first = max(1, self._exists - count + 1)
        return self._search([f"{first}:{self._exists}"])

    def existing(self, uids: Sequence[int]) -> list[int]:
        """Which of `uids` are in the open folder, in ascending order."""
        if not uids:
            return []
        wanted = ",".join(str(uid) for uid in sorted(set(uids)))
        return self._search(["UID", wanted])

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
        with self._errors():
            found = self._client.search(criteria, charset=charset)
        return sorted(int(uid) for uid in found)

    # Fetching (after examine)

    def summaries(self, uids: Sequence[int]) -> dict[int, Summary]:
        """Flags, date, size, and header bytes. Never marks anything read."""
        if not uids:
            return {}
        if len(uids) > MAX_HEADER_FETCH:
            raise ValueError("too many messages for one fetch")
        with self._errors():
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

    def message(self, uid: int, limit: int = MAX_MESSAGE_BYTES) -> tuple[bytes, bool]:
        """The whole message, up to `limit` bytes. Returns (bytes, cut_short).

        Uses BODY.PEEK, so the message isn't marked read.
        """
        with self._errors():
            sizes = self._client.fetch([uid], [b"RFC822.SIZE"])
        if uid not in sizes:
            raise MessageNotFoundError(
                "Message not found. It may have been moved or deleted; search again"
            )
        size = _int_or_none(sizes[uid].get(b"RFC822.SIZE")) or 0
        limit = max(1, min(limit, MAX_MESSAGE_BYTES))
        cut_short = size > limit
        part = f"BODY.PEEK[]<0.{limit}>" if cut_short else "BODY.PEEK[]"
        with self._errors():
            data = self._client.fetch([uid], [part.encode("ascii")])
        item = data.get(uid, {})
        body = next((value for key, value in item.items() if key.startswith(b"BODY[]")), None)
        if not isinstance(body, bytes):
            raise MessageNotFoundError(
                "Message not found. It may have been moved or deleted; search again"
            )
        return body, cut_short

    # Changes (after select_at). Policy checks come first, in the tools.

    def store_flags(self, uids: Sequence[int], add: Sequence[str], remove: Sequence[str]) -> None:
        """Add and remove seen or flagged on messages in the open folder (UID STORE)."""
        to_add, to_remove = _allowed_flags(add), _allowed_flags(remove)
        if not uids:
            return
        self._still_readable(self._open_folder)
        with self._errors():
            if to_add:
                self._client.add_flags(list(uids), to_add, silent=True)
            if to_remove:
                self._client.remove_flags(list(uids), to_remove, silent=True)

    def move(self, uids: Sequence[int], destination: Folder) -> None:
        """Move messages from the open folder with UID MOVE.

        `destination` must be an entry from `folders()`, checked by
        `policy.check_move_destination`; its name is sent as LIST gave it.
        """
        if not uids:
            return
        self._still_readable(self._open_folder)
        self._still_readable(destination)
        with self._errors():
            self._client.move(list(uids), destination.name)

    def append_draft(self, drafts: Folder, data: bytes) -> None:
        """Save a message in the drafts folder, marked as a draft."""
        if drafts.special_use != "\\Drafts" and not _is_drafts_name(drafts.name):
            raise ValueError("drafts are only saved in the drafts folder")
        with self._errors():
            self._client.append(drafts.name, data, flags=_DRAFT_FLAGS)


def _is_drafts_name(name: str) -> bool:
    return policy.normalize_folder_name(name) == "drafts"


def _quoted(text: str) -> str:
    """An IMAP quoted string. imaplib quotes the password but sends the username bare."""
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _allowed_flags(flags: Sequence[str]) -> list[bytes]:
    """The flags as IMAP sends them, after checking each is seen or flagged again."""
    for flag in flags:
        if flag not in policy.ALLOWED_FLAGS:
            raise ValueError("only seen and flagged can be changed")
    return [flag.encode("ascii") for flag in flags]


def _imap_case(flag: str) -> str:
    return "\\" + flag[1:].capitalize()


def _int_or_none(value: object) -> int | None:
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    if isinstance(value, bytes) and value.isdigit():
        return int(value)
    return None


def _is_ascii(item: object) -> bool:
    if isinstance(item, str | bytes):
        return item.isascii()
    return True


def _search_text(value: str, what: str) -> bytes:
    """A search value, sent as an IMAP literal so no character can change the command."""
    if len(value) > MAX_SEARCH_TEXT:
        raise ImapError(f"The {what} is too long to search for (at most {MAX_SEARCH_TEXT})")
    if any(ord(character) < 0x20 or ord(character) == 0x7F for character in value):  # noqa: PLR2004 - control characters
        raise ImapError(f"The {what} can't contain control characters, such as line breaks")
    if not value:
        raise ImapError(f"The {what} is empty")
    sent: bytes = bytes_literal(value.encode("utf-8"))
    return sent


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
    """True if any part would be listed as an attachment by read_message.

    That is a part that isn't text (an attached email included), or one with
    an attachment disposition or a file name, as mime.py decides. `structure`
    is imapclient's parsed BODYSTRUCTURE. Depth is limited so a hostile
    structure can't recurse forever.
    """
    if depth > 20 or not isinstance(structure, tuple | list) or not structure:  # noqa: PLR2004 - nesting limit
        return False
    if isinstance(structure[0], list | tuple):  # multipart: children first
        return any(_has_attachments(part, depth + 1) for part in structure[0])
    main = structure[0]
    if isinstance(main, bytes) and main.lower() != b"text":
        return True
    return any(_names_a_file(item) for item in structure)


_FILE_WORDS: Final = (b"attachment", b"filename", b"name", b"filename*", b"name*")


def _names_a_file(item: object, depth: int = 0) -> bool:
    if depth > 4:  # noqa: PLR2004 - parameters nest only a little
        return False
    if isinstance(item, bytes):
        return item.lower() in _FILE_WORDS
    if isinstance(item, tuple | list):
        return any(_names_a_file(child, depth + 1) for child in item)
    return False
