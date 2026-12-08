# 0005: Move with UID MOVE only

Status: accepted, 2026-12-07

## Decision

`move_message` uses the IMAP `UID MOVE` command. If the server doesn't advertise the MOVE capability, the tool refuses. It never falls back to copying the message and then deleting the original.

## Why

The usual fallback is COPY, then set `\Deleted`, then EXPUNGE. That breaks hard rule 1. Keeping the IMAP wrapper free of any delete or expunge capability means no bug can delete mail through it.

## Consequences

- Proton Mail Bridge and GreenMail both support MOVE, so this costs nothing in practice.
- A security test checks that the IMAP wrapper has no delete or expunge route.
