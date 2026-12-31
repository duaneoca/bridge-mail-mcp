# The menu bar app

The bridge-mail-mcp menu bar app shows whether everything is working, lists what the assistant did, and lets you change what it's allowed to do without Terminal. It needs macOS 15 or later.

From 0.4.0, the app is the switch for the assistant's access. While it's open and the envelope is in the menu bar, the assistant can use the tools your settings allow. While it's closed, every tool refuses, for every AI app on this Mac and for remote callers. The server still enforces every rule itself; the app only has to be open. See [when the app is closed](#when-the-app-is-closed).

The app is a download from release 0.2.0 on, signed and checked by Apple. See [install the menu bar app](install.md#optional-install-the-menu-bar-app).

## The icon

In Finder, the app's icon is a plug about to connect to an envelope. The icon in the menu bar is a small envelope. Its color tells you the overall state:

| Color | Meaning |
|---|---|
| Green | An AI app is running bridge-mail-mcp, Bridge is reachable, and the assistant can use the tools your profile allows |
| Yellow | Working, with something to know: the profile is read-only, bridge-mail-mcp is paused, an AI app is still running an older version, a call was refused in the last 5 minutes, or the activity list may be missing the newest calls |
| Red | Something needs fixing before the assistant can get mail, or remote access is on but the remote server isn't running. Open **Status and Activity** from the menu to see what and how to fix it |

For a few seconds after each new call the assistant makes, a small dot in your Mac's accent color shows at the envelope's bottom right, so you can see when the assistant is using your mail. It doesn't blink or move. Calls already in the log when the app opens don't show it. Refused calls show it too. The dot is a convenience: it reads the activity log, which any program running as you could change, so its absence doesn't prove nothing happened. Only a closed app does that.

Red wins over yellow: if anything is red, the icon is red. For a moment after the app opens, before its first check, the envelope is plain. The app checks every second, so the icon catches up within a few seconds of any change. With VoiceOver, the icon reads its meaning in words.

Click the icon for a menu with a one-line status, **Status and Activity**, **Pause** or **Resume**, **Settings…**, **Check for Updates…**, and **Quit**. When a newer release exists, the menu also has **Download bridge-mail-mcp** with its version; see [updates](#updates). While the menu is open, Command-Comma opens Settings. If the settings file is missing or has a problem, **Pause** says why it can't save and gives the command that pauses from Terminal.

## Status and Activity

This window shows what's happening: the status lines at the top, and the assistant's calls below them. You can leave it open while the assistant works.

### Status

Each line has a colored dot: green when it's fine, yellow for something to know, red when something needs fixing, and grey when the result isn't known or isn't current, such as before the server's first check.

- **AI app.** Whether an AI app on this Mac is running bridge-mail-mcp right now. While only the remote server runs, this is grey, not red, so using bridge-mail-mcp only remotely doesn't keep the icon red. Your AI app starts the server when it opens and stops it when it quits, so this is red while the AI app is closed. If two AI apps both use bridge-mail-mcp, it says so. After an update, it's yellow while an AI app is still running the older version, and names that version. Quit the AI app and open it again. For Claude Desktop, the line has a **Restart Claude Desktop…** button, which asks first, because restarting stops anything Claude Desktop is in the middle of. The app can't tell which AI app runs the older version, so the button shows whenever Claude Desktop is open; if another AI app is the one, restart that one instead. If Claude Desktop asks you something before it quits, answer it.
- **Permissions.** What the assistant can do right now. If you've set up [remote access](remote.md), it shows callers on this Mac and remote callers separately, such as **Local: Organize · Remote: Read only**. Remote callers never get more than local ones, so they show **Read only** whenever the profile is Read only, and **Off** while remote access is off or not completely set up. **Remote: Unknown** means the remote server uses a different data folder, so the app can't see its settings; the Remote tab shows how to fix that. Otherwise the line shows only your profile. If every tool refuses, it says why: not set up, a problem in the settings file, or paused.
- **Bridge.** Whether Proton Mail Bridge answers on the port in your settings. The server checks this every 10 seconds without logging in.
- **Certificate.** Whether Bridge's certificate matched the one you trusted during setup, the last time the server connected. The server checks it a few seconds after it starts, and again when Bridge opens, when you resume the server, or after you trust a new certificate with `setup --repin`, without logging in. Until then this says **Not checked yet**: for example while Bridge is closed or the server is paused. The app never connects to Bridge itself. If the trusted certificate is missing or can't be used, it shows the problem straight away, without waiting for a tool. While Bridge can't be reached, an earlier match says **Not checked since Bridge became unreachable**, because it says nothing about whatever answers now.
- **Remote.** Shown only once you've started setting up [remote access](remote.md). **Off** (grey) while it's switched off. **On, and the remote server is running** (green) while the remote server is running. **The remote server is starting** (yellow) for a few seconds after you switch it on. **Remote access is on, but the remote server isn't running** (red) otherwise; see [troubleshooting](troubleshooting.md#remote-access-is-on-but-the-remote-server-isnt-running). **Remote access is off, but a remote server is still running** (yellow) means remote calls are refused but something is still listening; see [troubleshooting](troubleshooting.md#remote-access-is-off-but-a-remote-server-is-still-running). If the activity log can't be read, the line says the app can't tell whether the remote server is running.
- **Server.** Shown only while the app is putting the server in place, or if that went wrong. See [the server the app carries](#the-server-the-app-carries).
- **Activity.** Shown only when there's something to know: a call was refused in the last 5 minutes, or the activity list may be missing the newest calls.

The Bridge and certificate lines show the time the server found that result.

Every red line has its fix on the [troubleshooting](troubleshooting.md#menu-bar-app) page, and the window links to it while anything is red.

### Activity

A live list of every tool call, newest first: the time, the tool, the folder, how many messages, and the outcome. A call that is still running shows **Running**.

- **Refused** calls are highlighted, with the reason, such as "Moving to Trash or Spam is disabled". A refusal means nothing was changed.
- **Error** means the call failed, for example because Bridge was closed. `server.log` has the details.
- Calls that could change mail (drafts, moves, flags, marking read) are marked **Write**.
- Calls from a remote agent are marked **Remote**, with the caller's subject from its sign-in token.
- **Show only refusals** hides everything else, and **Show only remote calls** hides local calls. Turn both on to see only refused remote calls.

The list shows up to 500 recent calls. The activity log on disk keeps 30 days. Subjects appear only if you turn on **Log subjects** in Settings.

The activity log is a file any program running as you could write to, so the app treats what it reads there as untrusted and shows it as plain text.

## Settings

This window is for everything you can change or look up. It has three tabs, and reopens on the one you used last.

### Permissions

Changes save at once and apply to the assistant's next tool call. You don't need to restart anything. Some AI apps keep showing the old list of tools until they restart, but a tool your settings don't allow still refuses.

- **Profile.** **Read only** (the default), **Organize** (also drafts, moves, and flags), or **Custom**. It applies to every AI app, on this Mac and remote. The Remote tab can limit remote callers further, but never give them more. See [profiles](configuration.md#profiles).
- **Tools.** Under Custom, one switch each for `create_draft`, `move_message`, and `set_flags`. The read tools are always on. Switching to Custom turns on whichever of these the settings file already had on, so check the switches after you choose it.
- **Folders the assistant can read.** **All folders** (the default), **All but the folders I hide**, or **Only the folders I choose**. For the last two, click **Choose Folders…**. The app asks Bridge, through the server it carries, for your folders, and lists them with a box to tick. In **All but** mode, a ticked folder and every folder inside it are private, and All Mail, Starred, and labels are always private, because they show copies of mail from the hidden folders. In **Only** mode, only the ticked folders are readable; folders inside them, and folders you make later, stay private, and All Mail never shows. Ticking Starred or a label in this mode shows a warning, because they show copies of mail from other folders, private ones too. A chosen folder that Bridge no longer has is listed first with a warning, so you can untick it. Before any change that lets the assistant read more, the app asks, and names the folders. Each mode keeps its own list, so switching back restores it. Bridge must be open to list the folders. See [`read`](configuration.md#read).
- **Don't move mail into these folders.** The assistant can't move mail into these folders, or into any folder inside them. It can still read the mail in them. Click **+** to add a folder, as Bridge names it (for example `Folders/Receipts`). To remove one, select it and click **-** or press Delete. The app compares names the way the server does, ignoring capitals and a trailing `/`, so it won't add the same folder twice. Trash and Spam are always on the list and can't be removed. Invisible characters in a name, such as the ones some emoji carry, are shown as escapes like `\ufe0f`, so a name that only looks right stands out.
- **Pause.** Makes every tool refuse, including `get_permissions`, until you resume. The same as `bridge-mail-mcp pause` for a working settings file. If the app can't save the pause, for example because another program held the settings too long, it pauses through the server instead, the way `pause` does. If the file has a problem, every tool already refuses; **Pause** in the menu then offers **Repair** (below) instead.
- **Log subjects.** Adds message subjects to the activity log. Off by default, because any program running as you can read the log.
- **Open at Login.** Opens the menu bar app when you log in to your Mac. It's off until you turn it on. Turn it on if you want the assistant, or a remote agent, to have access after your Mac restarts without opening the app yourself.
- **Check for updates once a day.** On unless you turn it off. See [updates](#updates).

The app saves your change the same careful way the `settings` commands do: it checks the result first, so it never writes a broken file, and it waits for any other program that is changing the settings at the same moment.

If the settings file is missing, save your account on the [Setup](#setup) tab, which creates it. If it has a problem, the app won't change it, so it can't make things worse. Every call refuses meanwhile, remote ones included, and the Remote tab still offers **Stop the remote server** if it's registered. The Permissions tab shows the problem and a **Repair…** button. After you confirm, Repair:

1. Saves a copy of the file in the data folder, named `settings.json.invalid-` and the time.
2. Replaces the file with one that keeps your Bridge account and is paused, so every tool still refuses.
3. Keeps which folders the assistant can read, so [private folders](configuration.md#read) stay private. If the file is too damaged to tell, no folder is readable until you choose them again, and Repair says so.
4. Puts every other setting back to its default: the Read only profile, no tool switches, no blocked folders, subjects off, and remote access off.

Set your choices again, then turn **Pause** off. It does the same as `bridge-mail-mcp pause`. Builds made from source can't run Repair, so they show that command instead.

### Remote

Remote access lets an AI agent in the cloud use your mail tools through a web address. Set up the tunnel and identity provider with the [remote access guide](remote.md), then fill in their values under **Setup** at the bottom of this tab.

- **Remote access.** The switch turns the remote server on and off. It does the same as `bridge-mail-mcp remote start` and `remote stop`: switching on saves `remote.enabled` and starts the server, and if the server can't start, the switch goes back to how it was. Switching off saves `remote.enabled` as false first, so remote calls are refused at once and the server stays off at the next login, then stops the server. It tries both even if one fails. While remote access is on, the remote server starts by itself when you log in.
- The switch can't be turned on until the public address, the issuer, and at least one allowed subject are set. The first time you switch it on, the app registers the remote server with macOS, as `bridge-mail-mcp remote register` does. It runs the server the app put in place.
- **Version.** The version the running remote server reports. After you update the app, it switches the remote server to the new version by itself.

- **Server.** The same as the Remote line in Status and Activity.
- **Stop the remote server.** Shown when remote access is off but a remote server is still running, for example after a stop that failed. It does the same as switching off.
- **The remote server uses a different data folder.** Shown at the top of the tab, even before remote access is set up here, when `remote register` was run with `BRIDGE_MAIL_MCP_HOME` set. The server then reads settings the app doesn't change, so the switch can't turn its remote access off. **Register It with This App's Folder…** stops that server and registers it again with the usual folder, after asking. It then follows the settings on this tab.
- **Remote limit.** What remote callers may use:
  - **Read only** (the default). They can only read, even if the Permissions tab allows more.
  - **Same as Permissions tab.** They get whatever your profile allows, and the text under it says what that is now. If you change the profile, this changes with it.

  The line below says what remote callers can do right now. A remote caller's sign-in token can narrow this further, which the app can't see. Pause and the list of folders mail can't be moved into always apply to remote callers too. See [what a remote caller can do](remote.md#what-a-remote-caller-can-do).
- **Last remote call.** The newest call from a remote agent: the tool, the caller, and the time, however long ago.
- **Requests refused for authentication.** How many requests the running remote server refused because they had no valid token, and the newest one's time. Anyone who knows your public address can send such requests, so they don't change the icon's color. A large or growing number means someone is trying the address; the [threat model](threat-model.md) says what protects you.
- **Setup.** The values from [step 3 of the guide](remote.md#step-3-tell-bridge-mail-mcp-about-it). Each is checked the way the server checks it, and saved when you press Return or click **Save**:
  - **Public address.** The `https://` address your tunnel gives.
  - **Issuer.** Your identity provider's issuer address, exactly as it gives it. While remote access is on, the app asks before changing it: your allowed subjects are then trusted from the new issuer.
  - **Allowed subjects.** Who may use remote access. Paste a subject and click **Add**; click **-** to remove one. The last one can't be removed while remote access is on.
  - **Port.** Where the remote server listens on `127.0.0.1`, from 1024 to 65535. Point your tunnel at it.

  Changing the address or the port restarts a running remote server, which reads them only when it starts. The other changes apply to the next request.

### Setup

Connects bridge-mail-mcp to Proton Mail Bridge. When there's no Bridge account in the settings yet, Settings opens on this tab when the app starts. You can come back to it to change the account, store a new password, or trust a new certificate.

- **Proton Mail Bridge.** **Open Bridge** opens it, or Proton's download page if it isn't installed. Paste the IMAP username and password from Bridge's mailbox details. The password is Bridge's own, not your Proton password. Port `1143` and **STARTTLS** are filled in; compare them with what Bridge shows. **Save** writes the account to `settings.json`, creating the file if there isn't one yet. A new file is read-only: the assistant can read and search, but can't write drafts or move anything. The app then hands the password to the server, which stores it in your Mac's Keychain. Leave the password empty to keep the one already stored. A new username needs its password.
- **Certificate.** In Bridge, open **Settings**, then **Advanced settings**, and choose **Export TLS certificates**. Click **Choose Exported Certificate…** and pick `cert.pem`. The tab shows the fingerprint of the certificate Bridge presents and whether it matches the file. If they match, click **Trust**. **Check Without the File** shows the fingerprint without comparing; trusting it then asks you to confirm, because without the file nothing shows the certificate is Bridge's. Replacing a certificate you trusted before always asks you to confirm. A password you typed but didn't save is forgotten when you close the window. Afterwards, delete the exported files: `key.pem` is private to Bridge.
- **Check.** Checks each part, including one login to Bridge, with a line each. It runs after you save or trust, and again when you click **Check Again**.
- **AI app.** **Add to Claude Desktop** makes a Claude Desktop extension and opens it with Claude Desktop, which asks you to confirm. Click **Install** there. Claude Desktop doesn't need to restart, and the app doesn't change Claude Desktop's settings file or your other servers. If you added bridge-mail-mcp to Claude Desktop's config file in an earlier version, remove that entry, or the assistant gets two copies of each tool. For another AI app, **Copy Settings** copies the command and arguments to paste where it lists its MCP servers. Neither holds a password. The server's path stays the same when the app updates it, so you do this once.

The app doesn't connect to Bridge or the Keychain itself. For the password, the certificate, and the check, it runs the server's `bridge-mail-mcp app` commands from the [server the app carries](#the-server-the-app-carries). Builds of the app made from source carry no server, so they can save the account but not the rest; use `bridge-mail-mcp setup` in Terminal for those.

## The server the app carries

Release builds of the app from 0.4.0 carry the server, with its own copy of Python. When the app opens, it copies the server to `~/Library/Application Support/BridgeMailMCP/runtime/` if that copy is missing or older. It checks every copied file against the list of files the app carries and makes sure the server starts before it uses the copy. If anything goes wrong, the copy is removed, the server already in place stays in use, and the Status window shows **The server couldn't be put in place**.

Each version gets its own folder in `runtime/versions/`, and `runtime/current` points at the one in use. The previous version stays, and older ones are removed once no running server uses them. An app older than the server in place leaves it alone.

After an update, if you registered the [remote server](remote.md), the app registers it again from the new copy and restarts it if it was running, so it doesn't keep running the old version. It leaves a remote server that uses another data folder alone.

Until a later version of the app adds the server to your AI app, your AI app keeps running the server you installed with uv.

App builds made from source carry no server, so they skip this.

## Updates

Once a day, while the app is open, it asks GitHub for the latest release of bridge-mail-mcp. If it's newer than the app, the menu shows **Download bridge-mail-mcp** with its version, which opens the release page. **Check for Updates…** in the menu asks at once and says what it found. To turn the daily check off, use **Check for updates once a day** on the Permissions tab.

The request sends nothing about you, your Mac, or your mail; GitHub sees your internet address, as for any web page. The app reads only the version number from the answer and builds the link itself. A failed check changes nothing and doesn't change the icon; the app tries again an hour later. The menu keeps showing the last release it found until the next check.

To update, download the disk image from the release page, quit the app, and drag the new one to Applications in place of the old one. Your settings stay as they are. When the new app opens, it puts its server in place and switches the remote server to it. Then restart your AI app, so it uses the new server too.

## What the app doesn't do

- It doesn't connect to Bridge or read your mail. Only the server does.
- It doesn't store your Bridge password. It passes what you type in Setup straight to the server on a pipe, never in a file or a command line, and the server stores it in the Keychain.
- It doesn't change your AI app's settings.
- It doesn't start or stop the server your AI app uses. Your AI app does that. The Remote access switch starts and stops only the remote server.

Its only connection off your Mac is the [update check](#updates), to GitHub. Its only changes to anything on your Mac are saving `settings.json` when you change a setting or save the account in Setup, running the server's `app` commands from Setup and to list your folders for **Choose Folders…**, putting the server it carries in `runtime/` (see above), and asking macOS (`/bin/launchctl`) to start or stop the remote server when you use the Remote access switch. It runs the server's own `remote register` the first time you switch remote access on, after an update, and from **Register It with This App's Folder…**, and `app repair` from **Repair…**.

## When the app is closed

Every tool refuses while the app is closed, including `get_permissions`, and the assistant gets the message "The bridge-mail-mcp app isn't open, so every tool refuses. Ask the user to open it." Each refusal is recorded in the activity log, so you see it in the Activity list once you open the app. The tools work again within a moment of opening it; your AI app doesn't need a restart.

Your AI app may still start bridge-mail-mcp while the app is closed. That's how AI apps run their tools. That copy can't do anything until the app opens.

The app shows that it's open by holding a lock on a file, `app.lock`, in the data folder. macOS lets go of it the moment the app quits or crashes, so the tools stop at once. If the app can't hold the file, Status and Activity shows a red **The assistant's tools are off because of app.lock** line; see [troubleshooting](troubleshooting.md#the-assistants-tools-are-off-because-of-applock).

A call that has already started when you quit finishes, but a change it was about to make is checked again first and refused. **Pause** stops the tools while the app stays open.

## Quit or remove the app

Quit from the menu. Every tool refuses until you open the app again.

To remove the app, quit it and move it from Applications to the Trash. Your settings and activity log stay where they are.
