# 0010: Add install screenshots in M4, not M1

Status: accepted, 2026-12-08

## Decision

Release 0.1.0 ships `install.md` with text-only steps. Screenshots of the Bridge and Claude Desktop screens, which SPEC section 12 asks for, are added in M4, when the install guide is rewritten around the menu bar app.

## Why

- The owner followed the text-only guide on a clean setup on 2026-12-08 and it worked. The places where it was unclear were fixed in text.
- M4 replaces most of these steps (Terminal commands, editing the Claude Desktop config file) with the app. Screenshots taken now would be thrown away a few releases later.
- Bridge and Claude Desktop change their screens often. Fewer screenshot sets means fewer that go stale.

## Consequences

- 0.1.0 is harder to follow for someone who has never used Terminal. The README and install guide already say this release is the manual install.
- The manual pre-release checklist still checks that the screens `install.md` names match current Bridge and Claude Desktop versions.
- M4's done criteria include current screenshots.
