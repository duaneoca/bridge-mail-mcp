# 0014: The 0.2.0 app has Status, Activity, and Permissions; Account editing and Setup wait for M4

Status: accepted, 2026-12-08. App rules changed by 0024.

## Decision

The menu bar app in 0.2.0 has these sections:

- **Status:** Bridge, server, MCP client, and certificate, each with a plain fix when something is wrong.
- **Activity:** the live call feed, with refusals highlighted.
- **Permissions:** profile, per-tool switches for the custom profile, blocked folders, the pause switch, and whether subjects are logged.
- **Account:** shown but not editable. It names the `bridge-mail-mcp setup` command for changes.

Editing the account, storing the Bridge password in the Keychain, re-pinning the certificate, and the Setup section (installing the server runtime and editing an MCP client's config) move to M4, alongside the packaging work they depend on.

## Why

- M2's done criteria cover status, permissions, and the activity feed. They don't cover the Account or Setup sections, and M4's do (cert re-pin from the app, client config merge).
- Writing the Keychain and editing MCP client configs are the riskiest things the app will ever do. Doing them once, in the milestone that also builds the runtime they point at, means one design and one security review instead of two.
- `bridge-mail-mcp setup` already covers account changes and works today.

## Consequences

- In 0.2.0 the app never touches the Keychain or any MCP client config. Its only writes are to `settings.json`.
- SPEC section 8 marks the Account editing and Setup parts as M4.
- Users still run `setup` in Terminal once in 0.2.0. The install guide says so.
- Decision 0015 changes how users get the app: a signed, notarized download from 0.2.0 instead of building from source.
