"""docs/tools.md lists exactly the tools the server registers, with matching inputs."""

import re
from pathlib import Path

from bridge_mail_mcp import tools

DOC = Path(__file__).resolve().parents[3] / "docs" / "tools.md"


def sections() -> dict[str, str]:
    """Each `## \\`name\\`` section of tools.md, by tool name."""
    text = DOC.read_text(encoding="utf-8")
    parts = re.split(r"^## `(\w+)`\s*$", text, flags=re.MULTILINE)
    return dict(zip(parts[1::2], parts[2::2], strict=True))


def test_every_registered_tool_has_a_section_and_no_other() -> None:
    assert list(sections()) == list(tools.SPECS)


def test_the_summary_table_lists_every_tool() -> None:
    text = DOC.read_text(encoding="utf-8")
    table = text.split("## Summary", 1)[1].split("\n## ", 1)[0]
    listed = re.findall(r"^\| `(\w+)` \|", table, flags=re.MULTILINE)
    assert listed == list(tools.SPECS)


def test_each_section_documents_the_inputs_the_tool_takes() -> None:
    for name, body in sections().items():
        declared = set(tools.SPECS[name].input_schema["properties"])
        inputs = body.split("**Inputs:**", 1)[1].split("**Returns", 1)[0]
        documented = set(re.findall(r"^\| `(\w+)` \|", inputs, flags=re.MULTILINE))
        if not declared:
            assert "none" in inputs.splitlines()[0] or not documented, name
        assert documented == declared, name
