from pathlib import Path

import pytest

from bridge_mail_mcp import paths


@pytest.fixture
def data_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Point the data folder at a temporary directory for the test."""
    home = tmp_path / "BridgeMailMCP"
    monkeypatch.setenv(paths.HOME_ENV_VAR, str(home))
    return home
