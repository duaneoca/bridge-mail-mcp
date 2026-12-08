import os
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


# Private files


def mode(path: Path) -> int:
    return path.stat().st_mode & 0o777


def test_make_private_file_creates_and_tightens(tmp_path: Path) -> None:
    new = tmp_path / "new.db"
    paths.make_private_file(new)
    assert mode(new) == 0o600
    loose = tmp_path / "loose.db"
    loose.write_text("keep me", encoding="utf-8")
    loose.chmod(0o644)
    paths.make_private_file(loose)
    assert mode(loose) == 0o600
    assert loose.read_text(encoding="utf-8") == "keep me"


@pytest.mark.parametrize("function", [paths.make_private_file, paths.tighten_if_present])
def test_symlinks_are_refused_and_not_followed(tmp_path: Path, function: object) -> None:
    target = tmp_path / "elsewhere"
    target.write_text("", encoding="utf-8")
    target.chmod(0o644)
    link = tmp_path / "activity.db"
    link.symlink_to(target)
    with pytest.raises(paths.UnsafeFileError, match="isn't a regular file"):
        function(link)  # type: ignore[operator]
    assert mode(target) == 0o644


@pytest.mark.parametrize("function", [paths.make_private_file, paths.tighten_if_present])
def test_fifos_and_folders_are_refused(tmp_path: Path, function: object) -> None:
    fifo = tmp_path / "fifo"
    os.mkfifo(fifo)
    folder = tmp_path / "folder"
    folder.mkdir()
    for path in (fifo, folder):
        with pytest.raises(paths.UnsafeFileError, match="isn't a regular file"):
            function(path)  # type: ignore[operator]


@pytest.mark.parametrize("function", [paths.make_private_file, paths.tighten_if_present])
def test_files_of_another_user_are_refused(
    tmp_path: Path, function: object, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "theirs"
    path.write_text("", encoding="utf-8")
    monkeypatch.setattr(os, "getuid", lambda: os.stat(path).st_uid + 1)
    with pytest.raises(paths.UnsafeFileError, match="another user"):
        function(path)  # type: ignore[operator]


def test_tighten_if_present_ignores_missing_files(tmp_path: Path) -> None:
    paths.tighten_if_present(tmp_path / "missing")
    assert not (tmp_path / "missing").exists()


def test_tighten_if_present_tightens(tmp_path: Path) -> None:
    path = tmp_path / "activity.db-wal"
    path.write_text("", encoding="utf-8")
    path.chmod(0o644)
    paths.tighten_if_present(path)
    assert mode(path) == 0o600


def test_other_errors_are_raised_as_they_are(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        paths.make_private_file(tmp_path / "no-folder" / "file")
    unreadable = tmp_path / "unreadable"
    unreadable.write_text("", encoding="utf-8")
    unreadable.chmod(0o000)
    try:
        with pytest.raises(PermissionError):
            paths.tighten_if_present(unreadable)
    finally:
        unreadable.chmod(0o600)
