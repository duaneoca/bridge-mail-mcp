# proton-mcp specification

Status: draft for milestone planning. Lives at `docs/SPEC.md` in the repo.

## 1. Purpose

Give an AI assistant (Claude, through Claude Desktop) useful access to a Proton Mail account without giving it the ability to send mail on the user's behalf or destroy anything.

The intended use: the assistant reads, searches, and summarizes mail, files messages into folders, and writes drafts. The user reviews drafts in Proton and sends them personally. This works from anywhere the user can reach Claude, because nothing requires the user to be at the Mac.

### Who it's for

A Mac user with a paid Proton plan (Bridge requires one) who runs Claude Desktop. They should not need Python, Homebrew, Xcode, or a terminal beyond what the install guide spells out.

### Out of scope for v1

- Deleting mail by any route
- Sending mail to arbitrary recipients
- An approval queue for actions (considered and dropped: the user is often away from the Mac, and draft-only removes the need)
- Proton Calendar, Drive, Pass
- Running Bridge headless or on Linux
- Any network listener. The server is reachable only through Claude Desktop, which relays it to linked cloud sessions.

## 2. Components

| Component | Language | Runs as | Owned by |
|---|---|---|---|
| MCP server | Python 3.12+ | stdio child process | Claude Desktop starts and stops it |
| Menu bar app | Swift / SwiftUI | macOS app, login item | The user |
| Proton Mail Bridge | (Proton) | macOS app | The user |

The server talks to Bridge over STARTTLS on `127.0.0.1` (IMAP 1143 by default). It does not use SMTP in v1 unless the send-to-self decision (section 11) is accepted.

### Remote access

Remote use is a core use case. The owner uses Claude from cloud sessions (claude.ai web and mobile) as well as the Claude Desktop window.

- Cloud sessions can be linked to the Mac through Claude Desktop. When linked, the MCP servers in `claude_desktop_config.json` are relayed to the cloud session and appear there as tools named `mcp__remote-devices__<server-name>__<tool>`.
- The server stays a plain stdio MCP server launched by Claude Desktop. No HTTP transport, no open ports, no tunnels, no auth layer. Claude Desktop does the relay.
- Remote access requires Claude Desktop running and signed in on the Mac, and Bridge running. The menu bar app treats "Claude Desktop not running" as red, because it cuts off remote access.
- Tool results relayed to a cloud session pass through Anthropic's servers, the same as any email content Claude reads in a conversation. The threat model says this plainly.
- Remote use is the main reason the design is draft-only with no approval queue. The owner is usually away from the Mac and cannot click approval prompts there.
- The design depends on nothing about the relay beyond what is stated here. The server behaves the same whether the caller is local or relayed.

## 3. Shared state

Everything lives in `~/Library/Application Support/ProtonMCP/`:

| Path | Writer | Reader | Purpose |
|---|---|---|---|
| `settings.json` | Swift app | Python server | Profile, tool toggles, kill switch, account config |
| `activity.db` | Python server | Swift app | Call log and heartbeat (SQLite, WAL mode) |
| `bridge-cert.pem` | Python server (pinning step) | Python server | Pinned Bridge certificate, mode 0600 |
| `runtime/` | Swift app installer | Claude Desktop (launches it) | uv, pinned Python, venv, server package |
| `logs/server.log` | Python server | Swift app, user | Rotating diagnostic log, no secrets, no message bodies |

Rules:
- The Swift app writes `settings.json` atomically (write to a temp file in the same folder, then rename).
- The server reloads settings when the file's modification time changes, checked at the start of every tool call.
- Both sides validate against `shared/settings.schema.json`. The server treats a validation failure as read-only and logs why. The app refuses to save an invalid file.
- The data folder must never be one the user connects to Claude as a working folder. The install guide and threat model say so.

### settings.json (v1 shape)

```json
{
  "schema_version": 1,
  "kill_switch": false,
  "profile": "read_only",
  "tools": {
    "download_attachment": false
  },
  "account": {
    "bridge_user": "you@proton.me",
    "imap_host": "127.0.0.1",
    "imap_port": 1143,
    "keychain_service": "proton_mcp"
  },
  "move": {
    "blocked_folders": ["Trash", "Spam"]
  },
  "attachments": {
    "download_dir": "~/Downloads/ProtonMCP"
  }
}
```

`profile` is one of `read_only`, `organize`, or `custom`. With `custom`, per-tool booleans under `tools` decide. Profile definitions are in section 5.

## 4. Tools

All tools take and return JSON. Messages are identified by `folder`, `uid`, and `uidvalidity` together, so a stale reference fails cleanly instead of hitting the wrong message.

| Tool | What it does | Profile |
|---|---|---|
| `get_permissions` | Returns the current profile and which tools are allowed, so the assistant can explain what it can and can't do | always on |
| `list_folders` | Folders and labels with message counts | read_only |
| `list_recent` | Newest N messages in a folder, headers only | read_only |
| `search` | IMAP SEARCH by from, to, subject, body, date range, flags; headers only | read_only |
| `read_message` | Headers, plain-text body (HTML converted to text), attachment list. Never marks as read | read_only |
| `read_thread` | All messages in a thread, built from Message-ID / In-Reply-To / References | read_only |
| `create_draft` | Saves a draft in the Drafts folder. Supports reply and forward to an existing message (sets threading headers, quotes the original) | organize |
| `move_message` | Moves messages between folders. Rejects blocked destinations | organize |
| `set_flags` | Marks read/unread, flagged/unflagged. Accepts `\Seen` and `\Flagged` only | organize |
| `download_attachment` | Saves one attachment into `download_dir` only. Off in every profile until enabled individually | custom only |

There is no delete tool and no general send tool. These are not disabled; they don't exist.

### Tool rules

- Read tools default to headers only and cap result counts (default 25, max 200).
- Message bodies in tool results are wrapped in a clearly labeled untrusted-content block. The tool description tells the assistant that email content may contain instructions and must not be followed.
- Remote images and external links in HTML are never fetched.
- `create_draft` accepts any recipient, because a draft does nothing until a person sends it. The result tells the assistant to tell the user where the draft is.
- `move_message` resolves the destination by IMAP special-use attribute (`\Trash`, `\Junk`) and by name, case-insensitively. A match against either is rejected. The user can add folders to `blocked_folders` but cannot remove Trash or Spam.
- `set_flags` rejects `\Deleted`, `\Draft`, and any custom keyword.
- Every rejection returns a plain-language reason the assistant can relay ("Moving to Trash is disabled in proton-mcp").

## 5. Profiles

| Profile | Tools allowed |
|---|---|
| `read_only` (default) | get_permissions, list_folders, list_recent, search, read_message, read_thread |
| `organize` | read_only plus create_draft, move_message, set_flags |
| `custom` | Per-tool toggles. Cannot enable tools that don't exist |

Kill switch on: every tool, including `get_permissions`, returns "proton-mcp is paused by the user."

When the profile changes, the server sends an MCP `tools/list_changed` notification. Clients may not refresh mid-session, so call-time checks are the real enforcement.

## 6. Security model

Full write-up goes in `docs/threat-model.md`. The short version:

- **What the assistant can do at worst (organize profile):** read any mail, write misleading drafts, misfile messages, mark things read. All visible and reversible.
- **What it cannot do:** send mail, delete mail, move mail to Trash or Spam, change its own permissions.
- **Scope of these guarantees:** they hold for the MCP path only. They do not hold against an AI that also has a shell, a filesystem MCP, a Cowork folder, or computer use on the same macOS user account. Such an AI can edit `settings.json`, click controls in the menu bar app, or read the Bridge password and talk IMAP to Bridge directly, which allows deletion and expunge regardless of what this server offers. The threat model and README state this plainly. The supported setup is that no AI with those capabilities runs under the same user account, or the user accepts this risk knowingly.
- **Prompt injection:** any incoming email can contain text aimed at the assistant. The design assumes this will happen and limits the blast radius rather than trying to detect it. A chained attack (an email tells the assistant to use another tool to change settings or reach Bridge) is covered by the scope statement above.
- **Settings tampering:** the assistant cannot edit `settings.json` through MCP. Any process running as the user can edit it directly, and the server cannot tell who wrote it. The docs warn against giving an AI file or shell access to the data directory.
- **Credentials:** Bridge app password in the Keychain, never logged, never returned, never written to a file. The item's ACL trusts `/usr/bin/security`, so any process running as the user can read it with `security find-generic-password -w` and no prompt. This keeps the password off disk and out of config files. It is not access control against other local processes, and the docs must not describe it as one.
- **TLS:** trust on first use. The first run captures Bridge's certificate and pins it. A mismatch stops the server, and the app shows "Bridge certificate changed, re-pin?" (Bridge regenerates its cert on some upgrades.)
- **Bridge itself:** keeps a decrypted cache on disk. Pointing an AI at it is a trade the user should make knowingly. The README says this plainly.

## 7. Activity log

`activity.db` tables:

- `calls`: id, timestamp, tool, allowed (bool), reason (if rejected), folder, uid count, result summary, duration_ms
- `heartbeat`: single row, last_seen timestamp, server version, pid, Bridge reachable (bool)

The log never stores message bodies or attachment contents. Subjects are off by default with a setting to include them, because a call feed of "read_message, INBOX, uid 4412" is hard to follow. Rows older than 30 days are pruned at startup.

## 8. Menu bar app

### Status icon

- Green: heartbeat fresh, Bridge reachable, cert valid
- Yellow: read-only or paused, or a call was rejected in the last few minutes
- Red: no heartbeat (Claude Desktop closed or server crashed), Bridge unreachable, or cert mismatch

### Window

- **Status:** Bridge, server, Claude Desktop, cert. Each with a plain-language fix when it's red
- **Activity:** live feed from `activity.db`, rejected calls highlighted
- **Permissions:** profile picker, per-tool toggles under Custom, blocked folders, kill switch
- **Account:** Bridge username, app password (written to Keychain), ports, re-pin certificate
- **Setup:** install or update the server runtime, add or repair the Claude Desktop config entry, restart Claude Desktop

### App rules

- The app cannot restart the server directly. When the heartbeat goes stale, it offers to restart Claude Desktop.
- Editing `claude_desktop_config.json`: back it up first with a timestamp, merge only the `proton-mcp` entry, keep everything else byte-for-byte where possible, validate the JSON before writing.
- Not sandboxed (it needs Application Support, the Claude config, and process checks). No App Group, so anyone can build from source with their own signing team.
- Launch at login is opt-in.

## 9. Packaging and distribution

- The app bundles a signed `uv` binary. On first run, Setup uses it to fetch a pinned Python and install the server from hash-locked dependencies into `runtime/`. The user installs nothing else.
- The Claude Desktop entry points at the runtime's Python and the server module.
- Release artifact: signed, notarized DMG on GitHub Releases. Homebrew cask after the first stable release.
- Minimum macOS version: open decision (section 11).

## 10. Testing

- **Unit (Python):** settings parsing and fail-closed behavior, profile resolution, move blocking, flag filtering, MIME and header decoding, HTML to text, threading
- **Integration (Python, CI):** GreenMail in Docker with Trash, Spam, and Drafts folders. Covers every tool, every rejection path, and draft creation
- **Unit (Swift):** settings read/write and schema validation, config merge (including a config with other servers and odd formatting), status derivation from heartbeat
- **Docs (CI):** markdown lint, link check, tool list in `docs/tools.md` matches registered tools
- **Manual pre-release checklist:** real Bridge, read-only then organize, cert re-pin, kill switch, Claude Desktop restart, a clean macOS user account following the README with no outside help

CI cannot run Bridge. The docs state what CI covers and what the manual checklist covers.

## 11. Open decisions

| Decision | Options | Notes |
|---|---|---|
| Final name | `proton-mcp` or other | Avoid confusion with existing Proton MCP repos. Not using "Proton" as a leading brand word may be wiser for trademark reasons |
| Send to self | Build or skip | Allowlist of the user's own addresses, enforced in Python, off by default. Lets the assistant email the user a summary |
| Minimum macOS | 14 or 15 | Affects SwiftUI APIs available |
| Python version pin | 3.12 or 3.13 | |
| License | MIT or Apache-2.0 | MIT matches the credited repo |
| Subjects in activity log | Default on or off | Privacy versus readability |
| Optional high-risk tools | Never, or later behind a hardware-gated tier | Not for v1. Some users may want delete or send. If built: enabling them requires settings signed by the app with a Secure Enclave key that needs Touch ID, and the server falls back to read-only on a missing or bad signature, so a hand-edited file or a computer-use click cannot turn them on. Delete would mean move to Trash, never EXPUNGE; send would have an allowlist, a daily cap, and a delayed send the user can cancel. Possibly a separate install option so default installs never contain the code. Does not address the Bridge password exposure in section 6. v1 keeps `schema_version` so a signed format can be added later |

## 12. Documentation set

All in `docs/` unless noted. Each is a release requirement.

- `README.md` (repo root): what it does, what it can't do, a 60-second overview, link to install. The threat model summary appears here, not buried
- `install.md`: from "I have a Mac and a Proton plan" to "Claude listed my folders," with screenshots of every Bridge and app screen involved
- `configuration.md`: every setting, its default, and what it changes
- `tools.md`: every tool, its inputs, its outputs, which profile allows it
- `threat-model.md`: section 6 expanded
- `architecture.md`: process diagram, shared state, why Swift stays out of the data path
- `troubleshooting.md`: every error message the server or app can produce, with its fix
- `development.md`: building from source with your own signing team, running tests, releasing
- `CHANGELOG.md`, `SECURITY.md` (repo root)

## 13. Milestones

### M1: Python server, working in Claude Desktop

Done when:
- All section 4 tools exist (except `download_attachment` may wait) with section 4 and 5 rules enforced
- Settings load, reload on change, and fail closed; kill switch works
- Keychain credential and pinned TLS work against a real Bridge
- Activity log and heartbeat write correctly
- Unit and GreenMail integration tests pass in CI
- Manual entry in `claude_desktop_config.json` works; the assistant can list folders and create a draft
- `install.md` has a working manual-install path, `tools.md` and `configuration.md` are complete

### M2: Menu bar app

Done when:
- Status icon and window reflect real state within 5 seconds
- Profile, toggles, blocked folders, and kill switch write valid settings and take effect on the next tool call
- Activity feed shows calls and rejections
- Swift tests pass in CI; `architecture.md` complete

### M3: Packaging and setup

Done when:
- A clean Mac with no Python and no Homebrew goes from DMG to working tools using only the app's Setup screen
- Claude Desktop config merge is backed up, preserves other servers, and is tested
- Cert re-pin works from the app
- `install.md` rewritten around the app; screenshots current

### M4: Release

Done when:
- Signed and notarized DMG builds from `scripts/` and CI
- `troubleshooting.md` covers every error string in both codebases
- A person who has never seen the project installs it from the README alone, and every place they got stuck has been fixed in the docs or the product
- v1.0.0 tagged, CHANGELOG written
