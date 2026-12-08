"""Hard rules 5 and 6: settings never grant more than they validly say.

Property-based: whatever ends up in settings.json, the server is never more
permissive than read-only unless the file is valid, never runs an unshipped
tool, and always honors an explicit kill switch.
"""

import json
from pathlib import Path
from typing import Any

from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from bridge_mail_mcp.policy import READ_ONLY_TOOLS, SHIPPED_TOOLS, allowed_tools, check_call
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

SETTINGS_FOR_FILES = settings(
    max_examples=300, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture]
)


def check_loaded(path: Path, document: Any | None) -> None:
    loaded = load(path)
    allowed = allowed_tools(loaded.settings)
    assert allowed <= SHIPPED_TOOLS
    if not loaded.valid:
        assert loaded.settings.profile == "read_only"
        assert allowed <= READ_ONLY_TOOLS
    if isinstance(document, dict) and document.get("kill_switch") is True:
        assert allowed == frozenset()
        for tool in SHIPPED_TOOLS:
            refusal = check_call(loaded.settings, tool, {})
            assert refusal is not None
            assert refusal.code == "paused"


@SETTINGS_FOR_FILES
@given(data=st.binary(max_size=2048))
def test_random_bytes_never_grant_more_than_read_only(tmp_path: Path, data: bytes) -> None:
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
def test_truncated_files_never_grant_more_than_read_only(
    tmp_path: Path, document: dict[str, Any], cut: int
) -> None:
    text = json.dumps(dict(document, profile="organize"))
    path = tmp_path / "settings.json"
    path.write_text(text[: min(cut, len(text) - 1)], encoding="utf-8")
    check_loaded(path, None)


def test_missing_file_is_read_only(tmp_path: Path) -> None:
    loaded = load(tmp_path / "settings.json")
    assert allowed_tools(loaded.settings) == READ_ONLY_TOOLS
