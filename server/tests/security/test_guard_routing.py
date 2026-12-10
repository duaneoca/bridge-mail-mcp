"""Hard rule 4: every tool call passes through the guard.

These read the source, so a later change can't add a route around it:
a tool handler is called only from `Guard._call`, which only `Guard.run`
reaches, and the MCP layer reaches tools only through `Guard.run`.
"""

import ast
from pathlib import Path

from bridge_mail_mcp import policy, server, tools

SRC = Path(server.__file__).parent


def parse(name: str) -> ast.Module:
    return ast.parse((SRC / name).read_text(encoding="utf-8"))


def functions(tree: ast.AST) -> dict[str, ast.FunctionDef | ast.AsyncFunctionDef]:
    return {
        node.name: node
        for node in ast.walk(tree)
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)
    }


def names_used(node: ast.AST) -> set[str]:
    found = set()
    for child in ast.walk(node):
        if isinstance(child, ast.Name):
            found.add(child.id)
        elif isinstance(child, ast.Attribute):
            found.add(child.attr)
    return found


def test_the_tool_sets_agree() -> None:
    assert set(tools.TOOLS) == set(tools.SPECS) == set(policy.SHIPPED_TOOLS)


def test_only_the_guard_holds_the_tool_handlers() -> None:
    """`TOOLS` is used only by server.py, and only as the guard's default handlers."""
    for path in SRC.rglob("*.py"):
        if path.relative_to(SRC).as_posix() in {"tools.py", "server.py"}:
            continue
        assert "TOOLS" not in names_used(ast.parse(path.read_text(encoding="utf-8"))), path.name
    tree = parse("server.py")
    guard = next(
        node for node in ast.walk(tree) if isinstance(node, ast.ClassDef) and node.name == "Guard"
    )
    outside = [node for node in ast.walk(tree) if node not in set(ast.walk(guard))]
    assert not any(isinstance(node, ast.Attribute) and node.attr == "TOOLS" for node in outside)


def test_no_other_module_imports_a_tool_handler() -> None:
    """`from bridge_mail_mcp.tools import move_message` or `tools.move_message(...)` elsewhere
    would be a route around the guard."""
    handlers = set(tools.TOOLS)
    for path in SRC.rglob("*.py"):
        if path.relative_to(SRC).as_posix() in {"tools.py", "server.py"}:
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module == "bridge_mail_mcp.tools":
                assert not {alias.name for alias in node.names} & handlers, path.name
            if isinstance(node, ast.Attribute) and ast.unparse(node.value) == "tools":
                assert node.attr not in handlers, (path.name, node.attr)
    server_tree = parse("server.py")
    for node in ast.walk(server_tree):
        if isinstance(node, ast.Attribute) and ast.unparse(node.value) == "tools":
            assert node.attr not in handlers, node.attr
    assert "getattr" not in names_used(server_tree)


def test_handlers_are_called_only_inside_the_guard() -> None:
    tree = parse("server.py")
    found = functions(tree)
    users = {name for name, node in found.items() if "handlers" in names_used(node)}
    assert users == {"_run"}, users
    callers_of_call = {name for name, node in found.items() if "_call" in names_used(node)}
    assert callers_of_call == {"_run"}, callers_of_call
    callers_of_inner = {name for name, node in found.items() if "_run" in names_used(node)}
    assert callers_of_inner == {"run"}, callers_of_inner
    # _call runs the handler it is given, and nothing else.
    calls = [node for node in ast.walk(found["_call"]) if isinstance(node, ast.Call)]
    called = {ast.unparse(node.func) for node in calls}
    assert "handler" in called
    assert not any(name.startswith("tools.") and name != "tools.ToolError" for name in called)


def test_the_mcp_layer_reaches_tools_only_through_the_guard() -> None:
    found = functions(parse("server.py"))
    call_tool = found["call_tool"]
    assert "run" in names_used(call_tool)
    for name in ("call_tool", "list_tools", "tools_changed", "serve_stdio"):
        used = names_used(found[name])
        assert "handlers" not in used, name
        assert not used & set(tools.TOOLS), name


def test_the_server_answers_only_the_methods_it_means_to() -> None:
    built = server.McpApp(None).build()  # type: ignore[arg-type]
    assert sorted(built._request_handlers) == [
        "ping",
        "server/discover",
        "subscriptions/listen",
        "tools/call",
        "tools/list",
    ]


def test_the_http_server_reaches_tools_only_through_the_mcp_layer() -> None:
    """The http package builds a Guard and an McpApp and never touches the
    guard's handlers or its inner steps."""
    for path in (SRC / "http").rglob("*.py"):
        used = names_used(ast.parse(path.read_text(encoding="utf-8")))
        assert not used & {"handlers", "_run", "_call", "run_sync"}, path.name
        assert not used & set(tools.TOOLS), path.name


def test_the_http_server_answers_the_same_methods() -> None:
    from bridge_mail_mcp.http import serve  # noqa: PLC0415

    built = serve.mcp_server(server.McpApp(None))  # type: ignore[arg-type]
    assert sorted(built._request_handlers) == sorted(
        server.McpApp(None).build()._request_handlers  # type: ignore[arg-type]
    )
