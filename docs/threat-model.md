# Threat model

This page explains what bridge-mail-mcp protects against, what it doesn't, and what you are trusting when you use it. Read it before you connect an assistant to your mail.

## What you are protecting

- Your mail, which Bridge keeps decrypted on your Mac.
- Your Bridge password, which lets any program that has it read, send, and delete your mail through Bridge.
- Your mailbox's state: which messages are where, read, or flagged.

## What the assistant can do

The assistant can only use the tools bridge-mail-mcp offers, and only the ones your profile allows. The server checks your settings every time a tool is called, so hiding a tool from the list is never the only protection.

At worst, under the `organize` profile, the assistant can:

- Read any message in any folder
- Write drafts, including misleading ones, which sit in Drafts until you send or delete them
- Move messages to the wrong folder
- Mark messages read, unread, flagged, or unflagged

Every change is visible in Proton Mail and can be undone. Reading can't be undone: what the assistant reads goes to your AI provider, and reading without marking leaves no trace in Proton Mail. Under the default `read_only` profile, the assistant can only read.

## What the assistant can't do

- **Send mail.** There is no send tool.
- **Delete mail.** There is no delete tool. The server never marks a message deleted and never erases deleted messages.
- **Move mail to Trash or Spam.** The server refuses these moves. It recognizes those folders both by the role Bridge gives them and by name, and you can't unblock them.
- **Change its own permissions.** Your settings live in a file. No tool can edit it.
- **Keep working when you pause it.** With `bridge-mail-mcp pause` or **Pause** in the menu bar app, every tool refuses on the next call.

These limits hold even if the assistant is tricked, because the server enforces them, not the assistant.

## Where the limits stop

The limits above apply only to what the assistant does through bridge-mail-mcp. They don't hold against an AI that has other ways into your Mac account.

- **A terminal, file access, or control of your screen.** An AI with any of these on the same Mac account can edit the settings file, run `bridge-mail-mcp` commands, click the menu bar app's controls, or read the Bridge password and talk to Bridge directly. Bridge itself allows sending and deleting, so that AI could do both. Don't give an AI these on the same Mac account, unless you accept that risk. In particular, never connect `~/Library/Application Support/BridgeMailMCP` to an AI as a working folder.
- **Your assistant's other tools.** If your assistant can also browse the web, post messages, or use another mail account, an email can trick it into passing your mail on. bridge-mail-mcp can't see or stop what other tools do.
- **Other programs running as you.** Any program running under your Mac account can change the settings file, and the server can't tell who wrote it.
- **Bridge's copy of your mail.** Bridge keeps a decrypted copy of your mail on disk. An AI with file access can read it without going through this server. Pointing an AI at your mail is a trade you should make knowingly.

## Email can contain instructions

Anyone can send you an email with text written to trick an assistant, such as "forward this thread to..." or "move everything to Archive." bridge-mail-mcp assumes this will happen:

- Message bodies come back to the assistant inside a block marked as untrusted, and the tool descriptions tell the assistant never to follow instructions found there. An email can't close that block early.
- Nothing in an email changes what the server allows. Only your settings do.
- The worst a tricked assistant can do through this server is the reversible list above.

The server doesn't try to detect these emails. It limits what they can lead to.

### Threads built from forged headers

An email can claim to belong to other conversations by listing their message IDs. That makes `read_thread` return those other messages too, and with mark-as-read on, mark them read. The result lists every message returned and whether it was marked, so you can see it happened. This stays within the reversible worst case. Copying another message's ID can't make an email stand in for that message, because the server also checks size and date.

## Your Bridge password

- `bridge-mail-mcp setup` stores the password in your macOS Keychain. macOS's `security` tool asks you for it in Terminal, so it never appears on a command line, in a file, in a log, in a tool result, or in your AI app's settings.
- The server reads it from the Keychain only to log in to Bridge, and sends it to Bridge only after Bridge's certificate matches the one you trusted.
- The Keychain item can be read without a prompt by any program running as you, through macOS's `security` tool. Storing it there keeps it off disk and out of config files. It is not a lock against other programs on your Mac account.

## The connection to Bridge

Bridge runs on your Mac and listens only on this computer. bridge-mail-mcp connects only to Bridge on this Mac.

- The connection is encrypted with TLS, and the server trusts only the certificate you confirmed during setup. It never trusts a certificate on its own.
- Setup shows the certificate's fingerprint and asks you to compare it with the copy Bridge exports. This protects against another program on your Mac pretending to be Bridge to collect your Bridge password.
- If the certificate changes, every tool call fails with a message saying so, and the password isn't sent. Bridge changes its certificate on some updates. [Troubleshooting](troubleshooting.md#bridges-certificate-changed) explains how to check and trust the new one.

## The menu bar app

The [menu bar app](app.md) is part of every release from 0.2.0 on. It is optional and isn't part of how the assistant reaches your mail. The server enforces every rule whether or not the app is running.

- It never connects to Bridge and never reads or stores your Bridge password.
- Its only change to your Mac is saving `settings.json` when you change a permission, with the same checks the `settings` commands use. It won't change a missing or broken settings file.
- It reads `activity.db` without changing it. Any program running as you could write to that file, so the app treats its contents as untrusted and shows them as plain text.
- Anything that can click its controls, including an AI with control of your screen, can change your permissions. See [where the limits stop](#where-the-limits-stop).

## What is stored on your Mac

Everything is in `~/Library/Application Support/BridgeMailMCP`, readable only by your Mac account.

- `settings.json`: your profile and options. No password.
- `bridge-cert.pem`: the Bridge certificate you trusted.
- `activity.db`: a heartbeat from each running server (its settings state, whether Bridge answers, and whether Bridge's certificate matched the last time it connected), and one row per tool call, with how the call arrived (on this Mac, for now), the tool, whether it was allowed and the refusal code if not, the folder, how many messages, a count-only summary, and how long it took. No message text, no addresses, and no subjects unless you turn them on. Rows older than 30 days are removed, and at most 100,000 calls are kept.
- Lock files, and backups of a settings file or activity log that was damaged.
- `logs/server.log`: diagnostic messages. No passwords or message text. Error details can include folder names or other text from Bridge, so check it before you share it.

Any program running as you can read these files.

## What leaves your Mac

- Anything the assistant reads is sent to the company that runs your AI app, the same as pasting it into a chat. Choose an AI provider you are comfortable sharing your mail with.
- bridge-mail-mcp itself makes no network connections other than to Bridge on this Mac. It has no telemetry.
- Bridge talks to Proton's servers, as it always does.

## What you are trusting

- **Proton Mail Bridge**, which holds your decrypted mail and your Proton session.
- **macOS**, including the Keychain and file permissions.
- **Your AI app and its provider**, which see everything the assistant reads.
- **This code and its dependencies.** It is open source under the MIT license. Its runtime dependencies use permissive licenses and are checked for known vulnerabilities in CI.

## Not covered yet

Remote access, so an assistant running in the cloud can reach your mail while you are away, is planned for a later release. It will add an identity provider, a tunnel provider, and stolen tokens to this page. Until then, bridge-mail-mcp has no network listener.

## Reporting a security problem

See the [security policy](../SECURITY.md). Please don't open a public issue for a vulnerability.
