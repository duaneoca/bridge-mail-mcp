# Install guide draft for 0.4.0

Status: draft for milestone 4. It describes an app that isn't released yet, so it lives here. It replaces `docs/install.md` just before 0.4.0 is released. The app is built to match it: if a step is hard to explain here, the app changes. Screenshots are added at the end of the milestone.

Everything below this line is the draft.

---

This guide takes you from "I have a Mac and a Proton plan" to "my assistant listed my mail folders." You don't need Terminal.

## Before you start

You need:

- A Mac with Apple silicon (M1 or later) and macOS 15 or later. To check, open the Apple menu and choose **About This Mac**
- A paid Proton Mail plan
- [Proton Mail Bridge](https://proton.me/mail/bridge) installed, open, and signed in to your Proton account
- An AI app that supports MCP servers. This guide uses Claude Desktop as the example

If you have version 0.1, 0.2, or 0.3, remove it first. See [coming from an earlier version](#coming-from-an-earlier-version).

## Step 1: install the app

1. Open the [latest release](https://github.com/duaneoca/bridge-mail-mcp/releases/latest) and download the file ending in `.dmg`, under **Assets**.
2. Open the downloaded file and drag **BridgeMailMCP** onto the Applications folder.
3. Open **BridgeMailMCP** from Applications. The first time, macOS says it was downloaded from the internet. Choose **Open**.

An envelope appears in the menu bar, and Settings opens on the **Setup** tab. The app puts the mail server in place by itself, without downloading anything more. When that's done, the **Server** line shows its version.

If you open the app from somewhere other than Applications, it offers to move itself there.

## Step 2: connect to Proton Mail Bridge

Bridge has its own password for mail apps. It is not your Proton account password.

1. In Setup, click **Open Bridge**. If Bridge isn't installed, the button takes you to Proton's download page.
2. In Bridge, select your account and open its mailbox details.
3. Copy the IMAP **username** and **password** from Bridge into Setup.
4. Compare the port and security with the ones Bridge shows. The usual values, port `1143` and `STARTTLS`, are already filled in.
5. Click **Save**.

The password goes into your Mac's Keychain. It is never saved in a file.

## Step 3: confirm Bridge's certificate

A certificate is how Bridge proves that it is Bridge, and not another program on your Mac. You confirm it once, and again if Bridge ever changes it.

1. In Bridge, open **Settings**, then **Advanced settings**, and choose **Export TLS certificates**. Save them to your Downloads folder.
2. In Setup, click **Choose exported certificate** and select `cert.pem`.
3. If Setup says the certificates match, click **Trust**.
4. Delete the exported files. One of them, `key.pem`, is private to Bridge.

If they don't match, don't trust the certificate. Quit any other program that might use Bridge's port, restart Bridge, and try again.

## Step 4: check the connection

Setup now checks each part, including one login to Bridge. Every line should be green. A line that isn't green says what to do.

## Step 5: add it to your AI app

The assistant will be able to read all your folders. To keep some private, click **Choose folders** first.

For Claude Desktop, click **Add to Claude Desktop**. Setup asks before it closes and reopens Claude, because Claude reads its list of servers only when it starts. Finish anything Claude is working on first. Setup keeps a backup of Claude's settings and doesn't change your other servers.

For any other app, click **Copy settings** and paste them into that app's MCP settings.

## Step 6: try it

Ask your assistant:

> What folders do I have in my mail?

It should list your Proton folders and labels.

## What the assistant can do

A new installation is read-only: the assistant can read and search, but can't write drafts or move anything. In Settings, the **Permissions** tab changes that. It also has **Folders the assistant can read**, which keeps private mail out of reach.

There is no tool to send or delete mail.

## Use it from a cloud agent

This is optional, and takes more work: a tunnel and an identity provider. See the [remote access guide](../remote.md).

## Update

The app looks for a new release once a day and shows it in the menu. You can switch this off, or choose **Check for Updates** at any time.

1. Click the update in the menu to open the download page.
2. Quit the app, then install the new one as in step 1, and choose **Replace**.
3. Open it. It updates the server by itself, and restarts the remote server if you use one.
4. If the app says your AI app is still running the old version, restart your AI app.

## Coming from an earlier version

Follow the [uninstall steps for versions 0.1 to 0.3](https://github.com/duaneoca/bridge-mail-mcp/blob/9bd1388/docs/install.md#uninstall) first, then start at step 1. If you use remote access, write down your public address, issuer, allowed subjects, and port before you start, and enter them again in the **Remote** tab afterward. You don't need to change your tunnel or your identity provider.

## Uninstall

1. Remove `bridge-mail-mcp` from your AI app's MCP settings, and restart that app.
2. If you use remote access, remove the remote server in the **Remote** tab.
3. Quit the app and move it from Applications to the Trash.
4. In Finder, open the **Go** menu, choose **Go to Folder**, enter `~/Library/Application Support`, and move the `BridgeMailMCP` folder to the Trash.
5. Open Keychain Access, search for `bridge_mail_mcp`, and delete that item.
