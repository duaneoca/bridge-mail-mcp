# 0032: Every tool refuses while the menu bar app isn't running

Status: accepted, 2026-12-29. Built in M4.

## Context

An AI app starts bridge-mail-mcp itself, as a stdio child process, and keeps it running until the AI app quits. That is how local MCP servers work in Claude Desktop, Codex, and most other clients, and stdio is the safer transport: only the AI app that started the server can talk to it. Until now the menu bar app was only a window onto the server. Quitting it changed nothing, so the assistant could read mail with no sign of it on screen, and each AI app ran its own copy.

The owner wants the app to be the visible switch: when the envelope is in the menu bar, the assistant has access; when it isn't, the assistant has none, whichever AI app asks.

## Decision

Every tool refuses, on every transport, while the menu bar app isn't running.

- **How the server knows.** While it runs, the app holds an exclusive lock (`flock`) on `app.lock` in the data folder. Before every call, and again before any change a tool makes, the server tries a shared lock on that file without waiting. If it gets one, or the file is missing or can't be opened, no app holds it, and the call refuses with code `app_not_running`. macOS releases the lock the moment the app quits or crashes, so there is no timeout to wait out and no clock to trust.
- **Where.** In the guard, as part of the settings each call sees, so the policy refuses it next to the pause switch, after the checks for a missing or bad settings file. Settings files don't change; nothing is written to them.
- **Remote calls too.** The remote server refuses as well while the app is closed. Turning **Open at Login** on keeps both working after a restart.
- **What it doesn't do.** The server still starts, answers the tool list, and checks Bridge without logging in, so the app can show its status as soon as it opens. The commands in Terminal (`setup`, `check`, `settings`, `pause`, `remote`) don't need the app.

## Consequences

- The menu bar envelope now means what it looks like: no envelope, no mail access. The message tells the assistant to ask the user to open the app.
- The lock proves only that some program running as the user holds the file, the same trust the settings file already relies on. Any such program could already change the settings.
- An app that hangs still holds the lock. The kill switch (**Pause**) remains the way to stop access without quitting.
- Running the server from source needs the app too, or a test that holds the lock. The integration tests hold it.
- Supersedes the rule in the brief and the architecture that "if the Swift app crashes or is closed, the server keeps running under the last saved settings." The server process keeps running; its tools refuse.
- A single server run by the app, reached over a Unix socket through a small connector, would also end the per-AI-app copies. That is left for M5.
