"""The shared settings vectors: Python must reach every verdict in expected.json.

The Swift app runs the same files against its own parser and validator, so
these vectors keep the two settings readers in step (decision 0012).
"""

import json
import re
from pathlib import Path
from typing import Any

import pytest

from bridge_mail_mcp.settings import load, parse_json, validation_problems

VECTORS = Path(__file__).resolve().parents[3] / "shared" / "settings-vectors"
EXPECTED: dict[str, dict[str, Any]] = json.loads((VECTORS / "expected.json").read_text("utf-8"))

_PATH = re.compile(r"^([A-Za-z0-9_.]+): ")
# Plain-language problem text, mapped to the rule names in the vectors' README.
_RULES = [
    ("unknown setting", "unknown_key"),
    ("missing the required", "missing"),
    ("should be one of", "enum"),
    ("should be from", "range"),
    ("characters long", "length"),
    ("same entry more than once", "unique"),
    ("entries", "max_items"),
    ("characters that aren't allowed", "pattern"),
    ("use 1 to 64 letters", "pattern"),
    ("control character", "control_character"),
    ("should be an https:// address", "url"),
    ("because the file has a remote section", "version"),
    ("because the file has a read section", "version"),
    ("can't be true until", "incomplete"),
    ("should be ", "type"),
]


def _rule(text: str) -> str:
    # Drop the echoed value, so text from the file can't look like another rule.
    text = text.split(", but is ", 1)[0]
    for marker, rule in _RULES:
        if marker in text:
            return rule
    raise AssertionError(f"no rule matches the problem {text!r}")


def _schema_problems(raw: bytes) -> list[dict[str, str]]:
    problems = []
    for problem in validation_problems(parse_json(raw.decode("utf-8"))):
        match = _PATH.match(problem)
        path, text = (match.group(1), problem[match.end() :]) if match else ("", problem)
        problems.append({"path": path, "rule": _rule(text)})
    return sorted(problems, key=lambda p: (p["path"], p["rule"]))


def _kind(problem: str) -> str:
    kinds = [
        ("is larger than", "too_large"),
        ("isn't UTF-8", "not_utf8"),
        ("nested too deeply", "too_deep"),
        ("is not allowed", "constant"),
        ("half of a character pair", "lone_surrogate"),
        ("far too long", "number_too_long"),
        ("appears more than once", "duplicate_key"),
        ("isn't valid JSON: line", "syntax"),
    ]
    for marker, kind in kinds:
        if marker in problem:
            return kind
    return "schema"


def _duplicate_lines(problem: str) -> list[int]:
    found = re.search(r"\((?:again on line|it's written on lines) ([0-9, ]+)", problem)
    return [int(n) for n in found.group(1).split(", ")] if found else []


def test_every_vector_has_an_expectation() -> None:
    for folder in ("valid", "invalid"):
        on_disk = {
            path.name for path in (VECTORS / folder).iterdir() if not path.name.startswith(".")
        }
        assert on_disk == set(EXPECTED[folder]), f"{folder}/ and expected.json list different files"


@pytest.mark.parametrize("name", sorted(EXPECTED["valid"]))
def test_valid_vector(name: str) -> None:
    want = EXPECTED["valid"][name]
    loaded = load(VECTORS / "valid" / name)
    assert loaded.problem is None
    settings = loaded.settings
    assert settings.profile == want["profile"]
    assert settings.kill_switch is want["kill_switch"]
    assert sorted(settings.enabled_tools) == want["enabled_tools"]
    assert list(settings.blocked_folders) == want["blocked_folders"]
    assert settings.include_subjects is want["include_subjects"]
    assert (settings.account is not None) is want["has_account"]
    remote = settings.remote
    if want["remote"] is None:
        assert remote is None
    else:
        assert remote is not None
        assert {
            "enabled": remote.enabled,
            "public_url": remote.public_url,
            "issuer": remote.issuer,
            "allowed_subjects": list(remote.allowed_subjects),
            "max_profile": remote.max_profile,
            "port": remote.port,
        } == want["remote"]
    read = settings.read
    if want["read"] is None:
        assert read is None
    else:
        assert read is not None
        assert {
            "mode": read.mode,
            "hidden_folders": list(read.hidden_folders),
            "readable_folders": list(read.readable_folders),
        } == want["read"]


@pytest.mark.parametrize("name", sorted(EXPECTED["invalid"]))
def test_invalid_vector(name: str) -> None:
    want = EXPECTED["invalid"][name]
    path = VECTORS / "invalid" / name
    loaded = load(path)
    assert loaded.problem is not None
    assert loaded.settings.locked == "invalid"
    assert _kind(loaded.problem) == want["kind"]
    if want["kind"] == "syntax":
        assert f"line {want['line']}, column {want['column']}:" in loaded.problem
    if want["kind"] == "duplicate_key":
        assert repr(want["key"]) in loaded.problem
        assert _duplicate_lines(loaded.problem) == want["lines"]
    if want["kind"] == "schema":
        assert _schema_problems(path.read_bytes()) == sorted(
            want["problems"], key=lambda p: (p["path"], p["rule"])
        )
