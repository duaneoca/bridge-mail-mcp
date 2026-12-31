"""Private folders against a real IMAP server (decision 0029, hard rules 4 and 9).

A canary message sits in a private folder, in folders inside it, in All Mail,
in Starred, and under a label, as Proton shows one message in many places.
Every tool, with every argument that names a folder or a message, runs
through the MCP layer and the guard in each restricted mode, over stdio and
over HTTP. Afterwards the canary must not appear in any result or error, in
the activity log, or in server.log, and the private messages must be where
they were, with the flags they had.
"""

import io
import json
import logging
import ssl
import sys
from dataclasses import replace
from email.message import EmailMessage
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Final

import imapclient
import pytest

from bridge_mail_mcp import cli, keychain, paths, server, setup_flow
from bridge_mail_mcp.keychain import Secret
from bridge_mail_mcp.settings import DEFAULT_SETTINGS, Account, Read, save
from tests.integration import seed
from tests.integration.test_canary import TRANSPORTS, Run, running

pytestmark = pytest.mark.integration

CANARY_BODY: Final = "Private canary body 7f3a9"
CANARY_SUBJECT: Final = "Private canary subject b81e"
CANARY_SENDER: Final = "canary-sender@example.test"
# Proton shows one message in its folder, in All Mail, and under its labels and stars.
PRIVATE_COPIES: Final = (
    "Folders/Personal",
    "Folders/Personal/Old",
    "All Mail",
    "Starred",
    "Labels/Family",
)
HIDE_PERSONAL: Final = Read(mode="all_except", hidden_folders=("Folders/Personal",))
ONLY_WORK: Final = Read(mode="only", readable_folders=("INBOX", "Sent", "Folders/Receipts"))
MODES: Final = {"all_except": HIDE_PERSONAL, "only": ONLY_WORK}
# Names the assistant might try for a private folder, and a folder that doesn't exist.
TRIED: Final = (
    *PRIVATE_COPIES,
    "folders/personal",
    "FOLDERS/PERSONAL",
    "Folders/Personal/",
    "Folders.Personal",
    "Labels",
)
MISSING: Final = "No such folder"


def _canary() -> EmailMessage:
    message = EmailMessage()
    message["From"] = f"Canary <{CANARY_SENDER}>"
    message["To"] = seed.USER
    message["Subject"] = CANARY_SUBJECT
    message["Date"] = "Tue, 10 Nov 2026 09:00:00 +0000"
    message["Message-ID"] = "<private-canary@example.test>"
    # Part of the lunch thread, so a thread search in any of these folders would find it.
    message["In-Reply-To"] = "<lunch@example.test>"
    message["References"] = "<lunch@example.test>"
    message.set_content(CANARY_BODY)
    return message


def _connect() -> imapclient.IMAPClient:
    context = ssl.create_default_context()
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE
    client = imapclient.IMAPClient(seed.HOST, seed.PORT, ssl=True, ssl_context=context, timeout=10)
    client.login(seed.USER, seed.PASSWORD)
    return client


@pytest.fixture
def private_refs(greenmail: None) -> dict[str, dict[str, Any]]:
    """Seed the mailbox, then add the canary to every private place. Returns its refs."""
    seed.seed()
    refs: dict[str, dict[str, Any]] = {}
    with _connect() as client:
        for folder in PRIVATE_COPIES:
            if not client.folder_exists(folder):
                client.create_folder(folder)
            client.append(folder, _canary().as_bytes(), ())
            status = client.select_folder(folder)
            uid = max(client.search(["ALL"]))
            refs[folder] = {
                "folder": folder,
                "uid": uid,
                "uidvalidity": status[b"UIDVALIDITY"],
            }
        client.logout()
    return refs


def _state() -> dict[str, list[tuple[int, tuple[bytes, ...]]]]:
    """Every message in every private place, with its flags."""
    with _connect() as client:
        found = {}
        for folder in PRIVATE_COPIES:
            client.select_folder(folder, readonly=True)
            flags = client.get_flags(client.search(["ALL"]))
            found[folder] = sorted((uid, tuple(sorted(f))) for uid, f in flags.items())
        client.logout()
    return found


async def _everything(run: Run, refs: dict[str, dict[str, Any]], read: Read) -> list[Any]:
    """Call every tool with every argument that can reach a private message."""
    results: list[Any] = []

    async def call(name: str, args: dict[str, Any] | None = None) -> dict[str, Any]:
        result = await run.call(name, args)
        results.append(result)
        return result

    listed = [item["name"] for item in (await call("list_folders"))["folders"]]
    for folder in PRIVATE_COPIES:
        assert folder not in listed
    if read.mode == "only":
        assert sorted(listed) == sorted(read.readable_folders)
    permissions = await call("get_permissions")
    assert permissions["private_folders"] is True

    # A private folder gets the same answer as one that doesn't exist.
    missing = (await call("list_recent", {"folder": MISSING}))["error"]
    for name in TRIED:
        assert (await call("list_recent", {"folder": name})) == {"error": missing}, name
        assert (await call("search", {"folder": name, "body": CANARY_BODY})) == {
            "error": missing
        }, name
    everywhere = await call("search", {"body": CANARY_BODY, "subject": CANARY_SUBJECT})
    assert everywhere["total_matches"] == 0

    inbox = (await call("list_recent", {"limit": 200}))["messages"]
    lunch = next(item["ref"] for item in inbox if item["subject"] == "Lunch on Friday?")
    thread = await call("read_thread", {"ref": lunch, "limit": 200, "mark_as_read": True})
    assert "Some folders are private" in thread["note"]
    assert all(item["ref"]["folder"] not in PRIVATE_COPIES for item in thread["messages"])

    for ref in refs.values():
        assert (await call("read_message", {"ref": ref})) == {"error": missing}
        assert (await call("read_message", {"ref": ref, "mark_as_read": True})) == {
            "error": missing
        }
        assert (await call("read_thread", {"ref": ref})) == {"error": missing}
        assert (await call("create_draft", {"reply_to": ref, "body": "hi"})) == {"error": missing}
        assert (await call("create_draft", {"forward": ref, "to": ["kim@example.test"]})) == {
            "error": missing
        }
        assert (await call("set_flags", {"refs": [ref], "add": ["\\Seen"]})) == {"error": missing}
        moved = await call("move_message", {"refs": [ref], "destination": "INBOX"})
        assert moved == {"error": missing}
    for name in TRIED:
        moved = await call("move_message", {"refs": [lunch], "destination": name})
        assert moved == {"error": missing}, name

    # What doesn't read private mail still works: a new draft, even if Drafts is private.
    draft = await call("create_draft", {"to": ["kim@example.test"], "body": "New plans"})
    assert draft["saved_to"] == "Drafts"
    return results


@pytest.mark.anyio
@pytest.mark.parametrize("transport", TRANSPORTS)
@pytest.mark.parametrize("mode", sorted(MODES))
async def test_private_mail_never_reaches_the_assistant(  # noqa: PLR0917 - pytest fixtures
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    account: Account,
    pinned: bytes,
    private_refs: dict[str, dict[str, Any]],
    caplog: pytest.LogCaptureFixture,
    transport: str,
    mode: str,
) -> None:
    caplog.set_level(logging.DEBUG)
    # About 80 calls: more than a remote caller may make in a minute. The rate
    # limit has its own tests; here every call must reach the folder check.
    monkeypatch.setattr(server.CallRate, "take", lambda _self, _who: True)
    read = MODES[mode]
    before = _state()
    async with running(tmp_path, monkeypatch, (account, pinned), transport, read=read) as run:
        results = await _everything(run, private_refs, read)
    assert _state() == before

    returned = json.dumps(results)
    server_side = [record for record in caplog.records if not record.name.startswith("mcp.client")]
    logged = "".join(record.getMessage() + str(record.args) for record in server_side)
    written = b""
    for path in sorted(run.home.rglob("*")):
        if path.is_file() and path.name not in {"bridge-cert.pem", "settings.json"}:
            written += path.read_bytes()
    assert b"list_folders" in written  # the activity log was really written
    for canary in (CANARY_BODY, CANARY_SUBJECT, CANARY_SENDER):
        assert canary not in returned, canary
        assert canary not in logged, canary
        assert canary.encode() not in written, canary
    # Nor are the private folders named, in results or on disk.
    for folder in ("Folders/Personal", "Starred", "Labels/Family"):
        assert f'"{folder}"' not in returned, folder
        assert folder.encode() not in written, folder


@pytest.mark.anyio
async def test_every_folder_is_readable_without_a_read_section(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    account: Account,
    pinned: bytes,
    private_refs: dict[str, dict[str, Any]],
) -> None:
    # The same mailbox, so the private tests above prove the gate, not the seed.
    async with running(tmp_path, monkeypatch, (account, pinned)) as run:
        listed = [item["name"] for item in (await run.call("list_folders"))["folders"]]
        assert set(PRIVATE_COPIES) <= set(listed)
        read = await run.call("read_message", {"ref": private_refs["Folders/Personal"]})
        assert CANARY_BODY in read["body"]
        permissions = await run.call("get_permissions")
        assert permissions["private_folders"] is False


def test_the_folder_picker_lists_every_folder_for_the_user(
    monkeypatch: pytest.MonkeyPatch,
    data_home: Path,
    account: Account,
    pinned: bytes,
    private_refs: dict[str, dict[str, Any]],
) -> None:
    """`app folders` shows the user every folder, private ones too, and never logs a call."""
    del private_refs
    paths.ensure_data_dir()
    save(paths.settings_path(), replace(DEFAULT_SETTINGS, account=account, read=HIDE_PERSONAL))
    setup_flow.save_trusted_pin(paths.bridge_cert_path(), pinned)
    monkeypatch.setattr(keychain, "read_password", lambda _s, _a: Secret(seed.PASSWORD))
    monkeypatch.setattr(sys, "stdin", SimpleNamespace(buffer=io.BytesIO()))
    out = io.StringIO()
    assert cli.main(["app", "folders"], out=out) == cli.EXIT_OK
    answer = json.loads(out.getvalue())
    by_name = {folder["name"]: folder for folder in answer["folders"]}
    assert set(PRIVATE_COPIES) <= set(by_name)
    assert by_name["Folders/Personal"]["in_all_except"] is True
    assert by_name["Folders/Personal"]["in_only"] is True
    assert by_name["All Mail"] == {
        "name": "All Mail",
        "selectable": True,
        "in_all_except": False,
        "in_only": False,
    }
    assert by_name["Starred"]["in_all_except"] is False
    assert by_name["Labels/Family"]["in_all_except"] is False
    assert by_name["Labels/Family"]["in_only"] is True
    assert not (data_home / "activity.db").exists()
    assert CANARY_SUBJECT not in out.getvalue()
