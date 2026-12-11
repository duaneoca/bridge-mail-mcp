from pathlib import Path

import pytest

from bridge_mail_mcp import logs, paths
from tests.fakebridge import BridgeCertificate, make_certificate


@pytest.fixture(autouse=True)
def fresh_repeats(monkeypatch: pytest.MonkeyPatch) -> None:
    """Each test starts with no lines held back by logs.repeats."""
    monkeypatch.setattr(logs, "repeats", logs.Repeats())


@pytest.fixture
def data_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Point the data folder at a temporary directory for the test."""
    home = tmp_path / "BridgeMailMCP"
    monkeypatch.setenv(paths.HOME_ENV_VAR, str(home))
    return home


@pytest.fixture(scope="session")
def bridge_cert(tmp_path_factory: pytest.TempPathFactory) -> BridgeCertificate:
    """A throwaway self-signed certificate for the fake Bridge."""
    return make_certificate(tmp_path_factory.mktemp("certs"), "bridge")


@pytest.fixture(scope="session")
def other_cert(tmp_path_factory: pytest.TempPathFactory) -> BridgeCertificate:
    """A second certificate, standing in for Bridge after it changed its certificate."""
    return make_certificate(tmp_path_factory.mktemp("certs-other"), "other")
