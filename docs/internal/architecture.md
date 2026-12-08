# Architecture

Status: milestone 1 sections are current. The menu bar app (M2) and remote access (M3) sections describe the plan and are completed in those milestones.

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

The menu bar app is never in the request path. It writes settings, reads the activity log, and checks health. If it is closed or crashes, the server keeps running under the last saved settings.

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
| `cli.py` | The commands in SPEC section 3: `serve`, `setup`, `check`, `client-config`, `settings` subcommands, `pause`, `resume` |
| `paths.py` | Data folder location and file paths |
| `context.py` | `CallContext` |
| `settings.py` | Schema validation, fail-closed loading, reload when the file's bytes change, atomic writes, the writers' lock |
| `policy.py` | Profiles, `required_permissions(tool, args)`, move blocking, flag filtering. Pure functions, no I/O |
| `keychain.py` | Store and read the Bridge password through `/usr/bin/security`. Writes let `security` prompt on the terminal, so the password never appears in argv |
| `tls.py` | Reading Bridge's certificate (STARTTLS or SSL, no login), fingerprints, the pin file, and `open_verified`, the only way to get a connection to Bridge: it checks the pin before returning the socket |
| `setup_flow.py` | `setup`, `setup --repin`, `check`, and `client-config`, with terminal input and output passed in so tests can drive them |
| `imap.py` | The only code that talks IMAP. Has no delete or expunge capability. Hands imapclient a socket from `tls.open_verified`, so LOGIN only ever goes to the pinned Bridge. Opens folders with EXAMINE and fetches with BODY.PEEK |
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

The `mcp` package brings HTTP libraries (starlette, uvicorn, httpx) with it. In M1 the server must never import or start the HTTP transport; only stdio exists until M3.

## Remote access (M3)

Planned. A launchd agent runs the server with the Streamable HTTP transport on `127.0.0.1`. A tunnel (Cloudflare Tunnel or Tailscale Funnel) gives it a public URL. Requests are checked as OAuth bearer tokens before any MCP handling. See SPEC section 2 and `decisions/0006-remote-access.md`.
