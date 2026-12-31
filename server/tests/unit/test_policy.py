from dataclasses import replace
from typing import Any

import pytest

from bridge_mail_mcp import policy
from bridge_mail_mcp.context import LOCAL_STDIO
from bridge_mail_mcp.policy import (
    READ_ONLY_TOOLS,
    SHIPPED_TOOLS,
    Refusal,
    allowed_tools,
    can_read,
    check_call,
    check_flag_change,
    check_move_destination,
    clamp_limit,
    is_always_blocked_name,
    normalize_flags,
    private_folders,
    required_permissions,
)
from bridge_mail_mcp.settings import DEFAULT_SETTINGS, Read, Settings

READ_ONLY = DEFAULT_SETTINGS
ORGANIZE = replace(DEFAULT_SETTINGS, profile="organize")
PAUSED = replace(ORGANIZE, kill_switch=True)


def custom(*tools: str) -> Settings:
    return replace(DEFAULT_SETTINGS, profile="custom", enabled_tools=frozenset(tools))


# allowed_tools


def test_read_only_allows_only_read_tools() -> None:
    assert allowed_tools(READ_ONLY, LOCAL_STDIO) == READ_ONLY_TOOLS


def test_organize_allows_every_shipped_tool() -> None:
    assert allowed_tools(ORGANIZE, LOCAL_STDIO) == SHIPPED_TOOLS


def test_paused_allows_nothing() -> None:
    assert allowed_tools(PAUSED, LOCAL_STDIO) == frozenset()


def test_a_closed_app_allows_nothing() -> None:
    closed = replace(ORGANIZE, app_closed=True)
    assert allowed_tools(closed, LOCAL_STDIO) == frozenset()
    assert check_call(closed, "get_permissions", {}, LOCAL_STDIO) == Refusal(
        "app_not_running", policy.APP_NOT_RUNNING
    )


def test_the_pause_is_named_before_the_closed_app() -> None:
    both = replace(PAUSED, app_closed=True)
    assert check_call(both, "search", {}, LOCAL_STDIO) == Refusal("paused", policy.PAUSED)


def test_custom_adds_only_enabled_write_tools() -> None:
    assert allowed_tools(custom("create_draft"), LOCAL_STDIO) == READ_ONLY_TOOLS | {"create_draft"}


def test_custom_never_enables_unshipped_or_unknown_tools() -> None:
    allowed = allowed_tools(
        custom("download_attachment", "delete_message", "send_mail"), LOCAL_STDIO
    )
    assert allowed == READ_ONLY_TOOLS


# required_permissions


def test_plain_read_needs_only_the_tool() -> None:
    assert required_permissions("read_message", {}) == {"read_message"}
    assert required_permissions("read_thread", {"mark_as_read": False}) == {"read_thread"}


@pytest.mark.parametrize("tool", ["read_message", "read_thread"])
def test_mark_as_read_needs_set_flags(tool: str) -> None:
    assert required_permissions(tool, {"mark_as_read": True}) == {tool, "set_flags"}


def test_mark_as_read_on_other_tools_is_ignored() -> None:
    assert required_permissions("search", {"mark_as_read": True}) == {"search"}


@pytest.mark.parametrize("value", ["true", 1, 0, None, [], {}])
def test_mark_as_read_must_be_a_real_boolean(value: Any) -> None:
    with pytest.raises(TypeError):
        required_permissions("read_message", {"mark_as_read": value})


# check_call


def test_kill_switch_wins_over_everything() -> None:
    refusal = check_call(PAUSED, "read_message", {"mark_as_read": "bad"}, LOCAL_STDIO)
    assert refusal == Refusal("paused", policy.PAUSED)
    assert check_call(PAUSED, "no_such_tool", {}, LOCAL_STDIO) == Refusal("paused", policy.PAUSED)


def test_unknown_tool_is_refused() -> None:
    refusal = check_call(ORGANIZE, "delete_message", {}, LOCAL_STDIO)
    assert refusal is not None
    assert refusal.code == "unknown_tool"


def test_unshipped_tool_is_refused_even_when_switched_on() -> None:
    refusal = check_call(custom("download_attachment"), "download_attachment", {}, LOCAL_STDIO)
    assert refusal is not None
    assert refusal.code == "unknown_tool"


def test_bad_mark_as_read_is_refused() -> None:
    refusal = check_call(ORGANIZE, "read_message", {"mark_as_read": "true"}, LOCAL_STDIO)
    assert refusal == Refusal("bad_argument", policy.MARK_AS_READ_NOT_BOOLEAN)


def test_allowed_call_passes() -> None:
    assert check_call(READ_ONLY, "search", {}, LOCAL_STDIO) is None
    assert check_call(ORGANIZE, "read_message", {"mark_as_read": True}, LOCAL_STDIO) is None
    assert (
        check_call(custom("set_flags"), "read_thread", {"mark_as_read": True}, LOCAL_STDIO) is None
    )


def test_write_tool_refused_in_read_only() -> None:
    refusal = check_call(READ_ONLY, "move_message", {}, LOCAL_STDIO)
    assert refusal is not None
    assert refusal.code == "not_allowed"
    assert "(read_only)" in refusal.message


@pytest.mark.parametrize("settings", [READ_ONLY, custom(), custom("create_draft")])
def test_mark_as_read_refused_without_set_flags(settings: Settings) -> None:
    refusal = check_call(settings, "read_message", {"mark_as_read": True}, LOCAL_STDIO)
    assert refusal == Refusal("mark_as_read_not_allowed", policy.MARK_AS_READ_NOT_ALLOWED)


# check_move_destination


@pytest.mark.parametrize("flag", ["\\Trash", "\\Junk", "\\TRASH", "\\junk"])
def test_special_use_trash_and_junk_are_blocked(flag: str) -> None:
    refusal = check_move_destination("Archive Of Things", ["\\HasNoChildren", flag], [])
    assert refusal == Refusal("trash_or_spam", policy.TRASH_OR_SPAM)


@pytest.mark.parametrize(
    "name",
    [
        "Trash",
        "trash",
        "TRASH",
        " Spam ",
        "Spam/",
        "Junk",
        "Folders/Trash",
        "INBOX.Spam",
        "Deleted Items",
        "\uff34rash",
    ],
)
def test_trash_and_spam_names_are_blocked(name: str) -> None:
    refusal = check_move_destination(name, [], [])
    assert refusal == Refusal("trash_or_spam", policy.TRASH_OR_SPAM)


def test_user_blocked_folder_is_refused_case_insensitively() -> None:
    refusal = check_move_destination("folders/taxes", [], ["Folders/Taxes"])
    assert refusal == Refusal("folder_blocked", policy.FOLDER_BLOCKED)


def test_ordinary_folder_is_allowed() -> None:
    assert (
        check_move_destination("Folders/Receipts", ["\\HasNoChildren"], ["Folders/Taxes"]) is None
    )
    assert check_move_destination("Archive", ["\\Archive"], []) is None


def test_always_blocked_names() -> None:
    assert is_always_blocked_name("Spam")
    assert is_always_blocked_name("Folders/trash")
    assert not is_always_blocked_name("Folders/Taxes")


# flags


def test_flags_are_canonicalized_and_deduplicated() -> None:
    assert normalize_flags(["\\seen", "\\SEEN", "\\Flagged"]) == ("\\Seen", "\\Flagged")


@pytest.mark.parametrize("flag", ["\\Deleted", "\\Draft", "\\Answered", "$Label1", "Seen", 7])
def test_other_flags_are_refused(flag: Any) -> None:
    assert normalize_flags([flag]) == Refusal("flag_not_allowed", policy.ONLY_SEEN_AND_FLAGGED)


def test_flag_change_ok() -> None:
    assert check_flag_change(["\\Seen"], ["\\flagged"]) == (("\\Seen",), ("\\Flagged",))


def test_flag_change_refuses_bad_add_or_remove() -> None:
    assert isinstance(check_flag_change(["\\Deleted"], []), Refusal)
    assert isinstance(check_flag_change([], ["\\Deleted"]), Refusal)


def test_flag_change_needs_something() -> None:
    assert check_flag_change([], []) == Refusal("no_flags", policy.NO_FLAGS_GIVEN)


# limits


@pytest.mark.parametrize(
    ("value", "expected"),
    [(None, 25), (1, 1), (25, 25), (200, 200), (0, 1), (-5, 1), (201, 200), (10**9, 200)],
)
def test_limit_is_clamped(value: Any, expected: int) -> None:
    assert clamp_limit(value) == expected


def test_limit_default_can_vary() -> None:
    assert clamp_limit(None, default=50) == 50


@pytest.mark.parametrize("value", [True, "10", 2.5])
def test_limit_wrong_type_is_refused(value: Any) -> None:
    assert clamp_limit(value) == Refusal("bad_argument", policy.LIMIT_NOT_NUMBER)


# Security review hardening (F4 to F6)


@pytest.mark.parametrize("key", ["Mark_As_Read", "markAsRead", "mark-as-read", "MARK_AS_READ"])
@pytest.mark.parametrize("tool", ["read_message", "read_thread"])
def test_mark_as_read_lookalike_keys_are_refused(tool: str, key: str) -> None:
    refusal = check_call(READ_ONLY, tool, {key: True}, LOCAL_STDIO)
    assert refusal is not None
    assert refusal.code == "bad_argument"
    assert key in refusal.message
    with pytest.raises(TypeError):
        required_permissions(tool, {key: True})


def test_non_mapping_arguments_are_refused() -> None:
    refusal = check_call(ORGANIZE, "read_message", [("mark_as_read", True)], LOCAL_STDIO)  # type: ignore[arg-type]
    assert refusal == Refusal("bad_argument", policy.ARGUMENTS_NOT_OBJECT)


@pytest.mark.parametrize("bad", ["\\Trash", b"\\Trash"])
def test_special_use_must_not_be_a_single_string(bad: Any) -> None:
    with pytest.raises(TypeError):
        check_move_destination("Papierkorb", bad, [])


def test_special_use_must_hold_strings() -> None:
    with pytest.raises(TypeError):
        check_move_destination("Papierkorb", [b"\\Trash"], [])  # type: ignore[list-item]


def test_blocked_folders_must_not_be_a_single_string() -> None:
    with pytest.raises(TypeError):
        check_move_destination("Folders/Taxes", [], "Folders/Taxes")


def test_special_use_with_stray_spaces_is_still_blocked() -> None:
    refusal = check_move_destination("Papierkorb", ["\\Trash "], [])
    assert refusal is not None
    assert refusal.code == "trash_or_spam"


@pytest.mark.parametrize(
    "name", ["Trash\x00", "Trash\r\nA1 UID STORE 1 +FLAGS (\\Deleted)", "A\x7f"]
)
def test_control_characters_in_destination_are_refused(name: str) -> None:
    refusal = check_move_destination(name, [], [])
    assert refusal == Refusal("bad_folder", policy.FOLDER_NAME_CONTROL)


@pytest.mark.parametrize("name", ["Trash/Old", "Spam.2024", "Folders/Junk/Sub"])
def test_any_blocked_path_segment_is_refused(name: str) -> None:
    refusal = check_move_destination(name, [], [])
    assert refusal is not None
    assert refusal.code == "trash_or_spam"
    assert is_always_blocked_name(name)


def test_children_of_a_user_blocked_folder_are_refused() -> None:
    refusal = check_move_destination("Folders/Taxes/2024", [], ["Folders/Taxes"])
    assert refusal is not None
    assert refusal.code == "folder_blocked"
    assert check_move_destination("Folders/Taxes2024", [], ["Folders/Taxes"]) is None


@pytest.mark.parametrize("flags", ["\\Seen", b"\\Seen"])
def test_flags_given_as_a_single_string_are_refused(flags: Any) -> None:
    assert isinstance(normalize_flags(flags), Refusal)


def test_every_refusal_code_is_a_fixed_word() -> None:
    """Codes reach activity.db's reason column, so none may be built from input."""
    import ast  # noqa: PLC0415 - only this test needs it
    import inspect  # noqa: PLC0415
    import re  # noqa: PLC0415

    tree = ast.parse(inspect.getsource(policy))
    calls = [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.Call) and getattr(node.func, "id", None) == "Refusal"
    ]
    assert len(calls) > 10
    for call in calls:
        code = call.args[0] if call.args else None
        assert isinstance(code, ast.Constant), ast.unparse(call)
        assert isinstance(code.value, str), ast.unparse(call)
        assert re.fullmatch(r"[a-z][a-z_]{0,39}", code.value), code.value


# Private folders (decision 0029)

_EXCEPT = Read(mode="all_except", hidden_folders=("Folders/Personal", "Archive"))
_ONLY = Read(mode="only", readable_folders=("INBOX", "Folders/Work", "Labels/Receipts", "Starred"))


@pytest.mark.parametrize(
    ("name", "flags"),
    [
        ("INBOX", ()),
        ("Folders/Personal", ()),
        ("All Mail", ("\\all",)),
        ("Labels/Receipts", ()),
        ("Starred", ("\\flagged",)),
    ],
)
def test_without_a_read_section_every_folder_is_readable(name: str, flags: tuple[str, ...]) -> None:
    assert can_read(None, name, flags)
    assert can_read(Read(mode="all", hidden_folders=("Folders/Personal",)), name, flags)


@pytest.mark.parametrize(
    ("name", "flags", "readable"),
    [
        ("INBOX", (), True),
        ("Folders/Work", (), True),
        ("Folders/Personal", (), False),
        ("Folders/Personal/Taxes", (), False),
        ("folders/personal", (), False),
        (" FOLDERS/PERSONAL/ ", (), False),
        ("Folders.Personal", (), False),
        ("Folders/Personalities", (), True),
        ("Archive", ("\\archive",), False),
        ("All Mail", (), False),
        ("Everything", ("\\All",), False),
        ("Starred", (), False),
        ("Favourites", ("\\Flagged",), False),
        ("Labels", ("\\noselect",), False),
        ("Labels/Receipts", (), False),
        ("labels/anything", (), False),
        ("Sent", ("\\sent",), True),
        ("Drafts", ("\\drafts",), True),
    ],
)
def test_all_except(name: str, flags: tuple[str, ...], readable: bool) -> None:
    assert can_read(_EXCEPT, name, flags) is readable


@pytest.mark.parametrize(
    ("name", "flags", "readable"),
    [
        ("INBOX", (), True),
        ("Inbox", (), True),
        ("Folders/Work", (), True),
        ("Folders/Work/Old", (), False),
        ("folders/work", (), False),
        ("Folders/Work/", (), False),
        ("Folders/Private", (), False),
        ("Labels/Receipts", (), True),
        ("Starred", ("\\flagged",), True),
        ("All Mail", ("\\all",), False),
        ("Sent", ("\\sent",), False),
        ("Drafts", ("\\drafts",), False),
    ],
)
def test_only(name: str, flags: tuple[str, ...], readable: bool) -> None:
    assert can_read(_ONLY, name, flags) is readable


def test_all_mail_is_never_readable_when_folders_are_private() -> None:
    chosen = Read(mode="only", readable_folders=("All Mail", "Archive/All Mail"))
    assert not can_read(chosen, "All Mail", ())
    assert not can_read(chosen, "Archive/All Mail", ())


def test_nothing_readable() -> None:
    nothing = Read(mode="only")
    assert not can_read(nothing, "INBOX", ())
    assert private_folders(nothing)
    assert not private_folders(None)
    assert not private_folders(Read(mode="all", readable_folders=("INBOX",)))


def test_inbox_matches_in_ascii_case_only() -> None:
    only = Read(mode="only", readable_folders=("INBOX",))
    assert can_read(only, "inbox", ())
    assert not can_read(only, "\u0131nbox", ())  # dotless i upper-cases to I
