import json
import os
import time
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from bridge_mail_mcp import settings as settings_module
from bridge_mail_mcp.settings import (
    ABOUT,
    DEFAULT_SETTINGS,
    LOCK_FILE_NAME,
    LONE_SURROGATE_PROBLEM,
    MAX_MESSAGE_CHARS,
    MAX_NESTING,
    MAX_PROBLEMS_SHOWN,
    MAX_SETTINGS_BYTES,
    NOTHING_READABLE,
    Account,
    LoadedSettings,
    Read,
    Settings,
    SettingsError,
    SettingsStore,
    _plain_error,
    from_document,
    has_lone_surrogate,
    load,
    nesting_depth,
    parse_json,
    safe_message,
    save,
    settings_lock,
    to_document,
    validation_problem,
)

LOCKED_MISSING = replace(DEFAULT_SETTINGS, locked="missing")
# A file that couldn't be read as an object can't say which folders are readable.
LOCKED_INVALID = replace(DEFAULT_SETTINGS, read=NOTHING_READABLE, locked="invalid")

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


def test_duplicate_key_names_the_line() -> None:
    text = '{\n  "profile": "read_only",\n  "kill_switch": false,\n  "profile": "organize"\n}'
    with pytest.raises(ValueError, match=r"'profile' appears more than once \(again on line 4\)$"):
        parse_json(text)


def test_duplicate_key_without_findable_line_still_says_which() -> None:
    text = '{"profile": "read_only", "\\u0070rofile": "organize"}'
    with pytest.raises(ValueError, match=r"'profile' appears more than once$"):
        parse_json(text)


def test_json_syntax_error_names_line_and_column() -> None:
    with pytest.raises(ValueError, match=r"^line 2, column 3: Expecting ',' delimiter$"):
        parse_json('{"profile": "read_only"\n  "kill_switch": false}')


@pytest.mark.parametrize("constant", ["NaN", "Infinity", "-Infinity"])
def test_parse_json_rejects_non_finite_numbers(constant: str) -> None:
    with pytest.raises(ValueError, match="not allowed"):
        parse_json(f'{{"imap_port": {constant}}}')


# validation_problem


def test_valid_document_has_no_problem() -> None:
    assert validation_problem(full_document()) is None


def test_problem_names_where_and_what() -> None:
    problem = validation_problem(full_document(profile="everything"))
    assert problem == (
        'profile: should be one of "read_only", "organize", "custom", but is "everything"'
    )


def test_problem_at_top_level_has_no_location() -> None:
    assert validation_problem([]) == "should be a section in { }, but is []"


def test_long_values_are_shortened() -> None:
    problem = validation_problem(full_document(profile="x" * 1000))
    assert problem is not None
    assert "..." in problem
    assert len(problem) < 300


@pytest.mark.parametrize(
    ("document", "expected"),
    [
        (
            full_document(profle="custom"),
            "unknown setting 'profle'. Check the spelling against docs/configuration.md",
        ),
        (
            {"schema_version": 1, "kill_switch": False},
            "missing the required setting 'profile'",
        ),
        (
            full_document(kill_switch="false"),
            'kill_switch: should be true or false, without quotes, but is "false"',
        ),
        (
            full_document(account=dict(ACCOUNT, imap_port=1143.0)),
            "account.imap_port: should be a whole number, without quotes or a decimal point, "
            "but is 1143.0",
        ),
        (
            full_document(account=dict(ACCOUNT, bridge_user=5)),
            "account.bridge_user: should be text in double quotes, but is 5",
        ),
        (full_document(schema_version=4), "schema_version: should be one of 1, 2, 3, but is 4"),
        (
            full_document(account=dict(ACCOUNT, imap_port=0)),
            "account.imap_port: should be from 1 to 65535, but is 0",
        ),
        (
            full_document(account=dict(ACCOUNT, bridge_user="")),
            "account.bridge_user: should be 1 to 320 characters long",
        ),
        (
            full_document(move={"blocked_folders": ["a", "a"]}),
            "move.blocked_folders: lists the same entry more than once",
        ),
        (
            full_document(move={"blocked_folders": [str(n) for n in range(201)]}),
            "move.blocked_folders: has more than 200 entries",
        ),
        (
            full_document(account=dict(ACCOUNT, keychain_service="bad name!")),
            "account.keychain_service: has characters that aren't allowed. "
            "Use letters, digits, dots, dashes, or underscores",
        ),
    ],
)
def test_problems_are_in_plain_language(document: Any, expected: str) -> None:
    assert validation_problem(document) == expected


def test_unrecognized_rule_falls_back_to_validator_message() -> None:
    error = SimpleNamespace(validator="multipleOf", validator_value=2, instance=3, message="nope")
    assert _plain_error(error) == "nope"


def test_several_missing_settings_are_named_once() -> None:
    assert validation_problem({"schema_version": 1}) == (
        "missing the required settings 'kill_switch', 'profile'"
    )


def test_every_problem_is_listed() -> None:
    document = full_document(profile="readonly", kill_switch=0, schema_version=4)
    assert validation_problem(document) == (
        "3 problems:\n"
        "- kill_switch: should be true or false, without quotes, but is 0\n"
        '- profile: should be one of "read_only", "organize", "custom", but is "readonly"\n'
        "- schema_version: should be one of 1, 2, 3, but is 4"
    )


def test_long_problem_lists_are_capped() -> None:
    document = full_document(
        profile="x", kill_switch=0, schema_version=4, a=1, tools={"set_flags": 1}, activity=1
    )
    problem = validation_problem(document)
    assert problem is not None
    lines = problem.split("\n")
    assert lines[0] == "6 problems:"
    assert len(lines) == 1 + MAX_PROBLEMS_SHOWN + 1
    assert lines[-1] == "- and 1 more"


def test_text_checks_are_skipped_when_account_has_schema_errors() -> None:
    document = full_document(account=dict(ACCOUNT, imap_port=0, bridge_user="a\nb"))
    assert validation_problem(document) == "account.imap_port: should be from 1 to 65535, but is 0"


def test_text_checks_are_added_to_other_problems() -> None:
    document = full_document(profile="x", account=dict(ACCOUNT, bridge_user="a\nb"))
    problem = validation_problem(document)
    assert problem is not None
    assert problem.startswith("2 problems:")
    assert "account.bridge_user: contains a control character or line break" in problem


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
        full_document(schema_version=4),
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
    bad = replace(DEFAULT_SETTINGS, account=replace(Account(**ACCOUNT), imap_host="10.0.0.1"))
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


# Hostile content in problem messages (security review of the messages)


@pytest.mark.parametrize("value", ["\ud800", "x\x7f\u202e\x9b2J", "\x1b[2J"])
def test_echoed_values_are_escaped_and_encodable(tmp_path: Path, value: str) -> None:
    text = json.dumps(full_document(profile=value))
    problem = load(write(tmp_path / "settings.json", text)).problem
    assert problem is not None
    problem.encode("utf-8")
    assert all(char == "\n" or char.isprintable() for char in problem)


def test_unencodable_problem_from_any_path_is_made_safe(tmp_path: Path) -> None:
    text = '{"\\ud800": 1, "\\ud800": 2}'
    problem = load(write(tmp_path / "settings.json", text)).problem
    assert problem is not None
    problem.encode("utf-8")
    assert "appears more than once" in problem


def test_safe_message_caps_length() -> None:
    assert safe_message("a" * 5000) == "a" * MAX_MESSAGE_CHARS + "..."
    assert safe_message("line one\nline two") == "line one\nline two"
    assert safe_message("x\ud800") == "x\\ud800"


def test_many_unknown_settings_are_capped(tmp_path: Path) -> None:
    document = full_document(**{f"extra{n:04}": 1 for n in range(4000)})
    problem = load(write_json(tmp_path / "settings.json", document)).problem
    assert problem is not None
    assert "unknown settings 'extra0000', 'extra0001'" in problem
    assert "and 3995 more" in problem
    assert len(problem) <= MAX_MESSAGE_CHARS + 3


def test_long_duplicate_key_is_shortened() -> None:
    key = "k" * 30000
    with pytest.raises(ValueError, match="appears more than once") as caught:
        parse_json(f'{{"{key}": 1, "{key}": 2}}')
    assert len(str(caught.value)) < 400


def test_many_identical_errors_are_fast(tmp_path: Path) -> None:
    """Checking errors grows linearly with their number, not quadratically.

    Compares two sizes on the same machine instead of a fixed time limit,
    which failed on busy CI runners. Linear is about 10x for 10x the input;
    quadratic would be about 100x.
    """

    def fastest_load(count: int) -> float:
        text = '{"schema_version":1,"kill_switch":false,"profile":"read_only",'
        text += '"move":{"blocked_folders":[' + ",".join(["1"] * count) + "]}}"
        path = write(tmp_path / f"settings-{count}.json", text)
        times = []
        for _ in range(3):
            started = time.perf_counter()
            loaded = load(path)
            times.append(time.perf_counter() - started)
            assert loaded.settings.locked == "invalid"
        return min(times)

    small, large = fastest_load(3000), fastest_load(30000)
    assert large < 40 * small + 0.05


def test_duplicate_in_nested_sections_lists_every_line() -> None:
    text = '{"activity": {"x": 1},\n"move": {"x": 1,\n\n"x": 2}}'
    with pytest.raises(ValueError, match=r"\(it's written on lines 1, 2, 4\)$"):
        parse_json(text)


def test_duplicate_written_many_times_caps_the_line_list() -> None:
    text = "{" + ",\n".join('"x": 1' for _ in range(8)) + "}"
    with pytest.raises(ValueError, match=r"lines 1, 2, 3, 4, 5, and more\)$"):
        parse_json(text)


def test_list_positions_sort_as_numbers() -> None:
    folders = [str(n) for n in range(11)]
    folders[2] = ""
    folders[10] = ""
    problem = validation_problem(full_document(move={"blocked_folders": folders}))
    assert problem is not None
    assert problem.index("blocked_folders.2:") < problem.index("blocked_folders.10:")


def test_huge_number_gets_a_plain_message() -> None:
    with pytest.raises(ValueError, match=r"^a number in the file is far too long$"):
        parse_json('{"imap_port": ' + "9" * 5000 + "}")


# Lone surrogates: half of a UTF-16 pair written as a \u escape isn't text.


@pytest.mark.parametrize(
    "document",
    [
        full_document(_about="note \ud800"),
        full_document(**{"\udc00x": 1}),
        full_document(move={"blocked_folders": ["Folders/\udbff"]}),
        full_document(account={**ACCOUNT, "bridge_user": "user\ud800@example.test"}),
    ],
    ids=["value", "key", "list-item", "account"],
)
def test_lone_surrogate_escape_locks(tmp_path: Path, document: dict[str, Any]) -> None:
    path = write_json(tmp_path / "settings.json", document)
    assert "\\ud" in path.read_text()  # json.dumps writes it as an escape
    loaded = load(path)
    assert loaded.problem == LONE_SURROGATE_PROBLEM
    assert loaded.settings.locked == "invalid"


def test_paired_surrogate_escape_is_one_character(tmp_path: Path) -> None:
    path = write(
        tmp_path / "settings.json",
        '{"schema_version": 1, "kill_switch": false, "profile": "read_only",'
        ' "_about": "\\ud83d\\udceb"}',
    )
    assert load(path).valid


def test_lone_surrogate_elsewhere_keeps_a_valid_account(tmp_path: Path) -> None:
    path = write_json(tmp_path / "settings.json", full_document(_about="\ud800"))
    assert load(path).settings.account == Account(**ACCOUNT)


def test_lone_surrogate_in_bridge_user_drops_the_account(tmp_path: Path) -> None:
    account = {**ACCOUNT, "bridge_user": "user\ud800@example.test"}
    path = write_json(tmp_path / "settings.json", full_document(account=account))
    assert load(path).settings.account is None


def test_save_refuses_a_lone_surrogate(tmp_path: Path) -> None:
    account = Account("user\ud800@example.test", "127.0.0.1", 1143, "starttls")
    with pytest.raises(SettingsError, match="half of a character pair"):
        save(tmp_path / "settings.json", Settings(account=account))
    assert not (tmp_path / "settings.json").exists()


def test_has_lone_surrogate_walks_deep_documents_without_recursion() -> None:
    deep: Any = "\udfff"
    for _ in range(50000):
        deep = [deep]
    assert has_lone_surrogate(deep)
    assert not has_lone_surrogate({"a": [1, True, None, {"b": "\U0001f4eb"}]})


def test_a_stuck_writer_makes_others_give_up_not_wait_forever(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import fcntl  # noqa: PLC0415
    import os  # noqa: PLC0415

    from bridge_mail_mcp import settings  # noqa: PLC0415

    monkeypatch.setattr(settings, "SETTINGS_LOCK_SECONDS", 0.2)
    path = tmp_path / "settings.json"
    path.parent.mkdir(exist_ok=True)
    held = os.open(path.with_name(settings.LOCK_FILE_NAME), os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(held, fcntl.LOCK_EX)
        with (
            pytest.raises(settings.SettingsError, match="didn't finish within"),
            settings.settings_lock(path),
        ):
            pass
    finally:
        os.close(held)


# Private folders (decision 0029)

READ_SECTION = {
    "mode": "all_except",
    "hidden_folders": ["Folders/Personal"],
    "readable_folders": ["INBOX"],
}
REMOTE_SECTION = {"enabled": False, "allowed_subjects": [], "max_profile": "read_only"}


def test_a_read_section_is_read() -> None:
    loaded = from_document(full_document(schema_version=3, read=READ_SECTION))
    assert loaded.read == Read(
        mode="all_except", hidden_folders=("Folders/Personal",), readable_folders=("INBOX",)
    )
    assert from_document(full_document()).read is None
    only_mode = from_document(full_document(schema_version=3, read={"mode": "only"}))
    assert only_mode.read == NOTHING_READABLE


@pytest.mark.parametrize(
    ("overrides", "problem"),
    [
        (
            {"read": READ_SECTION},
            "schema_version: should be 3, because the file has a read section",
        ),
        (
            {"schema_version": 2, "read": READ_SECTION, "remote": REMOTE_SECTION},
            "schema_version: should be 3, because the file has a read section",
        ),
        (
            {"schema_version": 3, "remote": REMOTE_SECTION},
            "schema_version: should be 2, because the file has a remote section",
        ),
        ({"schema_version": 3, "read": {}}, "read: missing the required setting 'mode'"),
        (
            {"schema_version": 3, "read": {"mode": "some"}},
            'read.mode: should be one of "all", "all_except", "only", but is "some"',
        ),
        (
            {"schema_version": 3, "read": {"mode": "only", "readable_folders": ["A", "A"]}},
            "read.readable_folders: lists the same entry more than once",
        ),
        (
            {"schema_version": 3, "read": {"mode": "all", "hidden": []}},
            "read: unknown setting 'hidden'. Check the spelling against docs/configuration.md",
        ),
    ],
)
def test_read_section_rules(overrides: dict[str, Any], problem: str) -> None:
    assert validation_problem(full_document(**overrides)) == problem


def test_version_3_needs_no_read_section() -> None:
    assert validation_problem(full_document(schema_version=3)) is None
    assert (
        validation_problem(
            full_document(schema_version=3, read=READ_SECTION, remote=REMOTE_SECTION)
        )
        is None
    )


def test_a_read_section_is_saved_as_version_3(tmp_path: Path) -> None:
    path = tmp_path / "settings.json"
    read = Read(mode="only", hidden_folders=("Folders/Personal",), readable_folders=("Work",))
    save(path, replace(DEFAULT_SETTINGS, read=read))
    document = json.loads(path.read_text("utf-8"))
    assert document["schema_version"] == 3
    assert document["read"] == {
        "mode": "only",
        "hidden_folders": ["Folders/Personal"],
        "readable_folders": ["Work"],
    }
    assert load(path).settings.read == read
    save(path, replace(DEFAULT_SETTINGS, read=None))
    assert json.loads(path.read_text("utf-8"))["schema_version"] == 1


@pytest.mark.parametrize(
    ("content", "kept"),
    [
        # Valid on its own: kept.
        (
            {
                "schema_version": 3,
                "kill_switch": "no",
                "profile": "read_only",
                "read": READ_SECTION,
            },
            Read(
                mode="all_except", hidden_folders=("Folders/Personal",), readable_folders=("INBOX",)
            ),
        ),
        # The file said nothing about folders: every folder, as before.
        ({"schema_version": 1, "kill_switch": "no", "profile": "read_only"}, None),
        # A broken read section can't be told.
        (
            {
                "schema_version": 3,
                "kill_switch": False,
                "profile": "read_only",
                "read": {"mode": 1},
            },
            NOTHING_READABLE,
        ),
        (
            {"schema_version": 3, "kill_switch": False, "profile": "read_only", "read": []},
            NOTHING_READABLE,
        ),
        ({"schema_version": 2, "kill_switch": "no", "profile": "read_only"}, None),
        # A hint that the file had a read section: what it said can't be told.
        (
            {"schema_version": 3, "kill_switch": "no", "profile": "read_only"},
            NOTHING_READABLE,
        ),
        (
            {
                "schema_version": 3,
                "kill_switch": False,
                "profile": "read_only",
                "Read": {"mode": "all_except", "hidden_folders": ["Folders/Personal"]},
            },
            NOTHING_READABLE,
        ),
        (
            {
                "schema_version": 1,
                "kill_switch": False,
                "profile": "read_only",
                "raed": {"mode": "only"},
            },
            NOTHING_READABLE,
        ),
        ({"schema_version": True, "kill_switch": False, "profile": "read_only"}, NOTHING_READABLE),
        ({"schema_version": "1", "kill_switch": False, "profile": "read_only"}, NOTHING_READABLE),
        ({"kill_switch": False, "profile": "read_only"}, NOTHING_READABLE),
        # A file that isn't an object can't say anything.
        ([], NOTHING_READABLE),
    ],
)
def test_an_invalid_file_keeps_its_read_section_only_when_it_can_be_told(
    tmp_path: Path, content: Any, kept: Read | None
) -> None:
    loaded = load(write_json(tmp_path / "settings.json", content))
    assert loaded.settings.locked == "invalid"
    assert loaded.settings.read == kept


def test_a_file_that_isnt_json_makes_nothing_readable(tmp_path: Path) -> None:
    loaded = load(write(tmp_path / "settings.json", '{"read": {"mode": "all"}'))
    assert loaded.settings.read == NOTHING_READABLE


def test_a_missing_file_says_nothing_about_folders(tmp_path: Path) -> None:
    assert load(tmp_path / "settings.json").settings.read is None


def test_a_lone_surrogate_in_the_read_section_makes_nothing_readable(tmp_path: Path) -> None:
    document = {
        "schema_version": 3,
        "kill_switch": False,
        "profile": "read_only",
        "read": {"mode": "all_except", "hidden_folders": ["\ud800"]},
    }
    loaded = load(write_json(tmp_path / "settings.json", document))
    assert loaded.settings.locked == "invalid"
    assert loaded.settings.read == NOTHING_READABLE


def test_a_read_section_that_cant_be_checked_makes_nothing_readable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(_document: Any) -> None:
        raise RecursionError

    monkeypatch.setattr(settings_module, "_read_kept", broken)
    loaded = load(write_json(tmp_path / "settings.json", {"schema_version": 1}))
    assert loaded.settings.read == NOTHING_READABLE
