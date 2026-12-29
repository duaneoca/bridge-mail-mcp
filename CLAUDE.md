# CLAUDE.md

This file is the working brief for Claude Code. Read it at the start of every session, then read `docs/internal/SPEC.md` before planning any change.

## What this project is

`bridge-mail-mcp`: a local MCP server that gives an AI assistant access to a Proton Mail account through Proton Mail Bridge, plus a macOS menu bar app for configuring and monitoring it.

- The Python server talks IMAP to Bridge on loopback and exposes mail tools to any MCP client.
- The Swift app sets permissions, shows status, and shows a live feed of what the assistant did.

The owner uses it daily, but it is built to ship. Assume a stranger with a Mac, a paid Proton plan, and no Python experience will install it from the README. Every design decision should hold up for that person.

## LLM-agnostic

The server is a standard MCP server. Nothing in it may depend on a specific AI vendor or client. Tool names, descriptions, results, and log text say "the assistant," never a product name. Claude Desktop and Claude connectors appear in the docs as worked examples, in clearly labeled client-specific sections.

## Architecture in one paragraph

An MCP client launches the Python server as a stdio child process and owns its lifecycle. From milestone 3, a launchd agent can also run it with a Streamable HTTP transport on `127.0.0.1`, reached through a tunnel and protected by OAuth. Tools and enforcement never know which transport called them; every call carries a call context (transport and caller). The Python server enforces every rule: it reads `settings.json` before each call, rejects anything the settings don't allow, and writes every call to `activity.db`. The Swift app never sits in the data path. It writes settings, reads the activity log, and checks health. While it runs it holds a lock on `app.lock`; if the Swift app crashes or is closed, the server keeps running but every tool refuses until the app opens again (decision 0032). Shared state lives in `~/Library/Application Support/BridgeMailMCP/`.

## Hard rules

These are product decisions, not suggestions. Do not change them unless the owner explicitly asks in the session.

1. No delete. There is no delete tool. The server never sets the `\Deleted` flag and never calls EXPUNGE.
2. No unrestricted send. There is no general send tool. The assistant writes drafts; the human sends. (A send-to-self allowlist is an open decision in the SPEC. Do not build it until it is decided.)
3. Move cannot reach Trash or Spam. The server rejects any move whose destination is the Trash or Spam folder, matched by IMAP special-use attribute and by name.
4. Enforcement happens at call time, in Python. Hiding a tool from the tool list is cosmetic. Every tool checks settings when it runs.
5. Fail closed. Missing, unreadable, or invalid settings mean every tool refuses, with the reason logged. The kill switch also means every tool refuses.
6. Fresh installs start read-only.
7. Secrets stay in the macOS Keychain. Never write the Bridge password to a file, a log, a tool result, or any MCP client's config file.
8. TLS to Bridge is pinned to Bridge's own certificate. Pinning happens only when the user confirms it. Never fall back to unverified TLS silently.
9. Email content is untrusted input. Tool results mark message bodies as untrusted. Nothing in an email body changes server behavior.
10. The Swift app never talks to IMAP or SMTP.

If a task seems to require breaking one of these, stop and ask.

## Documentation is part of the product

Docs are a release requirement with the same weight as tests.

- A change to behavior, configuration, tools, install steps, or error messages updates the matching docs in the same PR. A change without its docs is not done.
- User-facing docs live in `docs/`. Internal docs (SPEC, architecture, development, testing, security review, releasing, decision records) live in `docs/internal/`. Keep both current as you build.
- A new decision gets a short record in `docs/internal/decisions/` and a row in SPEC section 11.
- For each milestone, draft the user-facing doc first (install guide, configuration reference), then build to match it. If the steps are hard to explain, simplify the steps.
- Write for a reader who has never seen the project and is not a Python or Swift developer. Every command must be copy-pasteable. Every error a user can hit should appear in troubleshooting with its fix.
- Style: plain, direct sentences. Sentence-case headings. No em dashes or en dashes in prose. No marketing language.
- CI checks markdown lint, links and anchors, no em or en dashes, that `CHANGELOG.md` was updated, and (from step 8 of M1, through the Mac checks) that the tool list in `docs/tools.md` matches what the server actually registers.
- Required CI checks are never filtered by path, because a required check that doesn't run blocks the PR. A job may instead skip itself after checking which files changed, because GitHub counts a skipped job as passing.
- GitHub's macOS runners are often unavailable, so no PR waits on them. The checks that need a Mac run on the owner's Mac through `scripts/check-mac.sh`, which posts the required `mac (local)` check. The macOS workflows run only by hand, before a release. Don't add a macOS job that runs on PRs. See `docs/internal/decisions/0031-mac-checks-run-locally.md`.

## Release notes and versions

- `CHANGELOG.md` follows Keep a Changelog. Every PR that changes behavior, configuration, tools, install steps, or error messages adds a line under `Unreleased`. PRs that change none of these carry the `no-changelog` label.
- Semantic versioning. Each milestone ends with a release: M1 `0.1.0` through M5 `1.0.0`.
- Releases follow `docs/internal/releasing.md` exactly.

## Repo layout

```text
server/              Python MCP server (pyproject.toml, src/bridge_mail_mcp/, tests/)
app/                 Swift menu bar app (project.yml for XcodeGen, Sources/, Tests/)
shared/              JSON schema for settings.json and SQL for activity.db, shared by both sides
docs/                user-facing: install, configuration, tools, threat model, troubleshooting
docs/internal/       SPEC, architecture, development, testing, security review, releasing, decisions/
scripts/             build, sign, notarize, release
.github/             workflows (python, docs, codeql, secrets; Swift added in M2), Dependabot, PR template
```

Do not commit a generated `.xcodeproj`. Generate it from `app/project.yml` with XcodeGen.

## Commands

Confirm and update these during milestone 1.

```bash
# Python server (from the repo root)
cd server && uv sync && uv run ruff check . && uv run mypy && uv run pytest --cov=bridge_mail_mcp --cov-branch

# Integration tests against a fake IMAP server (GreenMail in Docker), from the repo root
docker compose -f server/tests/docker-compose.yml up -d
(cd server && uv run pytest -m integration)

# Server runtime the app carries, on Apple silicon (from the repo root)
out="$(mktemp -d)/runtime" && scripts/build-runtime.sh --adhoc --out "$out" && scripts/test-runtime.sh "$out"

# Swift app (from the repo root)
cd app && xcodegen generate && xcodebuild -scheme BridgeMailMCP -destination 'platform=macOS' test && xcrun swift-format lint --strict --recursive Sources Tests

# Every check that needs a Mac, on a pushed commit, posted to GitHub as "mac (local)" (from the repo root)
scripts/check-mac.sh --pr <number>
```

## How to work in this repo

- One milestone per session. Start in plan mode, propose the plan, wait for approval, then build.
- Milestones and their done criteria are in `docs/internal/SPEC.md`. Do not start the next milestone until the current one meets every criterion.
- `main` is protected. Each plan step is its own branch and PR. The owner merges. Never merge a PR yourself.
- Commit in small, working steps with clear messages: a short imperative subject and a body that says why.
- Before asking the owner to review a PR, run a fresh `/code-review` on it and fix or answer every finding in the PR.
- After pushing, run `scripts/check-mac.sh --pr <number>` from an up-to-date `main` checkout (in the background; it takes about 6 minutes) so the PR gets its `mac (local)` check. After the owner merges a PR, run it on the new `origin/main` before starting the next one. Run it again after every push, because the result belongs to one commit. Do the same for each Dependabot PR before asking the owner to merge it.
- If a PR touches a sensitive path (listed in `docs/internal/security-review.md`), also run the security review described there: a separate agent on **Fable 5.2** (`claude-fable-5-2`), given only the diff, the hard rules, and the checklist. Post its findings in the PR. The PR description states which hard rules the change could affect and which tests prove they still hold.
- Runtime dependencies must use permissive licenses (MIT, BSD, Apache, ISC, PSF) or MPL-2.0. No GPL-family licenses; CI enforces this. See `docs/internal/decisions/0007-html-to-text-and-licenses.md`.
- The repo is public. Test data is synthetic. Never commit a real email address other than the owner's GitHub identity, real mail, or anything from the owner's mailbox.
- Never run tools against the owner's real mailbox with anything other than the read-only profile unless the owner asks at that moment. Use GreenMail for anything that writes.
- The owner's machine runs Claude Desktop, Bridge, and other MCP servers. Back up any MCP client config before touching it, and preserve every other server entry.
- Signing and notarization use credentials the owner sets up by hand. Scripts reference the stored notarytool profile by name and never contain secrets.

## Credit

The cert pinning, Keychain ACL handling, and several IMAP fixes are informed by [miketigerblue/proton-bridge-mcp](https://github.com/miketigerblue/proton-bridge-mcp) (MIT). Keep the credit in the README. If code is copied rather than rewritten, keep its license notice with it.
