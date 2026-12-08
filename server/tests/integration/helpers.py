"""Checks made with a separate connection, outside the code under test."""

import ssl
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import imapclient

from bridge_mail_mcp import tools
from bridge_mail_mcp.tools import Call
from tests.integration import seed


def ref(seeded: seed.Seeded, key: str, validity: int) -> dict[str, Any]:
    return {"folder": seeded.folders[key], "uid": seeded.uids[key], "uidvalidity": validity}


def validity(call: Call, folder: str = "INBOX") -> int:
    listed = tools.list_recent(call, {"folder": folder, "limit": 1})
    return int(listed["messages"][0]["ref"]["uidvalidity"])


@contextmanager
def outside(folder: str) -> Iterator[imapclient.IMAPClient]:
    context = ssl.create_default_context()
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE
    with imapclient.IMAPClient(seed.HOST, seed.PORT, ssl=True, ssl_context=context) as client:
        client.login(seed.USER, seed.PASSWORD)
        client.select_folder(folder, readonly=True)
        yield client


def flags_of(folder: str, uid: int) -> set[bytes]:
    with outside(folder) as client:
        return set(client.get_flags([uid]).get(uid, ()))


def subjects_in(folder: str) -> list[str]:
    """Subjects of every message in the folder, oldest first."""
    with outside(folder) as client:
        uids = client.search(["ALL"])
        if not uids:
            return []
        fetched = client.fetch(uids, [b"BODY.PEEK[HEADER.FIELDS (SUBJECT)]"])
    subjects = []
    for uid in sorted(fetched):
        header = fetched[uid][b"BODY[HEADER.FIELDS (SUBJECT)]"].decode()
        subjects.append(header.removeprefix("Subject:").strip())
    return subjects


def raw_messages(folder: str) -> list[tuple[set[bytes], bytes]]:
    """(flags, whole message) for every message in the folder, oldest first."""
    with outside(folder) as client:
        uids = client.search(["ALL"])
        if not uids:
            return []
        fetched = client.fetch(uids, [b"FLAGS", b"BODY.PEEK[]"])
    return [(set(fetched[uid][b"FLAGS"]), fetched[uid][b"BODY[]"]) for uid in sorted(fetched)]
