from pathlib import Path

import pytest

from bridge_mail_mcp import paths


def test_default_data_dir_is_application_support(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(paths.HOME_ENV_VAR, raising=False)
    assert paths.data_dir() == Path.home() / "Library/Application Support/BridgeMailMCP"


def test_override_moves_every_file(data_home: Path) -> None:
    assert paths.data_dir() == data_home
    assert paths.settings_path() == data_home / "settings.json"
    assert paths.activity_db_path() == data_home / "activity.db"
    assert paths.bridge_cert_path() == data_home / "bridge-cert.pem"
    assert paths.log_dir() == data_home / "logs"


def test_ensure_data_dir_creates_private_folder(data_home: Path) -> None:
    created = paths.ensure_data_dir()
    assert created == data_home
    assert created.is_dir()
    assert created.stat().st_mode & 0o777 == 0o700
