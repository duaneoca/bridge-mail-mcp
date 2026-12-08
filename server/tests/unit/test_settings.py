import json
import os
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from bridge_mail_mcp.settings import (
    ABOUT,
    DEFAULT_SETTINGS,
    LOCK_FILE_NAME,
    MAX_NESTING,
    MAX_SETTINGS_BYTES,
    Account,
    LoadedSettings,
    Settings,
    SettingsError,
    SettingsStore,
    from_document,
    load,
    nesting_depth,
    parse_json,
    save,
    settings_lock,
    to_document,
    validation_problem,
)

LOCKED_MISSING = replace(DEFAULT_SETTINGS, locked="missing")
LOCKED_INVALID = replace(DEFAULT_SETTINGS, locked="invalid")

ACCOUNT: dict[str, Any] = {
    "bridge_user": "user@example.test",
    "imap_host": "127.0.0.1",
    "imap_port": 1143,
    "imap_security": "starttls",
    "keychain_service": "bridge_mail_mcp",
}


def full_document(**overrides: Any) -> dict[str, Any]:
    document: dict[str, Any] = {
        "schema_version": 1,
        "kill_switch": False,
        "profile": "custom",
        "tools": {"create_draft": True, "set_flags": False, "download_attachment": True},
        "account": dict(ACCOUNT),
        "move": {"blocked_folders": ["Folders/Taxes"]},
        "activity": {"include_subjects": True},
        "attachments": {"download_dir": "~/Somewhere"},
    }
    document.update(overrides)
    return document


def write(path: Path, content: str | bytes) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(content, str):
        path.write_text(content, encoding="utf-8")
    else:
        path.write_bytes(content)
    return path


def write_json(path: Path, document: Any) -> Path:
    return write(path, json.dumps(document))


# parse_json


def test_parse_json_rejects_duplicate_keys() -> None:
    with pytest.raises(ValueError, match="appears more than once"):
        parse_json('{"profile": "read_only", "profile": "organize"}')


@pytest.mark.parametrize("constant", ["NaN", "Infinity", "-Infinity"])
def test_parse_json_rejects_non_finite_numbers(constant: str) -> None:
    with pytest.raises(ValueError, match="not allowed"):
        parse_json(f'{{"imap_port": {constant}}}')


# validation_problem


def test_valid_document_has_no_problem() -> None:
    assert validation_problem(full_document()) is None


def test_problem_names_where_and_what() -> None:
    problem = validation_problem(full_document(profile="everything"))
    assert problem is not None
    assert problem.startswith("problem at profile:")


def test_problem_at_top_level() -> None:
    problem = validation_problem([])
    assert problem is not None
    assert "the top level" in problem


def test_long_problem_is_truncated() -> None:
    problem = validation_problem({"x" * 1000: 1, "schema_version": 1})
    assert problem is not None
    assert problem.endswith("...")
    assert len(problem) < 300


@pytest.mark.parametrize("host", ["10.0.0.5", "mail.example.com", "0.0.0.0", "127.0.0.2"])  # noqa: S104
def test_non_loopback_host_is_invalid(host: str) -> None:
    account = dict(ACCOUNT, imap_host=host)
    assert validation_problem(full_document(account=account)) is not None


@pytest.mark.parametrize(
    "document",
    [
        full_document(kill_switch=1),
        full_document(kill_switch="false"),
        full_document(tools={"create_draft": 1}),
        full_document(tools={"delete_message": True}),
        full_document(account=dict(ACCOUNT, imap_port=True)),
        full_document(account=dict(ACCOUNT, imap_port=70000)),
        full_document(account=dict(ACCOUNT, keychain_service="bad name!")),
        full_document(schema_version=2),
        full_document(schema_version=1.0),
        full_document(schema_version=True),
        full_document(account=dict(ACCOUNT, imap_port=1143.0)),
        full_document(account=dict(ACCOUNT, imap_port=1e3)),
        full_document(account=dict(ACCOUNT, imap_host="localhost")),
        full_document(account=dict(ACCOUNT, keychain_service="abc\n")),
        full_document(account=dict(ACCOUNT, bridge_user="user@example.test\r\nX: y")),
        full_document(account=dict(ACCOUNT, bridge_user="user\x00")),
        full_document(unknown_setting=True),
    ],
)
def test_wrong_types_and_unknown_keys_are_invalid(document: dict[str, Any]) -> None:
    assert validation_problem(document) is not None


# from_document and to_document


def test_from_document_reads_every_field() -> None:
    result = from_document(full_document())
    assert result == Settings(
        kill_switch=False,
        profile="custom",
        enabled_tools=frozenset({"create_draft"}),
        account=Account(**ACCOUNT),
        blocked_folders=("Folders/Taxes",),
        include_subjects=True,
        download_dir="~/Somewhere",
    )


def test_from_document_uses_defaults_for_optional_sections() -> None:
    result = from_document({"schema_version": 1, "kill_switch": False, "profile": "read_only"})
    assert result == DEFAULT_SETTINGS


def test_round_trip_through_document() -> None:
    original = from_document(full_document())
    document = to_document(original)
    assert validation_problem(document) is None
    assert from_document(document) == original


def test_to_document_without_account_omits_it() -> None:
    document = to_document(DEFAULT_SETTINGS)
    assert "account" not in document
    assert validation_problem(document) is None


# load: fail closed


def test_missing_file_is_locked_and_marked_missing(tmp_path: Path) -> None:
    loaded = load(tmp_path / "settings.json")
    assert loaded.settings == LOCKED_MISSING
    assert loaded.missing
    assert not loaded.valid
    assert loaded.problem is not None
    assert "setup" in loaded.problem


def test_unreadable_path_is_locked(tmp_path: Path) -> None:
    folder = tmp_path / "settings.json"
    folder.mkdir()
    loaded = load(folder)
    assert loaded.settings == LOCKED_INVALID
    assert loaded.problem is not None
    assert "can't be read" in loaded.problem


def test_oversized_file_is_locked(tmp_path: Path) -> None:
    path = write(tmp_path / "settings.json", " " * (MAX_SETTINGS_BYTES + 1))
    loaded = load(path)
    assert loaded.settings == LOCKED_INVALID
    assert loaded.problem is not None
    assert "larger than" in loaded.problem


def test_non_utf8_file_is_locked(tmp_path: Path) -> None:
    loaded = load(write(tmp_path / "settings.json", b"\xff\xfe{}"))
    assert loaded.problem == "the settings file isn't UTF-8 text"


def test_deeply_nested_file_is_locked(tmp_path: Path) -> None:
    depth = 20000
    loaded = load(write(tmp_path / "settings.json", "[" * depth + "]" * depth))
    assert loaded.settings == LOCKED_INVALID
    assert loaded.problem is not None
    assert "nested too deeply" in loaded.problem


def test_invalid_json_is_locked(tmp_path: Path) -> None:
    loaded = load(write(tmp_path / "settings.json", '{"profile": "organize",'))
    assert loaded.settings == LOCKED_INVALID
    assert loaded.problem is not None
    assert "isn't valid JSON" in loaded.problem


def test_invalid_document_is_locked_even_if_it_asks_for_more(tmp_path: Path) -> None:
    document = full_document(profile="organize", extra=True)
    loaded = load(write_json(tmp_path / "settings.json", document))
    assert loaded.settings.locked == "invalid"
    assert loaded.settings.profile == "read_only"
    assert loaded.settings.enabled_tools == frozenset()
    assert loaded.problem is not None


def test_invalid_document_is_locked_whatever_its_kill_switch_says(tmp_path: Path) -> None:
    for kill_switch in (True, False, "yes"):
        document = full_document(kill_switch=kill_switch, extra=True)
        loaded = load(write_json(tmp_path / "settings.json", document))
        assert loaded.settings.locked == "invalid"
        assert loaded.settings.kill_switch is False


def test_invalid_document_keeps_valid_account(tmp_path: Path) -> None:
    loaded = load(write_json(tmp_path / "settings.json", full_document(profile="bogus")))
    assert loaded.settings.account == Account(**ACCOUNT)
    assert loaded.settings.locked == "invalid"


def test_invalid_document_drops_invalid_account(tmp_path: Path) -> None:
    document = full_document(profile="bogus", account=dict(ACCOUNT, imap_host="10.0.0.1"))
    loaded = load(write_json(tmp_path / "settings.json", document))
    assert loaded.settings.account is None


def test_non_object_document_is_locked(tmp_path: Path) -> None:
    loaded = load(write_json(tmp_path / "settings.json", ["kill_switch", True]))
    assert loaded.settings == LOCKED_INVALID
    assert loaded.problem is not None


def test_valid_file_loads(tmp_path: Path) -> None:
    loaded = load(write_json(tmp_path / "settings.json", full_document()))
    assert loaded.valid
    assert not loaded.missing
    assert loaded.settings.profile == "custom"


# save


def test_save_writes_private_valid_file(tmp_path: Path) -> None:
    path = tmp_path / "new" / "settings.json"
    settings = replace(DEFAULT_SETTINGS, profile="organize", account=Account(**ACCOUNT))
    save(path, settings)
    assert path.stat().st_mode & 0o777 == 0o600
    assert path.parent.stat().st_mode & 0o777 == 0o700
    assert load(path).settings == settings
    assert list(path.parent.iterdir()) == [path]


def test_save_refuses_invalid_settings_and_leaves_file_alone(tmp_path: Path) -> None:
    path = write_json(tmp_path / "settings.json", full_document())
    before = path.read_bytes()
    bad = replace(DEFAULT_SETTINGS, account=Account(**dict(ACCOUNT, imap_host="10.0.0.1")))
    with pytest.raises(SettingsError, match="would be invalid"):
        save(path, bad)
    assert path.read_bytes() == before


def test_save_cleans_up_temp_file_on_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken_fsync(fd: int) -> None:
        raise OSError("disk full")

    monkeypatch.setattr("os.fsync", broken_fsync)
    path = tmp_path / "settings.json"
    with pytest.raises(OSError, match="disk full"):
        save(path, DEFAULT_SETTINGS)
    assert list(tmp_path.iterdir()) == []


# SettingsStore


def test_store_reparses_only_when_bytes_change(tmp_path: Path) -> None:
    path = tmp_path / "settings.json"
    store = SettingsStore(path)
    assert store.current().missing

    save(path, replace(DEFAULT_SETTINGS, profile="organize"))
    second = store.current()
    assert second.settings.profile == "organize"
    assert store.current() is second

    save(path, replace(DEFAULT_SETTINGS, kill_switch=True))
    assert store.current().settings.kill_switch is True

    path.unlink()
    assert store.current().missing


def test_store_notices_same_size_edit_with_unchanged_mtime(tmp_path: Path) -> None:
    running = json.dumps(full_document(kill_switch=False))
    paused = json.dumps(full_document(kill_switch=True))
    paused += " " * (len(running) - len(paused))
    path = write(tmp_path / "settings.json", running)
    store = SettingsStore(path)
    assert store.current().settings.kill_switch is False
    before = path.stat()
    path.write_text(paused, encoding="utf-8")
    os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))
    after = path.stat()
    assert (after.st_size, after.st_mtime_ns, after.st_ino) == (
        before.st_size,
        before.st_mtime_ns,
        before.st_ino,
    )
    assert store.current().settings.kill_switch is True


def test_store_drops_cache_when_file_goes_missing_between_reads(tmp_path: Path) -> None:
    path = tmp_path / "settings.json"
    store = SettingsStore(path)
    save(path, replace(DEFAULT_SETTINGS, profile="organize"))
    assert store.current().settings.profile == "organize"
    path.unlink()
    assert store.current().missing
    assert store.current().settings.locked == "missing"


def test_store_locks_when_valid_file_turns_invalid(tmp_path: Path) -> None:
    path = tmp_path / "settings.json"
    store = SettingsStore(path)
    save(path, replace(DEFAULT_SETTINGS, profile="organize"))
    assert store.current().settings.profile == "organize"
    write(path, '{"profile": "organize",}')
    loaded = store.current()
    assert not loaded.valid
    assert loaded.settings.locked == "invalid"


def test_store_notices_in_place_edit_with_new_mtime(tmp_path: Path) -> None:
    path = write_json(tmp_path / "settings.json", full_document(profile="read_only"))
    store = SettingsStore(path)
    assert store.current().settings.profile == "read_only"
    write_json(path, full_document(profile="organize"))
    stat = path.stat()
    os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns + 1_000_000))
    assert store.current().settings.profile == "organize"


# Hostile files (security review F1)


def deeply_nested_blocked_folders(depth: int) -> str:
    nested = "[" * depth + "]" * depth
    return (
        '{"schema_version":1,"kill_switch":true,"profile":"organize",'
        f'"move":{{"blocked_folders":[{nested},{nested}]}}}}'
    )


def test_deep_nesting_inside_valid_json_is_locked(tmp_path: Path) -> None:
    path = write(tmp_path / "settings.json", deeply_nested_blocked_folders(340))
    loaded = load(path)
    assert not loaded.valid
    assert "nested too deeply" in (loaded.problem or "")
    assert loaded.settings.locked == "invalid"
    assert SettingsStore(path).current().settings.locked == "invalid"


def test_deep_account_is_dropped_not_raised(tmp_path: Path) -> None:
    deep = "[" * 400 + "]" * 400
    text = '{"schema_version":1,"kill_switch":false,"profile":"organize","account":' + deep + "}"
    loaded = load(write(tmp_path / "settings.json", text))
    assert not loaded.valid
    assert loaded.settings.account is None


def test_nesting_depth_counts_containers() -> None:
    assert nesting_depth(1) == 0
    assert nesting_depth({}) == 1
    assert nesting_depth({"a": [[1]]}) == 3
    assert validation_problem(full_document()) is None
    assert nesting_depth(full_document()) <= MAX_NESTING


def test_unexpected_error_while_checking_fails_closed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def explode(_document: Any) -> str | None:
        raise RuntimeError("boom")

    monkeypatch.setattr("bridge_mail_mcp.settings.validation_problem", explode)
    path = write_json(
        tmp_path / "settings.json", full_document(kill_switch=True, profile="organize")
    )
    loaded = load(path)
    assert loaded.problem == "the settings file couldn't be checked (RuntimeError)"
    assert loaded.settings.locked == "invalid"


def test_fail_closed_drops_account_that_cant_be_checked(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def explode(_raw: Any) -> bool:
        raise RuntimeError("boom")

    monkeypatch.setattr("bridge_mail_mcp.settings._account_problem", explode)
    path = write_json(tmp_path / "settings.json", full_document(profile="nope"))
    assert load(path).settings.account is None


def test_reserved_tool_switch_is_dropped_on_load_and_save(tmp_path: Path) -> None:
    path = write_json(tmp_path / "settings.json", full_document())
    loaded = load(path)
    assert "download_attachment" not in loaded.settings.enabled_tools
    save(path, loaded.settings)
    assert "download_attachment" not in json.loads(path.read_text())["tools"]


# settings_lock


def test_settings_lock_creates_owner_only_lock_file(tmp_path: Path) -> None:
    path = tmp_path / "data" / "settings.json"
    with settings_lock(path):
        lock = path.with_name(LOCK_FILE_NAME)
        assert lock.exists()
        assert lock.stat().st_mode & 0o777 == 0o600
    with settings_lock(path):
        pass


# _about note


def test_saved_file_starts_with_about_note(tmp_path: Path) -> None:
    path = tmp_path / "settings.json"
    save(path, DEFAULT_SETTINGS)
    document = json.loads(path.read_text(encoding="utf-8"))
    assert next(iter(document)) == "_about"
    assert document["_about"] == ABOUT
    assert "docs/configuration.md" in ABOUT
    assert len(ABOUT) <= 1000


def test_hand_edited_about_note_is_ignored(tmp_path: Path) -> None:
    edited = full_document(_about="my notes: organize is on for now")
    loaded = load(write_json(tmp_path / "settings.json", edited))
    assert loaded.valid
    assert loaded.settings == load(write_json(tmp_path / "plain.json", full_document())).settings


@pytest.mark.parametrize("about", [1, None, ["note"], "x" * 1001])
def test_about_note_must_be_short_text(about: Any) -> None:
    assert validation_problem(full_document(_about=about)) is not None


# LoadedSettings invariant


@pytest.mark.parametrize(
    ("settings", "problem"),
    [(DEFAULT_SETTINGS, "something is wrong"), (LOCKED_INVALID, None), (LOCKED_MISSING, None)],
)
def test_loaded_settings_must_be_locked_exactly_when_there_is_a_problem(
    settings: Settings, problem: str | None
) -> None:
    with pytest.raises(ValueError, match="locked exactly"):
        LoadedSettings(settings=settings, problem=problem)
