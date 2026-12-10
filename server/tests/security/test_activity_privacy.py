"""Hard rules 7 and 9: the activity log holds only short, bounded, escaped text.

The log is readable by any local process and shown by the menu bar app, so
nothing from an email or an assistant's arguments may land there raw, and
subjects are stored only when the user turned them on.
"""

import sqlite3
from collections.abc import Iterator

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from bridge_mail_mcp import activity
from bridge_mail_mcp.activity import ActivityLog
from bridge_mail_mcp.context import CallContext

EXPECTED_CALL_COLUMNS = {
    "id",
    "started_at",
    "transport",
    "caller",
    "tool",
    "allowed",
    "reason",
    "is_write",
    "folder",
    "message_count",
    "subject",
    "outcome",
    "summary",
    "duration_ms",
}
LIMITS = {
    "caller": activity.MAX_CALLER,
    "tool": activity.MAX_TOOL,
    "folder": activity.MAX_FOLDER,
    "subject": activity.MAX_SUBJECT,
    "summary": activity.MAX_SUMMARY,
}
ANY_TEXT = st.text(max_size=2000)


@pytest.fixture(scope="module")
def log(tmp_path_factory: pytest.TempPathFactory) -> Iterator[ActivityLog]:
    opened = ActivityLog(tmp_path_factory.mktemp("activity") / "activity.db")
    opened.open()
    yield opened
    opened.close()


def last_call(log: ActivityLog) -> sqlite3.Row:
    connection = sqlite3.connect(log.path)
    connection.row_factory = sqlite3.Row
    try:
        row: sqlite3.Row = connection.execute(
            "SELECT * FROM calls ORDER BY id DESC LIMIT 1"
        ).fetchone()
        return row
    finally:
        connection.close()


def test_calls_table_has_no_column_for_content(log: ActivityLog) -> None:
    connection = sqlite3.connect(log.path)
    try:
        columns = {row[1] for row in connection.execute("PRAGMA table_info(calls)")}
    finally:
        connection.close()
    assert columns == EXPECTED_CALL_COLUMNS, (
        "A new column in calls needs a privacy review: never bodies, attachments, or passwords."
    )


# Format 3 added the rejection count and time only (decision 0020): nothing
# from a refused token, its claims, its subject, or the client's address.
EXPECTED_HEARTBEAT_COLUMNS = {
    "pid",
    "started_at",
    "last_seen",
    "version",
    "transport",
    "settings_state",
    "profile",
    "bridge_reachable",
    "bridge_checked_at",
    "pin_ok",
    "pin_checked_at",
    "remote_rejected_count",
    "remote_rejected_at",
}


def test_heartbeat_table_has_no_column_for_token_details(log: ActivityLog) -> None:
    connection = sqlite3.connect(log.path)
    try:
        columns = {row[1] for row in connection.execute("PRAGMA table_info(heartbeat)")}
    finally:
        connection.close()
    assert columns == EXPECTED_HEARTBEAT_COLUMNS, (
        "A new column in heartbeat needs a privacy review: never tokens, claims, "
        "subjects of refused requests, or client addresses."
    )


@settings(
    max_examples=200, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture]
)
@given(
    caller=ANY_TEXT.filter(bool),  # a call always names its caller
    tool=ANY_TEXT,
    folder=ANY_TEXT,
    summary=ANY_TEXT,
    subject=ANY_TEXT,
    include_subjects=st.booleans(),
)
def test_stored_text_is_bounded_and_printable(  # noqa: PLR0917 - one argument per column
    log: ActivityLog,
    caller: str,
    tool: str,
    folder: str,
    summary: str,
    subject: str,
    include_subjects: bool,
) -> None:
    call = log.begin_call(
        CallContext(transport="http", caller=caller, scopes=frozenset()),
        tool,
        allowed=True,
        is_write=False,
        folder=folder,
    )
    log.finish_call(
        call,
        outcome="ok",
        duration_ms=1,
        summary=summary,
        subject=subject,
        include_subjects=include_subjects,
    )
    row = last_call(log)
    for column, limit in LIMITS.items():
        value = row[column]
        if value is None:
            continue
        assert len(value) <= limit, column
        assert value.isprintable(), column
        value.encode("utf-8")
    if not include_subjects:
        assert row["subject"] is None


@settings(
    max_examples=200, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture]
)
@given(reason=ANY_TEXT)
def test_only_refusal_codes_are_stored_as_reasons(log: ActivityLog, reason: str) -> None:
    try:
        log.begin_call(
            CallContext(transport="stdio", caller="local"),
            "search",
            allowed=False,
            is_write=False,
            reason=reason,
        )
    except ValueError:
        return
    stored = last_call(log)["reason"]
    assert stored == reason
    assert stored.isascii()
    assert stored.replace("_", "").isalpha()
    assert stored.islower()
