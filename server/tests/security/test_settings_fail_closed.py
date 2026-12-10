"""Hard rules 5 and 6: settings never grant more than they validly say.

Property-based: whatever ends up in settings.json, every tool refuses unless
the file is valid, the server never runs an unshipped tool, and a valid kill
switch always stops everything.

The mutation tests start from valid documents and judge validity with
`strictly_valid` below, written by hand from the schema rather than by calling
the code under test.
"""

import json
import re
from pathlib import Path
from typing import Any

from hypothesis import HealthCheck, event, given, settings
from hypothesis import strategies as st

from bridge_mail_mcp.context import LOCAL_STDIO, CallContext
from bridge_mail_mcp.policy import (
    READ_ONLY_TOOLS,
    SHIPPED_TOOLS,
    WRITE_TOOLS,
    allowed_tools,
    check_call,
)
from bridge_mail_mcp.settings import load

PROFILES = st.sampled_from(["read_only", "organize", "custom", "Organize", "admin", "", None])
JSON_SCALARS = st.none() | st.booleans() | st.integers() | st.text(max_size=20)
JSON_VALUES = st.recursive(
    JSON_SCALARS,
    lambda children: (
        st.lists(children, max_size=4) | st.dictionaries(st.text(max_size=12), children, max_size=4)
    ),
    max_leaves=12,
)
TOOL_NAMES = st.sampled_from(
    ["create_draft", "move_message", "set_flags", "download_attachment", "delete", "send"]
)

PLAUSIBLE_DOCUMENTS = st.fixed_dictionaries(
    {},
    optional={
        "schema_version": st.sampled_from([1, 2, "1", None]),
        "kill_switch": st.sampled_from([True, False, 1, 0, "true", None]),
        "profile": PROFILES,
        "tools": st.dictionaries(TOOL_NAMES, JSON_SCALARS, max_size=6),
        "move": st.dictionaries(st.sampled_from(["blocked_folders", "x"]), JSON_VALUES),
        "activity": st.dictionaries(st.sampled_from(["include_subjects", "x"]), JSON_VALUES),
        "extra": JSON_VALUES,
    },
)

# Valid documents, built from the schema's rules.

FOLDER_NAMES = st.text(min_size=1, max_size=30)
VALID_ACCOUNTS = st.fixed_dictionaries(
    {
        "bridge_user": st.from_regex(r"[a-z]{1,10}@example\.test", fullmatch=True),
        "imap_host": st.sampled_from(["127.0.0.1", "::1"]),
        "imap_port": st.integers(min_value=1, max_value=65535),
        "imap_security": st.sampled_from(["starttls", "ssl"]),
        "keychain_service": st.from_regex(r"[A-Za-z0-9_.-]{1,64}", fullmatch=True),
    }
)
VALID_DOCUMENTS = st.fixed_dictionaries(
    {
        "schema_version": st.just(1),
        "kill_switch": st.booleans(),
        "profile": st.sampled_from(["read_only", "organize", "custom"]),
    },
    optional={
        "_about": st.text(max_size=50),
        "tools": st.dictionaries(
            st.sampled_from(["create_draft", "move_message", "set_flags", "download_attachment"]),
            st.booleans(),
        ),
        "account": VALID_ACCOUNTS,
        "move": st.fixed_dictionaries(
            {}, optional={"blocked_folders": st.lists(FOLDER_NAMES, max_size=5, unique=True)}
        ),
        "activity": st.fixed_dictionaries({}, optional={"include_subjects": st.booleans()}),
    },
)
WRONG_VALUES: st.SearchStrategy[Any] = st.sampled_from(
    [None, 0, 1, 1.0, 1143.0, "1", "true", "organize", True, False, [], {}, "x\n", 70000]
)


@st.composite
def mutated_documents(draw: st.DrawFn) -> tuple[dict[str, Any], bool]:
    """A valid document with zero or one change. Returns it and whether it changed."""
    document: dict[str, Any] = draw(VALID_DOCUMENTS)
    kind = draw(st.sampled_from(["none", "top", "tool", "account", "delete", "extra"]))
    if kind == "top":
        document[draw(st.sampled_from(["_about", "schema_version", "kill_switch", "profile"]))] = (
            draw(WRONG_VALUES)
        )
    elif kind == "tool":
        tools = dict(document.get("tools", {}))
        tools[draw(st.sampled_from([*sorted(WRITE_TOOLS), "delete", "send"]))] = draw(WRONG_VALUES)
        document["tools"] = tools
    elif kind == "account":
        account: dict[str, Any] = dict(draw(VALID_ACCOUNTS))
        account[draw(st.sampled_from(sorted(account)))] = draw(WRONG_VALUES)
        document["account"] = account
    elif kind == "delete":
        del document[draw(st.sampled_from(["schema_version", "kill_switch", "profile"]))]
    elif kind == "extra":
        document[draw(st.sampled_from(["remote", "Profile", "kill-switch"]))] = True
    return document, kind != "none"


def _is_int(value: Any) -> bool:
    return type(value) is int


def _account_ok(account: Any) -> bool:
    keys = {"bridge_user", "imap_host", "imap_port", "imap_security", "keychain_service"}
    if not isinstance(account, dict) or set(account) != keys:
        return False
    user, service = account["bridge_user"], account["keychain_service"]
    return (
        isinstance(user, str)
        and 1 <= len(user) <= 320
        and not re.search(r"[\x00-\x1f\x7f]", user)
        and account["imap_host"] in ("127.0.0.1", "::1")
        and _is_int(account["imap_port"])
        and 1 <= account["imap_port"] <= 65535
        and account["imap_security"] in ("starttls", "ssl")
        and isinstance(service, str)
        and re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", service) is not None
    )


def strictly_valid(document: Any) -> bool:  # noqa: PLR0911 - one rule per return
    """Hand-written copy of the schema's rules, independent of the code under test."""
    allowed = {"_about", "schema_version", "kill_switch", "profile"}
    allowed |= {"tools", "account", "move", "activity"}
    if not isinstance(document, dict) or not set(document) <= allowed:
        return False
    if not isinstance(document.get("_about", ""), str) or len(document.get("_about", "")) > 1000:
        return False
    if not _is_int(document.get("schema_version")) or document["schema_version"] != 1:
        return False
    if type(document.get("kill_switch")) is not bool:
        return False
    if document.get("profile") not in ("read_only", "organize", "custom"):
        return False
    tools = document.get("tools", {})
    tool_names = {*WRITE_TOOLS, "download_attachment"}
    if not set(tools) <= tool_names or not all(type(v) is bool for v in tools.values()):
        return False
    return "account" not in document or _account_ok(document["account"])


SETTINGS_FOR_FILES = settings(
    max_examples=300, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture]
)


# A remote caller whose token grants every scope: only the settings limit it.
REMOTE = CallContext(
    transport="http", caller="auth0|1", scopes=frozenset({"mail:read", "mail:organize"})
)
CALLERS = (LOCAL_STDIO, REMOTE)


def assert_everything_refused(loaded: Any, code: str) -> None:
    for caller in CALLERS:
        assert allowed_tools(loaded.settings, caller) == frozenset()
        for tool in SHIPPED_TOOLS:
            refusal = check_call(loaded.settings, tool, {"mark_as_read": False}, caller)
            assert refusal is not None
            assert refusal.code == code


def check_loaded(path: Path, document: Any | None) -> None:
    loaded = load(path)
    assert allowed_tools(loaded.settings, REMOTE) <= allowed_tools(loaded.settings, LOCAL_STDIO)
    assert allowed_tools(loaded.settings, LOCAL_STDIO) <= SHIPPED_TOOLS
    if not loaded.valid:
        assert_everything_refused(loaded, "not_set_up" if loaded.missing else "settings_invalid")
    elif isinstance(document, dict) and document.get("kill_switch") is True:
        assert_everything_refused(loaded, "paused")


@SETTINGS_FOR_FILES
@given(data=st.binary(max_size=2048))
def test_random_bytes_always_lock(tmp_path: Path, data: bytes) -> None:
    path = tmp_path / "settings.json"
    path.write_bytes(data)
    check_loaded(path, None)


@SETTINGS_FOR_FILES
@given(document=JSON_VALUES)
def test_random_json_never_grants_more_than_read_only(tmp_path: Path, document: Any) -> None:
    path = tmp_path / "settings.json"
    path.write_text(json.dumps(document), encoding="utf-8")
    check_loaded(path, document)


@SETTINGS_FOR_FILES
@given(document=PLAUSIBLE_DOCUMENTS)
def test_plausible_documents_follow_the_rules(tmp_path: Path, document: dict[str, Any]) -> None:
    path = tmp_path / "settings.json"
    path.write_text(json.dumps(document), encoding="utf-8")
    check_loaded(path, document)


@SETTINGS_FOR_FILES
@given(document=PLAUSIBLE_DOCUMENTS, cut=st.integers(min_value=0, max_value=400))
def test_truncated_files_always_lock(tmp_path: Path, document: dict[str, Any], cut: int) -> None:
    text = json.dumps(dict(document, profile="organize"))
    path = tmp_path / "settings.json"
    path.write_text(text[: min(cut, len(text) - 1)], encoding="utf-8")
    check_loaded(path, None)


def test_missing_file_refuses_everything(tmp_path: Path) -> None:
    loaded = load(tmp_path / "settings.json")
    assert_everything_refused(loaded, "not_set_up")


@SETTINGS_FOR_FILES
@given(case=mutated_documents())
def test_only_strictly_valid_documents_allow_any_tool(
    tmp_path: Path, case: tuple[dict[str, Any], bool]
) -> None:
    document, _changed = case
    valid = strictly_valid(document)
    event("valid" if valid else "invalid")
    path = tmp_path / "settings.json"
    path.write_text(json.dumps(document), encoding="utf-8")
    loaded = load(path)
    assert loaded.valid is valid, (document, loaded.problem)
    allowed = allowed_tools(loaded.settings, LOCAL_STDIO)
    assert allowed <= SHIPPED_TOOLS
    assert "download_attachment" not in loaded.settings.enabled_tools
    if not valid or document["kill_switch"]:
        assert allowed == frozenset()
    elif document["profile"] == "organize":
        assert allowed == SHIPPED_TOOLS
    else:
        assert allowed >= READ_ONLY_TOOLS
    check_loaded(path, document)


def test_mutation_strategy_produces_valid_and_invalid_documents() -> None:
    seen: set[bool] = set()

    @settings(max_examples=200, deadline=None)
    @given(case=mutated_documents())
    def collect(case: tuple[dict[str, Any], bool]) -> None:
        seen.add(strictly_valid(case[0]))

    collect()
    assert seen == {True, False}
