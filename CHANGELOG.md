# Changelog

All notable changes to this project are recorded here. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project uses [semantic versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added

- `bridge-mail-mcp app` commands for the menu bar app's coming Setup screen. They check the setup, compare Bridge's certificate with the one you export from Bridge, trust it, and store the Bridge password, and answer in JSON. The password goes to the Keychain on standard input, never on a command line. Nothing you use changes yet.

### Changed

- Release builds are a disk image for Macs with Apple silicon, instead of a zip, and the app inside carries the server with its own copy of Python. Nothing uses that copy yet; a later step installs it, so you won't need Terminal or uv. Intel Macs aren't supported from 0.4.0.
- The [update steps](docs/install.md#update) say to restart the remote server, which otherwise keeps running the old version. The [uninstall steps](docs/install.md#uninstall) say to remove remote access first.

## [0.3.1] - 2026-12-20

### Added

- The menu bar app has its own icon, shown in Finder, Spotlight, and Login Items: a plug about to connect to an envelope. On macOS 26 and later it follows your Mac's icon style, including dark and tinted icons. Building the app from source now needs Xcode 26 or later.

### Changed

- The menu bar app has two windows instead of one. **Status and Activity** shows the status lines with the assistant's calls below them. **Settings…**, which replaces **Open bridge-mail-mcp**, has the Permissions, Remote, and Account tabs, and reopens on the last one you used. **Open at Login** moved from the menu to the Permissions tab. See [the menu bar app](docs/app.md).
- The app says more clearly who a permission applies to. The Permissions line in Status and Activity, formerly Settings, shows what callers on this Mac and remote callers can do now, such as "Local: Organize · Remote: Read only". The remote limit's choices are **Same as Permissions tab** (formerly Organize) and **Read only**, with a line saying what remote callers can do right now. The permissions themselves and `settings.json` haven't changed.
- The app's **Blocked folders** list is now called **Don't move mail into these folders**, and says that the assistant can still read mail in them. You add and remove folders with **+** and **-**. The messages for a folder that can't be added say "on the list" instead of "blocked"; see [troubleshooting](docs/troubleshooting.md#that-folder-is-already-on-the-list-enter-a-folder-name-folder-names-can-be-at-most-512-characters-or-the-list-can-have-at-most-200-folders).
- The app explains a certificate that is [not checked yet](docs/troubleshooting.md#the-certificate-line-says-not-checked-yet).
- The server checks Bridge's certificate a few seconds after it starts, and again when Bridge opens or you resume it, without logging in, so the app's Certificate line shows a match or a [changed certificate](docs/troubleshooting.md#bridges-certificate-didnt-match-the-last-time-the-server-connected) before the assistant uses any tool. It doesn't check while paused, and a failed check doesn't stop the server. The settings file and activity log are unchanged.
- `create_draft` tells the assistant that a saved draft, reply, or forward can't be changed or deleted, so it should show you the text in the chat and save only once you're happy with it. Its result has a new `saved_at` time, and its `note` reminds the assistant to tell you which older draft to delete, by subject and time, when a draft replaces one saved earlier. You delete it in Proton Mail. See [changing a draft](docs/tools.md#changing-a-draft) and [old drafts pile up in Drafts](docs/troubleshooting.md#old-drafts-pile-up-in-drafts).

## [0.3.0] - 2026-12-11

### Added

- Remote access: a guide, [docs/remote.md](docs/remote.md), and the `remote` settings in [docs/configuration.md](docs/configuration.md#remote). The Tailscale Funnel steps haven't been followed on a real setup yet.
- A `remote` section in `settings.json` and the `settings remote` commands to fill it in: `url`, `issuer`, `allow-subject`, `disallow-subject`, `max-profile`, `port`, `on`, and `off`. Addresses must be `https://` with a lower-case host name, in one spelling only, because the server will compare them exactly. `on` refuses until the address, issuer, and a subject are set, and a file with remote access switched on but incomplete is invalid. Subjects with a space at either end are refused, and the last subject can't be removed while remote access is on. `pause` on a broken file now says it switched remote access off. Nothing uses these settings until the remote server arrives later in 0.3.0. See [configuration](docs/configuration.md#remote).

- Every tool call now carries its caller, and the server applies the remote limits to remote callers: a remote call must be allowed by the local settings, `remote.max_profile`, and its token's `mail:read` or `mail:organize` permission, and every remote call refuses while remote access is off or incomplete. The allowed subjects are checked on every call, so removing one stops that caller at once. This also covers the check each tool repeats just before it changes mail, and the tool list each caller sees. `get_permissions` reports `remote_limit` to remote callers. The new refusals, [remote access is turned off](docs/troubleshooting.md#remote-access-to-bridge-mail-mcp-is-turned-off), [the token doesn't grant mail:read](docs/troubleshooting.md#the-remote-callers-sign-in-token-doesnt-grant-mailread), [the caller isn't on the allowed list anymore](docs/troubleshooting.md#this-remote-caller-isnt-on-bridge-mail-mcps-allowed-list-anymore), and [this tool isn't allowed for remote callers](docs/troubleshooting.md#this-tool-isnt-allowed-for-remote-callers), have plain words in the menu bar app. Local calls behave exactly as before.

- The token checks for remote access: the server reads your identity provider's keys over HTTPS and checks each remote caller's token (signature, issuer, audience, expiry, and subject on your allowed list) before anything else. Nothing uses them until the remote server arrives later in 0.3.0. Each refusal is logged with a fixed reason, never the token; see [refused a remote request](docs/troubleshooting.md#refused-a-remote-request). `pyjwt`, `cryptography`, and `httpx2`, already installed with the MCP library, are now direct dependencies.

- The remote server runs as a macOS service. `bridge-mail-mcp remote register` registers it with macOS, `remote start` turns remote access on and starts it, `remote stop` turns remote access off and stops it, `remote status` shows whether it's running and listening, and `remote unregister` removes it. While remote access is on, it starts when you log in and again after a crash; after `remote stop`, or with a settings problem, it stays stopped, and [troubleshooting](docs/troubleshooting.md#server-not-running) explains why. The `remote` commands refuse to run with `sudo`.
- The menu bar app's **Remote** tab: a **Remote access** switch that starts and stops the remote server the way `remote start` and `remote stop` do, the remote limit, the last remote call, requests refused for authentication, and the remote setup, read only. The Status tab gains a Remote line, red while remote access is on and the remote server isn't running, and yellow while remote access is off but a remote server still runs. The AI app line no longer counts the remote server, and is grey rather than red while only the remote server runs. `remote stop` and the switch now turn the setting off before they stop the server, so an interrupted stop still leaves remote access off at the next login. The Activity tab marks remote calls with their caller and can show only remote calls. See [the menu bar app](docs/app.md#remote) and the new troubleshooting entry, [remote access is on, but the remote server isn't running](docs/troubleshooting.md#remote-access-is-on-but-the-remote-server-isnt-running).
- The remote server: `bridge-mail-mcp serve --http` runs the MCP server over Streamable HTTP on `127.0.0.1` only, on `remote.port`, for a tunnel to reach. Every request to it needs a valid token from your identity provider, checked before anything else; without one it gets error 401 pointing at the server's protected resource metadata. Each call runs as the token's subject, under your settings, the remote ceiling, and the token's scopes, and shows in the activity log with transport `http`. It answers only your public address's host and two exact paths, caps request size, time, and connections, binds each session to the token that opened it, closes connections that are refused or sit idle, ends open requests when a caller loses access or its token expires, refuses a caller's calls past 16 running or waiting (`too_many_calls`), keeps library log text out of its logs, and counts refused tokens in its heartbeat. It refuses to start until `remote.public_url` and `remote.issuer` are set. New troubleshooting entries cover [start failures](docs/troubleshooting.md#the-remote-server-cant-start-remote-access-isnt-set-up) and [refused requests](docs/troubleshooting.md#refused-a-request-for-another-host-name). `starlette` and `uvicorn`, already installed with the MCP library, are now direct dependencies.

- The remote access guide is complete and checked against Auth0's, Cloudflare's, Tailscale's, and Anthropic's current documentation: Cloudflare Tunnel is now set up from Cloudflare's dashboard, the guide sets Auth0 tokens to last one hour and to be renewed while you're away, the guide says what Auth0's free plan leaves out, and the Claude example follows Claude's current connector screens and published addresses. The [threat model](docs/threat-model.md#remote-access) covers remote access: the identity provider, the tunnel provider, stolen tokens, and the agent's provider. New troubleshooting entries cover [Auth0 errors](docs/troubleshooting.md#auth0-errors), [Cloudflare error 524](docs/troubleshooting.md#cloudflare-error-524), and [Tailscale Funnel on macOS](docs/troubleshooting.md#tailscale-says-funnel-isnt-supported).

- The remote access guide was followed on a real setup with Auth0, Cloudflare Tunnel, and Claude, and fixed where it differed: how to find the Auth0 tenant's full domain, the second token lifetime Auth0 requires, the API's **Application Access** grant without which Claude can't connect, the Test Application Auth0 creates by itself, the callback URLs on the application's URLs tab, step 2.4 granting both permissions in Auth0 so that the remote limit on your Mac is the one switch for what remote agents may do, and a new step 2.6 that turns off sign-ups and other sign-in methods, deletes unused applications, and limits how long a sign-in lasts. Before you start now says to update every copy of bridge-mail-mcp, because an older copy locks every tool once remote settings are saved. New troubleshooting entries cover [an agent that can't connect without showing a sign-in page](docs/troubleshooting.md#the-agent-cant-connect-and-no-sign-in-page-appears) and [every tool refusing after setting up remote access](docs/troubleshooting.md#every-tool-refuses-after-setting-up-remote-access).

### Changed

- The activity log moves to format 3: each remote server's heartbeat row gains the number of requests it refused for authentication and the time of the newest. Nothing about a refused token is stored. A 0.3.0 server upgrades a 0.1.0 or 0.2.0 `activity.db` in place and keeps its entries; after that, a 0.2.0 server or app can't use it, so update both together. The app reads formats 1 to 3. See [the activity log was made by a newer version](docs/troubleshooting.md#the-activity-log-was-made-by-a-newer-version-of-bridge-mail-mcp).
- Tighter remote access, from the independent security review before 0.3.0:
  - Remote tokens must say when they were issued and can't be issued for more than 24 hours (new reason `too_long_lived` in [refused a remote request](docs/troubleshooting.md#refused-a-remote-request)).
  - A token's mail permissions are the ones every permission claim in it agrees on, so an agent that asked Auth0 for only `mail:read` gets only that.
  - A caller who loses access has its sessions closed as well as its requests, and an open request ends when its token expires even if the Mac slept.
  - New connections must send a request within 3 seconds.
  - Refused requests write at most one line a minute of each kind to `server.log`, with a count, so a flood can't push everything else out.
  - The guide has a new section, [if a token leaks](docs/remote.md#if-a-token-leaks).
- `settings.json` can now be format 2. A file with a `remote` section must say `"schema_version": 2`; files without one stay at 1, so 0.2.0 tools keep reading them. A 0.2.0 server or app refuses a format 2 file, so update both before adding remote settings. The menu bar app keeps the `remote` section when it saves other changes.

### Fixed

- The remote server could lose a `401` (or other refusal) when the request body arrived after the headers: the connection was reset before the client read the answer. It now reads the rest of a small body first.
- A remote caller can no longer flood the activity log. Each one may make 60 calls at once and then 60 a minute; past that, calls are refused as `calls_too_fast`, with one activity row a minute for them ([troubleshooting](docs/troubleshooting.md#this-remote-caller-made-too-many-calls-in-a-short-time)). When the log holds more than 100,000 calls, refused calls and calls that touch no mail are removed before the ones that read or change mail, so a flood can't push out the record of what a caller read. Local calls have no rate limit. Found by the security review before 0.3.0.
- The app's Remote tab offers **Stop the remote server** whenever remote access is off but a remote server is still running, and warns when the remote server uses a different data folder from the app, which its switch can't control. A failed stop no longer hides a server that is still running.
- The remote commands, from the security review before 0.3.0:
  - Every command now refuses to run with `sudo`, not only the `remote` ones, because a root-owned settings file would stop the app from pausing.
  - Settings writers give up after waiting 5 seconds for another writer ([troubleshooting](docs/troubleshooting.md#another-program-is-changing-the-settings-and-didnt-finish-within-5-seconds)).
  - `remote unregister` turns remote access off first, a failed `remote start` unloads whatever launchd loaded, and `remote stop` tries to stop the server even when launchctl can't report its state.
  - `remote status` reports a program listening on the remote port while the service is stopped, and reads the service file safely.
  - The service runs Python with `-I`. Run `uv run bridge-mail-mcp remote register` again after updating to get it.
  - `register` refuses a Python that can't load bridge-mail-mcp in isolated mode, and warns when other users could change what it runs. `remote start` refuses, and `remote stop` says the server comes back at login, when the service uses a different data folder from the command.

- A tool call can no longer wait forever on a Bridge that keeps its connection open but stops answering. Every call now stops after 2 minutes with "Bridge didn't finish answering within 2 minutes" ([troubleshooting](docs/troubleshooting.md#bridge-didnt-finish-answering-within-2-minutes)). Before, the 60-second read limit restarted each time Bridge sent anything, and a call could wait for good, local and remote alike.

## [0.2.0] - 2026-12-09

### Added

- The menu bar app, for macOS 15 or later. Its icon turns green, yellow, or red within a few seconds of any change, by the rules in [docs/app.md](docs/app.md#the-icon). Its menu has Pause or Resume and Open at Login. Its window has four tabs:
  - **Status:** whether an AI app is running the server, the settings, Bridge, and Bridge's certificate, with the time each was checked.
  - **Activity:** every tool call, with refused calls highlighted and their reasons in plain words.
  - **Permissions:** the profile, tool switches, blocked folders, pause, and subject logging. Each change applies to the assistant's next tool call.
  - **Account:** the Bridge account, read only.
- The app is a download, signed with the project's Developer ID and notarized by Apple, so it opens without security warnings and needs no Xcode. See [install the menu bar app](docs/install.md#optional-install-the-menu-bar-app). `scripts/release-app.sh` builds, signs, notarizes, and zips it for each release. Building from source is in the [development guide](docs/internal/development.md#swift-app).
- The app saves `settings.json` by the server's own rules, and CI checks that the server accepts exactly what it writes. It never creates or changes a missing or broken settings file, and if Pause fails, it gives the Terminal command that always works.
- The app compares blocked folder names the same way the server does, so the two agree on every folder the app adds. A name it can't be sure to compare the same way is refused, with a message saying how to block it with the `settings` command.
- The app reads `activity.db` without ever changing or creating anything, and never opens a linked or shared log. It treats everything in the log as untrusted text.
- Documentation for the app: [docs/app.md](docs/app.md), its section in the install guide, every message it shows with its fix in troubleshooting, and what it can and can't do in the threat model.

### Changed

- The activity log (`activity.db`) is now format 2: each server's heartbeat row also records whether Bridge's certificate matched the pin the last time the server connected, so the menu bar app can show it. The server reads the pin file to notice a missing pin or a repin, and never connects to Bridge just to check. A 0.2.0 server upgrades a 0.1.0 log in place and keeps its entries. Update the server before or together with the app: an older server refuses a format 2 log and so refuses every call, with [the activity log was made by a different version of bridge-mail-mcp](docs/troubleshooting.md#the-activity-log-was-made-by-a-different-version-of-bridge-mail-mcp).
- A settings file with a `\u` escape for half of a character pair on its own (such as `\ud800`) is now invalid, so every tool refuses until it's fixed, the same as a file that isn't UTF-8. These escapes aren't real text, and the menu bar app can't read them. Settings commands never write them.

## [0.1.0] - 2026-12-08

### Added

- `serve`: runs the MCP server over stdio, the command MCP apps start. It works with clients using either the 2025-11-25 handshake protocol or 2026-07-28. Every call goes through one guard that reads the settings again, checks the profile and arguments, writes the call to the activity log before the tool runs (refusing if it can't), and turns errors into plain sentences. Unexpected errors are described only in `server.log`.
- `setup`: asks for the Bridge account details, stores the Bridge password in the macOS Keychain (macOS prompts for it, so it never appears on a command line or in a file), and pins Bridge's certificate only after you compare its fingerprint with the copy Bridge exports and type the whole word `yes`. Each part is saved as soon as it's done. `setup --repin` trusts Bridge's new certificate after it changes.
- `check`: one `OK` or `FIX` line each for settings, Keychain password, pinned certificate, Bridge reachable, and certificate matches the pin.
- `check` now logs in to Bridge once and logs out, and shows `OK    Bridge accepts the login`. The password is sent only after Bridge's certificate matches the pin.
- `client-config`: prints the block to add to your MCP app's settings, with this install's command path.
- Read tools: `get_permissions`, `list_folders`, `list_recent`, `search`, `read_message`, and `read_thread`. Reading never marks mail read; HTML is converted to text without loading anything; message bodies come back inside an untrusted-content block that an email can't close. A damaged or hostile message gets a short note in place of its body, and one unreadable message doesn't fail a whole thread.
- `mark_as_read` option for `read_message` and `read_thread`. Reading still peeks by default; marking read needs the same permission as `set_flags`.
- `mark_as_read` on `read_message` and `read_thread` now marks messages read when `set_flags` is allowed. The settings are checked again just before marking, so pausing in between marks nothing.
- Write tools for the `organize` profile: `create_draft` (new, reply, and forward drafts saved in Drafts, never sent), `move_message` (one IMAP MOVE; Trash, Spam, and blocked folders refused), and `set_flags` (read, unread, flagged, unflagged only).
- The settings are also checked again just before a draft is saved, a message is moved, or flags change, so pausing mid-request changes nothing. `create_draft` returns the recipients it wrote and notes when a reply goes to a Reply-To address that differs from the sender. Reply recipients are bare addresses; display names can't contain `@`, `<`, or `>`; address domains must be ASCII. Long Message-IDs from other mail systems are written intact so replies thread.
- The tool list shows `get_permissions` and the tools the profile allows, and MCP apps are told within about 2 seconds when that changes. The activity log records the folder (only one the mail server listed or opened), the message count, and a count-only summary for each call.
- A call that a rule stops inside a tool, such as a move into Trash or Spam, a blocked folder, or a flag other than read and flagged, is recorded in the activity log as `refused` with the rule's code, not as an error.
- Settings file loading that fails closed: if the file is missing, unreadable, or invalid, every tool refuses. `settings show` lists every problem in plain language, with the line or setting name for each.
- Ports and other numbers in the settings file must be whole numbers without a decimal point, and `imap_host` must be `127.0.0.1` or `::1`.
- An `_about` note at the top of the settings file that points to the configuration docs, since JSON doesn't allow comments.
- `settings` commands (`show`, `profile`, `tool`, `block-folder`, `unblock-folder`, `subjects`) and `pause` and `resume`. `pause` works even when the settings file is broken: it keeps a copy of the broken file, replaces it with a paused one, and says what it reset. Only `setup` and `pause` create a settings file; other commands refuse when there isn't one. Write failures are reported as plain messages.
- Permission rules for every tool, including `mark_as_read`, Trash and Spam blocking by role and by name anywhere in a folder's path, blocking of folders inside a blocked folder, and the `\Seen` and `\Flagged` flag limit.
- Activity log (`activity.db`): one row per tool call with the transport and caller, written before the tool runs, with refusals stored as codes and subjects only when turned on. Rows older than 30 days are removed at startup and daily, and only the newest 100,000 are kept. A damaged log, including one damaged behind a valid header, is set aside and a new one started; the three newest damaged copies are kept. The log refuses to open through a symlink, folder, hard link, or another user's file, and every opening problem makes tools refuse with "the activity log can't be opened". Several servers can start at once safely, a server follows a log that another server replaced, and a log that couldn't be opened is tried again on the next call.
- Heartbeat: each running server updates its own row every 2 seconds with its settings state and, every 10 seconds, whether Bridge's port answers.
- Diagnostic log at `logs/server.log`, readable only by you, rotated at 1 MB with 3 old copies kept. It records when the settings file becomes invalid, paused, or valid again, with the reason. The reason stays in `server.log`; your MCP client's log gets a fixed line. Several servers can share the log safely. If `server.log` can't be used, the server still starts and logs to your MCP client's log only.
- `docs/threat-model.md`: what bridge-mail-mcp protects against, where its limits stop, what is stored on your Mac and what leaves it, and what you are trusting.
- Install guide: check the Claude Desktop backup exists before editing, and note that the Claude app may start more than one copy of the server. Troubleshooting covers running `uv sync` outside the `server` folder.
- Install guide: after changing the profile, restart your AI app if it doesn't show the new tools (the Claude Desktop section says how). `tools.md` records that moving into a `Labels/` folder adds a label on real Bridge 3.27.2.
- Continuous integration: lint, type checks, tests with coverage gates, dependency vulnerability and license checks, docs checks, CodeQL, and secret scanning.
- Project specification, contributor brief, and decision records.
- Release process, testing strategy, and security review process.
- MIT license, security policy, and pull request template.
- Install guide, configuration reference, tools reference, and troubleshooting guide.
