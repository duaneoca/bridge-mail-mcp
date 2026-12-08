"""Hard rules 1, 8, and 9 in the IMAP code, checked on the source.

Behavior is tested against GreenMail in tests/integration; these checks make
sure no later change adds a route around the rules.
"""

import ast
from pathlib import Path

from bridge_mail_mcp import imap

SOURCE = Path(imap.__file__).parent
FORBIDDEN_CALLS = {
    "delete_messages",
    "delete_folder",
    "expunge",
    "uid_expunge",
    "rename_folder",
    "move",
    "copy",
    "append",
    "add_flags",
    "set_flags",
    "remove_flags",
    "add_gmail_labels",
    "set_gmail_labels",
}


_NEVER_MARKS = {"RFC822.SIZE", "BODYSTRUCTURE", "BODY"}


def sources() -> dict[str, str]:
    return {path.name: path.read_text(encoding="utf-8") for path in SOURCE.glob("*.py")}


def client_calls(text: str) -> set[str]:
    """Methods called on the IMAP client (`self._client.<method>(...)`)."""
    names = set()
    for node in ast.walk(ast.parse(text)):
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and isinstance(node.func.value, ast.Attribute)
            and node.func.value.attr == "_client"
        ):
            names.add(node.func.attr)
    return names


def code_words(text: str) -> list[str]:
    """Identifiers and string values in the code, docstrings and comments left out."""
    tree = ast.parse(text)
    docstrings = {
        id(node.body[0].value)
        for node in ast.walk(tree)
        if isinstance(node, ast.Module | ast.ClassDef | ast.FunctionDef)
        and node.body
        and isinstance(node.body[0], ast.Expr)
        and isinstance(node.body[0].value, ast.Constant)
    }
    words: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Name):
            words.append(node.id)
        elif isinstance(node, ast.Attribute):
            words.append(node.attr)
        elif isinstance(node, ast.Constant) and id(node) not in docstrings:
            if isinstance(node.value, str):
                words.append(node.value)
            elif isinstance(node.value, bytes):
                words.append(node.value.decode("latin-1"))
    return words


def test_no_module_can_delete_or_expunge() -> None:
    for name, text in sources().items():
        for word in code_words(text):
            assert "expunge" not in word.lower(), (name, word)
            assert "delete_" not in word.lower(), (name, word)
    # policy.py names the deleted flag only to refuse it.
    for word in code_words(sources()["imap.py"]):
        assert "\\deleted" not in word.lower(), word


def test_the_read_side_has_no_write_commands() -> None:
    called = client_calls(sources()["imap.py"])
    assert "fetch" in called  # the check finds client calls at all
    assert not called & FORBIDDEN_CALLS


def test_only_imap_talks_imap() -> None:
    for name, text in sources().items():
        if name != "imap.py":
            assert "imapclient" not in text, name
            assert "imaplib" not in text, name


def test_folders_are_only_opened_read_only() -> None:
    tree = ast.parse(sources()["imap.py"])
    opened = 0
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr in {"select", "select_folder"}
        ):
            opened += 1
            readonly = {kw.arg: kw.value for kw in node.keywords}.get("readonly")
            assert isinstance(readonly, ast.Constant)
            assert readonly.value is True
    assert opened == 1


def test_bodies_are_only_fetched_with_peek() -> None:
    """Every fetch item named in the code peeks. Reading a reply's keys doesn't count."""
    tree = ast.parse(sources()["imap.py"])
    reply_keys = {
        id(argument)
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr in {"get", "startswith"}
        for argument in node.args
    }
    checked = 0
    for node in ast.walk(tree):
        if id(node) in reply_keys:
            continue
        if isinstance(node, ast.Constant) and isinstance(node.value, str | bytes):
            value = node.value if isinstance(node.value, str) else node.value.decode("latin-1")
            upper = value.upper()
            if value.startswith(("BODY", "RFC822")):  # IMAP items are written in capitals
                checked += 1
                # BODY and BODYSTRUCTURE (no brackets) never set \\Seen; BODY is also a search key.
                if not upper.startswith("BODY.PEEK[") and upper not in _NEVER_MARKS:
                    raise AssertionError(f"non-peek fetch item {value!r}")
    assert checked >= 3


def test_connections_only_come_from_the_pin_check() -> None:
    text = sources()["imap.py"]
    assert "tls.open_verified(" in text
    assert "ssl=True" not in text
    assert ".starttls(" not in text
    assert "IMAP4_SSL" not in text
    assert "create_connection" not in text
