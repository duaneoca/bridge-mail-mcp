# 0030: The app adds the server to Claude Desktop as an extension

Status: accepted, 2026-12-22. Built in M4 step 6. Replaces 0026.

## Decision

**Add to Claude Desktop** makes a Claude Desktop extension (an MCP Bundle, `bridge-mail-mcp.mcpb`) and opens it with Claude Desktop, which asks the user to confirm. The app never reads or writes `claude_desktop_config.json`, and never quits or restarts Claude Desktop.

The extension holds only a manifest and a short README. Its server starts `runtime/current/bin/python3 -I -B -m bridge_mail_mcp serve`, an absolute path outside the extension that doesn't change between releases, so an update needs no new extension. It names a data folder only in builds that use another one than the default, which release builds never do. It holds no password (hard rule 7).

Other AI apps get the same command and arguments as settings to copy.

## Why

Decision 0026 said to try an extension first, and to use it if it was simpler and as reliable. It is both.

- **Tested on the owner's Mac on 2026-12-22, with Claude Desktop 19.39161.7:** a test extension that started the server from a runtime outside the extension, with an empty data folder, so every tool refused.
  - It installed from the confirmation dialog, and Claude Desktop started the server and listed its tools without a restart.
  - Claude Desktop copied the extension to `Claude Extensions/local.mcpb.bridge-mail-mcp.<name>` and kept its state in `Claude Extensions Settings`. It didn't change `claude_desktop_config.json`.
  - The environment variable from the manifest reached the server.
  - Claude Desktop recorded the extension as unsigned, and checked whether it could be installed, which is how an organization's policy can block extensions.
  - The manifest the app writes passes `mcpb validate`.
- Nothing has to be merged into a file that holds the user's other servers and their secrets, so there is no backup, no damaged-file case, and no lost change while Claude Desktop rewrites its file.
- Claude Desktop doesn't have to quit, so nothing the user is doing in it stops.

## Consequences

- If an organization blocks extensions, or the extension can't be made, the user pastes the copied settings into Claude Desktop's config by hand, as before.
- A `bridge-mail-mcp` entry left in `claude_desktop_config.json` by 0.1 to 0.3 runs a second server beside the extension. The Setup tab and the guide say to remove it. The app doesn't, since it doesn't touch that file.
- The extension is unsigned. Signing it is left for later.
- Opening the extension again, for example after the server moved, replaces it through the same dialog. This wasn't part of the test.
