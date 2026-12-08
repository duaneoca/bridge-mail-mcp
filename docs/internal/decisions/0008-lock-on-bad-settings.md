# 0008: Refuse every tool when settings are missing or bad

Status: accepted, 2026-12-07

## Decision

If `settings.json` is missing, can't be read, or fails validation for any reason, the server is locked: every tool refuses, including `get_permissions`, and the reason is logged. Nothing in a bad file is trusted. The only part read from it is a valid `account` block, so `pause` can replace the file without losing the connection details. That grants nothing, because a locked server runs no tool.

This replaces the earlier rule that bad settings fell back to read-only, with a kill switch and a valid account block kept from the bad file.

## Why

- Read-only still means the assistant reads mail. A broken file is a sign something went wrong, possibly tampering, and the safe answer to "what is the user allowing?" is "nothing until we know."
- One rule is easier to explain and test than a fallback that salvages parts of a bad file.
- The owner asked for it on 2026-12-07.

## Consequences

- A typo in a hand-edited file stops all access until it's fixed. The refusal message tells the assistant to point the user at `bridge-mail-mcp settings show`, and `pause` writes a clean file in one step.
- Before `setup` runs there is no file, so every tool refuses with "isn't set up yet." Fresh installs still start read-only, because `setup` writes a read-only file.
- Hard rule 5 in CLAUDE.md is updated to match.
