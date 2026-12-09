# The menu bar app

The bridge-mail-mcp menu bar app shows whether everything is working, lists what the assistant did, and lets you change what it's allowed to do without Terminal. It needs macOS 15 or later.

The app is optional. The server enforces every rule on its own, whether the app is open, closed, or not installed. Quitting the app changes nothing about what the assistant can do.

The app arrives in release 0.2.0 as a download that is signed and checked by Apple. See [install the menu bar app](install.md#optional-install-the-menu-bar-app).

## The icon

The icon in the menu bar is a small envelope. Its color tells you the overall state:

| Color | Meaning |
|---|---|
| Green | An AI app is running bridge-mail-mcp, Bridge is reachable, and the assistant can use the tools your profile allows |
| Yellow | Working, with something to know: the profile is read-only, bridge-mail-mcp is paused, a call was refused in the last 5 minutes, or the activity list may be missing the newest calls |
| Red | Something needs fixing before the assistant can get mail. Open the window to see what and how to fix it |

Red wins over yellow: if anything is red, the icon is red. For a moment after the app opens, before its first check, the envelope is plain. The app checks every second, so the icon catches up within a few seconds of any change. With VoiceOver, the icon reads its meaning in words.

Click the icon for a menu with a one-line status, **Pause** or **Resume**, **Open bridge-mail-mcp**, **Open at Login**, and **Quit**. If the settings file is missing or has a problem, **Pause** says why it can't save and gives the command that pauses from Terminal.

## Status

Each line has a colored dot: green when it's fine, yellow for something to know, red when something needs fixing, and grey when the result isn't known or isn't current, such as before the server's first check.

- **AI app.** Whether an AI app is running bridge-mail-mcp right now. Your AI app starts the server when it opens and stops it when it quits, so this is red while the AI app is closed. If two AI apps both use bridge-mail-mcp, it says so.
- **Settings.** Your profile, or why every tool refuses: not set up, a problem in the settings file, or paused.
- **Bridge.** Whether Proton Mail Bridge answers on the port in your settings. The server checks this every 10 seconds without logging in.
- **Certificate.** Whether Bridge's certificate matched the one you trusted during setup, the last time the server connected. Until the assistant uses a tool, and again right after you trust a new certificate with `setup --repin`, this says **Not checked yet**. If the trusted certificate is missing or can't be used, it shows the problem straight away, without waiting for a tool. While Bridge can't be reached, an earlier match says **Not checked since Bridge became unreachable**, because it says nothing about whatever answers now.
- **Activity.** Shown only when there's something to know: a call was refused in the last 5 minutes, or the activity list may be missing the newest calls.

The Bridge and certificate lines show the time the server found that result.

Every red line has its fix on the [troubleshooting](troubleshooting.md#menu-bar-app) page, and the Status tab links to it while anything is red.

## Activity

A live list of every tool call, newest first: the time, the tool, the folder, how many messages, and the outcome. A call that is still running shows **Running**.

- **Refused** calls are highlighted, with the reason, such as "Moving to Trash or Spam is disabled". A refusal means nothing was changed.
- **Error** means the call failed, for example because Bridge was closed. `server.log` has the details.
- Calls that could change mail (drafts, moves, flags, marking read) are marked **Write**.
- **Show only refusals** hides everything else.

The list shows up to 500 recent calls. The activity log on disk keeps 30 days. Subjects appear only if you turn them on under Permissions.

The activity log is a file any program running as you could write to, so the app treats what it reads there as untrusted and shows it as plain text.

## Permissions

Changes save at once and apply to the assistant's next tool call. You don't need to restart anything. Some AI apps keep showing the old list of tools until they restart, but a tool your settings don't allow still refuses.

- **Profile.** **Read only** (the default), **Organize** (also drafts, moves, and flags), or **Custom**. See [profiles](configuration.md#profiles).
- **Tools.** Under Custom, one switch each for `create_draft`, `move_message`, and `set_flags`. The read tools are always on. Switching to Custom turns on whichever of these the settings file already had on, so check the switches after you choose it.
- **Blocked folders.** Folders the assistant may not move mail into, as Bridge names them (for example `Folders/Receipts`). Blocking a folder also blocks every folder inside it. The app compares names the way the server does, ignoring capitals and a trailing `/`, so it won't add the same folder twice. Trash and Spam are listed as always blocked and can't be added or removed. Invisible characters in a name, such as the ones some emoji carry, are shown as escapes like `\ufe0f`, so a name that only looks right stands out.
- **Pause.** Makes every tool refuse, including `get_permissions`, until you resume. The same as `bridge-mail-mcp pause` for a working settings file. If the file has a problem, every tool already refuses, and only the `pause` command can replace the broken file. If Pause fails for any reason, the message gives that command to run in Terminal.
- **Log subjects.** Adds message subjects to the activity log. Off by default, because any program running as you can read the log.

The app saves your change the same careful way the `settings` commands do: it checks the result first, so it never writes a broken file, and it waits for any other program that is changing the settings at the same moment.

If the settings file is missing or has a problem, the app won't change it, so it can't make things worse. Permissions shows the command that fixes it instead.

## Account

Shows the Bridge username, host, port, and connection security from your settings. You can't change them here yet. To change them, or to store a new Bridge password, run setup in Terminal:

```bash
cd ~/bridge-mail-mcp/server && uv run bridge-mail-mcp setup
```

## Open at login

Choose **Open at Login** in the menu to start the app when you log in. It's off until you turn it on. Choose it again to turn it off.

## What the app doesn't do

- It doesn't connect to Bridge or read your mail. Only the server does.
- It doesn't read or store your Bridge password.
- It doesn't change your AI app's settings.
- It doesn't start or stop the server. Your AI app does that.

Its only change to anything on your Mac is saving `settings.json` when you change a permission.

## Quit or remove the app

Quit from the menu. The server keeps running under your last saved settings while your AI app is open.

To remove the app, quit it and move it from Applications to the Trash. Your settings and activity log stay where they are, and the server keeps working.
