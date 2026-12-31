"""Fixtures for the GreenMail integration tests (marker `integration`).

GreenMail must be running: docker compose -f server/tests/docker-compose.yml up -d
"""

from collections.abc import Iterator
from dataclasses import replace

import pytest

from bridge_mail_mcp import tls
from bridge_mail_mcp.context import LOCAL_STDIO
from bridge_mail_mcp.imap import Mailbox
from bridge_mail_mcp.keychain import Secret
from bridge_mail_mcp.settings import DEFAULT_SETTINGS, Account, Settings
from bridge_mail_mcp.tools import Call
from tests.integration import seed


@pytest.fixture(scope="session")
def greenmail() -> None:
    if not seed.ready():
        pytest.fail(
            "GreenMail isn't running. Start it with: "
            "docker compose -f server/tests/docker-compose.yml up -d"
        )


@pytest.fixture(scope="module")
def seeded(greenmail: None) -> seed.Seeded:
    """A fresh mailbox for each test module."""
    return seed.seed()


@pytest.fixture(scope="session")
def account(greenmail: None) -> Account:
    return Account(seed.USER, seed.HOST, seed.PORT, "ssl")


@pytest.fixture(scope="session")
def pinned(account: Account) -> bytes:
    """GreenMail's certificate, read the way setup reads Bridge's."""
    return tls.fetch_certificate(account.imap_host, account.imap_port, "ssl")


@pytest.fixture
def settings(account: Account) -> Settings:
    return replace(DEFAULT_SETTINGS, account=account)


@pytest.fixture
def call(settings: Settings, account: Account, pinned: bytes, seeded: seed.Seeded) -> Call:
    return Call(
        settings,
        lambda: Mailbox.connect(account, pinned, Secret(seed.PASSWORD), read=settings.read),
        lambda: settings,
        context=LOCAL_STDIO,
    )


@pytest.fixture
def mailbox(account: Account, pinned: bytes, seeded: seed.Seeded) -> Iterator[Mailbox]:
    with Mailbox.connect(account, pinned, Secret(seed.PASSWORD), read=None) as connected:
        yield connected
