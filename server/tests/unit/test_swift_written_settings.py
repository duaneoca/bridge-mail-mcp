"""Files the Swift menu bar app wrote: the server must agree with every one.

The Swift test CrossCheckOutput writes them when BRIDGE_MAIL_MCP_SWIFT_OUTPUT
names a folder; the swift CI workflow then runs this test against that folder.
Without the variable these tests are skipped.

- written/*.json: settings the app saved. Each must load as valid, and be
  exactly the bytes the server itself would write for the same settings, so
  the app's file and `_about` note match the server's (decision 0012).
- messages.json: the app's message for every invalid settings vector. Each
  must be the server's message, word for word.
"""

import json
import os
from pathlib import Path

import pytest

from bridge_mail_mcp.settings import load, to_document

_OUTPUT = os.environ.get("BRIDGE_MAIL_MCP_SWIFT_OUTPUT", "")
VECTORS = Path(__file__).resolve().parents[3] / "shared" / "settings-vectors"

pytestmark = pytest.mark.skipif(not _OUTPUT, reason="BRIDGE_MAIL_MCP_SWIFT_OUTPUT is not set")


def _written() -> list[Path]:
    if not _OUTPUT:
        return []
    return sorted((Path(_OUTPUT) / "written").glob("*.json"))


def test_the_app_wrote_files() -> None:
    assert _written(), f"no files in {_OUTPUT}/written"
    assert (Path(_OUTPUT) / "messages.json").is_file()


@pytest.mark.parametrize("path", _written(), ids=lambda path: path.name)
def test_the_server_accepts_and_would_write_the_same_bytes(path: Path) -> None:
    loaded = load(path)
    assert loaded.problem is None
    expected = json.dumps(to_document(loaded.settings), indent=2) + "\n"
    assert path.read_bytes() == expected.encode("utf-8")


def test_the_app_gives_the_servers_message_for_every_invalid_vector() -> None:
    messages = json.loads((Path(_OUTPUT) / "messages.json").read_text("utf-8"))
    names = sorted(path.name for path in (VECTORS / "invalid").iterdir())
    assert sorted(messages) == names
    different = {
        name: (messages[name], load(VECTORS / "invalid" / name).problem)
        for name in names
        if messages[name] != load(VECTORS / "invalid" / name).problem
    }
    assert different == {}
