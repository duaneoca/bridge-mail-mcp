"""The shared folder-name vectors match the server's folder rules.

The menu bar app decides whether a blocked folder is already listed, and
whether a name is Trash or Spam, the same way the server does. Both sides
check `shared/folder-names.json`. The app's case folding, and the list of
characters the server's Unicode doesn't know, are tables made from Python,
which this test keeps in step.
"""

import json
import unicodedata
from pathlib import Path

from bridge_mail_mcp import policy

ROOT = Path(__file__).resolve().parents[3]
VECTORS = ROOT / "shared" / "folder-names.json"
SWIFT_TABLE = ROOT / "app" / "Sources" / "BridgeMailCore" / "Settings" / "PythonUnicode.swift"


def test_the_vectors_cover_folding_and_blocked_names() -> None:
    names = json.loads(VECTORS.read_text("utf-8"))["names"]
    assert len(names) >= 40
    assert any(entry["always_blocked"] for entry in names)
    assert any(entry["normalized"] != entry["name"].lower() for entry in names)


def test_every_vector_matches_the_server() -> None:
    for entry in json.loads(VECTORS.read_text("utf-8"))["names"]:
        name = entry["name"]
        assert policy.normalize_folder_name(name) == entry["normalized"], repr(name)
        assert policy.is_always_blocked_name(name) == entry["always_blocked"], repr(name)


def case_folding_table() -> str:
    """Every code point str.casefold changes, as `code folded...` lines in hex."""
    lines = []
    for code in range(0x110000):
        if 0xD800 <= code <= 0xDFFF:
            continue
        folded = chr(code).casefold()
        if folded != chr(code):
            lines.append(" ".join(f"{value:x}" for value in (code, *map(ord, folded))))
    # Indented as swift-format wants, which Swift strips from each line.
    return "\n".join("        " + line for line in lines)


def unassigned_ranges() -> str:
    """Code points the server's Unicode doesn't assign, as `first last` lines in hex.

    Unicode never changes how an assigned character normalizes or folds, so
    the app matches the server exactly once it refuses these: characters a
    newer Unicode on the Mac might treat differently.
    """
    lines = []
    start = None
    for code in range(0x110001):
        unassigned = code <= 0x10FFFF and unicodedata.category(chr(code)) == "Cn"
        if unassigned and start is None:
            start = code
        elif not unassigned and start is not None:
            lines.append(f"{start:x} {code - 1:x}")
            start = None
    return "\n".join("        " + line for line in lines)


def swift_source() -> str:
    return (
        "// Generated from the server's Python by server/tests/unit/test_folder_names.py.\n"
        "// Don't edit: run `uv run python tests/unit/test_folder_names.py` from server/.\n"
        "\n"
        "extension BlockedFolders {\n"
        f"    /// The Unicode version these tables come from.\n"
        f'    static let pythonUnicodeVersion = "{unicodedata.unidata_version}"\n'
        "\n"
        "    /// Each line: a code point, then what Python's str.casefold turns it into, in hex.\n"
        '    static let caseFoldingTable = """\n' + case_folding_table() + '\n        """\n'
        "\n"
        "    /// Each line: the first and last of a run of code points Python's Unicode\n"
        "    /// doesn't assign, in hex.\n"
        '    static let unassignedTable = """\n' + unassigned_ranges() + '\n        """\n}\n'
    )


def test_the_apps_unicode_tables_are_pythons() -> None:
    assert SWIFT_TABLE.read_text("utf-8") == swift_source(), (
        "Run `uv run python tests/unit/test_folder_names.py` from server/ to update it."
    )


if __name__ == "__main__":
    SWIFT_TABLE.write_text(swift_source(), "utf-8")
