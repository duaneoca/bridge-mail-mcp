# Install bridge-mail-mcp

This guide takes you from "I have a Mac and a Proton plan" to "my assistant listed my mail folders." It takes about 15 minutes, or up to 30 if your Mac needs to install Apple's command line developer tools in step 3.

This is the manual install for milestone 1. It needs a few terminal commands, and each one is given in full, ready to copy. A later release replaces these steps with a menu bar app.

## Before you start

You need:

- A Mac
- A paid Proton Mail plan
- [Proton Mail Bridge](https://proton.me/mail/bridge) installed, open, and signed in to your Proton account
- An AI app that supports MCP servers. This guide uses Claude Desktop as the example, and shows the generic settings for any other app.

To open Terminal: press Command and Space, type `Terminal`, and press Return. Paste each command below into Terminal and press Return.

## Step 1: find your Bridge mailbox details

Bridge creates a separate password for mail apps. It is not your Proton account password.

1. Open Proton Mail Bridge.
2. Select your account, then open its mailbox details (IMAP settings).
3. Keep this window open. You need the **username**, **password**, **port**, and **security** shown under IMAP.

The usual values are host `127.0.0.1`, port `1143`, and security `STARTTLS`.

## Step 2: install uv

uv is a small tool that installs Python and this server's other parts for you. It doesn't change your system Python.

```bash
curl -LsSf https://astral.sh/uv/install.sh | sh
```

When it finishes, close Terminal and open it again so it picks up the new command.

## Step 3: download bridge-mail-mcp

```bash
git clone https://github.com/duaneoca/bridge-mail-mcp.git ~/bridge-mail-mcp
```

If your Mac asks to install the command line developer tools, click **Install**, wait for it to finish, and run the command again.

Then install the server:

```bash
cd ~/bridge-mail-mcp/server && uv sync
```

## Step 4: connect it to Bridge

```bash
cd ~/bridge-mail-mcp/server && uv run bridge-mail-mcp setup
```

Setup asks you for:

1. **Bridge username.** Copy it from the Bridge window.
2. **Host, port, and security.** Press Return to accept the value in brackets, or type the one Bridge shows. Security is `starttls` or `ssl`.
3. **Bridge password.** Copy it from the Bridge window. macOS asks for it twice (`password data for new item` and `retype password`); paste it each time and press Return. Nothing appears while you paste; that is normal. The password goes straight into your Mac's Keychain. It is never saved to a file.
4. **Certificate check.** Setup connects to Bridge and shows its certificate fingerprint, a long string of letters and numbers in pairs. Before you trust it, check that it really is Bridge's certificate and not another program on the same port (see below). Type the whole word `yes` to trust it; anything else, including `y`, leaves it untrusted. From then on, bridge-mail-mcp refuses to connect if that certificate changes.

### Check the certificate fingerprint

Bridge can save a copy of its certificate for you to compare:

1. In Bridge, open **Settings**, then **Advanced settings**, and choose **Export TLS certificates**. Save them to your Downloads folder.
2. In a second Terminal window, run:

   ```bash
   openssl x509 -in ~/Downloads/cert.pem -noout -fingerprint -sha256
   ```

3. The line it prints starts with `sha256 Fingerprint=`. The pairs after it must be exactly the ones setup shows. If they match, type `yes` in setup. If they don't, or you aren't sure, type `no` and see [Bridge's certificate changed](troubleshooting.md#bridges-certificate-changed).

You can delete the exported files afterward.

Setup saves each answer as soon as it has it, so if something goes wrong part way, run setup again: it offers your earlier answers in brackets. New installs start **read-only**: the assistant can read and search, but can't write drafts or move anything.

If you run setup again later, it asks whether to replace the stored password; press Return to keep it.

## Step 5: check that everything works

```bash
cd ~/bridge-mail-mcp/server && uv run bridge-mail-mcp check
```

It prints one line for each part of the setup. Every line should start with `OK`:

```text
OK    Settings
OK    Keychain password
OK    Pinned certificate
OK    Bridge reachable
OK    Certificate matches the pin
OK    Bridge accepts the login
```

A line that starts with `FIX` says what to do. The [troubleshooting guide](troubleshooting.md#setup-and-connection) has more detail on each message. `check` logs in to Bridge once and logs straight out, to prove the password works. It reads the password from the Keychain only for that, and sends it only after Bridge's certificate matches the pin.

## Step 6: add it to your AI app

Print the settings your AI app needs:

```bash
cd ~/bridge-mail-mcp/server && uv run bridge-mail-mcp client-config
```

It prints something like this, with your own home folder in the path:

```json
{
  "mcpServers": {
    "bridge-mail-mcp": {
      "command": "/Users/you/bridge-mail-mcp/server/.venv/bin/bridge-mail-mcp",
      "args": ["serve"]
    }
  }
}
```

### Claude Desktop

1. Back up your current Claude Desktop settings before you change anything. This is the copy you go back to if the file breaks:

   ```bash
   cp ~/Library/Application\ Support/Claude/claude_desktop_config.json ~/Library/Application\ Support/Claude/claude_desktop_config.backup.json
   ```

   If this says "No such file or directory," you have no settings yet, and there is nothing to back up. Otherwise, check that the copy is there before you go on:

   ```bash
   ls ~/Library/Application\ Support/Claude/claude_desktop_config.backup.json
   ```

2. In Claude Desktop, open **Settings**, then **Developer**, then click **Edit Config**. This shows the file `claude_desktop_config.json` in Finder. Control-click it and choose **Open With**, then **TextEdit**.
   In TextEdit, open the **Edit** menu, then **Substitutions**, and make sure **Smart Quotes** is off. Curly quotes break the file.
3. Add the server:
   - If the file is empty or contains only `{}`, replace everything with what `client-config` printed.
   - If the file already has an `"mcpServers"` section, add the `"bridge-mail-mcp": { ... }` block inside it, with a comma between it and the entry before it. Don't remove the other entries.
4. Save the file, then quit Claude Desktop completely (Claude menu, **Quit**) and open it again.

Claude Desktop reads the list of tools when it starts. After you change the profile, quit and reopen it so the assistant sees the new tools.

The Claude app may start bridge-mail-mcp more than once, for example once for chat and once for its Code tab. That's normal: every copy uses the same settings and writes to the same activity log.

If Claude Desktop shows an error about the settings file after restarting, restore the backup:

```bash
cp ~/Library/Application\ Support/Claude/claude_desktop_config.backup.json ~/Library/Application\ Support/Claude/claude_desktop_config.json
```

### Any other MCP app

bridge-mail-mcp is a standard MCP server using the stdio transport. In your app's MCP settings, add a server with:

- **Name:** `bridge-mail-mcp`
- **Command:** the `command` path that `client-config` printed
- **Arguments:** `serve`

## Step 7: try it

Ask your assistant:

> What folders do I have in my mail?

It should list your Proton folders and labels. Then try:

> Show me my five most recent emails.

## Next steps

- To let the assistant write drafts and organize mail, see [configuration](configuration.md#profiles).
- To pause all access at once, see [the kill switch](configuration.md#pause-everything).
- To see every tool and what it does, see [tools](tools.md).

## Optional: install the menu bar app

The [menu bar app](app.md) shows status and activity, and lets you change permissions without Terminal. It needs macOS 15 or later, and is part of every release from 0.2.0 on. If you'd rather not use it, skip this section; up to 0.3.1 the server works the same without the app. From 0.4.0 the assistant can use bridge-mail-mcp only while the app is open.

1. Open the [latest release](https://github.com/duaneoca/bridge-mail-mcp/releases/latest) and download `BridgeMailMCP-` followed by the version number and `.zip`, under **Assets**.
2. Open your Downloads folder and double-click the zip. Finder unzips it to `BridgeMailMCP.app`. If Downloads already has `BridgeMailMCP.app` and no zip, your browser unzipped it for you; go on to step 3.
3. Drag `BridgeMailMCP.app` into your Applications folder. If Finder asks, choose **Replace**.
4. Open Applications and double-click `BridgeMailMCP.app`. The first time, macOS says it was downloaded from the internet and asks whether to open it. Choose **Open**.

An envelope appears in the menu bar. Click it to check that everything is green or yellow.

The app is signed by the project's developer and checked by Apple (notarized), so macOS opens it without security warnings. If you see a different warning, such as "damaged" or "can't be opened", don't work around it: see [troubleshooting](troubleshooting.md#bridgemailmcp-is-damaged-and-cant-be-opened).

To check who signed the app, run this after step 3:

```bash
spctl -a -vv /Applications/BridgeMailMCP.app
```

It should say `accepted`, `source=Notarized Developer ID`, and an `origin` line ending in the team ID given in the release notes. If any of these differ, delete the app and see [troubleshooting](troubleshooting.md#bridgemailmcp-is-damaged-and-cant-be-opened).

To build the app from source instead, see the [development guide](internal/development.md#swift-app).

## Keep your setup safe

- Don't give an AI app file access to `~/Library/Application Support/BridgeMailMCP`, or a terminal, on the same Mac account. An AI with that access could change its own permissions.
- If Bridge updates and bridge-mail-mcp reports that the certificate changed, follow the fix in [troubleshooting](troubleshooting.md#bridges-certificate-changed).

## Update

```bash
cd ~/bridge-mail-mcp && git pull && cd server && uv sync
```

Then restart everything that runs bridge-mail-mcp, because a program that is already running keeps using the old version:

1. Restart your AI app.
2. If you use [remote access](remote.md), restart the remote server. It runs in the background on its own, so restarting your AI app doesn't restart it. Remote access is off between the two commands:

   ```bash
   cd ~/bridge-mail-mcp/server && uv run bridge-mail-mcp remote stop
   ```

   ```bash
   cd ~/bridge-mail-mcp/server && uv run bridge-mail-mcp remote start
   ```

   Skip this if you had turned remote access off, because `remote start` turns it on.

   If you registered the remote server from a different folder, first run `uv run bridge-mail-mcp remote register` in `~/bridge-mail-mcp/server`. Otherwise it starts the copy in the old folder again.
3. If you installed the menu bar app, quit it and repeat [install the menu bar app](#optional-install-the-menu-bar-app) with the new release.

## Uninstall

1. Remove the `bridge-mail-mcp` entry from your AI app's settings and restart the app.
2. If you set up remote access, follow [turn remote access off](remote.md#turn-remote-access-off), including the part about removing it completely. Do this before deleting the files, because it uses them.
3. If you installed the menu bar app, quit it and move `BridgeMailMCP.app` from Applications to the Trash.
4. Delete the files and the stored password:

   ```bash
   rm -rf ~/bridge-mail-mcp ~/Library/Application\ Support/BridgeMailMCP
   ```

   ```bash
   security delete-generic-password -s bridge_mail_mcp
   ```

5. Optional: remove uv by following [uv's uninstall instructions](https://docs.astral.sh/uv/getting-started/installation/#uninstallation).
