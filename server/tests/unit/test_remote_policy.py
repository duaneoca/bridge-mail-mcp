"""The remote ceiling and token scopes (decision 0018, hard rules 4 and 5).

A remote call may use a tool only when the local settings, remote.max_profile,
and the token's scopes all allow it, and remote access is on and completely
set up. Scopes only narrow. Checked against an independent statement of the
rule over every combination.
"""

import itertools
from dataclasses import replace
from typing import Any

import pytest

from bridge_mail_mcp import policy, tools
from bridge_mail_mcp.context import LOCAL_STDIO, CallContext
from bridge_mail_mcp.policy import READ_ONLY_TOOLS, SHIPPED_TOOLS, WRITE_TOOLS
from bridge_mail_mcp.settings import Account, Remote, Settings
from bridge_mail_mcp.tools import Call

ACCOUNT = Account("me@example.test", "127.0.0.1", 1143, "starttls")
READY = Remote(
    enabled=True,
    public_url="https://mail.example.com/mcp",
    issuer="https://idp.example.com/",
    allowed_subjects=("auth0|1",),
)
ALL_SCOPES = frozenset(policy.SCOPES)


def remote(*scopes: str) -> CallContext:
    return CallContext(transport="http", caller="auth0|1", scopes=frozenset(scopes))


def local_profiles() -> list[Settings]:
    found = [Settings(profile="read_only"), Settings(profile="organize")]
    for size in range(len(WRITE_TOOLS) + 1):
        for chosen in itertools.combinations(sorted(WRITE_TOOLS), size):
            found.append(Settings(profile="custom", enabled_tools=frozenset(chosen)))
    return found


REMOTES: list[Remote | None] = [
    None,
    READY,
    replace(READY, max_profile="organize"),
    replace(READY, enabled=False, max_profile="organize"),
    replace(READY, allowed_subjects=(), max_profile="organize"),
    replace(READY, issuer=None, max_profile="organize"),
]
SCOPE_SETS = [
    frozenset(chosen)
    for size in range(4)
    for chosen in itertools.combinations([*policy.SCOPES, "mail:delete"], size)
]
CALLS: list[tuple[str, dict[str, Any]]] = [
    *[(tool, {}) for tool in sorted(SHIPPED_TOOLS)],
    ("read_message", {"mark_as_read": True}),
    ("read_thread", {"mark_as_read": True}),
    ("read_message", {"mark_as_read": False}),
]


def expected(settings: Settings, tool: str, args: dict[str, Any], scopes: frozenset[str]) -> bool:
    """The rule written out separately from the code under test."""
    if settings.kill_switch or settings.locked is not None:
        return False
    rem = settings.remote
    if rem is None or not rem.enabled:
        return False
    if rem.public_url is None or rem.issuer is None or not rem.allowed_subjects:
        return False
    if "mail:read" not in scopes:
        return False
    needs = {tool} | ({"set_flags"} if args.get("mark_as_read") is True else set())
    if settings.profile == "organize":
        local = SHIPPED_TOOLS
    elif settings.profile == "custom":
        local = READ_ONLY_TOOLS | settings.enabled_tools
    else:
        local = READ_ONLY_TOOLS
    writes = needs - READ_ONLY_TOOLS
    if writes and (rem.max_profile != "organize" or "mail:organize" not in scopes):
        return False
    return needs <= local


def test_the_matrix_matches_the_rule() -> None:
    checked = 0
    for base, rem, scopes, paused in itertools.product(
        local_profiles(), REMOTES, SCOPE_SETS, (False, True)
    ):
        settings = replace(base, remote=rem, kill_switch=paused)
        context = remote(*scopes)
        listed = policy.allowed_tools(settings, context)
        for tool, args in CALLS:
            allowed = policy.check_call(settings, tool, args, context) is None
            want = expected(settings, tool, args, scopes)
            assert allowed == want, (settings, tool, args, sorted(scopes))
            if not args:
                assert (tool in listed) == want
            checked += 1
    assert checked > 10_000


def test_a_remote_caller_never_gets_more_than_a_local_one() -> None:
    for base, rem, scopes in itertools.product(local_profiles(), REMOTES, SCOPE_SETS):
        settings = replace(base, remote=rem)
        assert policy.allowed_tools(settings, remote(*scopes)) <= policy.allowed_tools(
            settings, LOCAL_STDIO
        )


def test_the_remote_section_never_changes_local_calls() -> None:
    for base, rem in itertools.product(local_profiles(), REMOTES):
        with_remote = replace(base, remote=rem)
        assert policy.allowed_tools(with_remote, LOCAL_STDIO) == policy.allowed_tools(
            base, LOCAL_STDIO
        )


@pytest.mark.parametrize(
    "rem",
    [None, replace(READY, enabled=False), replace(READY, allowed_subjects=())],
)
def test_remote_off_or_incomplete_refuses_with_its_own_code(rem: Remote | None) -> None:
    settings = Settings(profile="organize", remote=rem)
    refusal = policy.check_call(settings, "get_permissions", {}, remote(*ALL_SCOPES))
    assert refusal == policy.Refusal("remote_off", policy.REMOTE_OFF)


def test_pause_and_bad_settings_come_before_remote_off() -> None:
    paused = Settings(kill_switch=True)
    assert policy.check_call(paused, "search", {}, remote()) == policy.Refusal(
        "paused", policy.PAUSED
    )
    locked = Settings(locked="invalid")
    refusal = policy.check_call(locked, "search", {}, remote())
    assert refusal is not None
    assert refusal.code == "settings_invalid"


def test_refusals_name_the_limit_that_refused() -> None:
    organize = Settings(profile="organize", remote=READY)
    refusal = policy.check_call(organize, "move_message", {}, remote(*ALL_SCOPES))
    assert refusal is not None
    assert refusal.code == "remote_not_allowed"
    assert "read_only" in refusal.message
    local_limit = Settings(profile="read_only", remote=replace(READY, max_profile="organize"))
    refusal = policy.check_call(local_limit, "move_message", {}, remote(*ALL_SCOPES))
    assert refusal is not None
    assert refusal.code == "not_allowed"
    marking = policy.check_call(
        organize, "read_message", {"mark_as_read": True}, remote(*ALL_SCOPES)
    )
    assert marking == policy.Refusal("remote_not_allowed", policy.MARK_AS_READ_NOT_ALLOWED_REMOTELY)


def test_unknown_scopes_grant_nothing() -> None:
    settings = Settings(profile="organize", remote=replace(READY, max_profile="organize"))
    assert policy.allowed_tools(settings, remote("mail:delete", "openid", "*")) == frozenset()


def test_an_http_context_must_carry_scopes() -> None:
    with pytest.raises(ValueError, match="carry scopes"):
        CallContext(transport="http", caller="auth0|1")
    with pytest.raises(ValueError, match="carry scopes"):
        CallContext(transport="stdio", caller="local", scopes=frozenset())


# Tools check again, with the same caller, just before a change.


def test_get_permissions_reports_what_the_remote_caller_may_do() -> None:
    settings = Settings(profile="organize", account=ACCOUNT, remote=READY)
    call = Call(settings, lambda: None, lambda: settings, context=remote("mail:read"))  # type: ignore[arg-type, return-value]
    result = tools.get_permissions(call, {})
    assert result["allowed_tools"] == sorted(READ_ONLY_TOOLS)
    assert result["remote_limit"] == "read_only"
    local = Call(settings, lambda: None, lambda: settings, context=LOCAL_STDIO)  # type: ignore[arg-type, return-value]
    assert "remote_limit" not in tools.get_permissions(local, {})
