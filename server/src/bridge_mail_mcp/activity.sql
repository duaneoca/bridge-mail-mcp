-- Schema for activity.db, shared by the Python server (writer) and the menu
-- bar app (reader). The server applies it when user_version is 0 and refuses
-- to write to a database with a different version. Times are UTC, written as
-- text like 2026-12-07T14:03:22.125Z, so they sort as text.
--
-- Never stored here: message bodies, attachment contents, passwords, or the
-- text of settings problems. Subjects only when activity.include_subjects is on.
--
-- The server runs this whole file in one transaction, so user_version is set
-- last and only together with the tables. Format 2 added pin_ok and
-- pin_checked_at, and format 3 added remote_rejected_count and
-- remote_rejected_at; a server that opens a format 1 or 2 file adds the
-- missing columns the same way. The app reads formats 1 to 3.

-- One row per tool call. The row is written before the tool runs and
-- completed afterwards, so nothing happens that isn't logged. One exception:
-- of the calls a remote caller makes too fast (calls_too_fast), only the
-- first each minute gets a row; server.log counts the rest. None of them ran.
CREATE TABLE IF NOT EXISTS calls (
    id INTEGER PRIMARY KEY,
    started_at TEXT NOT NULL,
    transport TEXT NOT NULL CHECK (transport IN ('stdio', 'http')),
    caller TEXT NOT NULL,
    tool TEXT NOT NULL,
    allowed INTEGER NOT NULL CHECK (allowed IN (0, 1)),
    -- Refusal code, such as not_allowed or trash_or_spam. Never free text.
    reason TEXT,
    -- 1 if the call could change mail (drafts, moves, flags, mark_as_read).
    is_write INTEGER NOT NULL CHECK (is_write IN (0, 1)),
    folder TEXT,
    message_count INTEGER CHECK (message_count IS NULL OR message_count >= 0),
    subject TEXT,
    -- ok, refused, error, or NULL while the call is still running.
    outcome TEXT CHECK (outcome IS NULL OR outcome IN ('ok', 'refused', 'error')),
    -- A short count-style summary such as "3 messages moved". Never content.
    summary TEXT,
    duration_ms INTEGER CHECK (duration_ms IS NULL OR duration_ms >= 0)
) STRICT;

CREATE INDEX IF NOT EXISTS calls_started_at ON calls (started_at);

-- One row per running server process. A server removes its row when it stops
-- cleanly; rows that stop updating mean a server has gone away.
CREATE TABLE IF NOT EXISTS heartbeat (
    pid INTEGER PRIMARY KEY,
    started_at TEXT NOT NULL,
    last_seen TEXT NOT NULL,
    version TEXT NOT NULL,
    transport TEXT NOT NULL CHECK (transport IN ('stdio', 'http')),
    -- ok, paused, missing, or invalid: what the settings file currently means.
    settings_state TEXT NOT NULL CHECK (settings_state IN ('ok', 'paused', 'missing', 'invalid')),
    profile TEXT,
    -- 1 or 0 from a TCP connect to Bridge's IMAP port (no login); NULL if no account is set up.
    bridge_reachable INTEGER CHECK (bridge_reachable IS NULL OR bridge_reachable IN (0, 1)),
    bridge_checked_at TEXT,
    -- 1 if the last connection's certificate matched the pin, 0 if it didn't or
    -- the pin is missing or unusable, NULL before any connection reached the
    -- certificate or with no account. No connection is made to fill it in.
    pin_ok INTEGER CHECK (pin_ok IS NULL OR pin_ok IN (0, 1)),
    pin_checked_at TEXT,
    -- HTTP servers only (NULL for stdio): requests refused for authentication
    -- since this server started, and the newest one's time. Nothing about the
    -- token, its claims, its subject, or the client's address is ever stored.
    remote_rejected_count INTEGER CHECK (remote_rejected_count IS NULL OR remote_rejected_count >= 0),
    remote_rejected_at TEXT
) STRICT;

PRAGMA user_version = 3;
