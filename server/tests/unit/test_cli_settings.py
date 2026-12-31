import io
import json
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from bridge_mail_mcp import cli, paths, repair
from bridge_mail_mcp.cli import EXIT_OK, EXIT_REFUSED, main
from bridge_mail_mcp.settings import (
    DEFAULT_SETTINGS,
    Account,
    Read,
    Settings,
    SettingsError,
    load,
    save,
    settings_lock,
)


def run(*argv: str) -> tuple[int, str]:
    out = io.StringIO()
    code = main(list(argv), out=out)
    return code, out.getvalue()


@pytest.mark.usefixtures("data_home")
def test_show_without_file() -> None:
    code, out = run("settings", "show")
    assert code == EXIT_OK
    assert "No settings file yet, so every tool refuses" in out
    assert "Allowed tools" not in out


@pytest.mark.usefixtures("data_home")
def test_show_valid_and_paused() -> None:
    save(paths.settings_path(), replace(DEFAULT_SETTINGS, kill_switch=True))
    code, out = run("settings", "show")
    assert code == EXIT_OK
    assert "Settings are valid." in out
    assert "Paused: every tool refuses." in out


@pytest.mark.usefixtures("data_home")
def test_show_valid_lists_allowed_tools() -> None:
    save(paths.settings_path(), DEFAULT_SETTINGS)
    code, out = run("settings", "show")
    assert code == EXIT_OK
    assert "Allowed tools: get_permissions" in out
    assert '"profile": "read_only"' in out


def test_show_invalid(data_home: Path) -> None:
    data_home.mkdir(parents=True)
    paths.settings_path().write_text("{nope", encoding="utf-8")
    code, out = run("settings", "show")
    assert code == EXIT_OK
    assert "every tool refuses until it's fixed" in out
    assert "bridge-mail-mcp pause" in out
    assert "Allowed tools" not in out


@pytest.fixture
def existing_settings(data_home: Path) -> Path:
    """A valid read-only settings file, as setup would write."""
    save(paths.settings_path(), DEFAULT_SETTINGS)
    return data_home


@pytest.mark.usefixtures("existing_settings")
def test_profile_change() -> None:
    code, out = run("settings", "profile", "organize")
    assert code == EXIT_OK
    assert "organize" in out
    assert load(paths.settings_path()).settings.profile == "organize"


@pytest.mark.parametrize(
    "command",
    [
        ("resume",),
        ("settings", "profile", "organize"),
        ("settings", "tool", "create_draft", "off"),
        ("settings", "block-folder", "Archive"),
        ("settings", "unblock-folder", "Archive"),
        ("settings", "subjects", "off"),
    ],
)
@pytest.mark.usefixtures("data_home")
def test_edits_refuse_when_file_is_missing(
    command: tuple[str, ...], capsys: pytest.CaptureFixture[str]
) -> None:
    code, _ = run(*command)
    assert code == EXIT_REFUSED
    assert "Run bridge-mail-mcp setup first" in capsys.readouterr().err
    assert not paths.settings_path().exists()
    assert load(paths.settings_path()).settings.locked == "missing"


@pytest.mark.usefixtures("data_home")
def test_pause_on_missing_file_creates_a_paused_file() -> None:
    assert run("pause")[0] == EXIT_OK
    loaded = load(paths.settings_path())
    assert loaded.valid
    assert loaded.settings.kill_switch is True


@pytest.mark.usefixtures("data_home")
def test_profile_rejects_unknown_name(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit):
        main(["settings", "profile", "everything"])
    assert "invalid choice" in capsys.readouterr().err


@pytest.mark.usefixtures("existing_settings")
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


@pytest.mark.usefixtures("existing_settings")
def test_unshipped_tool_can_be_switched_off() -> None:
    assert run("settings", "tool", "download_attachment", "off")[0] == EXIT_OK


@pytest.mark.usefixtures("data_home")
def test_unknown_tool_is_refused(capsys: pytest.CaptureFixture[str]) -> None:
    code, _ = run("settings", "tool", "delete_message", "on")
    assert code == EXIT_REFUSED
    assert "Unknown tool: delete_message" in capsys.readouterr().err


@pytest.mark.usefixtures("existing_settings")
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


@pytest.mark.usefixtures("existing_settings")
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
    assert "Kept the account section from it (user@example.test, port 1143)" in out
    assert "Everything else was reset to the defaults" in out
    loaded = load(paths.settings_path())
    assert loaded.valid
    assert loaded.settings.kill_switch is True
    assert loaded.settings.profile == "read_only"
    assert loaded.settings.account == Account(**account)
    backups = list(data_home.glob("settings.json.invalid-*"))
    assert len(backups) == 1
    assert backups[0].read_text(encoding="utf-8") == broken


def test_pause_replaces_a_file_with_a_lone_surrogate(data_home: Path) -> None:
    data_home.mkdir(parents=True)
    account: dict[str, Any] = {
        "bridge_user": "user@example.test",
        "imap_host": "127.0.0.1",
        "imap_port": 1143,
        "imap_security": "starttls",
        "keychain_service": "bridge_mail_mcp",
    }
    broken = json.dumps(
        {
            "schema_version": 1,
            "kill_switch": False,
            "profile": "organize",
            "_about": "\ud800",
            "account": account,
        }
    )
    paths.settings_path().write_text(broken, encoding="utf-8")
    code, out = run("pause")
    assert code == EXIT_OK
    assert "Kept the account section from it (user@example.test, port 1143)" in out
    loaded = load(paths.settings_path())
    assert loaded.valid
    assert loaded.settings.kill_switch is True


@pytest.mark.usefixtures("existing_settings")
def test_save_failure_is_reported(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def refuse(path: Path, settings: Settings) -> None:
        raise SettingsError("Not saved, because the result would be invalid: test")

    monkeypatch.setattr(cli, "save", refuse)
    code, _ = run("settings", "profile", "organize")
    assert code == EXIT_REFUSED
    assert "Not saved" in capsys.readouterr().err


# Security review hardening (F1, F7)


def test_pause_works_on_deeply_nested_file(data_home: Path) -> None:
    data_home.mkdir(parents=True)
    nested = "[" * 340 + "]" * 340
    hostile = (
        '{"schema_version":1,"kill_switch":true,"profile":"organize",'
        f'"move":{{"blocked_folders":[{nested},{nested}]}}}}'
    )
    paths.settings_path().write_text(hostile, encoding="utf-8")
    assert run("settings", "show")[0] == EXIT_OK
    code, _ = run("pause")
    assert code == EXIT_OK
    loaded = load(paths.settings_path())
    assert loaded.valid
    assert loaded.settings.kill_switch is True


def test_pause_backups_never_overwrite_each_other(data_home: Path) -> None:
    data_home.mkdir(parents=True)
    for text in ("{one", "{two", "{three"):
        paths.settings_path().write_text(text, encoding="utf-8")
        assert run("pause")[0] == EXIT_OK
    backups = sorted(data_home.glob("settings.json.invalid-*"))
    assert {b.read_text(encoding="utf-8") for b in backups} == {"{one", "{two", "{three"}
    assert all(b.stat().st_mode & 0o777 == 0o600 for b in backups)


def test_backup_name_collision_gets_a_suffix(
    data_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data_home.mkdir(parents=True)
    path = paths.settings_path()
    path.write_text("{one", encoding="utf-8")

    class FixedClock:
        @staticmethod
        def now(_tz: Any) -> Any:
            return datetime(2026, 1, 2, 3, 4, 5, 6, tzinfo=UTC)

    monkeypatch.setattr("bridge_mail_mcp.repair.datetime", FixedClock)
    first = repair.back_up(path)
    second = repair.back_up(path)
    for _ in range(98):
        repair.back_up(path)
    with pytest.raises(FileExistsError):
        repair.back_up(path)
    assert first.name == "settings.json.invalid-20260102T030405000006Z"
    assert second.name == "settings.json.invalid-20260102T030405000006Z-1"


def test_pause_refuses_when_backup_fails_and_leaves_file(
    data_home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    data_home.mkdir(parents=True)
    paths.settings_path().write_text("{broken", encoding="utf-8")

    def no_space(_path: Path) -> Path:
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(repair, "back_up", no_space)
    code, _ = run("pause")
    assert code == EXIT_REFUSED
    err = capsys.readouterr().err
    assert "couldn't be backed up (No space left on device)" in err
    assert "Every tool refuses while the file is invalid" in err
    assert paths.settings_path().read_text(encoding="utf-8") == "{broken"


@pytest.mark.parametrize("command", [("pause",), ("settings", "profile", "organize")])
@pytest.mark.usefixtures("existing_settings")
def test_write_failure_is_a_plain_message(
    command: tuple[str, ...],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    def read_only_disk(path: Path, settings: Settings) -> None:
        raise OSError(30, "Read-only file system")

    monkeypatch.setattr(cli, "save", read_only_disk)
    monkeypatch.setattr(repair, "save", read_only_disk)
    code, _ = run(*command)
    assert code == EXIT_REFUSED
    err = capsys.readouterr().err
    assert "Couldn't write the settings file (Read-only file system)" in err
    assert "Traceback" not in err


@pytest.mark.usefixtures("data_home")
def test_unexpected_os_error_is_a_plain_message(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def no_lock(_path: Path) -> Any:
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(cli, "settings_lock", no_lock)
    code, _ = run("resume")
    assert code == EXIT_REFUSED
    assert "Couldn't change the settings file (Permission denied)" in capsys.readouterr().err


@pytest.mark.usefixtures("existing_settings")
def test_edits_hold_the_settings_lock(monkeypatch: pytest.MonkeyPatch) -> None:
    held: list[bool] = []
    state = {"inside": False}

    @contextmanager
    def tracking_lock(path: Path) -> Iterator[None]:
        with settings_lock(path):
            state["inside"] = True
            yield
            state["inside"] = False

    def checking_save(path: Path, settings: Settings) -> None:
        held.append(state["inside"])
        save(path, settings)

    for module in (cli, repair):
        monkeypatch.setattr(module, "settings_lock", tracking_lock)
        monkeypatch.setattr(module, "save", checking_save)
    assert run("settings", "profile", "organize")[0] == EXIT_OK
    assert run("pause")[0] == EXIT_OK
    assert held == [True, True]


def test_pause_on_invalid_file_without_account_says_what_was_reset(data_home: Path) -> None:
    data_home.mkdir(parents=True)
    paths.settings_path().write_text("{nope", encoding="utf-8")
    code, out = run("pause")
    assert code == EXIT_OK
    assert "Kept the account" not in out
    assert "Everything else was reset to the defaults" in out


def test_show_lists_every_problem_with_its_location(data_home: Path) -> None:
    data_home.mkdir(parents=True)
    document = {"schema_version": 1, "kill_switch": 0, "profile": "readonly", "profle": "x"}
    paths.settings_path().write_text(json.dumps(document), encoding="utf-8")
    code, out = run("settings", "show")
    assert code == EXIT_OK
    lines = out.splitlines()
    assert lines[1] == "Settings file is invalid, so every tool refuses until it's fixed."
    assert lines[2] == "3 problems:"
    assert lines[3].startswith("- unknown setting 'profle'.")
    assert lines[4] == "- kill_switch: should be true or false, without quotes, but is 0"
    assert lines[5].startswith("- profile: should be one of")


def test_show_names_the_line_of_a_json_mistake(data_home: Path) -> None:
    data_home.mkdir(parents=True)
    paths.settings_path().write_text(
        '{\n  "schema_version": 1\n  "kill_switch": false\n}', encoding="utf-8"
    )
    _, out = run("settings", "show")
    assert "isn't valid JSON: line 3, column 3: Expecting ',' delimiter" in out


@pytest.mark.usefixtures("data_home")
@pytest.mark.parametrize(
    ("read", "said"),
    [
        (None, "all."),
        (Read(mode="all", hidden_folders=("A",)), "all."),
        (
            Read(mode="all_except", hidden_folders=("A",)),
            "all but 1 chosen folder, and never All Mail, Starred, or a label.",
        ),
        (Read(mode="only", readable_folders=("A", "B")), "only 2 chosen folders."),
        (Read(mode="only"), "none."),
    ],
)
def test_show_says_which_folders_are_readable(read: Read | None, said: str) -> None:
    save(paths.settings_path(), replace(DEFAULT_SETTINGS, read=read))
    _code, out = run("settings", "show")
    assert f"Folders the assistant can read: {said}" in out
    # Never the names.
    assert '"A"' not in out.split("Folders the assistant can read:")[1].split("\n")[0]


def test_pause_says_when_no_folder_is_readable(data_home: Path) -> None:
    data_home.mkdir(parents=True)
    paths.settings_path().write_text("{", encoding="utf-8")
    code, out = run("pause")
    assert code == EXIT_OK
    assert "no folder is readable now" in out
    assert load(paths.settings_path()).settings.read == Read(mode="only")


def test_pause_keeps_a_valid_read_section(data_home: Path) -> None:
    data_home.mkdir(parents=True)
    document = {
        "schema_version": 3,
        "kill_switch": "broken",
        "profile": "read_only",
        "read": {"mode": "all_except", "hidden_folders": ["Folders/Personal"]},
    }
    paths.settings_path().write_text(json.dumps(document), encoding="utf-8")
    code, out = run("pause")
    assert code == EXIT_OK
    assert "no folder is readable" not in out
    kept = load(paths.settings_path()).settings
    assert kept.kill_switch is True
    assert kept.read == Read(mode="all_except", hidden_folders=("Folders/Personal",))
