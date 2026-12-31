# Troubleshooting

Start with the health check. It tests every part of the setup and says what to fix:

```bash
cd ~/bridge-mail-mcp/server && uv run bridge-mail-mcp check
```

Below are the messages you or your assistant may see, and how to fix each one. The headings are the messages themselves, so you can search this page for the text you saw.

## Installing

### zsh: command not found: uv

Terminal hasn't picked up uv yet. Close Terminal completely, open it again, and rerun the command. If it still fails, run the uv install command from [install step 2](install.md#step-2-install-uv) again.

### error: No `pyproject.toml` found in current directory or any parent directory

uv was run in the wrong folder. The server is in the `server` folder inside the download. Run the full command from the guide, which moves into that folder first:

```bash
cd ~/bridge-mail-mcp/server && uv sync
```

### fatal: destination path already exists

bridge-mail-mcp is already downloaded. To update it instead, see [update](install.md#update).

## Setup and connection

### bridge-mail-mcp is not set up yet

Setup hasn't been run, or the settings file has no account details.

```bash
cd ~/bridge-mail-mcp/server && uv run bridge-mail-mcp setup
```

### Setup asks questions, so run it in Terminal

Setup was started without a terminal, for example by another app or with input piped in. Open Terminal and run the setup command from [install step 4](install.md#step-4-connect-it-to-bridge).

### Setup was cancelled, or Stopped. Anything already saved was kept

Setup ended before it finished, because you pressed Control and D at a question, input ended, or you pressed Control and C. Whatever setup had already saved (account details, password, certificate) is kept. Run setup again to finish; it offers your earlier answers in brackets.

### Too many tries

Setup asked the same question five times without getting an answer it could use. Have Bridge's mailbox details open, then run setup again.

### The host must be this Mac

Setup only accepts `127.0.0.1` or `::1` as the IMAP host, because Bridge runs on your Mac and bridge-mail-mcp never sends your Bridge password to another computer. Press Return to accept `127.0.0.1`.

### The settings file is invalid, so setup didn't change anything

Setup won't overwrite a settings file that has a mistake in it, because that could lose your other settings. The message lists the problems. Fix them, or replace the file with a clean, paused one and run setup again:

```bash
cd ~/bridge-mail-mcp/server && uv run bridge-mail-mcp pause
```

```bash
cd ~/bridge-mail-mcp/server && uv run bridge-mail-mcp setup
```

Then turn the kill switch off with `uv run bridge-mail-mcp resume`.

### Can't reach Proton Mail Bridge

bridge-mail-mcp couldn't connect to Bridge at the host and port in your settings. The words in brackets say why:

- **nothing is listening there**: Bridge isn't running, or it uses a different port.
- **no answer in time**: something is on that port but didn't answer within 5 seconds (15 seconds for the whole exchange). Quit and reopen Bridge.
- **the secure connection failed; the security setting may be wrong**: Bridge's security setting (STARTTLS or SSL) doesn't match yours.

1. Make sure Proton Mail Bridge is open and signed in.
2. In Bridge, check the IMAP port and security setting in your mailbox details.
3. If they differ from your settings, run setup again and enter the values Bridge shows.

### Bridge didn't send an IMAP greeting in time

Your settings say `starttls`, and nothing on Bridge's port started the conversation. The usual cause is that Bridge is set to SSL, which waits for an encrypted connection instead. Check the security setting in Bridge's mailbox details. If it says SSL, run setup again and enter `ssl` for security. If it says STARTTLS, quit and reopen Bridge, then run `check` again.

### Bridge refused STARTTLS

Your settings say `starttls`, but the program on Bridge's port turned it down. Check the security setting in Bridge's mailbox details. If it says SSL, run setup again and enter `ssl` for security.

### The program on Bridge's port didn't answer like Bridge

Something other than Bridge is using that port. Check the port in Bridge's mailbox details and run setup again with it.

### Bridge closed the connection, Bridge didn't answer STARTTLS, or Bridge sent a line that was too long

The program on Bridge's port stopped part way or answered in a way Bridge doesn't. Quit and reopen Bridge, then run `check` again. If it keeps happening, another program may be using Bridge's port.

### Bridge sent unexpected data before TLS started

Something sent extra data at the moment the connection switched to encryption. That can be a sign that another program is interfering with the connection, so bridge-mail-mcp stopped. Quit and reopen Bridge, then run `check` again.

### Bridge didn't present a certificate

The secure connection started, but no certificate came back. Quit and reopen Bridge, then run setup again.

### The Bridge password isn't in the Keychain

The Keychain entry is missing, perhaps after the password was removed or the Mac was restored. Paste the password from Bridge's mailbox details on the menu bar app's [Setup](app.md#setup) tab and click **Save**, or run setup again.

### The Keychain couldn't save, look up, or read the Bridge password

macOS's `security` tool reported a problem, with the status number in the message. The usual cause is a locked Keychain: unlock it in Keychain Access, then try again. If you pressed Cancel or the two passwords you pasted didn't match, run setup again.

### The Keychain didn't answer in time

macOS may be showing a dialog asking whether to allow access to the Keychain. Answer it, then try again.

### The Bridge password in the Keychain isn't readable text

The stored item isn't a password bridge-mail-mcp can use. Paste the password again on the app's [Setup](app.md#setup) tab, or run setup again and replace the password when asked.

### Couldn't run /usr/bin/security

macOS's Keychain tool is missing or can't be run, which is very unusual. Restart your Mac and try again.

### Bridge rejected the username or password

`check` shows this as `FIX   Bridge accepts the login`. Tools show it too.

Bridge's mail password is different from your Proton account password. Copy both the username and the password from Bridge's mailbox details, then paste them on the app's [Setup](app.md#setup) tab, or run setup again.

Bridge changes this password if you remove and re-add your account in Bridge.

### No pinned certificate for Bridge

Setup hasn't saved Bridge's certificate yet, or the file was removed. Trust it on the app's [Setup](app.md#setup) tab, or run setup again and type `yes` at the certificate step.

### The certificate wasn't trusted

You didn't type `yes` at the certificate step (only the whole word counts; `y` doesn't), so bridge-mail-mcp won't connect to Bridge. Your other answers were saved. When you're ready, trust the certificate:

```bash
cd ~/bridge-mail-mcp/server && uv run bridge-mail-mcp setup --repin
```

### The certificate wasn't checked

Setup couldn't reach Bridge, so it skipped the certificate step. Your other answers were saved. Open Bridge, then run `setup --repin`.

### The pinned certificate can't be used

The file `bridge-cert.pem` in the data folder is damaged, isn't a plain file you own, isn't a certificate, or other accounts on this Mac could change it or its folder. Unless you changed the file yourself, treat this like [a changed certificate](#bridges-certificate-changed): check the fingerprint before you trust a new one. Then run `setup --repin`, check the fingerprint as [install step 4](install.md#check-the-certificate-fingerprint) shows, and type `yes` to replace it. Setup saves the new file with the right permissions.

When setup itself finds this, it says `WARNING: a certificate was trusted before, but its file can't be used`.

### Couldn't save the certificate

Setup couldn't write `bridge-cert.pem`, usually because the disk is full. Free some space and run `setup --repin`.

### Bridge's certificate changed

bridge-mail-mcp saw a different certificate than the one you trusted during setup, so it refused to connect. This usually happens after Bridge updates itself.

If you just updated, reinstalled, or reset Bridge, trust the new certificate on the app's [Setup](app.md#setup) tab, which compares it with the file you export from Bridge. From Terminal, setup shows a warning with the old and new fingerprints; check the new one against Bridge's own copy as [install step 4](install.md#check-the-certificate-fingerprint) shows, and type `yes` only if they match:

```bash
cd ~/bridge-mail-mcp/server && uv run bridge-mail-mcp setup --repin
```

If Bridge didn't change recently, something else may be answering on Bridge's port, pretending to be Bridge to get your Bridge password. Don't re-pin. Quit and reopen Bridge, then run `check` again. If the certificate still doesn't match Bridge's exported copy, restart your Mac and check again before you trust anything.

### bridge-mail-mcp only connects to Bridge on this Mac

The `account.imap_host` setting points somewhere other than this Mac. bridge-mail-mcp only talks to Bridge on your own Mac, so it doesn't send your Bridge password over a network. Set it back to `127.0.0.1` by running setup again.

## Settings

### bridge-mail-mcp's settings file has a problem, so every tool refuses until it's fixed

The settings file has a mistake, so the server refuses every tool and the assistant gets no mail until it's fixed. The menu bar app's Permissions tab shows what's wrong and offers **Repair…** (see [Permissions](app.md#permissions)). From Terminal, run this to see exactly what's wrong:

```bash
cd ~/bridge-mail-mcp/server && uv run bridge-mail-mcp settings show
```

It lists up to five problems, each with where it is. For example:

```text
Settings file is invalid, so every tool refuses until it's fixed.
2 problems:
- unknown setting 'profle'. Check the spelling against docs/configuration.md
- account.imap_port: should be a whole number, without quotes or a decimal point, but is 1143.0
```

- A name like `account.imap_port` means the `imap_port` setting inside the `account` section.
- If the file isn't valid JSON at all (a missing comma or bracket, or curly quotes), the message gives the line and column where reading stopped, such as `line 5, column 3`. The mistake is usually at the end of the line before.
- If a setting appears twice, the message names it and the line of the second one. If the same name is used in more than one section, it lists every line where the name appears, so you can find the section that has it twice.

- If you edited the file by hand, open it in a plain text editor and look for curly quotes, a missing or extra comma, a number written with quotes or a decimal point, or a misspelled setting name. See [configuration](configuration.md).
- If the problem is in the `account` section, run `uv run bridge-mail-mcp setup` again to rewrite it.
- If it says `remote.public_url` or `remote.issuer` should be an `https://` address, the address must start with `https://` and can't contain a user name, `?`, `#`, spaces, or letters outside A to Z. Copy it again from your tunnel or identity provider. See [remote access](remote.md).
- If it says `remote.enabled` can't be true until the other remote settings are set, either set them (see [remote access](remote.md)) or change `"enabled": true` to `false`.
- If it says `schema_version` should be 2 because the file has a remote section, change `"schema_version": 1` to `"schema_version": 2`. The `settings remote` commands do this for you.
- If it says the file has a `\u` escape for half of a character pair, search the file for `\ud8`, `\ud9`, `\uda`, `\udb`, `\udc`, `\udd`, `\ude`, and `\udf`. Each one must be part of a pair (such as `\ud83d\udceb`, one emoji). Delete any that stands alone, or type the character itself instead of the escape.
- The `settings` commands can't repair a broken file. They refuse to change it, so they can't make it worse.
- To start over from a clean file, click **Repair…** on the menu bar app's Permissions tab, or run `uv run bridge-mail-mcp pause`. Either one saves a copy of the broken file and writes a new, paused, read-only file that keeps a correct `account` section. Everything else goes back to the defaults, including blocked folders and remote access (switched off and its settings removed), and both say what was reset. Copy back what you want from the saved copy or set it again, then turn **Pause** off in the app or run `uv run bridge-mail-mcp resume`.

### Every tool refuses after setting up remote access

The log or the tool says every tool refuses because of these problems:

```text
- unknown setting 'remote'. Check the spelling against docs/configuration.md
- schema_version: should be 1, but is 2
```

A copy of bridge-mail-mcp older than 0.3.0 is reading settings that 0.3.0 wrote. Your AI app may run its own copy, in another folder. Find the folder in the AI app's MCP config, the path before `/server/.venv/bin/bridge-mail-mcp`, then update that copy:

```bash
cd ~/bridge-mail-mcp
```

```bash
git pull
```

```bash
cd server && uv sync
```

Use your copy's folder in the first command if it's somewhere else. These are the same steps as [update](install.md#update) in the install guide. Then quit your AI app completely and open it again, so it starts the updated copy.

If the menu bar app shows a problem at the same time, it's older than 0.3.0 too: download it from the same release, as in [install the menu bar app](install.md#optional-install-the-menu-bar-app).

### bridge-mail-mcp isn't set up yet

There's no settings file, so every tool refuses. Save your Bridge account on the menu bar app's [Setup](app.md#setup) tab, which creates a read-only settings file. From Terminal, run setup, which does the same:

```bash
cd ~/bridge-mail-mcp/server && uv run bridge-mail-mcp setup
```

### There's no settings file yet, so nothing was changed

The `settings` commands and `resume` only change an existing file. Run setup first, which creates a read-only settings file:

```bash
cd ~/bridge-mail-mcp/server && uv run bridge-mail-mcp setup
```

### Settings file is invalid, so it wasn't changed

A `settings` command found a mistake in the settings file and left it alone. Fix the mistake by hand (see [configuration](configuration.md)), or run `uv run bridge-mail-mcp pause` to replace the file with a clean, paused one. `pause` keeps a copy of the broken file next to it.

### Not saved, because the result would be invalid

The change you asked for would break a rule in the settings file, so nothing was saved. The message says which rule. The usual cause is `block-folder` with more than 200 folders, or a folder name longer than 512 characters. Unblock some folders, or use a shorter name.

### Couldn't write the settings file

bridge-mail-mcp couldn't save the settings file, so nothing changed. The message gives the reason, such as a full disk or a folder you can't write to. Free some disk space, or check that you own the settings folder:

```bash
ls -ld ~/Library/Application\ Support/BridgeMailMCP
```

The first column should start with `drwx` and the owner should be you. Then run the command again.

### Another program is changing the settings and didn't finish within 5 seconds

Only one program changes `settings.json` at a time. Another one, usually the menu bar app or a second Terminal window, held it for more than 5 seconds, so nothing was changed. Quit the menu bar app and run the command again. If it keeps happening, a stuck process is holding it: restart the Mac.

If you were turning remote access off, `remote stop` still stops the remote server after this message, so remote calls stop either way.

### Couldn't change the settings file

The same as above, but bridge-mail-mcp couldn't even open the settings folder to make the change. Check the folder with the command above.

### The settings file is invalid and couldn't be backed up

`pause` found a broken settings file and couldn't save a copy of it, so it left the file alone rather than lose it. While the file is broken, every tool refuses anyway. Fix the cause in the message (usually a full disk) and run `pause` again.

### Unknown tool

You named a tool that `settings tool` can't switch. The tools you can switch are `create_draft`, `move_message`, and `set_flags`.

### Remote access wasn't turned on, because remote.public_url, remote.issuer, remote.allowed_subjects isn't set yet

The message lists only what's missing, so you may see one or two of these names. `settings remote on`, and the app's **Remote access** switch, need the public address, the issuer, and at least one allowed subject first. Set each one under **Setup** on the app's Remote tab, or as [remote access step 3](remote.md#step-3-tell-bridge-mail-mcp-about-it) shows, then try again.

### That isn't a usable address, so nothing was changed

The public address or issuer, typed on the app's Remote tab or given to `settings remote url` or `settings remote issuer`, must start with `https://`, use a lower-case host name (not an IP address or `localhost`), and can't contain a user name, `?`, `#`, spaces, letters outside A to Z, `:443`, or `.` and `..` in the path. The full rule is under [`remote`](configuration.md#remote). Copy the address again from your tunnel (for `url`) or your identity provider (for `issuer`), and put it in single quotes if it has unusual characters.

### That subject starts or ends with a space

A subject with a space at either end can never match a token, so it isn't saved. Copy the subject again from your identity provider, without spaces. For Auth0 it's the **user_id**, such as `auth0|65f1...`, and goes in single quotes.

### That's the last allowed subject, and remote access is on

Removing it would leave remote access on with nobody allowed in. Switch **Remote access** off on the app's Remote tab, or run `uv run bridge-mail-mcp settings remote off`, then remove the subject.

### The port must be from 1024 to 65535, so nothing was changed

Choose a port from 1024 to 65535 that no other program on this Mac uses, and point your tunnel at `127.0.0.1` and that port. The default, 8765, is usually free.

### Trash and Spam are always blocked and can't be unblocked

That's a fixed rule. See [move](configuration.md#move) for the full list of always-blocked names.

### The bridge-mail-mcp app isn't open, so every tool refuses

From 0.4.0, the assistant can use bridge-mail-mcp only while the [menu bar app](app.md#when-the-app-is-closed) is open. Open it from Applications; the tools work again within a moment, without restarting your AI app. To have it open after every restart, turn on **Open at Login** on the Permissions tab.

If the app is open and the assistant still gets this message:

- Check for the red **The assistant's tools are off because of app.lock** line in Status and Activity, and see [its fix](#the-assistants-tools-are-off-because-of-applock).
- The AI app or the remote server may use a different data folder from the app's, set with `BRIDGE_MAIL_MCP_HOME`. The app's Remote tab says so for the remote server. Use the standard folder for both.

### bridge-mail-mcp is paused by the user

The kill switch is on, so every tool refuses.

```bash
cd ~/bridge-mail-mcp/server && uv run bridge-mail-mcp resume
```

### This tool is not allowed by the current profile

The assistant tried a tool that your profile doesn't allow. That's working as designed. If you want to allow it, change the profile. See [profiles](configuration.md#profiles).

### Too many calls from this caller are running or waiting

One caller had 16 calls running or waiting at once, so the next was refused at once (reason `too_many_calls`). Usually an agent sent many calls in a burst, or dropped its connection and tried again while the earlier calls still waited. It clears as the earlier calls finish. If it happens often from a remote caller you don't expect to be that busy, its token may be in the wrong hands: remove the subject with `uv run bridge-mail-mcp settings remote disallow-subject 'SUBJECT'`.

### This remote caller made too many calls in a short time

A remote caller made more than 60 calls in a burst, or kept on at more than 60 a minute, so the next call was refused at once (reason `calls_too_fast`). It clears by itself: the caller gets one call back each second. Only the first refused call in each minute appears in the activity log; `server.log` has a line with the count of the rest. Local AI apps on this Mac have no such limit.

An agent working through a big mailbox can hit this; it slows down rather than fails. If a remote caller you don't expect to be that busy hits it, its token may be in the wrong hands. See [stolen tokens](threat-model.md#stolen-tokens).

### This tool isn't allowed for remote callers

A remote caller tried a tool that your profile allows but the remote limits don't. Remote callers can do at most what `remote.max_profile` allows, and only what their token's permissions grant. That's working as designed. To allow organize tools remotely, both:

- set the ceiling: `uv run bridge-mail-mcp settings remote max-profile organize`
- grant the `mail:organize` permission to the user or application at your identity provider (for Auth0, see [step 2](remote.md#step-2-set-up-auth0))

### This remote caller isn't on bridge-mail-mcp's allowed list anymore

The caller signed in, but its subject was removed from `remote.allowed_subjects` since. bridge-mail-mcp checks the list on every call, so removing a subject stops that caller at once, even mid-session. If that's what you wanted, nothing more to do. If not, add it back with `uv run bridge-mail-mcp settings remote allow-subject 'SUBJECT'`.

### The remote caller's sign-in token doesn't grant mail:read

The token the remote agent signed in with has no `mail:read` permission, so it can't use any tool, not even `get_permissions`. Grant `mail:read` to the user at your identity provider (for Auth0, step 2.4 in [remote access](remote.md#step-2-set-up-auth0)), then have the agent sign in again so it gets a new token.

### Remote access to bridge-mail-mcp is turned off

A remote call arrived while remote access is off, or while it's on but missing its address, issuer, or allowed subjects. Every remote call refuses until it's on and complete. Local calls aren't affected. To turn it on, run `uv run bridge-mail-mcp settings remote on`, which names anything still missing.

## Activity log

These appear in `logs/server.log`, and in your MCP client's log for this server.

### The activity log was damaged. It was set aside and a new one started

SQLite couldn't read `activity.db`, so bridge-mail-mcp renamed it to `activity.db.damaged-` plus the date and time and started a new, empty log. Nothing else changed. Earlier entries are in the damaged copy; you can delete it once you no longer need them. bridge-mail-mcp keeps only the three newest damaged copies and deletes older ones.

### The activity log was made by a different version of bridge-mail-mcp

`activity.db` comes from a newer version of bridge-mail-mcp, or has a format number this version doesn't recognize, so this version leaves it alone. Because it can't log calls, it refuses them. (A log from an older version is upgraded in place, keeping its entries. A 0.3.0 server upgrades a 0.1.0 or 0.2.0 log this way, and after that a 0.2.0 server shows this message for it.) Update bridge-mail-mcp to the latest version, then quit and reopen every MCP client that uses it, so none still runs the old version. If you don't need the old entries, quit your MCP client, move `activity.db` out of the data folder, and start the client again:

```bash
mv ~/Library/Application\ Support/BridgeMailMCP/activity.db ~/Desktop/old-activity.db
```

### bridge-mail-mcp can't write its activity log, so every tool refuses until it can

bridge-mail-mcp writes every call to `activity.db` before it runs, and refuses any call it can't log. `server.log` says why. The causes and fixes are the same as for [the activity log can't be opened](#the-activity-log-cant-be-opened). It tries again on every call, so once the cause is fixed, the next call works.

### The activity log can't be opened

bridge-mail-mcp couldn't open or create `activity.db`, so it can't log calls, and it refuses them until it can. The text in brackets after the message says why. Common causes:

- **"isn't a regular file"** or **"isn't a regular folder"**: something other than a plain file is at `activity.db`, `activity.db-wal`, or `activity.db-shm`, such as a folder or a shortcut (symlink) to another file, or the data folder itself is a symlink. bridge-mail-mcp won't write through it. Quit your MCP client, move the item out of the data folder, and start the client again. To see what's there:

  ```bash
  ls -la ~/Library/Application\ Support/BridgeMailMCP/ ~/Library/Application\ Support/BridgeMailMCP/logs/
  ```

- **"belongs to another user"**: the file was created by a different macOS user, for example by running a command with `sudo`. Quit your MCP client, move the file out of the data folder, and start the client again. A new one is created.
- **"has another name (a hard link)"**: `activity.db` is also reachable under another name. Quit your MCP client, move `activity.db` out of the data folder, and start the client again.
- **"changed while it was being opened"**: something replaced `activity.db` at the moment the server opened it. Start your MCP client again. If it keeps happening, check what else writes to the data folder.
- **"another server kept it busy"** or **"database is locked"**: another bridge-mail-mcp server or another program is holding `activity.db`. The server tries again on the next tool call, so waiting a few seconds is usually enough. If it persists, quit anything you opened it with, such as a database browser.
- **"disk I/O error"** or **"database or disk is full"**: free some disk space, then start your MCP client again.

### The activity log was replaced by another server; opening the new one

Another bridge-mail-mcp server, for example one started by a second MCP client, found `activity.db` damaged and started a new one. This server noticed and switched to the new file. Nothing to do.

### Activity log row was begun before the log was reopened, so it can't be completed

The activity log was reopened while a tool call was running, usually because another server replaced a damaged log. The call's row stays in the older copy without an outcome. Nothing to do.

### Activity log row: a refusal had no valid reason code

The line in `server.log` starts with the row's number. A tool refused a call but didn't give a refusal code, which is a bug in bridge-mail-mcp. The call was still refused, and its row is marked `error` instead of `refused`. Please [report it](https://github.com/duaneoca/bridge-mail-mcp/issues), with the lines around it in `server.log`.

### Couldn't remove old activity log rows

The daily cleanup of old rows in `activity.db` failed, usually because the disk is full or another program had the database open. It's tried again 5 minutes later, and calls are still logged meanwhile. If it keeps appearing, free some disk space.

### Every tool refuses: the settings file is invalid

This line appears in your MCP client's log. The details stay in `logs/server.log`, because they can quote your settings file. See what's wrong with:

```bash
uv run bridge-mail-mcp settings show
```

### Every tool refuses: the settings file is missing

bridge-mail-mcp isn't set up yet. Run:

```bash
uv run bridge-mail-mcp setup
```

### Heartbeat failed; trying again every 2.0 seconds

In your MCP client's log this reads "Heartbeat failed (error type). Details are in server.log". Something stopped the server from updating its heartbeat row, usually one of the problems under [the activity log can't be opened](#the-activity-log-cant-be-opened). The traceback in `server.log` explains the cause. While it keeps failing, a short "Heartbeat still failing" line appears every 5 minutes. "Heartbeat recovered" means it's working again.

## Diagnostic log

### server.log can't be used. Log lines go only here until that's fixed

This appears in your MCP client's log. `logs/server.log` or the `logs` folder isn't a plain file or folder owned by you, for example it's a symlink, a hard link, or was created with `sudo`. The server still runs and still refuses or logs every call in `activity.db`; only the diagnostic log is missing. Quit your MCP client, move the item aside, and start the client again:

```bash
mv ~/Library/Application\ Support/BridgeMailMCP/logs ~/Desktop/old-bridge-mail-mcp-logs
```

### bridge-mail-mcp couldn't write to server.log; some lines are lost

Writing to `logs/server.log` failed, usually because the disk is full. Free some disk space. The line appears once per run of failures, so it won't flood your MCP client's log.

## Tool refusals

These come back to the assistant, which should pass them on to you.

### Marking as read isn't allowed for remote callers

A remote caller asked to mark messages read, which needs both `remote.max_profile` set to `organize` and the token's `mail:organize` permission. Nothing was read or changed. The assistant can read without marking. See [this tool isn't allowed for remote callers](#this-tool-isnt-allowed-for-remote-callers) to allow it.

### Marking as read isn't allowed by the current profile

The assistant asked to read a message and mark it read, but your profile only allows reading. Nothing was read or changed. The assistant can read without marking (a peek), or you can allow it by switching to the `organize` profile or turning on `set_flags` in the `custom` profile. See [profiles](configuration.md#profiles).

### Moving to Trash or Spam is disabled in bridge-mail-mcp

This is a fixed rule and can't be turned off. Move the message yourself in Proton Mail if you want it there.

### Moving to this folder is blocked by your settings

The folder is in your `move.blocked_folders` setting. Remove it with `settings unblock-folder` if you want to allow it.

### Folder names can't have an empty part, such as // or a / at the start

Bridge's folder names never start with `/` or have two separators in a row, so a blocked folder written that way would never match. Type the name as Proton Mail shows it, such as `Folders/Receipts`.

### That folder name has a character bridge-mail-mcp doesn't know

The name has a character newer than the Unicode version the server uses, so the app can't be sure the server would compare it the same way. Real Proton Mail folder names almost never have one. If yours does, block it with the `settings` command, which uses the server's own rules:

```bash
cd ~/bridge-mail-mcp/server && uv run bridge-mail-mcp settings block-folder "Folders/Name"
```

### Folder names can't contain control characters

The assistant sent a folder name with an invisible control character, such as a line break. Nothing was moved. This can mean an email tried to trick the assistant. Ask it to pick the folder from `list_folders` again.

### Unknown argument. Use mark_as_read

The assistant misspelled the `mark_as_read` option, for example as `markAsRead`. Nothing was read or changed. It should try again with the exact name.

### Tool arguments must be an object of named values

The assistant's MCP client sent the tool's inputs in the wrong shape. Nothing happened. If it keeps happening, the client may not follow the MCP standard; try another client or report it.

### Only \Seen and \Flagged can be changed

The assistant asked to set some other flag. bridge-mail-mcp only allows marking read or unread and flagged or unflagged.

### This message reference is out of date

The folder changed since the assistant listed it, so the old message numbers can't be trusted. Ask the assistant to list or search the folder again.

### Folder not found

The folder name the assistant used doesn't exist, or you made it [private](configuration.md#read). A private folder gets the same answer, so the assistant can't tell which. Folder names are shown by `list_folders`, which leaves private folders out. Bridge puts your own folders under `Folders/` and labels under `Labels/`.

If you expected the assistant to read the folder, check which folders are private on the app's [Permissions](app.md#permissions) tab, or in the `read` section of the settings. In the `all_except` mode, All Mail, Starred, and every label are private too, because they also show mail from the hidden folders. In the `only` mode, a folder must be listed by its exact name, and folders inside it aren't included.

### No folder is readable after a repair

Repair, or `bridge-mail-mcp pause`, replaced a broken settings file. It couldn't tell which folders the file kept private, so it made none readable rather than risk showing private mail. Every folder tool says "Folder not found" until you choose the folders again on the app's [Permissions](app.md#permissions) tab (see [`read`](configuration.md#read)). The copy of the broken file, named `settings.json.invalid-` and the time, still has your old choice.

### Message not found

The message was moved or deleted (by you, in Proton Mail) since the assistant listed it. Ask the assistant to search again.

### This mail server can't move messages without deleting them, so moving is turned off

The server didn't advertise the IMAP MOVE feature. bridge-mail-mcp never deletes mail, so it won't move messages any other way. Proton Mail Bridge supports MOVE, so this should only happen with a different mail server.

### Give at least one flag to add or remove

The assistant called `set_flags` without saying what to change. It should try again with a flag.

### mark_as_read must be true or false

The assistant sent something other than `true` or `false` for `mark_as_read`. Nothing was read or changed. It should try again.

### limit must be a whole number

The assistant sent a limit that isn't a number. Numbers that are too big or too small are adjusted automatically; only the wrong kind of value is refused.

### Unknown argument

The message names the argument and lists the ones the tool takes. The assistant used an input the tool doesn't have, often a misspelling. Nothing happened. It should try again with one of the listed names.

### folder must be a folder name, or That folder name is too long

The assistant sent something other than a folder name, such as a number or empty text. Folder names come from `list_folders`.

### ref must be a message reference

A message reference has exactly three parts: `folder`, `uid`, and `uidvalidity`, as `list_recent` and `search` return them. The assistant sent something else. It should list or search again and use a reference from the result.

### max_body_chars must be a whole number

The assistant sent a body length that isn't a whole number. Lengths outside 1 to 100000 are adjusted automatically.

### Must be text, must be true or false, or must be a date written YYYY-MM-DD

The assistant sent the wrong kind of value for a `search` input, for example a number for `subject`, or a date like `3/31/2026`. Dates must be real dates written like `2026-03-31`.

### Can't contain control characters, is too long to search for, or is empty

A `search` text input had a line break or other invisible character, was over 500 characters, or was empty. Nothing was searched. A line break in a search can mean an email tried to trick the assistant.

`read_thread` never shows this message: it leaves out any ID from an email that is too long or has unusual characters, and searches for the rest.

### bridge-mail-mcp doesn't have a Bridge account yet

The settings file has no account details, so the tools can't reach Bridge. Save them on the menu bar app's [Setup](app.md#setup) tab, or run setup:

```bash
cd ~/bridge-mail-mcp/server && uv run bridge-mail-mcp setup
```

### Bridge stopped answering, or Lost the connection to Bridge

Bridge didn't reply within 60 seconds, or the connection dropped part way. Make sure Bridge is open and signed in, then ask the assistant to try again. If Bridge is still syncing your mailbox after you signed in, wait until it finishes.

### Bridge didn't finish answering within 2 minutes

bridge-mail-mcp stops any call that takes longer than 2 minutes, so a stuck Bridge can't keep your assistant waiting. Bridge was connected but didn't finish answering. If it happens once, ask the assistant to try again. If the call was a change, such as creating a draft or moving a message, check your mailbox first: Bridge may have made the change before it stopped answering, and trying again could make it twice. If it keeps happening, Bridge itself is stuck, and other mail apps that use Bridge may be waiting too: quit Bridge and open it again. If Bridge is still syncing your mailbox after you signed in, wait until it finishes.

### Bridge refused the request

Bridge answered with an error. Its reply isn't shown, because it can repeat text from your mail. Try again. If it keeps happening, quit and reopen Bridge, and run `check`.

### Bridge sent a reply that couldn't be read

Bridge's reply was too long or too complicated to read, for example the list of messages in a very large folder, or the structure of a very unusual message. Try again. If it keeps happening with one message, use `read_message` on the others. If it happens everywhere, quit and reopen Bridge.

### The stored password has characters Bridge passwords never contain

The password in the Keychain has characters such as accented letters or emoji, which a Bridge password never has. It was probably pasted wrong. Copy the password again from Bridge's mailbox details and paste it on the app's [Setup](app.md#setup) tab, or run setup:

```bash
cd ~/bridge-mail-mcp/server && uv run bridge-mail-mcp setup
```

### Not read: the conversation is larger than one read_thread call can hold

`read_thread` reads at most 32 MB of mail in one call, and this conversation is bigger, usually because of attachments. The messages before this one were read. Ask the assistant to read the rest with `read_message`.

### This message couldn't be decoded, or has too many nested parts to read

This appears in square brackets as a message body. The message is damaged or built in an unusual way, so its text couldn't be shown safely. Its headers are still shown. Open it in Proton Mail to read it.

### Bridge didn't say which version of the folder this is

Bridge opened the folder without the information bridge-mail-mcp needs to keep message references safe, so nothing was read. Quit and reopen Bridge, then try again.

### There is no tool named

The assistant tried a tool that doesn't exist, such as a delete or send tool. bridge-mail-mcp has no such tools.

### Reply and forward can't be combined

The assistant asked for a draft that is both a reply and a forward. It should choose one.

### Each address must be one email address

An address in `to`, `cc`, or `bcc` wasn't a single email address. Common causes are two addresses in one entry (`a@example.com, b@example.com`), a missing `@`, a space in the address, a domain with non-ASCII letters (such as `bücher.example`), or a display name containing `@`, `<`, or `>`. Nothing was saved. The assistant should send each address as its own entry. For a domain with non-ASCII letters, use its ASCII form, which starts with `xn--`.

### to, cc, or bcc must be a list of email addresses, or A draft can have at most 100 recipients

The assistant sent a single address as text instead of a list, or more than 100 addresses in all. Nothing was saved.

### subject can't contain control characters, or subject can be at most 1000 characters

The subject had a line break or was too long. Nothing was saved. A line break in a subject can mean an email tried to trick the assistant into adding a hidden recipient.

### body can be at most 1000000 characters

The draft text was too long. Nothing was saved.

### subject must be text, or body must be text

The assistant sent something other than text, such as a number or a list. Nothing was saved.

### The draft couldn't be built from that text

The email package refused one of the addresses or the subject, usually because of an unusual character. Nothing was saved. Ask the assistant to retype the addresses and subject in plain characters.

### The original asked for replies to go to a different address than its sender

This is a `note` on a `create_draft` result. The message you replied to had a Reply-To address that differs from its sender, and the draft is addressed to the Reply-To address. That is normal for mailing lists and support desks, but a scam can use it too. Check the `To` line of the draft before you send it.

### The original message has no sender address that can be replied to

The message being replied to has no usable From or Reply-To address. Nothing was saved. Ask the assistant to add the address in `to`.

### Couldn't find a Drafts folder

bridge-mail-mcp looks for the folder marked as Drafts, or one named Drafts. Nothing was saved. Make sure Bridge is signed in and finished syncing, then run `list_folders`.

### That folder can't hold messages

The destination is a container, such as `Labels` or `Folders` itself. Nothing was moved. Choose a folder inside it, as `list_folders` shows.

### The messages are already in that folder

The destination is the folder the messages are in. Nothing was moved.

### A flag can't be both added and removed

The assistant asked `set_flags` to add and remove the same flag in one call. Nothing changed. It should choose one.

### add or remove must be a list of flags

The assistant sent a flag as text instead of a list, for example `"\\Seen"` instead of `["\\Seen"]`. Nothing changed.

### Some of the messages weren't found

This is a `note` on a `move_message` or `set_flags` result. Those messages were moved or deleted (by you, in Proton Mail) since the assistant listed them. The others were changed. Ask the assistant to search again if needed.

### Nothing was marked as read

This is a `note` on a `read_message` or `read_thread` result. The messages were read, but between reading and marking, bridge-mail-mcp was paused or the profile stopped allowing `set_flags`, so nothing was marked. The rest of the note gives the reason.

### Some messages couldn't be marked as read

This is a `note` on a `read_message` or `read_thread` result. The text was returned, but marking failed for some messages, usually because the connection dropped or the folder changed. Each message's `marked_read` says which were marked. Ask the assistant to try `set_flags` for the others.

### A draft needs at least one recipient

The assistant tried to write a new message or forward without any address. It should ask you who the message is for.

### Too many messages, or messages from more than one folder

`move_message` and `set_flags` take up to 100 messages at a time, all from the same folder. The assistant should split the request.

### Nothing was changed

The message continues with a reason, such as "bridge-mail-mcp is paused by the user." bridge-mail-mcp reads your settings again just before it saves a draft, moves messages, or changes flags. You paused it or changed the profile while the assistant's request was running, so nothing was changed. Turn it back on, or choose a profile that allows the tool, and ask again.

### Something went wrong inside bridge-mail-mcp, so the request stopped

A tool hit an error bridge-mail-mcp didn't expect. Nothing about it is shown to the assistant, because the error text could contain mail. `server.log` records the kind of error and where in the code it happened, never the error's own text, in the lines after the tool's name and "failed unexpectedly":

```bash
grep -A 20 "failed unexpectedly" ~/Library/Application\ Support/BridgeMailMCP/logs/server.log
```

If it keeps happening, please [report it](https://github.com/duaneoca/bridge-mail-mcp/issues) with those lines. They hold file names and lines of bridge-mail-mcp's code, not your mail, but read them before you post them.

### This tool isn't available yet

You tried to switch on `download_attachment`. It is reserved for a later release and has no effect yet.

## Remote access

These appear in `logs/server.log` when the remote server can't start, or refuses a request before it reaches any tool. The remote agent sees only that it isn't authorized, or an HTTP error. The token and its contents are never logged.

### The remote server isn't registered with macOS yet

`remote start` needs the service registered first. The menu bar app registers it when you switch **Remote access** on, so switching it on there is the simplest fix. If you installed from source, run `uv run bridge-mail-mcp remote register` from the server folder, then `remote start` again or switch it on in the app.

### launchctl bootstrap failed (or bootout, print)

macOS refused to load or unload the remote server. The line includes macOS's own reason.

- **Bootstrap failed: 5: Input/output error**: often a leftover registration. Run `uv run bridge-mail-mcp remote unregister`, then `remote register` and `remote start`.
- **Domain does not support specified action**, or a failure only when you're connected over SSH: launchd starts per-user services only in a logged-in session. Run the command in Terminal on the Mac itself.

### launchctl couldn't be run

macOS's `/bin/launchctl` didn't start or didn't answer within 15 seconds. Try the command again. If it keeps happening, restart the Mac; launchd itself may be stuck.

### bridge-mail-mcp couldn't find the absolute path of its own Python

`remote register` records the Python that runs bridge-mail-mcp, and couldn't tell where it is. Run it the way the guide shows, from the server folder: `uv run bridge-mail-mcp remote register`.

### The remote server couldn't be registered

bridge-mail-mcp couldn't write its service file in `~/Library/LaunchAgents`, or its log file. The line names both folders. Check that they belong to you: `ls -ld ~/Library/LaunchAgents`. If the folder belongs to another user, fix it with `sudo chown "$USER" ~/Library/LaunchAgents`.

### Remote access is on, but the remote server didn't start

`remote start`, or the app's **Remote access** switch, turned remote access on, then macOS refused to start the server. The line above it says why; see [launchctl bootstrap failed](#launchctl-bootstrap-failed-or-bootout-print). Fix that, then run `uv run bridge-mail-mcp remote start` again, or switch it on again in the app. Remote access is put back the way it was, and the message says which: **Remote access was left off**, or **Remote access was already on and stays on**.

### Don't run bridge-mail-mcp with sudo

Every file bridge-mail-mcp writes belongs to you. Under `sudo` they would become root's, and then the menu bar app and later commands couldn't change them, not even to pause or to turn remote access off. Run the command again without `sudo`. If an earlier `sudo` run left files you can't change, fix them with `sudo chown -R "$USER" ~/Library/LaunchAgents ~/Library/Application\ Support/BridgeMailMCP`.

### Remote status says the server is stopped, but something is listening

`remote status` found no remote server run by macOS, but a program accepts connections on the remote port. It may be another program using that port, or a remote server you started by hand with `serve --http`. The line gives a command that names the program. If it's bridge-mail-mcp, stop it with Control-C in its Terminal window, or quit it by its process ID. If it's another program, choose another port with `uv run bridge-mail-mcp settings remote port 8766` and tell your tunnel to use it.

### The remote server uses a different data folder

`remote register` was run with `BRIDGE_MAIL_MCP_HOME` set, so the remote server reads its settings from that folder instead of the usual one. The menu bar app always uses the usual folder, so its **Remote access** switch can't turn this server off. From a Terminal whose folder doesn't match, `remote start` refuses and changes nothing, and `remote stop` stops the server but says it will start again at the next login, because it couldn't turn remote access off in the service's own settings. Unless you set that variable on purpose, run `uv run bridge-mail-mcp remote stop` from a Terminal where it is set, then run `unset BRIDGE_MAIL_MCP_HOME` and `uv run bridge-mail-mcp remote register` again.

### Its Python can't load bridge-mail-mcp without PYTHONPATH or the user's site folder

The remote server runs Python in isolated mode, which ignores `PYTHONPATH` and packages installed with `pip install --user`. This install depends on one of those, so it would fail at every login, and `remote register` refused. Install bridge-mail-mcp with `uv` as [the install guide](install.md) describes, then run `uv run bridge-mail-mcp remote register` from that folder.

### Other users of this Mac can change the folder that holds bridge-mail-mcp

`remote register` or `remote status` found that a folder holding bridge-mail-mcp, or the Python it runs, can be changed by other users of this Mac, or belongs to one. They could change what the remote server does with your mail. Move the bridge-mail-mcp folder into your home folder, for example `~/bridge-mail-mcp`, and run `uv run bridge-mail-mcp remote register` again from there.

### The remote server didn't stop within 10 seconds

macOS was still stopping the server when `remote stop` gave up waiting. Wait a few seconds and run `uv run bridge-mail-mcp remote status`. If it still says running, run `remote stop` again; if that fails too, restart the Mac.

### The remote server may still be running

`remote stop` couldn't get macOS to stop the server; the line above says why. It still turned remote access off, so every remote call refuses. Run `remote stop` again, or restart the Mac.

### Another program is using 127.0.0.1:8765

`remote status` found something else on the remote server's port, so the server couldn't start there. Find it with `lsof -nP -iTCP:8765 -sTCP:LISTEN`, or choose another port as in [port can't be used](#the-remote-server-cant-start-port-8765-on-127001-cant-be-used).

### The service uses a different data folder

The remote server was registered with a different data folder than the one this command uses, so settings you change here don't reach it. This only happens if `BRIDGE_MAIL_MCP_HOME` was set; it's meant for tests. Run `uv run bridge-mail-mcp remote register` again from the shell you use, then `remote stop` and `remote start`.

### Remote access wasn't turned off in the settings

`remote stop`, or the app's switch, couldn't change the settings file, because it's missing or invalid. It still stopped the server, unless the message also says [it may still be running](#the-remote-server-may-still-be-running), and with a broken file every remote call is refused anyway. Run `uv run bridge-mail-mcp settings show` to see what's wrong with the file.

### Server: not running

`remote status` shows the server is registered but not running. The status line ends with the last exit status:

- **last exit status 0, and the next line says remote access is off**: that's expected after `remote stop`, or after a login while remote access is off. Run `uv run bridge-mail-mcp remote start` to turn it on and start it.
- **last exit status 0 otherwise**: the server refused to start. Its reason is the last "The remote server can't start" line in `server.log`; the entries below say how to fix each one. Then run `uv run bridge-mail-mcp remote start` again.
- **any other number**: the server stopped unexpectedly. macOS starts it again after 30 seconds. If it keeps stopping, look at the end of `server.log` and `logs/remote-stderr.log`, and report it as a bug with those lines.

### The registered program is gone

You moved or reinstalled bridge-mail-mcp after registering, so macOS would try to run a Python that's no longer there. Run `uv run bridge-mail-mcp remote register` from the server folder where it's installed now, then `remote stop` and `remote start`.

### The remote server can't start: the settings file is missing (or invalid)

The remote server reads `settings.json` before it starts, and won't start with a missing or broken file. Run `uv run bridge-mail-mcp settings show` to see what's wrong, fix it, and start the remote server again.

### The remote server can't start: remote access isn't set up

The settings have no `remote.public_url` or no `remote.issuer`. Set both as in [step 3 of remote access](remote.md#step-3-tell-bridge-mail-mcp-about-it), then start the remote server again.

### The remote server can't start: port 8765 on 127.0.0.1 can't be used

Another program is using that port, or another copy of the remote server is already running. Check with:

```bash
lsof -nP -iTCP:8765 -sTCP:LISTEN
```

Use your port number in place of 8765. If it's another program, choose another port, point your tunnel at it, and start the remote server again:

```bash
uv run bridge-mail-mcp settings remote port 8766
```

### Refused a request for another host name

A request reached the remote server with a `Host` that is neither your public address's host nor `127.0.0.1:PORT`, so it got error 421. If your agent gets 421 through the tunnel, the tunnel is rewriting the host name: in Cloudflare Tunnel, leave **HTTP Host Header** empty in the public hostname's settings. If you changed `remote.public_url` while the remote server was running, restart it. Otherwise someone is probing the port, and nothing reached any tool.

### Refused a request from another web origin

A web page in a browser tried to call the remote server, and got error 403. bridge-mail-mcp allows no cross-site requests, so a web page can't use your token. Agents that run as programs don't send an origin and aren't affected.

### Too many connections at once; a request got error 503

The remote server had 64 connections open, so it turned one away. Connections that sit without a request are closed within 20 seconds, so this usually clears by itself. If it keeps happening, something is opening many connections to your address; check your tunnel provider's traffic view.

### A web library logged a warning (or an error)

One of the libraries the remote server is built on reported something. Its own text isn't kept, because it can quote what a client sent. One now and then is harmless. If the same line appears every minute, note the name in brackets and report it as an issue.

### Ended open requests whose caller no longer has access

You removed a subject or turned remote access off, and the remote server closed that caller's open connections. That's working as designed: the agent sees its connection end and is refused if it tries again.

### A request body took longer than 10.0 seconds; dropped

A client started a request and sent the rest too slowly, so it got error 408. A bad connection can cause this now and then. If it happens all the time, someone may be trying to tie up the server; it frees the connection each time.

### Refused a remote request

The line ends with a reason. Find it here:

| Reason | What it means | What to do |
|---|---|---|
| `app_not_running` | The menu bar app was closed when the request came | Open the app, and turn on **Open at Login** so it opens after a restart. See [the bridge-mail-mcp app isn't open](#the-bridge-mail-mcp-app-isnt-open-so-every-tool-refuses) |
| `remote_off` | Remote access is off, or its address, issuer, or subjects aren't set | Run `uv run bridge-mail-mcp settings remote on`, which names anything missing |
| `provider_unreachable` | bridge-mail-mcp couldn't get your identity provider's keys | See [couldn't fetch the identity provider's keys](#couldnt-fetch-the-identity-providers-keys) |
| `expired` | The token is out of date | Usually harmless: the agent gets a new one. If every request says this, check the Mac's clock in **System Settings > General > Date & Time** |
| `not_yet_valid` | The token isn't valid yet | Check the Mac's clock, as for `expired` |
| `wrong_audience` | The token was issued for a different address | `remote.public_url` must equal your Auth0 API's **Identifier** character for character, including any trailing `/`. Check both, and check that the Resource Parameter Compatibility Profile is on (step 2.2 in [remote access](remote.md#22-let-tokens-name-your-server)) |
| `wrong_issuer` | The token came from a different provider or tenant | `remote.issuer` must equal the provider's issuer exactly. For Auth0 it ends with `/` |
| `subject_not_allowed` | The user signed in, but isn't on your allowed list | Add the user's ID with `uv run bridge-mail-mcp settings remote allow-subject 'SUBJECT'`. If you didn't expect this user, leave it |
| `unknown_key` | The token was signed with a key your provider doesn't publish | If it happens once after a provider key change, it fixes itself within a minute. Otherwise the token didn't come from your provider |
| `bad_signature` | The token's signature doesn't match | The token was changed or forged. Nothing to fix on your side |
| `algorithm`, `header`, `key_mismatch` | The token uses a signing method bridge-mail-mcp doesn't accept | Use RS256 (Auth0's default for APIs). Don't use HS256 |
| `missing_claim`, `invalid_claim` | The token lacks something bridge-mail-mcp needs, such as an audience, a subject, or the time it was issued | For Auth0, make sure the agent asks for your API (step 2.3) |
| `too_long_lived` | The token was issued for more than 24 hours | Lower the API's **Maximum Access Token Lifetime** in Auth0 to `3600` (step 2.3 in [remote access](remote.md#23-create-an-api-for-the-server)), then reconnect the agent so it gets a new token |
| `malformed`, `too_large` | What was sent isn't a token bridge-mail-mcp can read | Usually a misbehaving client or someone probing your address. Nothing to fix on your side |
| `internal_error` | Checking the token failed in a way bridge-mail-mcp didn't expect. The request was refused | Look for "Checking a remote token failed unexpectedly" just before it in `server.log`, and report it as a bug with that line |

### Couldn't fetch the identity provider's keys

bridge-mail-mcp reads your provider's discovery document and keys over HTTPS. The line says why it failed:

- **the provider answered with HTTP 404**: `remote.issuer` is wrong. Open `ISSUER.well-known/openid-configuration` in a browser (for Auth0, `https://YOUR-TENANT.us.auth0.com/.well-known/openid-configuration`); it should show a page of JSON.
- **the provider answered with HTTP 301 or 302**: bridge-mail-mcp doesn't follow redirects. Use the address the provider redirects to as `remote.issuer`.
- **the discovery document names a different issuer**: the `issuer` in that JSON must equal `remote.issuer` exactly. Copy it from there, including any trailing `/`.
- **the provider didn't answer within 10 seconds**: the provider is slow or down. bridge-mail-mcp tries again on a later request, at most once a minute.
- **the response was compressed, which isn't accepted**: bridge-mail-mcp asks for an uncompressed answer and refuses a compressed one. Providers honor this; if yours doesn't, report it to the provider.
- **the request failed**: the Mac couldn't reach the provider. Check the internet connection. bridge-mail-mcp doesn't use proxy settings from the environment.
- **the key set contains a private or symmetric key**: the provider published a key it shouldn't have. bridge-mail-mcp won't use any of its keys. Contact the provider.
- Anything else: the provider's answer wasn't usable. Try again later.

Keys that were already fetched keep working for up to four hours while the provider is unreachable.

### Auth0 errors

These appear in your browser or your agent while signing in, before bridge-mail-mcp sees anything. Each names the step of [remote access](remote.md#step-2-set-up-auth0) to check.

- **Callback URL mismatch**: the agent's callback URL isn't in the application's **Allowed Callback URLs**, on its **URLs** tab (step 2.5). Copy it from the agent's documentation exactly. For Claude, both URLs in [the Claude example](remote.md#example-claude). If the URLs are right, check that you gave the agent the Client ID of the application you created, not **bridge-mail-mcp (Test Application)**, which Auth0 creates by itself. Compare the client ID in the error page's details with the one on each application's **Settings** tab.
- **Client "..." is not authorized to access resource server "..."**: the application isn't allowed to use your API. Grant it user access on the API's **Application Access** tab (step 2.5, item 7). Some agents, Claude among them, show only a general error for this: see [the agent can't connect and no sign-in page appears](#the-agent-cant-connect-and-no-sign-in-page-appears).
- **Saving the API's settings fails** with a message that a token lifetime can't be greater than the maximum: lower **Implicit / Hybrid Flow Access Token Lifetime (Seconds)** to the same value as **Maximum Access Token Lifetime (Seconds)**, then save (step 2.3).
- **Service not found**, followed by an address: no Auth0 API has that address as its **Identifier**. The identifier must equal your public address exactly: lower case, with `/mcp`, and no `/` at the end (step 2.3). An identifier can't be edited, so create a new API with the right one and delete the old one.
- **`wrong_audience` in `server.log`** after a sign-in that seemed to work: Auth0 issued a token for something other than your server. Turn on **Resource Parameter Compatibility Profile** (step 2.2), then have the agent sign in again.
- **The agent works for a day, then asks you to sign in again**: it isn't getting refresh tokens. Turn on **Allow Offline Access** on the API (step 2.3) and tick **Refresh Token** under the application's grant types (step 2.5), then sign in again. Being asked once a month is expected if you set a maximum refresh token lifetime of 30 days (step 2.6).
- **The token has no `mail:read` permission**: see [the remote caller's sign-in token doesn't grant mail:read](#the-remote-callers-sign-in-token-doesnt-grant-mailread).
- **An agent that registered itself can't sign in, or says no connection is available**: promote the sign-in connection to domain level and set the API's default permissions for third-party applications, as in [agents that register themselves](remote.md#agents-that-register-themselves).

### The agent can't connect and no sign-in page appears

For example, Claude says it couldn't finish connecting, and no Auth0 page opened. Auth0 refused the request before showing a page, and the agent didn't pass on the reason. Check, in order:

1. The application is allowed to use your API: **Applications > APIs > bridge-mail-mcp > Application Access**, with user access granted to your application ([remote access](remote.md#25-register-your-ai-agent), step 2.5, item 7). This was the cause in the guide's own test.
2. The agent has the Client ID and Client Secret of the application you created in step 2.5, not of **bridge-mail-mcp (Test Application)** or **Default App**.
3. **Monitoring > Logs** in the Auth0 dashboard. A failed attempt shows there with Auth0's reason.

After a fix, remove the connector in your agent and add it again if it can't retry.

### Cloudflare error 524

Cloudflare closes a request that gets no answer for 125 seconds. bridge-mail-mcp stops a mail call that Bridge takes longer than 2 minutes to answer, with [Bridge didn't finish answering within 2 minutes](#bridge-didnt-finish-answering-within-2-minutes). A call can still pass 125 seconds when Bridge is also slow to accept the connection, or when several calls wait for each other. Ask the assistant to try again. If 524 keeps happening, the remote server itself may be slow to answer: check that your Mac is awake and run `uv run bridge-mail-mcp remote status`.

### Tailscale says Funnel isn't supported

Some macOS versions of Tailscale can't run Funnel, and Tailscale's documentation disagrees about which. Install the open-source version of Tailscale for macOS from Tailscale's [macOS variants](https://tailscale.com/kb/1065/macos-variants) page, then run `tailscale funnel --bg 8765` again. Or use Cloudflare Tunnel instead.

## Your AI app

### Couldn't find the installed command

`client-config` couldn't find the `bridge-mail-mcp` program it should point your AI app to. Run it from the install folder, exactly as in [install step 6](install.md#step-6-add-it-to-your-ai-app):

```bash
cd ~/bridge-mail-mcp/server && uv run bridge-mail-mcp client-config
```

### Add to Claude Desktop didn't add it

- **Nothing opened.** Open Claude Desktop, then click **Add to Claude Desktop** again.
- **Claude Desktop says extensions aren't allowed**, or doesn't offer to install it. Your organization may have turned extensions off. Add it to Claude Desktop's config file by hand instead:
  1. Click **Copy Settings** in Setup.
  2. In Claude Desktop, open **Settings**, then **Developer**, then **Edit Config**. Finder shows `claude_desktop_config.json`. Make a copy of it first (select it and press Command-D), because it holds your other servers' settings.
  3. Open the file in TextEdit. If it's empty or contains only `{}`, replace everything with what you copied.
  4. Otherwise, find `"mcpServers": {`. Paste only the lines of the `"bridge-mail-mcp"` entry from what you copied, from `"bridge-mail-mcp": {` to its closing `}`, just after `"mcpServers": {`, and add a comma after that closing `}`. Don't change anything else.
  5. Save, quit Claude Desktop, and open it again. If Claude Desktop says the file is invalid, put the copy back and try again.
- **The extension couldn't be made.** Add it by hand as above.
- **Claude Desktop says the extension is unsigned.** That's expected, but only in the dialog that opens right after you click **Add to Claude Desktop**. Never install a `bridge-mail-mcp` extension file you got anywhere else: an extension can run any program.

### The assistant sees two copies of each tool

Claude Desktop has bridge-mail-mcp both as an extension and in its config file, from an earlier version. In Claude Desktop, open **Settings**, then **Developer**, then **Edit Config**, and remove the `bridge-mail-mcp` entry inside `mcpServers`, keeping the others. Quit Claude Desktop and open it again.

### The assistant doesn't see any mail tools

1. Run `check` and fix anything that isn't `OK`.
2. Make sure the `command` path in your AI app's settings matches what `uv run bridge-mail-mcp client-config` prints.
3. Quit your AI app completely and open it again.
4. In Claude Desktop, open **Settings**, then **Developer**, to see whether `bridge-mail-mcp` shows an error.

### The assistant still sees tools I turned off

Some apps only refresh the tool list when they restart. The server still refuses those tools when they're called. Restart your AI app to update the list.

### Old drafts pile up in Drafts

A saved draft can't be changed, and bridge-mail-mcp can't delete one, so each time the assistant changes a draft, reply, or forward, it saves a new draft and the old one stays. Proton Mail won't move a draft to Trash, so the assistant can't clear it either. See [changing a draft](tools.md#changing-a-draft).

To have fewer leftovers, ask the assistant to show you the text in the chat and to save it only when you say it's ready. When it does save a new version, it should tell you which older draft to delete, by subject and time.

To delete an older draft, open Proton Mail, go to **Drafts**, select the draft with that subject and time, and delete it. Check the time before you delete: replies in one conversation often have the same subject.

## Menu bar app

These are the messages the [menu bar app](app.md) shows, from release 0.2.0. When the app shows a message that the server or a command also gives, such as "Can't reach Proton Mail Bridge", the fix is in the section for that message above.

### Setup tab

These are the messages the **Setup** tab can show, other than the ones the [check](#setup-and-connection) and the [Keychain](#the-keychain-couldnt-save-look-up-or-read-the-bridge-password) give.

- **Paste the password from Bridge. It isn't your Proton password.** A new account, or a new username, needs its password. Copy it from the mailbox details in Bridge.
- **The port must be a number, such as 1143.** Type the port Bridge shows, without spaces.
- **The account was saved, but the password wasn't stored.** The reason follows it. Fix that, type the password again, and click **Save**.
- **That doesn't look like a Bridge password** or **That's too long for a Bridge password.** Copy the password from Bridge again. Bridge's passwords are letters, digits, and punctuation.
- **That file isn't a certificate. Choose the cert.pem file that Bridge exported.** Pick `cert.pem` from the folder you exported to, not `key.pem` or another file.
- **That file is Bridge's private key, not its certificate.** You picked `key.pem`. Pick `cert.pem` instead, and delete both files when you're done.
- **That file can't be read.** Export the certificates from Bridge again, to your Downloads folder, and pick `cert.pem` there.
- **The certificates don't match.** Don't trust it. Another program may be answering on Bridge's port. Quit programs you don't recognize, restart Bridge, export the certificates again, and compare again. If it still doesn't match, check the port in Setup against the one Bridge shows.
- **Bridge presents a different certificate from the one you trusted.** Bridge may have made a new certificate, for example after a reinstall. Export it from Bridge and compare before you trust it. See [Bridge's certificate changed](#bridges-certificate-changed).
- **Bridge now presents a different certificate from the one you were shown, so nothing was trusted.** Bridge's answer changed between showing it and trusting it. Compare again, then click **Trust**.
- **There are no Bridge account details yet. Save them first.** Save the account before you check the certificate.
- **This copy of the app has no server to run.** The app was built from source. Use a release build, or run setup in Terminal: `cd ~/bridge-mail-mcp/server && uv run bridge-mail-mcp setup`.
- **The server couldn't be run** or **The server's answer couldn't be read.** The server the app carries may be damaged. Quit the app and open it again, which puts it in place again if needed. If it keeps happening, download the app again.

### Choose Folders

These are the messages **Choose Folders…** on the **Permissions** tab can show.

- **Couldn't get the folders from Bridge.** The reason follows it. The app lists your folders through the server, which logs in to Bridge, so make sure Bridge is open, then click **Try Again**. If the reason is about the certificate or the password, fix it on the [Setup](app.md#setup) tab first. A changed certificate is explained in [Bridge's certificate changed](#bridges-certificate-changed).
- **Bridge no longer has these folders.** A folder on your list was renamed or deleted in Proton Mail. In **All but** mode a name counts as present if it matches a folder ignoring capitals, as the server matches it. In **Only** mode it does nothing now; in **All but** mode a new folder with that name would be private. Untick it and click **Save** to take it off the list.
- **Shows copies of mail from other folders, private ones too.** You ticked Starred or a label in **Only** mode. A message in a private folder that is starred or labeled shows there too. Untick it unless that's what you want.
- **Bridge has folders this list can't show.** The list stops at 2,000 folders, or fewer when names are long, and leaves out a name that isn't valid text. Those folders can't be ticked. To keep them private, hide a folder that holds them, or use **Only** mode, where a folder you didn't choose stays private.
- **Which folders the assistant can read changed meanwhile, so nothing was saved.** The settings changed while you were choosing, for example in another window or by hand. Look at the choice again, then change it.
- **The list can have at most 200 folders** or another reason the settings weren't saved. Each list holds up to 200 folders. In **Only** mode, choose fewer folders; in **All but** mode, hide a folder that holds the others instead.

### The assistant's tools are off because of app.lock

The app couldn't hold its lock on `app.lock` in the data folder, so the server treats it as closed and every tool refuses. The line's details say why.

- **isn't a file this app made**: something else is at `~/Library/Application Support/BridgeMailMCP/app.lock`. Move it to the Desktop, then quit the app and open it again.
- **couldn't be opened**: check that you own the data folder and that your Mac has free disk space, then quit the app and open it again.

### The server couldn't be put in place

The app couldn't copy the server it carries into `~/Library/Application Support/BridgeMailMCP/runtime/`. The line's details say why. Nothing changed: the server already in place, if any, stays in use. Fix what the details name, then quit the app and open it again.

- **runtime.json can't be used**, or **The copied server didn't match what the app carries**: the app is damaged. Download it again and replace it.
- **Copying the server out of the app failed**: check that your Mac has at least 200 MB free.
- **isn't a folder or link this app made**: something else is at that path. Move it to the Desktop, then open the app again.
- **Another copy of bridge-mail-mcp has been putting the server in place**: quit every copy of the app, including any in another user's login, then open one again.
- **The copied server didn't start**: download the app again. If it still fails, [open an issue](https://github.com/duaneoca/bridge-mail-mcp/issues) with the details.

### The remote server still runs the earlier version

The app put a new version of the server in place, but couldn't register the [remote server](remote.md) again from it or restart it, so the remote server may still run the earlier version. The line's details say why. Quit the app and open it again to try again; the app keeps trying each time it opens until it works.

### The remote server wasn't switched to the new version

The remote server uses a data folder other than the standard one, set with `BRIDGE_MAIL_MCP_HOME` when it was registered. The app only manages the standard folder, so it left the remote server alone. If you didn't set that folder on purpose, click **Register It with This App's Folder…** on the Remote tab. Otherwise register it again from the command line with the same `BRIDGE_MAIL_MCP_HOME`, as in [remote access](remote.md).

### No AI app is running bridge-mail-mcp

The app found no running server. Your AI app starts bridge-mail-mcp when it opens and stops it when it quits, so this is normal while the AI app is closed.

- Open your AI app. The line turns green within a few seconds.
- If the AI app is open, quit it completely and open it again.
- If it stays red, the AI app may not have bridge-mail-mcp in its settings, or can't start it. See [the assistant doesn't see any mail tools](#the-assistant-doesnt-see-any-mail-tools).

### Bridge's certificate didn't match the last time the server connected

The server connected to Bridge and the certificate wasn't the one you trusted. The server checks when it starts and when Bridge opens, so this can show before the assistant uses any tool. `server.log` has a line saying "Bridge's certificate changed since you trusted it". The app shows the same message, without any connection, when the pinned certificate file is missing or can't be used. The server didn't send your password. Run the health check to see which:

```bash
cd ~/bridge-mail-mcp/server && uv run bridge-mail-mcp check
```

Then follow the fix for the line marked `FIX`. Usually that is [Bridge's certificate changed](#bridges-certificate-changed).

### Settings can't be changed here until bridge-mail-mcp is set up

There's no settings file yet, and the app never creates one. Run setup in Terminal, which creates a read-only settings file:

```bash
cd ~/bridge-mail-mcp/server && uv run bridge-mail-mcp setup
```

### The settings file has a problem, so the app won't change it

The settings file has a mistake. The app leaves a broken file alone so it can't make it worse. Every tool refuses until it's fixed. See [the settings file has a problem](#bridge-mail-mcps-settings-file-has-a-problem-so-every-tool-refuses-until-its-fixed) for how to find and fix the mistake, or click **Repair…** on the Permissions tab to start over from a clean, paused file. See [Permissions](app.md#permissions).

### The settings file wasn't repaired

**Repair…** couldn't replace the file, and changed nothing. The message gives the reason:

- **couldn't be backed up**: the copy of the broken file couldn't be saved, usually because the disk is full. Free some space and try again. While the file is broken, every tool refuses anyway.
- **another program is changing the settings**: try again in a moment.
- **This copy of the app has no server to run**: builds made from source can't run Repair. Run `uv run bridge-mail-mcp pause` from the server folder instead.

### The remote server couldn't be registered with macOS

The app tried to register the remote server when you switched **Remote access** on, or from **Register It with This App's Folder…**, and it failed. The message ends with the server's own reason; look it up in [remote access](#remote-access) above. Fix it, then switch **Remote access** on again.

### Another program is changing the settings. Try again in a moment

A `settings` command or another copy of the app was saving the settings at the same moment, and it didn't finish within 5 seconds. Nothing was changed. Try again. If it keeps happening, quit any other copy of the app and any `bridge-mail-mcp` command still running in Terminal.

### Couldn't pause from the app

If the app can't save a pause, it pauses through the server instead, which usually works. If that fails too, the message says why; try again. If the settings file has a problem, **Pause** offers **Repair…**, which makes every tool refuse at once by replacing the file with a clean, paused one; see [Permissions](app.md#permissions). In a build made from source, the message ends with a command instead. Run it in Terminal. It works even when the settings file is broken:

```bash
cd ~/bridge-mail-mcp/server && uv run bridge-mail-mcp pause
```

### Remote access is on, but the remote server isn't running

Remote access is switched on, but the app sees no running remote server, so remote agents can't connect. Run this in Terminal to see why:

```bash
cd ~/bridge-mail-mcp/server && uv run bridge-mail-mcp remote status
```

Then follow the entry for what it says, usually [Server: not running](#server-not-running). Common causes: the server refused to start because of the settings or the port, you just logged in and the server is still starting, or the remote server was stopped with `launchctl` directly. Switching **Remote access** off and on again in the app restarts it.

### Remote access is off, but a remote server is still running

Remote access is switched off, or the settings file can't be used, so every remote call is refused. But the app still sees a running remote server, so something on your Mac is listening for the tunnel. Usually a stop didn't finish. Click **Stop the remote server** on the app's Remote tab, or run:

```bash
cd ~/bridge-mail-mcp/server && uv run bridge-mail-mcp remote stop
```

Or click **Stop the remote server** on the Remote tab. If the line stays yellow, run `uv run bridge-mail-mcp remote status`; if the server isn't registered, it was started some other way, such as `serve --http` in a Terminal window. Close that window.

### Remote access is on. The app can't tell whether the remote server is running

The app can't read the activity log, so it can't see the remote server's heartbeat. The AI app line says why the log can't be read; fix that first, such as [the activity log was made by a newer version](#the-activity-log-was-made-by-a-newer-version-of-bridge-mail-mcp). Meanwhile `uv run bridge-mail-mcp remote status` shows whether the server is running.

### An AI app is still running bridge-mail-mcp 0.3.1

The version in the line is the one still running. The app put a newer server in place, but an AI app started the older one before that and keeps it until it quits. Tools still work, under the older version's rules.

- Quit the AI app completely and open it again. The line turns green within a few seconds.
- For Claude Desktop, click **Restart Claude Desktop…** on the line instead. If the app says **Claude Desktop didn't quit**, Claude Desktop is probably asking you something, such as whether to stop a conversation. Answer it, or quit Claude Desktop yourself, then open it again.
- If it stays yellow, the AI app may be starting bridge-mail-mcp from an older copy in its own settings. See [the assistant sees two copies of each tool](#the-assistant-sees-two-copies-of-each-tool), and remove the old entry.

### Couldn't check for updates

**Check for Updates** couldn't get an answer from GitHub. Nothing changed.

- **GitHub couldn't be reached**: check your internet connection, and try again later. A firewall or filter may be blocking `api.github.com`.
- **GitHub's answer didn't name a release version this app understands**: try again later, or look at the [releases page](https://github.com/duaneoca/bridge-mail-mcp/releases) yourself.

### No AI app on this Mac is running bridge-mail-mcp

Shown in grey while the remote server is running and no AI app on this Mac is. That's normal if you use bridge-mail-mcp only from a remote agent. If you also expect a local AI app to use it, see [no AI app is running bridge-mail-mcp](#no-ai-app-is-running-bridge-mail-mcp).

### Remote access isn't set up yet

The **Remote access** switch can't turn remote access on until the public address, the issuer, and at least one allowed subject are set. The message lists the ones missing. Set them as in [step 3 of remote access](remote.md#step-3-tell-bridge-mail-mcp-about-it), then switch it on again. The switch stays dimmed while anything is missing; you'd see this message only if the settings changed while you were switching.

### Couldn't save the settings

The app couldn't write the settings file, so nothing changed. The message gives the reason, such as a full disk. Free some disk space, or check that you own the settings folder:

```bash
ls -ld ~/Library/Application\ Support/BridgeMailMCP
```

The first column should start with `drwx` and the owner should be you.

### The settings folder isn't safe to use

The settings folder is a link to somewhere else or belongs to another user, or the lock file inside it (`.settings.lock`) is a link or isn't yours. The app won't save settings there. Check the folder with the command above. (If other users could change the folder, the app makes it private itself, as setup does, and carries on.)

If the message names the lock file, remove it. The next save makes a new one:

```bash
rm ~/Library/Application\ Support/BridgeMailMCP/.settings.lock
```

If it's a link, or the owner isn't you, move it aside and run setup again. This starts over: setup asks for your Bridge details and certificate again, and your other settings go back to the defaults.

```bash
mv ~/Library/Application\ Support/BridgeMailMCP ~/Library/Application\ Support/BridgeMailMCP.old && cd ~/bridge-mail-mcp/server && uv run bridge-mail-mcp setup
```

### Couldn't save the settings, because the result would be invalid

The change would have broken a settings rule, so nothing was saved and your settings are as they were. The message names the rule, for example `move.blocked_folders: has more than 200 entries`. Undo the change, such as removing a blocked folder you no longer need, and try again. If the message doesn't match anything you changed, [report it](https://github.com/duaneoca/bridge-mail-mcp/issues).

### That folder is already on the list, Enter a folder name, Folder names can be at most 512 characters, or The list can have at most 200 folders

The folder wasn't added to **Don't move mail into these folders**. Check the name against the folder list in Proton Mail, or remove a folder you no longer need there. The app compares names the way the server does, so `Folders/Receipts` and `folders/RECEIPTS/` are the same folder.

### Trash and Spam are always on this list

You tried to add Trash, Spam, or a folder inside one, such as `Folders/Trash`. The server never moves mail into those, whatever the settings say, so there's nothing to add. This covers the other names Trash and Spam go by, such as Junk and Deleted Items.

### Folder names can't have an empty part, such as // or a / at the start

Bridge's folder names never start with `/` or have two separators in a row, so a blocked folder written that way would never match. Type the name as Proton Mail shows it, such as `Folders/Receipts`.

### That folder name has a character bridge-mail-mcp doesn't know

The name has a character newer than the Unicode version the server uses, so the app can't be sure the server would compare it the same way. Real Proton Mail folder names almost never have one. If yours does, block it with the `settings` command, which uses the server's own rules:

```bash
cd ~/bridge-mail-mcp/server && uv run bridge-mail-mcp settings block-folder "Folders/Name"
```

### Folder names can't contain control characters

The name had an invisible control character in it, usually from pasting. No folder name has one, so type the name again.

### The activity log can't be read

The app couldn't open `activity.db`, so the Activity list is empty and the status can't tell whether a server is running. The message gives the reason:

- **It's a link, or belongs to another user.** The server refuses such a file too, so every tool refuses. Remove it; the server starts a new one on its next call:

  ```bash
  cd ~/Library/Application\ Support/BridgeMailMCP && rm -f activity.db activity.db-wal activity.db-shm
  ```

- **It's damaged.** The server sets a damaged log aside and starts a new one the next time it starts. Quit and reopen your AI app.
- **"its tables aren't the server's"**, **"reading it took too long"**, or **"it holds a value that is too long"**: something other than bridge-mail-mcp changed `activity.db`. The server checks its tables too, and refuses calls if they're wrong. Remove the file as shown above; the server starts a new one on its next call.
- **"database is locked"** or **"changed while it was being read"**: another program has kept `activity.db` busy for several seconds. Quit anything you opened it with, such as a database browser. If it's the server itself, quit and reopen your AI app.

### The activity log was made by a newer version of bridge-mail-mcp

The server was updated and the app wasn't. For example, a 0.3.0 server upgrades the activity log as soon as it starts, and a 0.2.0 app can't read the upgraded log. Download the app from the same release as your server: see [install the menu bar app](install.md#optional-install-the-menu-bar-app).

### The certificate line says Not checked yet

The server checks Bridge's certificate a few seconds after it starts, and again when Bridge opens or you resume it, without logging in. The app never connects to Bridge itself, so it can only show what the server found. If the line stays at **Not checked yet**:

- **Bridge isn't open.** Open Proton Mail Bridge. The line changes within about 10 seconds.
- **The server is paused.** A paused server leaves Bridge alone. Choose **Resume** from the menu, or run `bridge-mail-mcp resume`.
- **The server couldn't finish the check.** It tries again every minute. The reason is in `server.log`, on a line starting "Couldn't check Bridge's certificate yet". Run the health check to see what's wrong:

```bash
cd ~/bridge-mail-mcp/server && uv run bridge-mail-mcp check
```

Then follow the fix for the line marked `FIX`. A wrong security setting is the usual cause; see [Bridge didn't send an IMAP greeting in time](#bridge-didnt-send-an-imap-greeting-in-time).

### A call was refused in the last 5 minutes

This is a notice, not a fault: the icon is yellow because the server refused a tool call recently, so nothing was changed by that call. Choose **Status and Activity** from the menu and turn on **Show only refusals** to see which call and why. The reason is in plain words, such as "Moving to Trash or Spam is disabled". If the refusal is one you expect, there's nothing to do. Five minutes after the last refusal it stops counting, and the icon shows whatever else is true: green, or still yellow if, for example, the profile is Read only. If the assistant needs that tool, change the profile on the **Permissions** tab in Settings.

### The activity list may be missing the newest calls

A server is running, but the app could read only the part of the activity log that the server has already saved into `activity.db` itself, usually because `activity.db-shm` was removed while the server ran. The status is still right; only the newest calls may be missing from the list. Quit and reopen your AI app.

### No activity yet

The assistant hasn't used any tools since the activity log was started, or no server has ever run. This isn't an error.

### Couldn't turn Open at Login on or off

macOS didn't accept the change you made on the **Permissions** tab in Settings. Open **System Settings > General > Login Items & Extensions** and turn bridge-mail-mcp on or off there.

### BridgeMailMCP is damaged and can't be opened

macOS checked the app's signature and it didn't match, or Apple's check failed. Don't open it another way. Move it to the Trash, empty the Trash, and download it again from the [releases page](https://github.com/duaneoca/bridge-mail-mcp/releases/latest), using Safari or another browser rather than a download manager. Unzip it by double-clicking it in Finder.

If the new download says the same thing, or the signature check in [install the menu bar app](install.md#optional-install-the-menu-bar-app) shows a different team ID, [report it](https://github.com/duaneoca/bridge-mail-mcp/issues), because a correct download should always open.

### Apple could not verify BridgeMailMCP is free of malware

The same as above: this copy wasn't checked by Apple, so it may not be the release. Delete it and download it again from the releases page. Never get past this message with **Open Anyway** in System Settings, by Control-clicking and choosing **Open**, or with `xattr` in Terminal: a real release never needs it.

### You can't use this version of the application with this version of macOS

The app needs macOS 15 or later. Update macOS. From 0.4.0 the assistant can use bridge-mail-mcp only while the app is open, so it can't be used without it.
