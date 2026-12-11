# bridge-mail-mcp

Let an AI assistant read, search, and organize your Proton Mail, and write drafts for you to send. It can't send mail or delete anything.

> **Status: in development.** Release 0.3.0 has the server, a manual install, the optional menu bar app for macOS 15 or later, and [remote access](docs/remote.md) for cloud agents.

## What it does

bridge-mail-mcp is an [MCP](https://modelcontextprotocol.io) server. MCP is an open standard that lets AI assistants use tools. This server connects to [Proton Mail Bridge](https://proton.me/mail/bridge) on your Mac and gives your assistant mail tools:

- List folders, list recent mail, search, read messages and whole threads
- Write drafts, including replies and forwards, which you review and send yourself in Proton Mail
- Move messages between folders and mark them read or flagged

It works with any AI client that supports MCP. Claude Desktop is the example used in the guides.

An optional macOS [menu bar app](docs/app.md) shows status and a live activity feed, and changes permissions without Terminal. You can also change settings with a short command.

## What it can't do

- **Send mail.** There is no send tool. The assistant writes drafts; you send them.
- **Delete mail.** There is no delete tool, and the server never marks messages deleted or erases them.
- **Move mail to Trash or Spam.** Those moves are refused.
- **Change its own permissions.** Permissions live in a settings file the assistant has no tool to edit.

New installs start **read-only**. You choose when to allow drafts and organizing.

## What you should know before using it

The [threat model](docs/threat-model.md) covers these in more detail.

- **These limits apply to this server only.** If you also give an AI a terminal, file access to your home folder, or control of your screen on the same Mac account, that AI could change these settings or reach your mail through Bridge directly. Don't combine them unless you accept that risk.
- **Email can contain instructions aimed at your assistant.** The server marks every message body as untrusted, and the limits above cap what a tricked assistant can do. They can't stop it from reading mail or writing a misleading draft.
- **Your assistant's other tools are outside these limits.** If your assistant can also browse the web, post messages, or use other mail accounts, an email could trick it into passing your mail to someone else. This server can't prevent that. Be careful which tools you enable alongside it.
- **Your mail goes to your AI provider.** Anything the assistant reads is sent to the company that runs your AI, the same as pasting it into a chat.
- **Bridge keeps a decrypted copy of your mail on your Mac.** That is how Bridge works. Pointing an AI at it is a trade you should make knowingly.

## Requirements

- A Mac
- A paid Proton Mail plan (Bridge requires one) with Proton Mail Bridge installed and signed in
- An AI app that supports MCP servers, such as Claude Desktop

## Get started

Follow the [install guide](docs/install.md).

## Documentation

- [Install](docs/install.md)
- [Configuration](docs/configuration.md)
- [Menu bar app](docs/app.md)
- [Tools](docs/tools.md)
- [Troubleshooting](docs/troubleshooting.md)
- [Threat model](docs/threat-model.md)
- [Changelog](CHANGELOG.md)
- [Security policy](SECURITY.md)

Contributors: start with [CLAUDE.md](CLAUDE.md) and the [internal docs](docs/internal/SPEC.md).

## Credit

The certificate pinning, Keychain handling, and several IMAP fixes are informed by [miketigerblue/proton-bridge-mcp](https://github.com/miketigerblue/proton-bridge-mcp) (MIT).

This project is not affiliated with or endorsed by Proton AG.

## License

[MIT](LICENSE)
