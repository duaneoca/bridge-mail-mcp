# 0026: How the app adds the server to Claude Desktop

Status: replaced by 0030 on 2026-12-22, before it was built. The extension it said to try first worked.

## Decision

The app adds or replaces only the `bridge-mail-mcp` entry in `claude_desktop_config.json`. Every other byte of the file stays the same. The steps are: ask the user, quit Claude Desktop, back the file up, make the change, check the result, replace the file in one step, and open Claude Desktop again.

If the file is missing or empty, as on a new Claude Desktop, the app creates it with only our entry. If Claude Desktop itself isn't installed, the app offers only the settings to copy.

The app leaves the file alone, and shows settings to copy instead, if the file isn't valid JSON, has duplicate names, is a link, or changed while the app was working.

Other AI apps get settings to copy. Support for more of them can be added one at a time.

Before this is built, a Claude Desktop extension (a file the user opens to add the server) is tried. If it is simpler and as reliable, it replaces this, with a new record.

## Why

- The file holds the user's other servers, and often their secrets.
- Claude Desktop appears to write this file while it runs, so a change made then could be lost. This is to be confirmed when it is built.
- Claude Desktop reads its list of servers when it starts, so it has to restart anyway.

## Consequences

- Quitting Claude Desktop stops whatever it is doing. The app always asks first and never forces it to quit.
- Backups have the same permissions as the original, because they hold the same secrets.
- The entry holds a path and arguments, never a password (hard rule 7).
