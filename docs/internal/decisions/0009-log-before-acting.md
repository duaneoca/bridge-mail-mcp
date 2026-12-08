# 0009: Log each call before it runs, and refuse if that fails

Status: accepted, 2026-12-07

## Decision

The guard writes a call's row to `activity.db` before the tool runs. If the write fails (disk full, database locked past the 5-second timeout, a database from another version), the call is refused. After the tool runs, the row is completed with the outcome; if that update fails, the error goes to `server.log` and the call's result is still returned.

Each running server process has its own heartbeat row, keyed by its process ID, instead of one shared row.

## Why

- The activity log is how the user checks what the assistant did. A move or a draft that never shows up there is worse than a refused call, so logging fails closed, like settings (hard rule 5).
- Writing first means a crash during a tool still leaves a row, with an empty outcome, that the app can show as "didn't finish".
- More than one MCP client can run its own copy of the server, and from M3 a background server may run as well. A single heartbeat row would flicker between them and hide one that had died.

## Consequences

- A full disk stops the assistant. The refusal message and troubleshooting entry say so.
- The app treats a heartbeat row as alive when `last_seen` is recent, and ignores stale rows. Servers remove their own row on a clean stop and clear rows of dead processes at startup.
