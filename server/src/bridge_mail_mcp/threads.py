"""Which messages belong to a conversation. Pure functions, no I/O.

A conversation is found from the Message-ID, In-Reply-To, and References
headers. Those headers are written by senders, so an email can claim to be
part of any conversation (SPEC section 6, forged thread headers). That only
widens what `read_thread` shows, and every message returned is listed.
"""

import datetime as dt
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Final

from bridge_mail_mcp.mime import Headers

# How many IDs to search for. The newest references are the closest
# relatives, so those are kept when there are more.
MAX_SEARCH_IDS: Final = 20

SENT_NAMES: Final = ("sent", "sent items", "sent messages", "sent mail")
ALL_MAIL_NAMES: Final = ("all mail", "archive/all mail")


@dataclass(frozen=True)
class Member:
    """A message found while gathering a thread."""

    folder: str
    uid: int
    uidvalidity: int
    headers: Headers
    size: int = 0


def search_ids(start: Headers) -> list[str]:
    """IDs to search for: the message's own, what it replies to, and its newest references."""
    ids: list[str] = []
    for value in (start.message_id, start.in_reply_to, *reversed(start.references)):
        if value and value not in ids:
            ids.append(value)
        if len(ids) >= MAX_SEARCH_IDS:
            break
    return ids


def belongs(headers: Headers, ids: Iterable[str]) -> bool:
    """True if the message is one of `ids` or refers to one of them.

    IMAP header search matches substrings, so every search hit is checked
    again here against whole IDs.
    """
    wanted = set(ids)
    own = {headers.message_id} if headers.message_id else set()
    replied = {headers.in_reply_to} if headers.in_reply_to else set()
    return bool(wanted & (own | replied | set(headers.references)))


def merge(found: Sequence[Member], start_folder: str) -> list[Member]:
    """One copy of each message, preferring the copy in the starting folder.

    Copies are the same message only if the Message-ID, size, and Date all
    match. A sender chooses the Message-ID, so an email that copies another
    message's ID is kept as a separate message instead of replacing it.
    Messages without a Message-ID can't be matched across folders, so each
    folder's copy is kept.
    """
    chosen: dict[object, Member] = {}
    for member in found:
        headers = member.headers
        key: object = (
            (headers.message_id, member.size, headers.date)
            if headers.message_id
            else (member.folder, member.uid)
        )
        current = chosen.get(key)
        if current is None or (member.folder == start_folder != current.folder):
            chosen[key] = member
    return list(chosen.values())


def _when(member: Member) -> dt.datetime | None:
    if not member.headers.date:
        return None
    try:
        moment = dt.datetime.fromisoformat(member.headers.date)
    except ValueError:
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=dt.UTC)


def oldest_first(members: Sequence[Member]) -> list[Member]:
    """Sort by the Date header; messages without a usable one go last, in folder order."""
    timed = [(when, member) for member in members if (when := _when(member)) is not None]
    untimed = [member for member in members if _when(member) is None]
    return [member for _, member in sorted(timed, key=lambda pair: pair[0])] + untimed


def newest(members: Sequence[Member], limit: int) -> tuple[list[Member], bool]:
    """The newest `limit` members, still oldest first, and whether any were left out."""
    ordered = oldest_first(members)
    if len(ordered) <= limit:
        return ordered, False
    return ordered[-limit:], True
