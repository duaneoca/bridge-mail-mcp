"""Decision 0021 against GreenMail: a starting server fills in the certificate
status without any tool call, and without logging in.
"""

import sqlite3
import time
from collections.abc import Iterator
from contextlib import closing
from dataclasses import replace
from pathlib import Path

import pytest

from bridge_mail_mcp import tls
from bridge_mail_mcp.activity import ActivityLog, Heartbeat
from bridge_mail_mcp.settings import DEFAULT_SETTINGS, Account, SettingsStore, save
from tests.fakebridge import BridgeCertificate

pytestmark = pytest.mark.integration


@pytest.fixture
def log(tmp_path: Path) -> Iterator[ActivityLog]:
    opened = ActivityLog(tmp_path / "activity.db")
    opened.open()
    yield opened
    opened.close()


def pin_ok(path: Path) -> object:
    with closing(sqlite3.connect(path)) as connection:
        row = connection.execute("SELECT pin_ok FROM heartbeat").fetchone()
    return None if row is None else row[0]


@pytest.mark.parametrize("matches", [True, False])
def test_a_starting_server_checks_the_certificate(
    log: ActivityLog,
    tmp_path: Path,
    account: Account,
    pinned: bytes,
    other_cert: BridgeCertificate,
    *,
    matches: bool,
) -> None:
    settings_file = tmp_path / "settings.json"
    save(settings_file, replace(DEFAULT_SETTINGS, account=account))
    pin = tmp_path / "pin" / "bridge-cert.pem"
    tls.save_pin(pin, pinned if matches else other_cert.der)
    heartbeat = Heartbeat(
        log, SettingsStore(settings_file), transport="stdio", pin_path=pin, interval=0.1
    )
    heartbeat.start()
    try:
        deadline = time.monotonic() + 10
        while pin_ok(tmp_path / "activity.db") is None and time.monotonic() < deadline:
            time.sleep(0.1)
        assert pin_ok(tmp_path / "activity.db") == (1 if matches else 0)
    finally:
        heartbeat.stop()
