import json
import os
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from bridge_mail_mcp.settings import (
    DEFAULT_SETTINGS,
    MAX_SETTINGS_BYTES,
    Account,
    Settings,
    SettingsError,
    SettingsStore,
    from_document,
    load,
    parse_json,
    save,
    to_document,
    validation_problem,
)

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
        enabled_tools=frozenset({"create_draft", "download_attachment"}),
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


def test_missing_file_is_read_only_and_marked_missing(tmp_path: Path) -> None:
    loaded = load(tmp_path / "settings.json")
    assert loaded.settings == DEFAULT_SETTINGS
    assert loaded.missing
    assert not loaded.valid
    assert loaded.problem is not None
    assert "setup" in loaded.problem


def test_unreadable_path_is_read_only(tmp_path: Path) -> None:
    folder = tmp_path / "settings.json"
    folder.mkdir()
    loaded = load(folder)
    assert loaded.settings == DEFAULT_SETTINGS
    assert loaded.problem is not None
    assert "can't be read" in loaded.problem


def test_oversized_file_is_read_only(tmp_path: Path) -> None:
    path = write(tmp_path / "settings.json", " " * (MAX_SETTINGS_BYTES + 1))
    loaded = load(path)
    assert loaded.settings == DEFAULT_SETTINGS
    assert loaded.problem is not None
    assert "larger than" in loaded.problem


def test_non_utf8_file_is_read_only(tmp_path: Path) -> None:
    loaded = load(write(tmp_path / "settings.json", b"\xff\xfe{}"))
    assert loaded.problem == "the settings file isn't UTF-8 text"


def test_deeply_nested_file_is_read_only(tmp_path: Path) -> None:
    depth = 20000
    loaded = load(write(tmp_path / "settings.json", "[" * depth + "]" * depth))
    assert loaded.settings == DEFAULT_SETTINGS
    assert loaded.problem is not None
    assert "nested too deeply" in loaded.problem


def test_invalid_json_is_read_only(tmp_path: Path) -> None:
    loaded = load(write(tmp_path / "settings.json", '{"profile": "organize",'))
    assert loaded.settings == DEFAULT_SETTINGS
    assert loaded.problem is not None
    assert "isn't valid JSON" in loaded.problem


def test_invalid_document_is_read_only_even_if_it_asks_for_more(tmp_path: Path) -> None:
    document = full_document(profile="organize", extra=True)
    loaded = load(write_json(tmp_path / "settings.json", document))
    assert loaded.settings.profile == "read_only"
    assert loaded.settings.enabled_tools == frozenset()
    assert loaded.problem is not None


def test_invalid_document_keeps_kill_switch(tmp_path: Path) -> None:
    document = full_document(kill_switch=True, extra=True)
    loaded = load(write_json(tmp_path / "settings.json", document))
    assert loaded.settings.kill_switch is True
    assert loaded.settings.profile == "read_only"


def test_invalid_document_ignores_truthy_non_boolean_kill_switch(tmp_path: Path) -> None:
    loaded = load(write_json(tmp_path / "settings.json", full_document(kill_switch="yes")))
    assert loaded.settings.kill_switch is False
    assert loaded.settings.profile == "read_only"


def test_invalid_document_keeps_valid_account(tmp_path: Path) -> None:
    loaded = load(write_json(tmp_path / "settings.json", full_document(profile="bogus")))
    assert loaded.settings.account == Account(**ACCOUNT)
    assert loaded.settings.profile == "read_only"


def test_invalid_document_drops_invalid_account(tmp_path: Path) -> None:
    document = full_document(profile="bogus", account=dict(ACCOUNT, imap_host="10.0.0.1"))
    loaded = load(write_json(tmp_path / "settings.json", document))
    assert loaded.settings.account is None


def test_non_object_document_is_read_only(tmp_path: Path) -> None:
    loaded = load(write_json(tmp_path / "settings.json", ["kill_switch", True]))
    assert loaded.settings == DEFAULT_SETTINGS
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


def test_store_reloads_only_when_file_changes(tmp_path: Path) -> None:
    path = tmp_path / "settings.json"
    store = SettingsStore(path)
    first = store.current()
    assert first.missing
    assert store.current() is first

    save(path, replace(DEFAULT_SETTINGS, profile="organize"))
    second = store.current()
    assert second.settings.profile == "organize"
    assert store.current() is second

    save(path, replace(DEFAULT_SETTINGS, kill_switch=True))
    assert store.current().settings.kill_switch is True

    path.unlink()
    assert store.current().missing


def test_store_notices_in_place_edit_with_new_mtime(tmp_path: Path) -> None:
    path = write_json(tmp_path / "settings.json", full_document(profile="read_only"))
    store = SettingsStore(path)
    assert store.current().settings.profile == "read_only"
    write_json(path, full_document(profile="organize"))
    stat = path.stat()
    os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns + 1_000_000))
    assert store.current().settings.profile == "organize"
