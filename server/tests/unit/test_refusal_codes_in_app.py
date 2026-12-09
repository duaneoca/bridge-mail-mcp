"""Every refusal code the server can store has plain words in the menu bar app.

The app shows a refused call's reason from `calls.reason`. A code it doesn't
know still shows, as "Refused (code)", but every code the server writes should
have its own sentence. This keeps the two lists in step.
"""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
SERVER = ROOT / "server" / "src" / "bridge_mail_mcp"
APP_REASONS = ROOT / "app" / "Sources" / "BridgeMailCore" / "Activity" / "RefusalReasons.swift"


def server_codes() -> set[str]:
    codes: set[str] = set()
    for source in SERVER.glob("*.py"):
        codes.update(re.findall(r'Refusal\(\s*"([a-z_]+)"', source.read_text("utf-8")))
    return codes


def app_codes() -> set[str]:
    return set(re.findall(r'^\s*"([a-z_]+)": "', APP_REASONS.read_text("utf-8"), re.MULTILINE))


def test_the_server_has_refusal_codes() -> None:
    assert {"trash_or_spam", "paused", "not_allowed"} <= server_codes()


def test_every_server_refusal_code_has_words_in_the_app() -> None:
    missing = server_codes() - app_codes()
    assert not missing, f"Add these to {APP_REASONS.name}: {sorted(missing)}"


def test_the_app_lists_no_codes_the_server_never_writes() -> None:
    extra = app_codes() - server_codes()
    assert not extra, f"Remove these from {APP_REASONS.name}: {sorted(extra)}"
