# Decision records

One short record per product or architecture decision. Each says what was decided, why, and what it rules out. To change a decision, add a new record that replaces the old one and update the old one's status.

| Record | Decision | Status |
|---|---|---|
| [0001](0001-name.md) | Name the project bridge-mail-mcp | Accepted |
| [0002](0002-python-and-license.md) | Python 3.13 and the MIT license | Accepted |
| [0003](0003-llm-agnostic.md) | Stay LLM-agnostic: standard MCP only | Accepted |
| [0004](0004-explicit-pinning.md) | Pin Bridge's certificate only when the user confirms | Accepted; extended by 0025 |
| [0005](0005-move-only.md) | Move with UID MOVE only, never copy plus delete | Accepted |
| [0006](0006-remote-access.md) | Remote access through HTTP, a tunnel, and OAuth | Accepted, built in M3 |
| [0007](0007-html-to-text-and-licenses.md) | Convert HTML with the standard library; no GPL-family dependencies | Accepted |
| [0008](0008-lock-on-bad-settings.md) | Refuse every tool when settings are missing or bad | Accepted |
| [0009](0009-log-before-acting.md) | Log each call before it runs, and refuse if that fails | Accepted |
| [0010](0010-screenshots-from-m4.md) | Add install screenshots in M4, not M1 | Accepted |
| [0011](0011-minimum-macos-15.md) | The menu bar app requires macOS 15 | Accepted |
| [0012](0012-swift-settings-writer.md) | The menu bar app validates and writes settings in Swift | Accepted; amended by 0024 |
| [0013](0013-pin-status-in-heartbeat.md) | The server reports certificate pin status in its heartbeat | Accepted, built in M2; amended by 0021 |
| [0014](0014-m2-window-scope.md) | The 0.2.0 app has Status, Activity, and Permissions; Account editing and Setup wait for M4 | Accepted; install path changed by 0015, app rules by 0024 |
| [0015](0015-signed-app-from-0-2-0.md) | Ship the menu bar app signed and notarized from 0.2.0 | Accepted; amended by 0028 |
| [0016](0016-oauth-client-registration.md) | Client registration is the identity provider's job | Accepted |
| [0017](0017-auth0-worked-example.md) | Auth0 is the worked example identity provider | Accepted |
| [0018](0018-remote-ceiling-and-scopes.md) | Remote calls are capped by a ceiling and by token scopes | Accepted |
| [0019](0019-app-starts-remote-service.md) | The CLI registers the remote service and the app turns it on and off | Accepted; amended by 0023 and 0024 |
| [0020](0020-rejected-requests-in-heartbeat.md) | The heartbeat counts rejected remote requests | Accepted |
| [0021](0021-pin-check-at-start.md) | The server checks Bridge's certificate when it starts | Accepted, amends 0013 |
| [0022](0022-draft-guidance.md) | Drafts are changed by saving a new one, with guidance to delete the old | Accepted |
| [0023](0023-app-carries-the-server.md) | The app carries the server and installs one shared copy | Accepted; runtime build in M4 step 3, the app's copying to follow |
| [0024](0024-app-runs-server-commands.md) | The app runs server commands for setup, and passes the password through a pipe | Accepted; built in M4 steps 2 and 5 |
| [0025](0025-compare-certificate-in-app.md) | The app compares Bridge's certificate with the exported one | Accepted; built in M4 step 5 |
| [0026](0026-claude-desktop-config.md) | How the app adds the server to Claude Desktop | Replaced by 0030 |
| [0027](0027-update-checks.md) | The app checks for updates once a day | Accepted; built in M4 step 7 |
| [0028](0028-disk-image-apple-silicon.md) | From 0.4.0 the app is a disk image for Apple silicon | Accepted; built in M4 step 3 |
| [0029](0029-private-folders.md) | The user chooses which folders the assistant can read | Accepted, to be built in M4 |
| [0030](0030-claude-desktop-extension.md) | The app adds the server to Claude Desktop as an extension | Accepted; built in M4 step 6 |
| [0031](0031-mac-checks-run-locally.md) | The checks that need a Mac run on the owner's Mac | Accepted |
| [0032](0032-tools-need-the-app.md) | Every tool refuses while the menu bar app isn't running | Accepted; built in M4 |
