# 0020: The heartbeat counts rejected remote requests

Status: accepted, 2026-12-09. `activity.db` format 3.

## Context

A request with a missing or bad token never becomes a tool call, so it has no row in `calls`. Without a record the app can't show that someone is trying a stolen or forged token.

## Decision

- The HTTP server's heartbeat row gains `remote_rejected_count` (requests refused for authentication since the server started) and `remote_rejected_at` (the newest).
- Nothing about the token is stored: no token, no claims, no subject, no client address. The reason for each rejection goes to `server.log` as a fixed code.
- `activity.db` moves to format 3. A server upgrades a format 1 or 2 file in place, in one transaction with `user_version` set last, as it did for format 2. The app reads formats 1 to 3.

## Why

- Counting is enough to raise the alarm, and the user can read `server.log` for detail.
- Storing token contents would put credential material in a file any process running as the user can read.

## Consequences

- The app shows the count and time on its Remote status line.
- An older server refuses a format 3 file, so the server must be updated before or with the app, as in 0.2.0.
