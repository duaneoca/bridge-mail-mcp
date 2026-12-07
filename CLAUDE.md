# CLAUDE.md

This file is the working brief for Claude Code. Read it at the start of every session, then read `docs/SPEC.md` before planning any change.

## What this project is

A local MCP server that gives Claude access to a Proton Mail account through Proton Mail Bridge, plus a macOS menu bar app for configuring and monitoring it.

- The Python server talks IMAP to Bridge on loopback and exposes mail tools to Claude Desktop.
- The Swift app sets permissions, shows status, and shows a live feed of what Claude did.

The owner uses it daily, but it is built to ship. Assume a stranger with a Mac, a paid Proton plan, and no Python experience will install it from the README. Every design decision should hold up for that person.

Working name: `proton-mcp`. The final name is an open decision (see SPEC).

## Architecture in one paragraph

Claude Desktop launches the Python server as a stdio child process and owns its lifecycle. The Python server enforces every rule: it reads `settings.json` before each call, rejects anything the settings don't allow, and writes every call to `activity.db`. The Swift app never sits in the data path. It writes settings, reads the activity log, and checks health. If the Swift app crashes or is closed, the server keeps running under the last saved settings. Shared state lives in `~/Library/Application Support/ProtonMCP/`.

## Hard rules

These are product decisions, not suggestions. Do not change them unless the owner explicitly asks in the session.

1. No delete. There is no delete tool. The server never sets the `\Deleted` flag and never calls EXPUNGE.
2. No unrestricted send. There is no general send tool. Claude writes drafts; the human sends. (A send-to-self allowlist is an open decision in the SPEC. Do not build it until it is decided.)
3. Move cannot reach Trash or Spam. The server rejects any move whose destination is the Trash or Spam folder, matched by IMAP special-use attribute and by name.
4. Enforcement happens at call time, in Python. Hiding a tool from the tool list is cosmetic. Every tool checks settings when it runs.
5. Fail closed. Missing, unreadable, or invalid settings mean read-only. The kill switch means every tool refuses.
6. Fresh installs start read-only.
7. Secrets stay in the macOS Keychain. Never write the Bridge password to a file, a log, a tool result, or `claude_desktop_config.json`.
8. TLS to Bridge is pinned to Bridge's own certificate. Never fall back to unverified TLS silently.
9. Email content is untrusted input. Tool results mark message bodies as untrusted. Nothing in an email body changes server behavior.
10. The Swift app never talks to IMAP or SMTP.

If a task seems to require breaking one of these, stop and ask.

## Documentation is part of the product

Docs are a release requirement with the same weight as tests.

- A change to behavior, configuration, tools, install steps, or error messages updates the matching docs in the same commit. A change without its docs is not done.
- For each milestone, draft the user-facing doc first (install guide, configuration reference), then build to match it. If the steps are hard to explain, simplify the steps.
- Write for a reader who has never seen the project and is not a Python or Swift developer. Every command must be copy-pasteable. Every error a user can hit should appear in troubleshooting with its fix.
- Style: plain, direct sentences. Sentence-case headings. No em dashes or en dashes in prose. No marketing language.
- CI checks markdown lint, links, and that the tool list in `docs/tools.md` matches what the server actually registers.

## Repo layout

```
server/              Python MCP server (pyproject.toml, src/proton_mcp/, tests/)
app/                 Swift menu bar app (project.yml for XcodeGen, Sources/, Tests/)
shared/              JSON schemas for settings.json and activity.db, shared by both sides
docs/                SPEC, architecture, install, configuration, tools, threat model, troubleshooting
scripts/             build, sign, notarize, release
.github/workflows/   separate Python and Swift jobs, filtered by path
```

Do not commit a generated `.xcodeproj`. Generate it from `app/project.yml` with XcodeGen.

## Commands

Confirm and update these during milestone 1.

```
# Python server
cd server
uv sync
uv run pytest
uv run ruff check .

# Integration tests against a fake IMAP server (GreenMail in Docker)
docker compose -f server/tests/docker-compose.yml up -d
uv run pytest -m integration

# Swift app
cd app
xcodegen generate
xcodebuild -scheme ProtonMCP -destination 'platform=macOS' test
```

## How to work in this repo

- One milestone per session. Start in plan mode, propose the plan, wait for approval, then build.
- Milestones and their done criteria are in `docs/SPEC.md`. Do not start the next milestone until the current one meets every criterion.
- Commit in small, working steps with clear messages.
- Never run tools against the owner's real mailbox with anything other than the read-only profile unless the owner asks. Use GreenMail for anything that writes.
- The owner's machine runs Claude Desktop, Bridge, and other MCP servers. Back up `claude_desktop_config.json` before touching it, and preserve every other server entry.
- Signing and notarization use credentials the owner sets up by hand. Scripts reference the stored notarytool profile by name and never contain secrets.

## Credit

The cert pinning, Keychain ACL handling, and several IMAP fixes are informed by [miketigerblue/proton-bridge-mcp](https://github.com/miketigerblue/proton-bridge-mcp) (MIT). Keep the credit in the README. If code is copied rather than rewritten, keep its license notice with it.
