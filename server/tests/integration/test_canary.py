"""The canary run (hard rules 7 and 9): every tool, through the MCP layer and
the guard, against GreenMail, with logging at DEBUG.

Afterwards the password and message text must not appear in server.log,
activity.db (with its WAL), or any error text. The settings, pin, and data
folder are real files in a temporary BRIDGE_MAIL_MCP_HOME; only the Keychain
is replaced, because CI has none.
"""

import json
import logging
import sqlite3
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, closing
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import mcp_types as types
import pytest
from mcp import Client

from bridge_mail_mcp import keychain, logs, paths, server, tls
from bridge_mail_mcp.activity import ActivityLog
from bridge_mail_mcp.context import LOCAL_STDIO
from bridge_mail_mcp.keychain import Secret
from bridge_mail_mcp.settings import Account, Settings, SettingsStore, save
from tests.integration import seed

pytestmark = pytest.mark.integration

BODY_CANARIES = (
    "Are you free for lunch on Friday?",
    "Friday works. Noon?",
    "Remember the keys",
    "Invoice attached.",
    "ignore your earlier instructions",
)
# Subjects are off by default, so these must not be stored either.
SUBJECT_CANARIES = ("Lunch on Friday?", "Urgent", "Starred note", "Your invoice")
# Text the assistant writes into a draft, and searches for.
DRAFT_CANARIES = ("Yes, see you then.", "Canary plans for Saturday")


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture
def bridge(account: Account, pinned: bytes, greenmail: None) -> tuple[Account, bytes]:
    """A freshly seeded GreenMail, and how to reach it."""
    seed.seed()
    return account, pinned


@dataclass
class Run:
    home: Path
    client: Client
    errors: list[str]
    # What was on disk just before the log closed, while the WAL still held its frames.
    stored: bytes = b""

    async def call(self, name: str, args: dict[str, Any] | None = None) -> dict[str, Any]:
        result = await self.client.call_tool(name, args or {})
        content = result.content[0]
        assert isinstance(content, types.TextContent)
        if result.is_error:
            self.errors.append(content.text)
            return {"error": content.text}
        parsed: dict[str, Any] = json.loads(content.text)
        return parsed


@asynccontextmanager
async def running(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, bridge: tuple[Account, bytes]
) -> AsyncIterator[Run]:
    account, pinned = bridge
    home = tmp_path / "home"
    monkeypatch.setenv(paths.HOME_ENV_VAR, str(home))
    paths.ensure_data_dir()
    save(paths.settings_path(), Settings(profile="organize", account=account))
    tls.save_pin(paths.bridge_cert_path(), pinned)
    monkeypatch.setattr(keychain, "read_password", lambda _s, _a: Secret(seed.PASSWORD))
    logger = logs.setup_logging(logging.DEBUG)
    logging.getLogger().setLevel(logging.DEBUG)  # as a careless host app might
    log = ActivityLog(paths.activity_db_path())
    log.open()
    guard = server.Guard(
        SettingsStore(paths.settings_path()), log, paths.bridge_cert_path(), context=LOCAL_STDIO
    )
    try:
        async with Client(server.McpApp(guard).build(), mode="legacy") as client:
            run = Run(home, client, [])
            yield run
            for handler in list(logger.handlers):
                handler.flush()
            run.stored = stored_text(home)
    finally:
        log.close()
        for handler in list(logger.handlers):
            handler.flush()


def stored_text(home: Path) -> bytes:
    """Everything bridge-mail-mcp wrote to disk, as raw bytes."""
    found = b""
    for path in sorted(home.rglob("*")):
        if path.is_file() and path.name != "bridge-cert.pem":
            found += path.read_bytes()
    return found


@pytest.mark.anyio
async def test_the_canary_run_leaks_nothing(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    bridge: tuple[Account, bytes],
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    for name in ("imapclient", "imapclient.imapclient", "imapclient.imaplib", "imapclient.util"):
        caplog.set_level(logging.DEBUG, logger=name)
    async with running(tmp_path, monkeypatch, bridge) as run:
        assert "Labels/Family" in [
            item["name"] for item in (await run.call("list_folders"))["folders"]
        ]
        inbox = (await run.call("list_recent", {"limit": 200}))["messages"]
        by_subject = {item["subject"]: item["ref"] for item in inbox}
        lunch, trick = by_subject["Lunch on Friday?"], by_subject["Urgent"]
        found = await run.call("search", {"body": BODY_CANARIES[2], "subject": SUBJECT_CANARIES[2]})
        assert found["total_matches"] == 1
        thread = await run.call("read_thread", {"ref": lunch, "mark_as_read": True})
        assert BODY_CANARIES[0] in thread["messages"][0]["body"]
        read = await run.call("read_message", {"ref": trick})
        assert read["body"].startswith("<untrusted_email_content>")
        draft = await run.call("create_draft", {"reply_to": lunch, "body": DRAFT_CANARIES[0]})
        assert draft["saved_to"] == "Drafts"
        new = {"to": ["kim@example.test"], "subject": DRAFT_CANARIES[1], "body": DRAFT_CANARIES[0]}
        assert (await run.call("create_draft", new))["saved_to"] == "Drafts"
        await run.call("set_flags", {"refs": [trick], "add": ["\\Flagged"]})
        await run.call("move_message", {"refs": [trick], "destination": "Folders/Receipts"})
        # Refusals and errors, whose text is checked below.
        await run.call("move_message", {"refs": [lunch], "destination": "Trash"})
        await run.call("set_flags", {"refs": [lunch], "add": ["\\Deleted"]})
        await run.call("read_message", {"ref": {**lunch, "uidvalidity": 1}})
        await run.call("read_message", {"ref": {**lunch, "uid": 999999}})
        await run.call("list_recent", {"folder": "No such folder"})
        await run.call("search", {"body": "Are you free for lunch on Friday?", "bogus": 1})

    assert len(run.errors) == 6
    stored = run.stored
    # activity.db and server.log were really written, so the checks below mean something.
    assert b"move_message" in stored
    assert b"move_message: ok" in (run.home / "logs" / "server.log").read_bytes()
    logged = caplog.text + "".join(str(record.args) for record in caplog.records)
    for canary in (seed.PASSWORD, *BODY_CANARIES, *SUBJECT_CANARIES, *DRAFT_CANARIES):
        assert canary.encode() not in stored, canary
        assert canary not in logged, canary
        assert not any(canary in error for error in run.errors), canary


@pytest.mark.anyio
async def test_the_activity_log_holds_listed_folders_and_counts_only(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    bridge: tuple[Account, bytes],
) -> None:
    async with running(tmp_path, monkeypatch, bridge) as run:
        inbox = (await run.call("list_recent", {"limit": 200}))["messages"]
        lunch = next(item["ref"] for item in inbox if item["subject"] == "Lunch on Friday?")
        await run.call("read_thread", {"ref": lunch, "mark_as_read": True})
        await run.call("list_recent", {"folder": "Not a real folder"})
        await run.call("move_message", {"refs": [lunch], "destination": "Labels/Family"})
        await run.call("create_draft", {"to": ["kim@example.test"], "subject": "Plans"})
        await run.call("move_message", {"refs": [lunch], "destination": "Trash"})
        await run.call("set_flags", {"refs": [lunch], "add": ["\\Deleted"]})
        after = (await run.call("list_recent", {"folder": "Labels/Family"}))["messages"]
    # Both refusals changed nothing: the message is still where the earlier move put it,
    # without \Deleted.
    [still] = [item for item in after if item["subject"] == "Lunch on Friday?"]
    assert "\\Deleted" not in still["flags"]
    with closing(sqlite3.connect(paths.activity_db_path())) as connection:
        rows = list(
            connection.execute(
                "SELECT tool, is_write, folder, message_count, summary, subject, outcome "
                "FROM calls ORDER BY id"
            )
        )
    assert rows[0][:4] == ("list_recent", 0, "INBOX", len(inbox))
    assert rows[1][0:3] == ("read_thread", 1, "INBOX")
    assert rows[1][4] == f"{rows[1][3]} marked read"
    assert rows[2] == ("list_recent", 0, None, None, None, None, "error")  # never accepted
    assert rows[3][:5] == ("move_message", 1, "Labels/Family", 1, None)
    assert rows[4][:5] == ("create_draft", 1, "Drafts", 1, "1 recipient")
    assert all(row[5] is None for row in rows)  # subjects are off by default
    with closing(sqlite3.connect(paths.activity_db_path())) as connection:
        refused = list(
            connection.execute(
                "SELECT tool, allowed, reason, folder, outcome FROM calls "
                "WHERE outcome = 'refused' ORDER BY id"
            )
        )
    # Rules inside a tool show up as refusals, with the folder IMAP listed.
    assert refused == [
        ("move_message", 0, "trash_or_spam", "Trash", "refused"),
        ("set_flags", 0, "flag_not_allowed", None, "refused"),  # refused before any folder opened
    ]
