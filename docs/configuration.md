# Configuration

bridge-mail-mcp reads its settings from one file:

```text
~/Library/Application Support/BridgeMailMCP/settings.json
```

`bridge-mail-mcp setup` creates it. The server rereads it before every tool call, so changes take effect on the assistant's next request. You don't need to restart anything. Some AI apps keep showing the old list of tools until they restart, but a tool your settings don't allow still refuses.

## Change settings with commands

The safest way to change settings is with the `settings` commands. They check your change before saving it, so a typo can't break the file. Run them from the server folder:

```bash
cd ~/bridge-mail-mcp/server
```

| To do this | Run |
|---|---|
| See current settings | `uv run bridge-mail-mcp settings show` |
| Switch profile | `uv run bridge-mail-mcp settings profile organize` |
| Turn one tool on or off (custom profile) | `uv run bridge-mail-mcp settings tool create_draft on` |
| Block moves into a folder | `uv run bridge-mail-mcp settings block-folder "Folders/Receipts"` |
| Unblock a folder | `uv run bridge-mail-mcp settings unblock-folder "Folders/Receipts"` |
| Include subjects in the activity log | `uv run bridge-mail-mcp settings subjects on` |
| Set up remote access (from 0.3.0) | `uv run bridge-mail-mcp settings remote ...`; see [remote access](remote.md#step-3-tell-bridge-mail-mcp-about-it) |
| Turn remote access on or off | `uv run bridge-mail-mcp settings remote on` or `off` |
| Pause everything | `uv run bridge-mail-mcp pause` |
| Resume | `uv run bridge-mail-mcp resume` |

From release 0.2.0, if you installed the [menu bar app](app.md), the **Permissions** tab of its Settings window changes the same settings: profile, tool switches, the folders mail can't be moved into, pause, and subjects. It checks each change the same way the commands do and never saves a broken file. The app and the commands can be used side by side; each waits for the other to finish saving.

You can also edit the file in a plain text editor. If you use TextEdit, turn off **Smart Quotes** in **Edit > Substitutions** first, because curly quotes break the file. If the **Format** menu shows **Make Plain Text**, choose it.

## If the file is missing or broken

bridge-mail-mcp **fails closed**. If the settings file is missing, can't be read, or has any mistake in it, **every tool refuses**, so the assistant gets no mail at all, and the server logs the reason. Nothing in a broken file is trusted, not even settings that look correct. The assistant is told the settings have a problem, and `uv run bridge-mail-mcp settings show` lists what's wrong, with the line number or setting name for each problem. See [troubleshooting](troubleshooting.md#bridge-mail-mcps-settings-file-has-a-problem-so-every-tool-refuses-until-its-fixed) for how to read it.

The settings commands and the menu bar app won't edit a broken file, so they can't make it worse. The exception is `pause`: it saves a copy of the broken file (named `settings.json.invalid-` plus the date and time) and then replaces it with a new, paused, read-only file. It keeps your `account` section if that section on its own is correct, so you don't have to run setup again. It keeps your [`read`](#read) section the same way, so private folders stay private. If the `read` section is broken, or `pause` can't tell whether the file had one (for example, the section's name is misspelled, or `schema_version` isn't `1` or `2`), no folder is readable until you choose them again, and `pause` says so. It resets everything else to the defaults (read-only profile, no tool switches, no blocked folders, subjects off, remote access off and its settings removed) and tells you so. Copy any settings you want back from the saved copy, or set them again with the `settings` commands, then run `resume`. `pause` works with a broken file as long as the settings folder can be written to. If it can't save the copy, it changes nothing and tells you why.

The file must be strict JSON: no duplicate settings, no `\u` escapes for half of a character pair (`\ud800` to `\udfff` on their own; a correct pair such as `\ud83d\udceb` is fine), `true` and `false` rather than `1` and `0`, whole numbers without quotes or a decimal point (`1143`, not `"1143"` or `1143.0`), and no settings that aren't listed on this page.

## Profiles

A profile decides which tools the assistant may use.

| Profile | What the assistant can do |
|---|---|
| `read_only` (default) | List folders, list recent mail, search, read messages and threads without marking them read |
| `organize` | Everything in `read_only`, plus write drafts, move messages, and mark messages read or flagged (including while reading them) |
| `custom` | Everything in `read_only`, plus only the tools you switch on under `tools` |

No profile allows sending or deleting mail. Those tools don't exist.

## Pause everything

The kill switch makes every tool refuse, including `get_permissions`. The assistant gets the message "bridge-mail-mcp is paused by the user."

From 0.4.0, every tool also refuses while the [menu bar app](app.md#when-the-app-is-closed) is closed. Pausing is for stopping the assistant while the app stays open.

```bash
cd ~/bridge-mail-mcp/server && uv run bridge-mail-mcp pause
```

```bash
cd ~/bridge-mail-mcp/server && uv run bridge-mail-mcp resume
```

In the [menu bar app](app.md), choose **Pause** or **Resume** from the menu.

## Every setting

### Top level

| Setting | Default | What it does |
|---|---|---|
| `_about` | a note pointing to this page | A note for people reading the file. bridge-mail-mcp ignores it, so you can change it, as long as it stays text of up to 1,000 characters. JSON doesn't allow comments, so this is where the file explains itself. The `settings` commands and `pause` rewrite it each time they save. |
| `schema_version` | `1` | Version of the settings format: `1`; `2` when the file has a `remote` section; `3` when it has a `read` section, with or without `remote`. A section in a file whose version is too low is a mistake. Versions before 0.4.0 refuse a version `3` file, so an older server never ignores your private folders. The app and the `settings` commands set it for you. |
| `kill_switch` | `false` | `true` pauses every tool. |
| `profile` | `"read_only"` | `read_only`, `organize`, or `custom`. See [profiles](#profiles). |

### `tools`

Used only when `profile` is `custom`. Each entry is `true` (allowed) or `false` (not allowed). A tool that isn't listed is not allowed. The read-only tools are always allowed and aren't listed here.

| Setting | Default | What it does |
|---|---|---|
| `tools.create_draft` | `false` | Write drafts, replies, and forwards |
| `tools.move_message` | `false` | Move messages between folders |
| `tools.set_flags` | `false` | Mark messages read, unread, flagged, or unflagged, including the `mark_as_read` option when reading |
| `tools.download_attachment` | `false` | Not available yet. The file accepts `true` but it has no effect, and it is dropped the next time settings are saved, so you'll switch it on again once the tool ships. The `settings tool` command refuses to switch it on. |

### `account`

`setup` fills these in. Change them only if Bridge's settings change.

| Setting | Default | What it does |
|---|---|---|
| `account.bridge_user` | none | Your Bridge IMAP username. Up to 320 characters, on one line. |
| `account.imap_host` | `"127.0.0.1"` | Where Bridge listens. Only `"127.0.0.1"` or `"::1"` (this Mac) is accepted. Names such as `localhost` aren't, because a name could point somewhere else. |
| `account.imap_port` | `1143` | Bridge's IMAP port |
| `account.imap_security` | `"starttls"` | `starttls` or `ssl`. Must match the security setting Bridge shows. |
| `account.keychain_service` | `"bridge_mail_mcp"` | Name of the Keychain entry holding the Bridge password |

The Bridge password is never in this file. It is in your Mac's Keychain. To change it, run `uv run bridge-mail-mcp setup` again.

### `move`

| Setting | Default | What it does |
|---|---|---|
| `move.blocked_folders` | `[]` | Extra folders the assistant may not move mail into, matched by name, ignoring case. Folders inside a blocked folder are blocked too. Up to 200 folders, each up to 512 characters. The menu bar app calls this list **Don't move mail into these folders**. |

This setting only stops moves. The assistant can still read mail in a blocked folder. To keep mail from the assistant, use [`read`](#read).

Trash and Spam are always blocked, whether or not they're listed. You can't unblock them. So are folders named Junk, Bin, Deleted, Deleted Items, Deleted Messages, Junk Email, or Junk E-mail, including any folder with one of those names anywhere in its path, such as `Folders/Trash` or `Trash/Old`. Case doesn't matter.

### `activity`

| Setting | Default | What it does |
|---|---|---|
| `activity.include_subjects` | `false` | `true` records the subject of each message the assistant touched in the activity log. Off by default because any program on your Mac can read that log. |

### `attachments`

| Setting | Default | What it does |
|---|---|---|
| `attachments.download_dir` | `"~/Downloads/BridgeMailMCP"` | Not used yet. Reserved for the attachment download tool. |

### `read`

From release 0.4.0 ([decision 0029](internal/decisions/0029-private-folders.md)). Which folders the assistant can read. Without this section, it can read every folder. Local and remote callers get the same folders. The menu bar app's [**Permissions**](app.md#permissions) tab sets it from release 0.4.0, with a list of your folders to tick. `settings show` says which folders are readable, by count, without naming them.

| Setting | Default | What it does |
|---|---|---|
| `read.mode` | none, required | `all`: every folder. `all_except`: every folder but the ones in `hidden_folders`. `only`: just the folders in `readable_folders`. |
| `read.hidden_folders` | `[]` | The folders `all_except` keeps private, as Bridge names them, such as `Folders/Personal`. Matched ignoring case, like `move.blocked_folders`. Up to 200 folders, each up to 512 characters. |
| `read.readable_folders` | `[]` | The folders `only` lets the assistant read, as Bridge names them. Matched exactly, except that `INBOX` matches in any case. Same limits. |

Each mode uses its own list, so switching between them never turns a list of private folders into a list of allowed ones. A list the mode doesn't use is kept for later.

**All except the ones chosen** (`all_except`) is easier when only a few folders are private:

- Folders inside a hidden folder are hidden too, so hiding `Folders/Personal` hides `Folders/Personal/Taxes`.
- New folders are readable.
- All Mail, Starred, and every label are always hidden in this mode, because they also show mail from the hidden folders. So the assistant can't add labels either.
- A renamed folder becomes readable under its new name.

**Only the ones chosen** (`only`) is safer, because anything you didn't choose stays private:

- Names must match exactly, so folders inside a chosen one, new folders, and renamed ones stay private.
- All Mail is never readable in this mode, even if listed, because it holds every message.
- Starred and labels show messages from other folders, including private ones. Choose them only if that's what you want.
- An empty list means no folder is readable.

In both restricted modes:

- A private folder gets the same answer as one that doesn't exist: "Folder not found". The assistant isn't told its name.
- `list_folders` leaves private folders out, and `get_permissions` says only that some folders are private.
- A conversation read with `read_thread` leaves out messages in private folders, and says it may be incomplete.
- Moving mail into or out of a private folder is refused, and so are replies and forwards of private mail.
- The assistant can still save a new draft when Drafts is private, because saving reads nothing.

Sent, Drafts, and Trash can hold mail from any of your addresses. If you use `only` to keep the assistant to one address's folders, think about whether to include them.

If the settings file is deleted, a new one has no `read` section, so every folder is readable again. Set it again after creating a new file.

This setting limits what this server does. An AI that can also use other tools on your Mac, such as a shell, isn't limited by it. See the [threat model](threat-model.md).

### `remote`

From release 0.3.0. Remote access lets an AI agent running in the cloud reach your mail through a public web address. It is off unless this section exists and `remote.enabled` is `true`. Set it up by following [remote access](remote.md), which explains each value. A mistake in this section makes every tool refuse, local ones too, the same as any other mistake in the file.

| Setting | Default | What it does |
|---|---|---|
| `remote.enabled` | `false` | `true` lets the remote server answer tool calls. It can only be `true` when `public_url`, `issuer`, and at least one subject are set; otherwise the file is invalid. With `false`, every remote call refuses with "Remote access is turned off", even if the remote server is running. Local use doesn't change. |
| `remote.public_url` | none | Can be left out while you set up, but remote access won't start without it. The web address your tunnel gives the server, including the path, such as `https://mail.example.com/mcp`. Must start with `https://`, with a lower-case host name (not an IP address), no user name, `?`, or `#`, no `:443` (leave the port out), and no `.` or `..` in the path. Tokens must be issued for exactly this address, character for character. |
| `remote.issuer` | none | Can be left out while you set up, but remote access won't start without it. Your identity provider's issuer address, such as `https://example.us.auth0.com/`. Same rules as `public_url`. It must match what the provider reports character for character, including any trailing `/`. |
| `remote.allowed_subjects` | `[]` | The accounts allowed in, by the provider's subject ID (for Auth0, a value such as `auth0\|6571...`). Up to 20. An empty list lets nobody in. |
| `remote.max_profile` | `"read_only"` | The most a remote caller may do: `read_only` or `organize`. Remote calls get whichever is less: this, your `profile`, and the token's scopes. |
| `remote.port` | `8765` | The port the remote server listens on, on this Mac only (`127.0.0.1`). 1024 to 65535. Your tunnel points at it. Restart the remote server after changing it, or after changing `public_url`. |

The remote server never listens on any address but `127.0.0.1`. Only your tunnel can reach it.

## Example

```json
{
  "_about": "Settings for bridge-mail-mcp. Every setting is explained at https://github.com/duaneoca/bridge-mail-mcp/blob/main/docs/configuration.md Edit with care: if this file has any mistake, every tool refuses until it is fixed. To change settings safely, use: bridge-mail-mcp settings",
  "schema_version": 1,
  "kill_switch": false,
  "profile": "organize",
  "tools": {},
  "account": {
    "bridge_user": "you@proton.me",
    "imap_host": "127.0.0.1",
    "imap_port": 1143,
    "imap_security": "starttls",
    "keychain_service": "bridge_mail_mcp"
  },
  "move": {
    "blocked_folders": ["Folders/Taxes"]
  },
  "activity": {
    "include_subjects": false
  },
  "attachments": {
    "download_dir": "~/Downloads/BridgeMailMCP"
  }
}
```

## Other files in the same folder

| File | What it is |
|---|---|
| `activity.db` | Log of every tool call and whether it was allowed, plus a heartbeat from each running server with whether Bridge answers and whether its certificate matched. The menu bar app reads it. Never contains message bodies. Entries older than 30 days are removed automatically, and only the newest 100,000 are kept. |
| `.activity.db.lock`, `logs/.server.log.lock`, `.settings.lock` | Empty files that let several servers share the logs, and the commands and the menu bar app take turns saving settings. Leave them alone. |
| `bridge-cert.pem` | Bridge's pinned certificate, saved by `setup` |
| `logs/server.log` | Diagnostic log, including why the settings file was rejected. Never contains your password or message bodies. Kept to about 4 MB: when it reaches 1 MB it's renamed `server.log.1`, and the three newest old copies are kept. |

Don't give an AI app access to this folder. An AI that can edit `settings.json` can change its own permissions.
