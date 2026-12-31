"""Hard rules 7 and 9 on a real IMAP conversation: with every logger at DEBUG,
neither the password nor message text reaches a log record or an error.

The full canary run through the guard, server.log, and activity.db is in
test_canary.py.
"""

import logging

import pytest

from bridge_mail_mcp import imap, tools
from bridge_mail_mcp.imap import Mailbox
from bridge_mail_mcp.keychain import Secret
from bridge_mail_mcp.settings import Account
from bridge_mail_mcp.tools import Call
from tests.integration import seed

pytestmark = pytest.mark.integration

BODY_CANARY = "Are you free for lunch on Friday?"

IMAP_LOGGERS = ("imapclient", "imapclient.imapclient", "imapclient.imaplib", "imapclient.util")


def test_reading_mail_logs_no_password_or_content(
    call: Call, seeded: seed.Seeded, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)  # root, as a careless host app might
    for name in IMAP_LOGGERS:  # and imapclient's own loggers, set directly
        caplog.set_level(logging.DEBUG, logger=name)
    listed = tools.list_recent(call, {"limit": 200})["messages"]
    lunch = next(item for item in listed if item["subject"] == "Lunch on Friday?")
    result = tools.read_thread(call, {"ref": lunch["ref"]})
    assert BODY_CANARY in result["messages"][0]["body"]
    logged = caplog.text + "".join(str(record.args) for record in caplog.records)
    assert seed.PASSWORD not in logged
    assert BODY_CANARY not in logged


def test_failed_login_logs_no_password(
    account: Account, pinned: bytes, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    for name in IMAP_LOGGERS:
        caplog.set_level(logging.DEBUG, logger=name)
    canary = "canary-wrong-pw-123"  # gitleaks:allow - synthetic test value
    with pytest.raises(imap.LoginRejectedError) as raised:
        Mailbox.connect(account, pinned, Secret(canary), read=None)
    assert canary not in caplog.text
    assert canary not in str(raised.value)
    assert raised.value.__context__ is None
