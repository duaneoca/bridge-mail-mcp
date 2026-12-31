# Threat model

This page explains what bridge-mail-mcp protects against, what it doesn't, and what you are trusting when you use it. Read it before you connect an assistant to your mail.

## What you are protecting

- Your mail, which Bridge keeps decrypted on your Mac.
- Your Bridge password, which lets any program that has it read, send, and delete your mail through Bridge.
- Your mailbox's state: which messages are where, read, or flagged.

## What the assistant can do

The assistant can only use the tools bridge-mail-mcp offers, and only the ones your profile allows. The server checks your settings every time a tool is called, so hiding a tool from the list is never the only protection.

At worst, under the `organize` profile, the assistant can:

- Read any message in any folder you haven't made private (see [`read`](configuration.md#read))
- Write drafts, including misleading ones, which sit in Drafts until you send or delete them
- Move messages to the wrong folder
- Mark messages read, unread, flagged, or unflagged

Every change is visible in Proton Mail and can be undone. Reading can't be undone: what the assistant reads goes to your AI provider, and reading without marking leaves no trace in Proton Mail. Under the default `read_only` profile, the assistant can only read.

## What the assistant can't do

- **Send mail.** There is no send tool.
- **Delete mail.** There is no delete tool. The server never marks a message deleted and never erases deleted messages.
- **Move mail to Trash or Spam.** The server refuses these moves. It recognizes those folders both by the role Bridge gives them and by name, and you can't unblock them.
- **Read private folders.** From 0.4.0 you can keep folders from the assistant. Every folder the server opens, counts, lists, or moves mail into or out of is checked against your choice first, and a private folder gets the same answer as one that doesn't exist. Folders that also show mail from elsewhere, such as All Mail, are hidden with them.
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
- The server also checks the certificate on its own when it starts, when Bridge opens, and when you resume it, so the menu bar app can show the result. That check stops after the secure connection is set up: it never logs in and never reads the password.
- If the certificate changes, every tool call fails with a message saying so, and the password isn't sent. Bridge changes its certificate on some updates. [Troubleshooting](troubleshooting.md#bridges-certificate-changed) explains how to check and trust the new one.

## The menu bar app

The [menu bar app](app.md) is part of every release from 0.2.0 on. It isn't part of how the assistant reaches your mail: the server enforces every rule. From 0.4.0, every tool refuses while the app is closed, so the envelope in the menu bar shows when the assistant has access. The server learns the app is open from a lock the app holds on `app.lock`. Any program running as you could hold that lock, as it could change your settings; the check is there to show you when access is on, not to stop such a program.

- It never connects to Bridge and never reads or stores your Bridge password.
- Its only changes to your Mac are saving `settings.json` when you change a setting, with the same checks the `settings` commands use, and, from 0.3.0, asking macOS to start or stop the remote server when you use the **Remote access** switch. It won't change a missing or broken settings file.
- It reads `activity.db` without changing it. Any program running as you could write to that file, so the app treats its contents as untrusted and shows them as plain text.
- Anything that can click its controls, including an AI with control of your screen, can change your permissions. See [where the limits stop](#where-the-limits-stop).

## What is stored on your Mac

Everything is in `~/Library/Application Support/BridgeMailMCP`, readable only by your Mac account.

- `settings.json`: your profile and options. No password.
- `bridge-cert.pem`: the Bridge certificate you trusted.
- `activity.db`: a heartbeat from each running server (its settings state, whether Bridge answers, whether Bridge's certificate matched the last time it connected, and for the remote server, how many requests it refused for authentication), and one row per tool call, with how the call arrived (on this Mac, or remote with the caller's subject from its token), the tool, whether it was allowed and the refusal code if not, the folder, how many messages, a count-only summary, and how long it took. No message text, no addresses, and no subjects unless you turn them on. Rows older than 30 days are removed, and at most 100,000 calls are kept, removing refused calls and calls that touch no mail before the ones that read or change mail, so a flood of cheap calls can't hide what was read.
- Lock files, and backups of a settings file or activity log that was damaged.
- `logs/server.log`: diagnostic messages. No passwords, tokens, or message text. Error details can include folder names or other text from Bridge, so check it before you share it. With remote access, refused requests are logged with a fixed reason only, never the token or the caller's address.
- `logs/remote-stderr.log`: anything the remote server writes to standard error, normally nothing.

With remote access registered, `~/Library/LaunchAgents/io.github.duaneoca.bridge-mail-mcp.remote.plist` tells macOS how to start the remote server. It holds the path of bridge-mail-mcp's Python and nothing secret.

Any program running as you can read these files.

## What leaves your Mac

- Anything the assistant reads is sent to the company that runs your AI app, the same as pasting it into a chat. Choose an AI provider you are comfortable sharing your mail with.
- bridge-mail-mcp itself makes no network connections other than to Bridge on this Mac, unless you set up remote access. It has no telemetry.
- From 0.4.0, the menu bar app asks GitHub once a day for the latest release's version, unless you turn that off. The request carries nothing about you or your mail. See [updates](app.md#updates).
- With remote access, the remote server also fetches your identity provider's public keys over HTTPS, from the issuer address in your settings, to check tokens. That's its only outgoing connection besides Bridge.
- Bridge talks to Proton's servers, as it always does.

## What you are trusting

- **Proton Mail Bridge**, which holds your decrypted mail and your Proton session.
- **macOS**, including the Keychain and file permissions.
- **Your AI app and its provider**, which see everything the assistant reads.
- **With remote access: your identity provider and your tunnel provider.** See [remote access](#remote-access).
- **This code and its dependencies.** It is open source under the MIT license. Its runtime dependencies use permissive licenses and are checked for known vulnerabilities in CI.

## Remote access

From 0.3.0, you can let an AI agent in the cloud reach your mail through a public address. It's off unless you set it up with the [remote access guide](remote.md). Without it, bridge-mail-mcp has no network listener.

### What changes

- **An internet address that can read your mail.** The remote server listens only on `127.0.0.1`, and a tunnel you set up carries requests to it. Anyone who knows the address can send requests. Every request needs a token your identity provider signed, for your public address, for a subject on your allowed list, and not expired. Anything else is refused before it reaches a tool, and nothing about the refused token is stored.
- **Remote callers have their own limit.** A remote call needs your settings, the remote limit (`remote.max_profile`, read-only unless you change it), and the token's permissions (`mail:read`, `mail:organize`) all to allow it. A remote caller can never do more than a local one. Every remote call is in the activity log with the caller's subject.
- **You can switch it off at once.** The **Remote access** switch, `remote stop`, `settings remote off`, and `pause` all make every remote call refuse on the next request. Removing a subject from the allowed list stops that caller on its next call, and also ends its requests that are still running.

### Your identity provider

The identity provider (Auth0 in the guide) decides who gets a token. Anyone who can sign in as your user there, or who controls the provider, can get a token that bridge-mail-mcp accepts, up to your remote limit.

- Turn on multi-factor authentication for your provider account and for the user you allow, if your plan includes it. Otherwise give both long, unique passwords.
- Keep the allowed list to your own user's subject.
- If you turn on dynamic client registration, anyone can register an application in your tenant. That doesn't get them a token for your user, but they could ask you to sign in to it and approve it, and bridge-mail-mcp would accept the resulting token: it doesn't check which application a token was issued to. The guide leaves registration off. Watch the provider's logs, and never approve a sign-in you didn't start.
- bridge-mail-mcp trusts the keys published at your issuer's address. Someone who controls that address, or your DNS for it, could sign tokens. Use your provider's own domain, not a custom one you don't fully control.

### Your tunnel provider

- **Cloudflare Tunnel** ends HTTPS at Cloudflare's edge. Cloudflare can read every request and response, including mail the agent reads and the tokens it sends. You're trusting Cloudflare with that.
- **Tailscale Funnel** relays the encrypted connection, and HTTPS ends on your Mac. Tailscale can see that a connection happened, not what's in it.
- Either provider can stop forwarding requests, or forward them somewhere else, which can deny you remote access. Neither can make a new token. But Cloudflare sees the tokens it relays, so it, or anyone who broke into its edge, could reuse one until it expires, within your remote limit. Funnel never sees them.

### Stolen tokens

A token is a password for its lifetime. Someone who copies one, from the agent's provider or a log, can use it until it expires, within your remote limit and the token's permissions.

- That's why the remote limit starts at read-only. With `organize`, a stolen token can also draft, move, and flag mail, all of which can be undone. No token can send or delete mail.
- Keep token lifetimes short at your provider. The guide sets one hour, and bridge-mail-mcp refuses any token issued for more than 24 hours.
- bridge-mail-mcp can't tell a stolen token from the agent's own: both carry your user ID. Switching off **Remote access** stops both at once. Removing the subject does too, but adding it back lets the stolen token in again until it expires. The agent's refresh token, if it was taken too, can get new tokens until you remove the agent's application at your provider. [If a token leaks](remote.md#if-a-token-leaks) gives the steps.
- If your provider stops publishing a signing key, bridge-mail-mcp keeps trusting it for up to an hour, or up to 4 hours while it can't reach the provider. Switch off **Remote access** if you need it to stop sooner.
- Tokens are never written to `activity.db` or the logs.
- Each remote caller can make at most 60 calls a minute after a first burst of 60, which slows down a stolen token and keeps a flood of calls from filling the activity log. The limit counts calls, not messages: one search can still return many.

### Your AI agent's provider

The company running the cloud agent receives what the agent reads, as with a local AI app. It also holds the agent's tokens, and usually a refresh token that lets it get new ones while you're away. Revoke the agent's access at your identity provider when you stop using it.

## Reporting a security problem

See the [security policy](../SECURITY.md). Please don't open a public issue for a vulnerability.
