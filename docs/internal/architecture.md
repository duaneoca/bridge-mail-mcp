# Architecture

Status: milestone 1, 2, and 3 sections are current.

## Processes

```text
  AI client (any MCP client)
        |
        | stdio (M1)            Streamable HTTP on 127.0.0.1 (M3, via tunnel + OAuth)
        v
  +------------------------------+
  | bridge-mail-mcp server       |   reads   settings.json  <-- written by CLI / menu bar app
  |  transport layer             |   writes  activity.db    --> read by menu bar app
  |  guard (every call)          |   reads   bridge-cert.pem
  |  tools (transport-agnostic)  |   reads   Keychain (via /usr/bin/security)
  |  imap.py (only IMAP code)    |
  +------------------------------+
        |
        | IMAP over TLS (STARTTLS or implicit), pinned cert, 127.0.0.1 only
        v
  Proton Mail Bridge  ---->  Proton servers
```

The menu bar app is never in the request path. It writes settings, reads the activity log, and checks health. While it runs it holds an exclusive lock on `app.lock` in the data folder. If it is closed or crashes, the lock goes, and every tool refuses until the app opens again (decision 0032). The server process keeps running, so the app shows its status as soon as it opens.

## Request flow

1. The transport receives a tool call and builds a `CallContext` (transport, caller).
2. The guard reads `settings.json` and re-parses it if its bytes changed. Invalid or missing settings lock the server: every tool refuses.
3. The guard asks `policy.required_permissions(tool, args)`, because some arguments need extra permission (`mark_as_read` needs `set_flags`). Before the handler runs, it refuses the call if the settings are locked (checked first), the kill switch is on, or any required permission is missing.
4. The tool runs. Any rule specific to the tool (blocked folders, allowed flags, stale references) is checked inside the tool, through `policy.py`.
5. The guard completes the call's row in `calls` with the outcome and duration, and turns any exception into a plain-language error. The row itself was written before the handler ran; if that write failed, the call was refused (decision 0009).

Every registered tool is wrapped by the guard. A test enforces this.

## Modules

| Module | Responsibility |
|---|---|
| `cli.py` | The commands in SPEC section 3: `serve`, `setup`, `check`, `client-config`, `settings` subcommands, `pause`, `resume`, `remote`, and `app` |
| `paths.py` | Data folder location and file paths |
| `context.py` | `CallContext` |
| `settings.py` | Schema validation, fail-closed loading, reload when the file's bytes change, atomic writes, the writers' lock |
| `policy.py` | Profiles, `required_permissions(tool, args)`, move blocking, flag filtering, and `can_read`, the private folder rule. Pure functions, no I/O |
| `keychain.py` | Store and read the Bridge password through `/usr/bin/security`. `setup` lets `security` prompt on the terminal; the app's password goes to `security -i` on standard input as hex. Either way the password never appears in argv |
| `tls.py` | Reading Bridge's certificate (STARTTLS or SSL, no login), fingerprints, the pin file, and `open_verified`, the only way to get a connection to Bridge: it checks the pin before returning the socket. `check_pin` opens and closes one, for the heartbeat's own check (decision 0021) |
| `setup_flow.py` | `setup`, `setup --repin`, `check`, and `client-config`, with terminal input and output passed in so tests can drive them. `save_trusted_pin` is the one place a pin is saved |
| `app_commands.py` | `app check`, `app certificate`, `app trust`, `app store-password`, `app folders`, and `app repair`: the JSON commands the menu bar app runs (decision 0024) |
| `fixes.py` | Where the user fixes a problem: the app's tab first, then the command. Shared by every message that ends with what to do |
| `repair.py` | `pause`, shared by `bridge-mail-mcp pause` and `app repair`: backs up an invalid settings file and replaces it with a paused one |
| `imap.py` | The only code that talks IMAP. Has no delete or expunge capability. Hands imapclient a socket from `tls.open_verified`, so LOGIN only ever goes to the pinned Bridge. Opens folders with EXAMINE and fetches with BODY.PEEK. `Mailbox` gets the settings' `read` section when it connects and checks `policy.can_read` against Bridge's LIST before every open, count, folder list, and write, so private folders are never opened |
| `mime.py` | Header decoding, body extraction, HTML to text |
| `threads.py` | Thread reconstruction |
| `drafts.py` | Building draft, reply, and forward messages |
| `activity.py` | Call log (written before each tool runs), per-process heartbeat thread (also re-reads settings, triggers `tools/list_changed`, and logs settings changes), Bridge reachability probe, pruning |
| `logs.py` | `server.log` setup: private, rotating, never stdout |
| `tools.py` | Tool implementations |
| `server.py` | MCP registration, guard, filtered tool list, transports |

## Why the Swift app stays out of the data path

- One enforcement point. Every rule lives in Python and runs on every call, whichever client or transport made it.
- The app can crash, be quit, or be absent (M1 has no app) without changing what the assistant can do.
- Hard rule 10: the app never talks to IMAP or SMTP, so it never needs the password at run time beyond writing it to the Keychain.

## Shared state

See SPEC section 3. The schemas in `shared/` are the contract between the Python and Swift sides. The Python package carries a copy of `settings.schema.json`, and a unit test fails if the copy and `shared/` differ.

## Dependencies

The `mcp` package brings HTTP libraries (starlette, uvicorn, httpx2) with it. From M3, starlette and uvicorn are direct dependencies, used only by the `http` package, which `serve` imports only with `--http`; the stdio server never starts a listener.

## Menu bar app (M2)

See SPEC section 8 and decisions 0011 to 0014, and 0019 for the M3 Remote tab.

```text
  BridgeMailMCP.app (SwiftUI, macOS 15+, not sandboxed)
  +-------------------------------------------+
  | UI: MenuBarExtra, two windows, login item |
  +-------------------------------------------+
  | BridgeMailCore (static framework, no UI)  |
  |  AppModel (read loop, saves)              |
  |  StrictJSON, SettingsRules,               |---- read, lock, atomic write ---> settings.json
  |  SettingsFile, SettingsStore,             |
  |  BlockedFolders, PrivateFolders           |
  |  ActivityReader (SQLite, read-only),      |<--- read every 1 s ------------- activity.db
  |  ActivityFeed, StatusModel (pure)         |
  |  RemoteService, RemoteStatus (M3)         |---- /bin/launchctl print, bootstrap, bootout
  +-------------------------------------------+
```

| Part | Responsibility |
|---|---|
| `StrictJSON` | Parses JSON the way the server's Python parser does, with errors at the same line and column, on code points rather than Swift strings, so a lone `\ud800` survives to be refused and duplicate names compare as Python compares them. Integers keep their digits, so `1143.0` and numbers past 64 bits are caught. It never recurses; it stops at 1,000 levels, where Python stops near 10,000, and either way the file is invalid |
| `SettingsRules` | The checks in `shared/settings.schema.json`, by hand, following the server's JSON Schema library for this schema: which rule applies to which kind of value, `1` equal to `1.0` but not to `true`, `$` matching before a final line break, and the order of problems |
| `SettingsFile` | Bytes to settings in the server's order (size, UTF-8, parser, depth, lone surrogates, schema), with the server's messages word for word, and settings to the exact bytes the server's `json.dumps(indent=2)` writes. Kept in step by `shared/settings-vectors/` and the cross-check in CI |
| `SettingsStore` | Loads (fail closed: missing or invalid), and saves under `.settings.lock` with a temp file, fsync, mode 0600, and rename, after checking the exact bytes with the reading rules. Refuses to edit a missing or invalid file, and creates one only for Setup's Save (read-only defaults), refuses a data folder that is a link or belongs to someone else, and makes one others can change private (0700) as the server does, so Pause still works. Refuses a lock file that is a link or has another name. Release builds ignore `BRIDGE_MAIL_MCP_HOME`. Waits at most 5 seconds for another writer |
| `ActivityReader` | Opens `activity.db` read-only and afresh for each read, in one short transaction, so it never holds up the server's checkpoints and always reads the current file. First checks with `lstat` that the data folder isn't a link and that the file, `-wal`, and `-shm` aren't links, second names, or another user's files. Resolves links above the data folder, because SQLite's no-follow option refuses a link anywhere in the path. With no `-shm` (no server running) or files a read-only connection can't use (a crashed server), reads the main file as unchanging, and throws the result away if the file or `-wal` changed meanwhile. Reads formats 1 to 3, and only when the file has the server's two tables and no views or triggers. Schema code isn't trusted, values over 64 KB fail the read, and a read is cut off after 2 seconds, so a hostile file can't hang or flood the app. Checks every value's stored type, ignores call ids no server reaches, drops rows it can't read, keeps refusal codes only in the server's shape, and escapes and caps all text again |
| `ActivityFeed` | Builds up the newest 500 calls from successive reads: new calls by id, calls that were running read again, and a fresh start when the server replaced the log. A passing problem (the file was busy) keeps the last picture; any other clears it |
| `BlockedFolders` | Adds and removes blocked folders with the server's own comparison (`policy.normalize_folder_name`): NFKC, Python's full case folding, and the same trimming, so the app and server agree on duplicates and on Trash and Spam. The case folding is a table generated from Python's `str.casefold` (`PythonUnicode.swift`), and names with a character the server's Unicode doesn't assign are refused, because Unicode never changes how an assigned character normalizes; a Python test fails if the tables drift. Names with an empty part, which no folder has, are refused too, and `shared/folder-names.json` holds cases both sides check |
| `AppModel` | The one object the UI watches. Started once when the app launches, it reads `settings.json` and `activity.db` off the main thread once a second, drops a read that finishes after a newer one, works out the status, and saves each change through `SettingsStore.update`, which applies just that change to the file as it is on disk under the lock. With a settings file that has a problem, it runs Repair (`app repair`) from the runtime; a build from source gives the `bridge-mail-mcp pause` command instead. It also runs the runtime's `remote register` for the Remote tab |
| `RemoteService` (M3) | The Remote access switch's launchd steps, the same as `service.py`'s: `print` to read the agent's state, `bootstrap` to load it, `bootout` and a wait until launchd lets it go to unload it, never `kickstart`. Runs only `/bin/launchctl`, without a shell, with an empty environment, a 15-second limit (then SIGTERM, then SIGKILL), and arguments built from the fixed label, the user's ID, and the fixed plist path, with the home folder from `getpwuid`. Counts the plist as registered only if it's a regular file the user owns, and never reads it. It's the only code in the app that starts a program; a test checks that |
| `RuntimeInstaller` (M4) | Copies the runtime the app carries into `runtime/versions/`, checks it against `runtime.json`, and switches `runtime/current`; registers the remote server again after an update (decision 0023). Starts programs only through `RemoteService.capture` |
| `PrivateFolders` (M4) | The folder picker's rules (decision 0029): names compared by code point as Python compares them, which folders a hidden one covers (by `normalize_folder_name` parts, as `policy.can_read`), chosen folders Bridge no longer lists, and which changes let the assistant read more. What each mode does with a folder comes from the server's `app folders`, not from a copy of the rule. Saving changes only the chosen list, as it is on disk |
| `ServerCommands` (M4) | Runs the server's `app` commands for Setup and the folder picker with fixed arguments, a small fixed environment, a time limit, and standard input for the password or the exported certificate, and reads one JSON answer (decision 0024). Starts programs only through `RemoteService.capture` |
| `UpdateCheck`, `UpdateModel` (M4) | Ask GitHub's API once a day for the latest release, with no cookies, cache, or identifier, and read only `tag_name`, refused unless it is three plain numbers; the release page link is built from those numbers. `StatusModel` compares running servers' versions with the one `RuntimeInstaller` put in place (decision 0027) |
| `ClientConfig` (M4) | The command and arguments an AI app needs, as settings to copy and as a Claude Desktop extension (a zipped manifest, made with `/usr/bin/ditto` through `RemoteService.capture`) that the window opens with Claude Desktop (decision 0030) |
| `SetupModel` (M4) | The Setup tab: saves the account through `AppModel.change(creating:)`, stores the password, compares and trusts the certificate (only on the user's click, with the fingerprint shown), and runs the check |
| `RemoteStatus` (M3) | The Remote line (off, running, starting, not running, still running while off, can't tell) and the rejected-request count, summed without overflow and capped, from fresh `http` heartbeats |
| `CallerAccess` | Plain words for what local and remote callers can do: the Status window's Permissions line and the text of the Remote limit. It only describes what `policy.allowed_tools` decides, from the settings alone, so it can't see a token's scopes. No I/O |
| `StatusModel` | Turns the feed, the app's own read of `settings.json`, and the time into green, yellow, or red lines with reasons, worded as the troubleshooting headings. A heartbeat counts when its `last_seen` is within 10 seconds either way. Any running server's failure counts (Bridge unreachable, certificate mismatch, or settings it can't use), whatever times the rows claim, so one server's good result can't hide another's bad one. A certificate match isn't shown as current while Bridge is unreachable. Bridge and certificate lines carry the time the server found the result, never a time in the future. A line can carry a shorter text for the menu and icon, and an explanation shown under it. No I/O, so every case is a unit test |

`BridgeMailCore` is a static framework linked into the app binary. A dynamic one would be refused at launch: the hardened runtime loads only libraries signed by the app's own team, and the default ad-hoc signature has no team. The UI target stays thin; anything worth testing goes in the core, which `BridgeMailCoreTests` tests without starting the app.

The UI target holds the menu (status line, Status and Activity, Pause or Resume, Settings, Quit), the icon (an envelope colored by the status, plain until the first read, with a spoken label), the Status and Activity window (`StatusWindow`: the status lines above the live feed), and the Settings window (`SettingsWindow`: Setup, Permissions, and Remote tabs, opened on Setup at launch while there's no account, with the last tab used kept in the app's own preferences). Open at Login, through `SMAppService`, is on the Permissions tab in every state, and is read from macOS again whenever the app becomes active. Every control writes through `AppModel`; a failed save shows its message. Text from either file is shown with `Text(verbatim:)`, after `DisplayText` escaping, so nothing in it is read as Markdown, and rows clip their contents.

The app's only writes are to `settings.json`. In M2 it has no Keychain, IMAP, SMTP, or MCP client config code (decision 0014); those arrive, for Keychain and client config only, in M4. From M3 it also runs `/bin/launchctl` for the Remote access switch (decision 0019). `AppModel.setRemote` does what `remote start` and `remote stop` do, in the same order: on, it checks the registration and the setup, saves `remote.enabled`, then loads the agent, and puts the switch back (and unloads) if loading fails; off, it saves `remote.enabled = false` first, then unloads, trying both. launchctl runs on a dispatch thread, since unloading can wait 10 seconds.

## Remote access (M3)

A launchd agent runs `bridge-mail-mcp serve --http --service`, the Streamable HTTP transport on `127.0.0.1`. `bridge-mail-mcp remote register` writes the agent's plist, and `remote start` and `remote stop`, or the app's switch, load and unload it. A tunnel (Cloudflare Tunnel or Tailscale Funnel) gives it a public URL. See SPEC section 6, "HTTP server", and `decisions/0006-remote-access.md`.

```text
uvicorn (socket bound by http/serve.py on 127.0.0.1)
  -> HostCheck        Host and Origin, exact            421 / 403
  -> Routes           two exact paths                   404
       metadata       from the current settings         404 while off
       MCP endpoint
         -> bearer auth (auth/verify.py)                401, rejection counted
         -> BodyDeadline  1 MB, 10 s                    413 / 408
         -> SDK session manager (sessions bound to the token)
              -> McpApp -> Guard.run(tool, args, caller from the token)
```

| Module | Role |
|---|---|
| `http/app.py` | The ASGI layers above, the fixed `Address`, and the lifespan that runs the session manager and the heartbeat |
| `http/serve.py` | `serve --http`: start checks, binding, uvicorn settings, library log levels, clean shutdown |
| `service.py` | The launchd agent: writes its plist, and loads, unloads, and reads it with `/bin/launchctl` |
| `auth/` | The token checks (step 4 of M3); the HTTP server passes each rejection to the heartbeat's count |

The guard, tools, policy, and activity log are the ones stdio uses. `McpApp` takes the caller from the stdio guard's fixed context, or for HTTP from the verified token on the request that carried each message.
