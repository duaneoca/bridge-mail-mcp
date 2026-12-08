import io
import json
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from bridge_mail_mcp import cli, paths
from bridge_mail_mcp.cli import EXIT_OK, EXIT_REFUSED, main
from bridge_mail_mcp.settings import DEFAULT_SETTINGS, Account, Settings, SettingsError, load, save


def run(*argv: str) -> tuple[int, str]:
    out = io.StringIO()
    code = main(list(argv), out=out)
    return code, out.getvalue()


@pytest.mark.usefixtures("data_home")
def test_show_without_file() -> None:
    code, out = run("settings", "show")
    assert code == EXIT_OK
    assert "No settings file yet" in out
    assert "Allowed tools: get_permissions" in out


@pytest.mark.usefixtures("data_home")
def test_show_valid_and_paused() -> None:
    save(paths.settings_path(), replace(DEFAULT_SETTINGS, kill_switch=True))
    code, out = run("settings", "show")
    assert code == EXIT_OK
    assert "Settings are valid." in out
    assert "Paused: every tool refuses." in out


def test_show_invalid(data_home: Path) -> None:
    data_home.mkdir(parents=True)
    paths.settings_path().write_text("{nope", encoding="utf-8")
    code, out = run("settings", "show")
    assert code == EXIT_OK
    assert "running read-only" in out


@pytest.mark.usefixtures("data_home")
def test_profile_creates_file_when_missing() -> None:
    code, out = run("settings", "profile", "organize")
    assert code == EXIT_OK
    assert "organize" in out
    assert load(paths.settings_path()).settings.profile == "organize"


@pytest.mark.usefixtures("data_home")
def test_profile_rejects_unknown_name(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit):
        main(["settings", "profile", "everything"])
    assert "invalid choice" in capsys.readouterr().err


@pytest.mark.usefixtures("data_home")
def test_tool_on_and_off() -> None:
    assert run("settings", "tool", "create_draft", "on")[0] == EXIT_OK
    assert load(paths.settings_path()).settings.enabled_tools == {"create_draft"}
    assert run("settings", "tool", "create_draft", "off")[0] == EXIT_OK
    assert load(paths.settings_path()).settings.enabled_tools == frozenset()


@pytest.mark.usefixtures("data_home")
def test_unshipped_tool_cannot_be_switched_on(capsys: pytest.CaptureFixture[str]) -> None:
    code, _ = run("settings", "tool", "download_attachment", "on")
    assert code == EXIT_REFUSED
    assert "isn't available yet" in capsys.readouterr().err
    assert not paths.settings_path().exists()


@pytest.mark.usefixtures("data_home")
def test_unshipped_tool_can_be_switched_off() -> None:
    assert run("settings", "tool", "download_attachment", "off")[0] == EXIT_OK


@pytest.mark.usefixtures("data_home")
def test_unknown_tool_is_refused(capsys: pytest.CaptureFixture[str]) -> None:
    code, _ = run("settings", "tool", "delete_message", "on")
    assert code == EXIT_REFUSED
    assert "Unknown tool: delete_message" in capsys.readouterr().err


@pytest.mark.usefixtures("data_home")
def test_block_and_unblock_folder() -> None:
    assert run("settings", "block-folder", "Folders/Taxes")[0] == EXIT_OK
    assert run("settings", "block-folder", "folders/taxes")[0] == EXIT_OK
    assert load(paths.settings_path()).settings.blocked_folders == ("Folders/Taxes",)
    assert run("settings", "unblock-folder", "FOLDERS/TAXES")[0] == EXIT_OK
    assert load(paths.settings_path()).settings.blocked_folders == ()


@pytest.mark.usefixtures("data_home")
def test_trash_cannot_be_unblocked(capsys: pytest.CaptureFixture[str]) -> None:
    code, _ = run("settings", "unblock-folder", "Trash")
    assert code == EXIT_REFUSED
    assert "always blocked" in capsys.readouterr().err


@pytest.mark.usefixtures("data_home")
def test_subjects_on_and_off() -> None:
    assert run("settings", "subjects", "on")[0] == EXIT_OK
    assert load(paths.settings_path()).settings.include_subjects is True
    assert run("settings", "subjects", "off")[0] == EXIT_OK
    assert load(paths.settings_path()).settings.include_subjects is False


@pytest.mark.usefixtures("data_home")
def test_pause_and_resume() -> None:
    code, out = run("pause")
    assert code == EXIT_OK
    assert "Paused" in out
    assert load(paths.settings_path()).settings.kill_switch is True
    code, out = run("resume")
    assert code == EXIT_OK
    assert load(paths.settings_path()).settings.kill_switch is False


def test_edits_refuse_invalid_file(data_home: Path, capsys: pytest.CaptureFixture[str]) -> None:
    data_home.mkdir(parents=True)
    paths.settings_path().write_text('{"profile": "organize"}', encoding="utf-8")
    code, _ = run("settings", "profile", "organize")
    assert code == EXIT_REFUSED
    assert "Settings file is invalid, so it wasn't changed" in capsys.readouterr().err
    assert paths.settings_path().read_text(encoding="utf-8") == '{"profile": "organize"}'


def test_resume_refuses_invalid_file(data_home: Path) -> None:
    data_home.mkdir(parents=True)
    paths.settings_path().write_text("{nope", encoding="utf-8")
    assert run("resume")[0] == EXIT_REFUSED


def test_pause_works_on_invalid_file_and_keeps_a_backup(data_home: Path) -> None:
    data_home.mkdir(parents=True)
    account: dict[str, Any] = {
        "bridge_user": "user@example.test",
        "imap_host": "127.0.0.1",
        "imap_port": 1143,
        "imap_security": "starttls",
        "keychain_service": "bridge_mail_mcp",
    }
    broken = json.dumps({"profile": "organize", "account": account})
    paths.settings_path().write_text(broken, encoding="utf-8")
    code, out = run("pause")
    assert code == EXIT_OK
    assert "was invalid" in out
    loaded = load(paths.settings_path())
    assert loaded.valid
    assert loaded.settings.kill_switch is True
    assert loaded.settings.profile == "read_only"
    assert loaded.settings.account == Account(**account)
    backups = list(data_home.glob("settings.json.invalid-*"))
    assert len(backups) == 1
    assert backups[0].read_text(encoding="utf-8") == broken


@pytest.mark.usefixtures("data_home")
def test_save_failure_is_reported(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def refuse(path: Path, settings: Settings) -> None:
        raise SettingsError("Not saved, because the result would be invalid: test")

    monkeypatch.setattr(cli, "save", refuse)
    code, _ = run("settings", "profile", "organize")
    assert code == EXIT_REFUSED
    assert "Not saved" in capsys.readouterr().err
