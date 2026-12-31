# bridge-mail-mcp specification

Status: milestones 1 to 3 built and released as 0.1.0, 0.2.0, and 0.3.0, followed by the 0.3.1 patch release. Lives at `docs/internal/SPEC.md` in the repo.

## 1. Purpose

Give an AI assistant useful access to a Proton Mail account without giving it the ability to send mail on the user's behalf or destroy anything.

The intended use: the assistant reads, searches, and summarizes mail, files messages into folders, and writes drafts. The user reviews drafts in Proton and sends them personally. This works from anywhere the user can reach their assistant, because nothing requires the user to be at the Mac.

### LLM-agnostic

The server is a standards-compliant MCP server. Nothing in it depends on a specific AI vendor or client.

- Any MCP client that supports the stdio transport can use it locally. From milestone 3, any client that supports Streamable HTTP and the MCP authorization spec can use it remotely.
- Tool names, descriptions, and results refer to "the assistant," never to a product.
- Claude Desktop and Claude connectors are documented as worked examples, not as the target. Client-specific steps live in clearly labeled sections of the docs.

### Who it's for

A Mac user with a paid Proton plan (Bridge requires one) who runs an MCP-capable AI client. They should not need Python, Homebrew, Xcode, or a terminal beyond what the install guide spells out. Until milestone 4 the install is manual and needs a few terminal commands. From milestone 4 the app needs a Mac with Apple silicon (`decisions/0028-disk-image-apple-silicon.md`).

### Out of scope for v1

- Deleting mail by any route
- Sending mail to arbitrary recipients
- An approval queue for actions (considered and dropped: the user is often away from the Mac, and draft-only removes the need)
- Proton Calendar, Drive, Pass
- Running Bridge headless or on Linux
- Any network listener before milestone 3. From milestone 3, one listener on `127.0.0.1` only, reached through a tunnel the user sets up and protected by OAuth (section 2).

## 2. Components

| Component | Language | Runs as | Owned by |
|---|---|---|---|
| MCP server | Python 3.13 | stdio child process of the MCP client; from M3 also a background service for remote access | The MCP client (stdio) or launchd (remote) |
| Menu bar app | Swift / SwiftUI | macOS app, login item | The user |
| Proton Mail Bridge | (Proton) | macOS app | The user |

The server talks to Bridge over TLS on `127.0.0.1` (IMAP 1143 by default), using STARTTLS or implicit TLS to match Bridge's setting. It does not use SMTP in v1 unless the send-to-self decision (section 11) is accepted.

### Code structure

Tool implementations and enforcement do not know which transport called them. Every call carries a call context (transport and caller identity). The stdio transport sets `transport = "stdio"` and `caller = "local"`. The remote transport in M3 sets `transport = "http"` and the caller to the OAuth token's subject. Adding a transport never changes a tool or a rule.

### Remote access

Remote use is a core use case. The owner uses cloud agents (for example Claude Duet) that run while the Mac is unattended, as well as desktop clients.

Today's option, client relay: some desktop clients relay local MCP servers to their own cloud sessions. Claude Desktop does this for linked cloud sessions. The server stays a plain stdio server and needs no listener. This requires the desktop client to be running and signed in on the Mac.

Milestone 3, direct remote access, for cloud agents that call remote MCP servers by URL:

- The server listens with Streamable HTTP on `127.0.0.1` only. It never binds to another interface.
- The user exposes it through a tunnel. The docs cover Cloudflare Tunnel (with an edge rule that admits only the client's published egress addresses where the client publishes them) and Tailscale Funnel (TLS ends on the Mac). Tailscale without Funnel does not work, because cloud clients are not on the user's tailnet.
- The server is an OAuth resource server under the MCP authorization spec. It does not issue tokens. Any standards-compliant OpenID Connect provider issues them, configured by issuer URL. The docs include one worked example.
- Every request without a valid token gets `401` with a `WWW-Authenticate` header pointing at the protected resource metadata, before any MCP processing.
- Token checks: signature against the provider's JWKS, issuer, audience equal to the server's public URL, expiry, and subject in an allowlist in settings. Details below.
- Remote callers have their own ceiling, `remote.max_profile`, default `read_only`, separate from the local profile. A stolen token can at most do what that ceiling allows. Token scopes can narrow it, never widen it (`decisions/0018-remote-ceiling-and-scopes.md`).
- The activity log records the transport and the caller for every call. Requests refused for authentication are counted in the HTTP server's heartbeat (section 7).
- The server never registers clients. Registration is between the client and the identity provider (`decisions/0016-oauth-client-registration.md`). The docs walk through Auth0 (`decisions/0017-auth0-worked-example.md`).

#### Token checks

Code: `server/src/bridge_mail_mcp/auth/` (`fetch.py`, `keys.py`, `verify.py`). `RemoteTokenVerifier` implements the SDK's `TokenVerifier` and reads the remote settings for every token, so a changed issuer, address, or subject list applies to the next request.

- The server fetches `<issuer without trailing slash>/.well-known/openid-configuration` over verified HTTPS. Its `issuer` must equal `remote.issuer` exactly, and its `jwks_uri` must pass the same address rule as `remote.issuer`. Every fetch: no redirects at all (any status but 200 fails), no proxy or netrc from the environment, a 5 second limit on each step and 10 seconds for the whole request, compressed answers refused, and a size cap on the bytes as they arrive (64 KB for discovery, 256 KB for keys). A refetch in progress never holds up a token whose key is already cached and fresh. This and the key fetch are the only connections the server makes off the Mac.
- The key set: at most 50 keys. A set containing any private or symmetric key member (`d`, `p`, `q`, `dp`, `dq`, `qi`, `oth`, `k`) is refused whole. Keys without a `kid`, with `use` other than `sig`, of a type other than RSA, EC, or OKP, or that don't parse are skipped. Two keys with the same `kid` are both dropped. `jwks_uri` may be on another host than the issuer (Google publishes keys on `www.googleapis.com`), so it is held only to the address rule: the fetch sends no credentials, follows no redirect, and its answer never reaches the caller.
- Keys are cached for an hour. A token naming an unknown key ID causes a refetch at most once a minute, and refetches never run in parallel. Ages are measured on `CLOCK_MONOTONIC`, which keeps counting while the Mac sleeps. A fetched set with no usable key, or any fetch failure, keeps the keys already fetched; they stay usable for up to 4 hours from their fetch; after that, or if no fetch has worked yet, every token is refused (`provider_unreachable`).
- Before any parsing: tokens over 8 KB are refused, and anything but three base64url parts joined by dots is refused.
- Header: `alg` must be RS256, PS256, ES256, or EdDSA. Never `none`, any HS algorithm, or any other. A `kid` is required. Headers `jku`, `jwk`, `x5u`, and `x5c` are refused (`header`), and `crit` and `b64` too (PyJWT refuses them first, as `malformed`); keys only ever come from the provider's key set.
- Key fit: RS256 and PS256 need an RSA key of at least 2048 bits, ES256 a P-256 key, EdDSA an Ed25519 key. If the key set gives the key an `alg`, the token's must equal it.
- `verify_token` never raises: the SDK would turn an exception into a 500, so an unexpected failure is a refusal like any other.
- Claims, checked by PyJWT with 60 seconds of leeway: `iss`, `aud`, `exp`, `iat`, and `sub` are required. `iss` must equal `remote.issuer` exactly. `aud` (a string, or a list) must contain `remote.public_url` exactly. `exp`, `iat`, and `nbf` when present, are honored. `sub` must be a non-empty string in `remote.allowed_subjects`, compared exactly.
- Lifetime: a token issued for more than 24 hours (`exp` minus `iat`), or with more than 24 hours left, is refused (`too_long_lived`), both with the 60 seconds of leeway. A stolen token can't be withdrawn on the Mac without also locking out the real agent, which has the same subject, so it must run out soon. Auth0's default is 24 hours; the guide sets one hour. `client_id`, from `client_id` or `azp`, must be printable and at most 255 characters, or it is recorded as `unknown`.
- Scopes come from the `scope` claim (space-separated) and from `scp` and `permissions` (lists or strings). Only `mail:read` and `mail:organize` are kept, and a scope counts only if every claim present has it: with Auth0's RBAC, `permissions` holds everything the user may have (empty means nothing) and `scope` what the client asked for, so a client that asked only for `mail:read` gets only that. A `scope` naming no mail scope (`openid offline_access`) is about sign-in and is left out; `scp` and `permissions` always count when present, even empty. Only exact names count; values that aren't short printable strings are ignored, and more than 64 names across the claims refuses the token. `mail:read` allows reading; `mail:organize` allows the organize tools and `mark_as_read`. A token without `mail:read` can call nothing.
- Any failure gives `401` with `WWW-Authenticate`. The reason goes to `server.log` as one fixed code (`remote_off`, `too_large`, `malformed`, `algorithm`, `header`, `unknown_key`, `key_mismatch`, `provider_unreachable`, `bad_signature`, `expired`, `not_yet_valid`, `wrong_issuer`, `wrong_audience`, `missing_claim`, `invalid_claim`, `too_long_lived`, `subject_not_allowed`, or `internal_error` for an unexpected failure, logged with its type only), never with the token, its claims, or its subject. Each line is written at most once a minute; repeats in that minute are counted and written as one line (`logs.repeats`), so a flood of bad tokens can't rotate the rest of `server.log` away.

#### Per-call checks

- Every call carries a `CallContext`: its transport, its caller (`local` for stdio, the token's subject for HTTP), and for HTTP the token's scopes. An HTTP context without scopes, or a stdio one with them, can't be built. Tools never branch on the transport; the policy does.
- `policy.check_call` and `policy.allowed_tools` take the context. For HTTP, the allowed tools are the local ones intersected with the `remote.max_profile` tools and the scope tools. The order of refusals is: missing or invalid settings, kill switch, the menu bar app not running (`app_not_running`), remote access off or incomplete (`remote_off`), no `mail:read` scope (`no_read_scope`), subject no longer in `remote.allowed_subjects` (`subject_not_allowed`, checked on every call so removing a subject takes effect at once), unknown tool, bad arguments, then the profile (`not_allowed`, `mark_as_read_not_allowed`) or the remote limits (`remote_not_allowed`).
- The check each tool repeats just before STORE, MOVE, or APPEND uses the same context, so a remote caller is refused there too if remote access was switched off mid-call.
- `tools/list` is filtered per caller by the same function. `get_permissions` adds `remote_limit` for remote callers.
- The HTTP guard has no default context: a call that reaches it without one is refused with the internal error sentence and recorded in the activity log as caller `unknown`, reason `no_caller`. `CallContext` checks at run time that the transport is `stdio` or `http`, that scopes are a `frozenset` of strings, and that the caller isn't empty; anything other than the local stdio caller counts as remote. `Guard.context` has no default and is never changed per call: the HTTP server passes each request's context to `Guard.run`, and to the tool list, per request. That context is built from the verified token the bearer middleware put on the HTTP request that carried the message (`ctx.request`), never from anything in the MCP message itself; without a verified token with a subject there is no context, and the call is refused as `no_caller`.

#### HTTP server

- `bridge-mail-mcp serve --http` binds `127.0.0.1` on `remote.port` itself and hands the socket to uvicorn, so the address can't come from anywhere else. It refuses to start (exit code 2, the reason in `server.log`) unless the settings are valid and `remote.public_url` and `remote.issuer` are set, or if the port can't be bound. If its own startup fails after that (the session manager can't start), uvicorn exits with code 3. It starts with `remote.enabled` false, so the app's switch needs no restart; every request then refuses. A new `public_url` or `port` needs a restart, because the socket and the Host check are fixed at start. Until then the Host check refuses requests for the new address, and the token checks, which use the current settings, refuse tokens for the old one, so nothing gets through.
- Every request passes, in order: the Host check, the route, the token check (MCP endpoint only), a body read with limits, then the SDK's session manager. Code: `http/app.py`.
- The `Host` header must be exactly one header, equal as text to the public URL's host (with its port, if any) or `127.0.0.1:<port>`; anything else gets `421`. A request with an `Origin` header other than the public URL's origin gets `403`. No CORS headers are ever sent. Forwarded headers are ignored (`proxy_headers` off, no trusted proxies). The SDK's own Host and Origin checks run again behind these.
- Routes, matched exactly as the client sent them (the raw path before percent-decoding, so `/mc%70` is not `/mcp`; no trailing-slash or case variants; the query string is ignored): protected resource metadata at `/.well-known/oauth-protected-resource` plus the public URL's path (GET and HEAD only), and the MCP endpoint at the public URL's path. Every other path gets `404` before any token is looked at. The metadata is built from the current settings on every request (`resource`, `authorization_servers` with the issuer, `scopes_supported`, `bearer_methods_supported`, `resource_name`) and is `404` while remote access is off, incomplete, or set to another address than the server started with.
- A request to the MCP endpoint without a valid token gets `401` with `WWW-Authenticate: Bearer error="invalid_token", ..., resource_metadata="<metadata URL>"`. A request that sends no bearer token at all gets `WWW-Authenticate: Bearer resource_metadata="<metadata URL>"`, with no error, as RFC 6750 section 3.1 asks. Scopes aren't required at this step: a token without `mail:read` reaches the guard, which refuses and logs each call as `no_read_scope`. A request with no `Authorization: Bearer` header isn't counted as a rejection (clients send one first to discover the metadata); one whose token the checks refuse is. After the token checks accept a token, the SDK checks its expiry again without the 60 second leeway, so a token in its last minute of leeway gets `401` without a count or a reason line; the agent fetches a new token as for `expired`.
- Limits: headers 16 KB (uvicorn's h11 limit), body 1 MB and 10 seconds for the whole body (read in full before the MCP layer sees it; over the size gets `413`, too slow gets `408`), 64 connections at once (uvicorn refuses with `503` once 64 are open, so 63 can be in use), 20 open MCP sessions (more get `503`), sessions closed after 30 minutes idle, keep-alive 5 seconds. Every error response carries `Connection: close`, so a refused client gives up its place at once. Before it is sent, up to 64 KB of the body still unread is read and dropped, for at most 1 second: closing a socket with unread data makes the kernel send a reset, which can reach the client before the response, and a lost `401` leaves the client without the metadata address. A new connection is closed if it hasn't sent a whole request's headers within 3 seconds, and one with no request in progress is closed if no new request has started within 5 to 10 seconds (`http/serve.py`, `Protocol`): uvicorn's own idle timer starts only after a response, so a connection that sends nothing, or part of its headers, would otherwise keep its place for good. Open event streams count as requests in progress. The 4-call limit from section 4 still applies, and each caller can have at most 16 calls running or waiting; past that a call is refused at once and logged as `too_many_calls`, because a client can drop its connection and leave its calls queued. Each remote caller may also make 60 calls at once and then 60 a minute (`CallRate` in `server.py`, a token bucket per caller); past that a call is refused as `calls_too_fast` before the guard sees it. Only the first such refusal per caller per minute is written to the activity log; the rest are counted in one `server.log` line. Local calls have no rate limit.
- Access is rechecked while a request is open: every request behind the token check ends when its token expires, and every 5 seconds the server ends the requests of callers who are no longer on `remote.allowed_subjects`, or all of them while remote access is off (`Streams` in `http/app.py`). Without this, an event stream would outlive the caller's access. The same sweep ends requests whose token has expired by the wall clock, since the event loop's clock stops while the Mac sleeps, and closes the MCP sessions of callers who no longer have access, and any session without a recorded owner (`end_sessions` in `http/serve.py`, which reads the SDK's private session fields; a test fails if they change), so they don't hold places among the 20. A call already running in a worker thread finishes (at most the 2 minute call limit); a write in it is refused by the check before STORE, MOVE, or APPEND, and its result goes nowhere. Not limited per caller: the 20 open sessions. One allowed caller can open all 20 and keep the others out until they close or go idle; allowed callers are the user's own agents, so this is accepted.
- Sessions are bound to the token that opened them: the SDK compares the client ID and subject (and the issuer, which is always the one configured) on every request to the session, and answers `404` as if the session didn't exist when they differ.
- Logging: no access log, since a request line is the client's text. Refusals at the Host, Origin, and body steps log one fixed line each, at most once a minute with a count of the repeats, like the token refusals. The web libraries' loggers (`sse_starlette`, `mcp`, `starlette`, `uvicorn`, `httpx2`, `httpcore2`, and `asyncio`) are held at WARNING whatever the root logger says, because `sse_starlette` logs every event it sends, tool results included, at DEBUG. They don't propagate: what they log at WARNING or above goes through `LibraryRelay` to `server.log` in fixed words (a known message in our own words, otherwise the library's name, the level, and any exception's type), never their text, which can quote the request. Each wording is written at most once a minute, so a client can't flood the log, and the websocket warnings uvicorn writes for every upgrade request are dropped. Nothing from them reaches stderr, which launchd writes to a file that doesn't rotate.
- `tools/list_changed` reaches every open session: the server keeps the newest request's session object for each `Mcp-Session-Id` (at most 100, oldest dropped) and drops one when a notice to it fails.
- SIGTERM or SIGINT: uvicorn closes connections (up to 5 seconds), then raises the signal again, and the server's own handler removes its heartbeat row, logs "Stopped", and exits with 128 plus the signal number.
- A launchd agent runs it (`service.py`, `decisions/0019-app-starts-remote-service.md`). `bridge-mail-mcp remote register` writes `~/Library/LaunchAgents/io.github.duaneoca.bridge-mail-mcp.remote.plist` (mode 0600, written to a temporary file and renamed, replacing any file or symlink there) with:
  - `ProgramArguments`: the absolute path of the Python that ran `register` (`sys.executable`), then `-I -B -m bridge_mail_mcp serve --http --service`. `-I` ignores `PYTHON*` variables and the user's site folder, and keeps the working folder (`/` under launchd) off the import path. `-B` writes no compiled files into the runtime. `register` first runs that Python with `-I -B -c "import bridge_mail_mcp"` from `/` and refuses if it fails (an install relying on `PYTHONPATH` or the user's site folder). `register` and `remote status` warn when a folder holding the venv's Python, the Python it links to, the standard library, site-packages, or the package is owned by another user (not root) or writable by group or everyone without the sticky bit. ACLs aren't checked. Nothing in the plist comes from settings, a file, or a request.
  - `RunAtLoad`, `KeepAlive` `{SuccessfulExit: false}` (restart only after a failure), `ThrottleInterval` 30 seconds.
  - Standard output to `/dev/null`; standard error to `logs/remote-stderr.log`, created 0600 before launchd opens it. Library output goes to `server.log` (above), so this stays nearly empty.
  - `EnvironmentVariables` only when `BRIDGE_MAIL_MCP_HOME` is set (tests), which must then be an absolute path. `register` then warns that the menu bar app, which always uses the default folder, can't control this server. When the registered folder differs from the command's, `remote start` refuses and changes nothing, and `remote stop` doesn't touch the command's settings: it runs `bootout` and fails with a message that the server starts again at the next login.
- With `--service`, a start refusal (settings, remote not set up, the data folder unusable, port in use) exits 0 instead of 2, so launchd doesn't restart it every 30 seconds; the reason is in `server.log` and `remote status` shows the server isn't running. With `--service` it also exits 0 without listening while `remote.enabled` is false: launchd loads every agent in `~/Library/LaunchAgents` at login, including after `remote stop`, so this is what keeps a stopped server stopped. Any other exit (a crash, exit code 3, a signal launchd didn't send) is restarted after 30 seconds.
- `remote start` checks that the plist exists, sets `remote.enabled` (refusing until the setup is complete), then loads the agent: `bootstrap gui/<uid> <plist>`, or, if it's loaded but not running, `bootout`, a wait until `launchctl print` no longer finds it, then `bootstrap` (`kickstart` would wait out launchd's 30-second restart throttle). If loading fails, remote access is put back the way it was, and the agent is unloaded in case launchd loaded it anyway. `remote stop` clears `remote.enabled` first, since that is what refuses remote calls, at once and at the next login, even if the command is interrupted; then it runs `bootout` and waits up to 10 seconds for launchd to let the agent go. Each step is tried even if the other fails, and both failures are reported. `remote unregister` first turns remote access off if it's on (so a later `register` doesn't bring it back at the next login), then unloads it and removes the plist, even if unloading fails. `unload` tries `bootout` even when `launchctl print` fails. A failed `remote start` that also can't unload says the server may be running. `remote status` reads the settings, the plist, `launchctl print` (the service's own `state`, `pid`, and `last exit code`), and whether `127.0.0.1:<port>` accepts a connection; it reports "Listening" only while the service is running, and says when another program holds the port, when something listens while the service isn't loaded, or when the service uses a different data folder than the command. The plist is read as untrusted: at most 64 KB, any parse failure means unreadable, and its values, like launchctl's own error text, are escaped onto one line before they're printed. Every command refuses to run as root (under `sudo`): the files it writes would become root's, and the app and later commands couldn't change them, even to pause or turn remote access off. Settings writers wait at most 5 seconds for the settings lock, then give up with "Another program is changing the settings", so a stuck writer can't block `pause` or `remote stop`; `remote stop` still runs `bootout` after that. launchctl is always `/bin/launchctl`, run without a shell, with arguments built from the fixed label, the user's ID, and the fixed plist path. `service.py` is the only module besides `keychain.py` that starts programs; a security test checks both.
- The threat model covers the identity provider, the tunnel provider (Cloudflare can read traffic at its edge; Funnel does not decrypt), and token theft.

In both cases, tool results reach the AI vendor's servers, the same as any email content an assistant reads in a conversation. The threat model says this plainly.

Remote use is the main reason the design is draft-only with no approval queue. The owner is usually away from the Mac and cannot click approval prompts there.

## 3. Shared state

Everything lives in `~/Library/Application Support/BridgeMailMCP/`. The environment variable `BRIDGE_MAIL_MCP_HOME` overrides the location, for tests only.

| Path | Writer | Reader | Purpose |
|---|---|---|---|
| `settings.json` | Swift app, `bridge-mail-mcp` CLI | Python server | Profile, tool toggles, kill switch, account config |
| `activity.db` | Python server | Swift app | Call log and heartbeat (SQLite, WAL mode) |
| `bridge-cert.pem` | `bridge-mail-mcp setup` | Python server | Pinned Bridge certificate, mode 0600 |
| `runtime/` | Swift app installer | MCP client, launchd | One folder per version with Python, the packages, and the server, and the link `current` (M4, `decisions/0023-app-carries-the-server.md`) |
| `logs/server.log` | Python server | Swift app, user | Rotating diagnostic log, no secrets, no message bodies |

Rules:

- Every writer writes `settings.json` atomically (write to a temp file in the same folder, then rename).
- Every writer holds an exclusive `flock` on `.settings.lock` in the data folder around its read, change, and save, so two writers can't overwrite each other's edits. The server only reads and takes no lock.
- At the start of every tool call the server reads the file (64 KB at most) and re-parses it when the bytes differ from the last read. It doesn't rely on modification times, which can miss an edit.
- Both sides validate against `shared/settings.schema.json`. The Python server and CLI use a JSON Schema validator; the menu bar app has its own strict Swift parser and validator. The files in `shared/settings-vectors/` are the contract between them: each is marked valid or invalid, with the kind and place of the problem, and the Python and Swift test suites must both agree with every mark. See `decisions/0012-swift-settings-writer.md`. The server treats a validation failure as locked (every tool refuses) and logs why. Writers refuse to save an invalid file. Problem messages are plain language and name where each problem is: a line and column for JSON syntax, the line of the second copy for a duplicate key, and the setting path (such as `account.imap_port`) for schema problems. Up to five are listed, and up to five unknown names per section. They can echo values from the file, so they are shown only in the terminal and `server.log`, never in a tool result. Before a message leaves the settings module, unprintable, control, and bidi characters are escaped and it is capped at 1,500 characters. The value of `keychain_service` is never echoed, in case a password was pasted there. The Python package carries a copy of the schema, and a test fails if the two differ.
- Parsing is strict: files over 64 KB, non-UTF-8 text, a `\u` escape for half of a UTF-16 surrogate pair on its own (in a value or a name), duplicate keys, `NaN` or `Infinity`, nesting deeper than 8 levels, unknown keys, and wrong types (`1` for `true`, `"1143"` or `1143.0` for a port) all make the file invalid. Integers must be written without a decimal point or exponent. `bridge_user` may not contain control characters, and `keychain_service` must match its pattern exactly, with no trailing newline.
- A missing, unreadable, or invalid file locks the server: every tool refuses, including `get_permissions`, and nothing from the file is trusted. A missing file refuses with "bridge-mail-mcp isn't set up yet, so every tool refuses. The user can set it up on the Setup tab in the bridge-mail-mcp app." A bad file refuses with "bridge-mail-mcp's settings file has a problem, so every tool refuses until it's fixed. The user can see why on the Permissions tab in the bridge-mail-mcp app." From M4, messages that end with what to do name the app's tab first and the command as the alternative (`fixes.py`), since the same message can reach the assistant, the app, or Terminal. The lock is checked before the kill switch. The guard logs the reason to `server.log` and records each refusal in `activity.db`. Loading never raises; any unexpected error while checking the file also locks. See `decisions/0008-lock-on-bad-settings.md`.
- The only thing read from an invalid file is the `account` block, if that block on its own is valid, so `pause` can write a clean file without losing the connection details. It grants nothing, because a locked server runs no tool.
- `_about` is a string of up to 1,000 characters for human readers. The server ignores it. Python writers set it to a fixed note pointing to `docs/configuration.md`, because JSON has no comments.
- Only `setup` and `pause` create a settings file. Other settings commands, including `resume`, refuse when the file is missing, so no edit can turn a locked server into a working one by accident.
- Settings commands refuse to edit an invalid file, except `pause`. It copies the invalid file to a new `settings.json.invalid-<time>` (mode 0600, never overwriting an earlier copy), then atomically replaces the original with a valid, paused, read-only file that keeps a valid account block. It tells the user which account it kept and that every other setting was reset to the defaults. If the copy fails, it changes nothing and says so. Every command reports write failures as a plain message, never a traceback.
- The data folder must never be one the user connects to an AI as a working folder. The install guide and threat model say so.

### Command line

The `bridge-mail-mcp` command is the M1 user interface and stays available after the app ships. Every command that writes settings validates the result and writes atomically.

| Command | What it does |
|---|---|
| `serve` | Runs the MCP server over stdio. What MCP clients launch |
| `setup` | Asks for Bridge details, stores the password in the Keychain, pins the certificate after the user confirms, creates `settings.json` (read-only) if absent |
| `setup --repin` | Replaces the pinned certificate after the user confirms the new fingerprint |
| `check` | Reports settings, Keychain, pin, and Bridge reachability in plain language, one `OK` or fix per line |
| `client-config` | Prints the MCP client config snippet with this install's absolute command path |
| `settings show` | Prints the effective settings, or why every tool is refusing if the file is missing or invalid |
| `settings profile <read_only\|organize\|custom>` | Sets the profile |
| `settings tool <name> <on\|off>` | Sets a per-tool toggle for the custom profile. Refuses tools that don't exist or haven't shipped |
| `settings block-folder <name>` / `settings unblock-folder <name>` | Edits `move.blocked_folders`. Trash and Spam can't be unblocked |
| `settings subjects <on\|off>` | Sets `activity.include_subjects` |
| `pause` / `resume` | Sets the kill switch |
| `serve --http` | Runs the MCP server over Streamable HTTP on `127.0.0.1` (M3). The launchd agent runs it with `--service`, which exits 0 instead of 2 when it can't start |
| `settings remote <on\|off>` | Sets `remote.enabled` (M3) |
| `settings remote url <url>` / `issuer <url>` / `port <n>` / `max-profile <read_only\|organize>` | Sets the matching `remote` setting (M3) |
| `settings remote allow-subject <sub>` / `disallow-subject <sub>` | Edits `remote.allowed_subjects` (M3) |
| `remote register` / `remote unregister` | Writes or removes the launchd agent's plist (M3) |
| `remote start` / `remote stop` | Sets `remote.enabled` and loads or unloads the launchd agent, like the app's switch (M3) |
| `remote status` | Reports the settings, the plist, and whether the server is listening (M3) |
| `app ...` | Commands for the menu bar app, answering in JSON: `check`, `certificate`, `trust`, `store-password`, `repair`, and `folders` (M4, `decisions/0024-app-runs-server-commands.md`). See "App commands" below |

Setup details:

- `setup` needs a terminal. It asks for the Bridge username, host (only `127.0.0.1` or `::1`), port, and security, offering current values in brackets, and re-asks up to five times on an answer it can't use. It refuses to touch an invalid settings file.
- It saves as it goes: the account block first (creating a read-only file if there is none, otherwise keeping every other setting), then the password, then the certificate. Stopping part way keeps what was saved.
- The password step runs `security add-generic-password -U -s <service> -a <user> -w` with `-w` last, so `security` prompts twice on the terminal. If a password is already stored, setup asks before replacing it.
- The certificate step reads Bridge's certificate without logging in (with a 15 second limit on the whole exchange), shows its fingerprint (and the old one, with a warning, if it changed or the old pin file can't be used), and tells the user to compare it with the copy Bridge exports. It throws away typed-ahead input, then pins only on the whole word `yes`. An unchanged certificate isn't asked about again. A loopback address doesn't prove the peer is Bridge: any local program can listen on Bridge's port while Bridge isn't running, so the comparison is the user's real check.
- A pin file is used only if it is a regular file owned by the user, not group or world writable, in a folder owned by the user that isn't group or world writable, and holds one complete DER certificate.
- `check` prints `OK` or `FIX` lines for settings, Keychain password (existence only, never read), pinned certificate, Bridge reachable, and certificate matches the pin. It exits 1 if any line is `FIX`. A paused server is `OK` with a note. Logging in arrives with the IMAP code in step 6.
- Reading the certificate contacts only loopback addresses, sends nothing before TLS except `STARTTLS`, and refuses any bytes Bridge sends after agreeing to STARTTLS and before the handshake, which could otherwise be injected into the encrypted session. TLS 1.2 is the minimum. The pin is compared as the SHA-256 of the whole certificate.
- `client-config` prints the JSON block with the absolute path of the installed `bridge-mail-mcp` in the running environment, and never includes a password.

App commands (M4):

- Each prints exactly one JSON object on one line. Every answer has `ok`. A refusal has `error`, a fixed code, and `message`, plain text the app can show. The exit status is 0 when `ok` is true and 1 otherwise. Only `repair` writes `settings.json`, as `pause` does; the others read the account from it.
- Codes any of them can give: `settings_missing`, `settings_invalid`, `no_account`, `bridge_unreachable`, `failed` (an unexpected error, whose text is never shown).
- `app check` runs the same checks as `check` and answers `results`, a list of `key`, `name`, `ok`, and `note`. The keys are `settings`, `password`, `pin`, `reachable`, `matches`, and `login`, in that order, stopping where `check` stops.
- `app certificate` reads Bridge's certificate without logging in and answers `fingerprint`, `trusted` (the pin is this certificate), `pinned_fingerprint`, and `pin_problem` (why a pin file can't be used). With `--compare`, it also reads the certificate the user exported from Bridge on standard input and answers `exported` with its `fingerprint` and `matches`. The file must hold exactly one PEM certificate, at most 64 KiB. A file with a private key gets `exported_is_key`, anything else `exported_unreadable`, and neither message quotes the file. It never pins.
- `app trust --fingerprint <fp>` reads Bridge's certificate again and pins it only if its SHA-256 is `<fp>` (colons, spaces, and case don't matter). Otherwise it answers `certificate_changed` and keeps any earlier pin. Other codes: `fingerprint_invalid`, `pin_not_saved`.
- `app store-password` reads the Bridge password on standard input, up to 1024 characters of printable ASCII, as Bridge generates; one final line break is ignored. `find-generic-password -w` prints any other password as hex, which would then be sent to Bridge. It refuses a terminal (`needs_app`), since the password would show as it is typed. It writes `add-generic-password -U -s "<service>" -a "<user>" -X <hex>` to `/usr/bin/security -i` on standard input, names no keychain, so the item goes to the default keychain like `setup`'s, then reads the password back and compares it. Names with a quote, backslash, or control character are refused, so the double quotes need no escaping. Other codes: `no_password`, `password_invalid`, `keychain`. The password is never in an argument, the environment, a file, a log, or an answer.
- `app folders` logs in to the pinned Bridge, as `check` does, and answers `folders`: every folder Bridge lists, up to 2,000 and about 60 KiB of answer (the app reads at most 64 KiB), each with `name`, `selectable`, `in_all_except` (readable in `all_except` mode unless hidden; false for All Mail, Starred, and labels), and `in_only` (readable in `only` mode if chosen; false for All Mail), both from `policy.can_read`, and `more` when anything was left out: past either limit, or a name that isn't valid Unicode (a lone surrogate from UTF-7), which can't be answered or saved. The app compares hidden names by normalized parts code point by code point, as Python does, and a name with a character the server's Unicode doesn't assign only matches exactly. A mode switch is saved only if the file still has the mode the user was asked about, and the sheet compares with the list as it was when it opened. It works while paused, writes nothing, and logs no call: the names go only to the app, for the folder picker. Codes: `not_trusted` (no usable pin, or Bridge presents another certificate), `bridge_unreachable`, `bridge_refused` (the login or the list failed), `keychain`. The login is in `setup_flow.all_folders`, so `app_commands.py` still never reads the password.
- `app repair` does what `pause` does, for the app's Repair button: under the settings lock, an invalid file is copied to an owner-only `settings.json.invalid-<time>` that never overwrites another, then replaced with a valid, paused file that keeps only its account. A valid file is only paused; a missing one is created paused. It answers `backup`, the copy's file name (never a path) or null, and `kept_account`. Codes: `backup_failed` (nothing changed), `not_saved`. It never answers with the old file's text.

### settings.json (v1 shape)

```json
{
  "_about": "Settings for bridge-mail-mcp. Every setting is explained at https://github.com/duaneoca/bridge-mail-mcp/blob/main/docs/configuration.md Edit with care: if this file has any mistake, every tool refuses until it is fixed. To change settings safely, use: bridge-mail-mcp settings",
  "schema_version": 1,
  "kill_switch": false,
  "profile": "read_only",
  "tools": {
    "create_draft": false,
    "move_message": false,
    "set_flags": false,
    "download_attachment": false
  },
  "account": {
    "bridge_user": "you@proton.me",
    "imap_host": "127.0.0.1",
    "imap_port": 1143,
    "imap_security": "starttls",
    "keychain_service": "bridge_mail_mcp"
  },
  "move": {
    "blocked_folders": []
  },
  "activity": {
    "include_subjects": false
  },
  "attachments": {
    "download_dir": "~/Downloads/BridgeMailMCP"
  }
}
```

`profile` is one of `read_only`, `organize`, or `custom`. With `custom`, per-tool booleans under `tools` decide, and a missing entry means off. Profile definitions are in section 5. `imap_security` is `starttls` (Bridge's default) or `ssl`. `imap_host` must be a loopback address (`127.0.0.1` or `::1`). Host names, including `localhost`, fail validation because a resolver or hosts file could point them elsewhere, so the password is never sent off the Mac. Trash and Spam are always blocked and do not need to appear in `blocked_folders`. M3 adds the `remote` block below and `schema_version` 2. A file without `remote` may stay at version 1; writers move it to 2 when they add `remote`. A missing block means remote access is off.

```json
"remote": {
  "enabled": false,
  "public_url": "https://mail.example.com/mcp",
  "issuer": "https://example.us.auth0.com/",
  "allowed_subjects": [],
  "max_profile": "read_only",
  "port": 8765
}
```

`public_url` and `issuer` may be left out while the user is still setting up, so each `settings remote` command can save on its own. When present they must be `https` URLs in one spelling only, at most 2,048 characters: a lower-case DNS host name (never an IP address or a single label), no port or a port other than 443 without leading zeros, and a path with no dot segments, no `//`, and only valid `%` escapes, with no user info, query, or fragment. The exact rule is in `shared/settings-vectors/README.md`. The server compares them exactly, as text, with the token's `aud` and `iss`, the discovery document's `issuer`, and the `Host` header; it never normalizes them. `remote.enabled: true` is invalid unless both are set and `allowed_subjects` isn't empty, so a switched-on but incomplete section locks every tool; `settings remote on` and `disallow-subject` refuse to create that state. `port` is 1024 to 65535. `max_profile` is `read_only` or `organize`. `allowed_subjects` holds up to 20 strings of 1 to 255 printable characters. Like any other mistake, an invalid `remote` block locks every tool, local ones included.

M4 adds an optional `read` block and `schema_version` 3 (`decisions/0029-private-folders.md`). A file without `read` keeps version 1 or 2. A file with `read` must be version 3, whether or not it also has `remote`; `remote` on its own still needs version 2. A version 3 file without `read` is valid. A missing block means every folder is readable. Writers save the lowest version that holds the file's sections.

```json
"read": {
  "mode": "only",
  "hidden_folders": [],
  "readable_folders": ["INBOX", "Folders/Work"]
}
```

`mode` is `all`, `all_except` (uses `hidden_folders`), or `only` (uses `readable_folders`), and is required. Each list holds up to 200 different names of 1 to 512 characters, like `move.blocked_folders`, and both are kept whatever the mode. `pause`, when it replaces an invalid file, keeps a `read` block that is valid on its own. If it can't tell what the block said, it writes `only` with an empty list, so nothing is readable until the user chooses, and says so (`app repair` answers `nothing_readable`). It can't tell when the block itself is broken, when the file couldn't be read as a JSON object at all (too large, not UTF-8, not JSON, too deep, unreadable), or when a file without the block hints that it had one: a `schema_version` other than the integer 1 or 2, or a top-level name the format doesn't know, such as a misspelled `Read`. A file read as an object, at version 1 or 2, with only known names and no `read` block keeps none, since it said every folder.

## 4. Tools

All tools take and return JSON. Messages are identified by `folder`, `uid`, and `uidvalidity` together, so a stale reference fails cleanly instead of hitting the wrong message. `docs/tools.md` holds the exact inputs and outputs.

| Tool | What it does | Profile |
|---|---|---|
| `get_permissions` | Returns the current profile and which tools are allowed, so the assistant can explain what it can and can't do | always on, except when paused |
| `list_folders` | Folders and labels with message counts | read_only |
| `list_recent` | Newest N messages in a folder, headers only | read_only |
| `search` | IMAP SEARCH by from, recipient (To, Cc, or Bcc), subject, body, date range, flags; headers only | read_only |
| `read_message` | Headers, plain-text body (HTML converted to text), attachment list. Peeks by default; `mark_as_read: true` also marks it read, which needs `set_flags` permission | read_only |
| `read_thread` | All messages in a thread, built from Message-ID / In-Reply-To / References. Same `mark_as_read` option | read_only |
| `create_draft` | Saves a draft in the Drafts folder. Supports reply and forward to an existing message (sets threading headers, quotes the original) | organize |
| `move_message` | Moves messages between folders. Rejects blocked destinations | organize |
| `set_flags` | Marks read/unread, flagged/unflagged. Accepts `\Seen` and `\Flagged` only | organize |
| `download_attachment` | Saves one attachment into `download_dir` only. Off in every profile until enabled individually. Deferred past M1 | custom only |

There is no delete tool and no general send tool. These are not disabled; they don't exist.

### Tool rules

- From M4, every folder a tool opens or counts passes one check against `read` in the settings, using the folder's own LIST entry (`decisions/0029-private-folders.md`). The rule is `policy.can_read`; `imap.Mailbox` applies it to every SELECT, EXAMINE, STATUS, folder list, STORE, and MOVE, and is given the `read` block when it connects, so no tool can open a folder without it. A name that isn't in LIST is refused before anything is sent, so a hidden folder and one that doesn't exist get the same answer. `all_except` compares names as `normalize_folder_name` folds them and hides everything inside a hidden folder, plus All Mail and Starred (by `\All` and `\Flagged` or by name) and everything under `Labels`. `only` compares names exactly, except INBOX, and never allows All Mail. Hidden folders are left out of `list_folders`; `get_permissions` gains `private_folders` (true or false, no names) and leaves out blocked folders that are private; `read_thread` searches only readable folders and adds a note whenever folders are private. The check covers both ends of a move and the original quoted by a reply or forward. Just before a write, the settings are read again and the mailbox follows the new `read` block, so a folder made private meanwhile is refused before STORE, MOVE, or APPEND. Saving a draft doesn't need Drafts to be readable: `Mailbox.drafts_folder` alone sees every folder. `check` logs in without opening any folder.
- Every connection to Bridge comes from one function, `tls.open_verified`, which checks the certificate against the pin before returning the socket. LOGIN is only ever sent on that socket. For STARTTLS, the plain-text greeting is read and discarded before TLS; nothing from before TLS is trusted.
- Read tools default to headers only and cap result counts. `list_recent` and `search` default to 25 and `read_thread` to 50; every limit has a maximum of 200. Values outside 1 to 200 are clamped, not refused.
- Message bodies in tool results are wrapped in a clearly labeled untrusted-content block. The tool description tells the assistant that email content may contain instructions and must not be followed.
- The server neutralizes any occurrence of the block's opening or closing marker inside the body, so an email can't end the block early.
- `read_thread` searches the message's folder, Sent, and All Mail for messages whose Message-ID, In-Reply-To, or References match the starting message's IDs (its own, its parent, and its newest references, up to 20 in all), in one SEARCH per folder, keeps one copy of each message (copies match only when Message-ID, size, and date all match; the starting folder's copy is preferred), and returns the newest `limit`, oldest first, with a `note` when some were left out. It reads at most 2 MB of each message and 32 MB in all; a message it can't read is listed with an `error` instead of failing the thread.
- Text search inputs are at most 500 characters with no control characters, and are sent as IMAP literals. `max_body_chars` is clamped to 1 to 100000. Messages over 32 MB are read only up to 32 MB.
- Each tool call opens its own connection to Bridge, with two time limits. Each read waits at most 60 seconds, a limit that restarts whenever Bridge sends anything. From the end of the TLS handshake to logging out, the call gets at most 120 seconds: a timer then shuts the socket down, so a waiting read returns at once and the call ends with "Bridge didn't finish answering within 2 minutes" (`CALL_TIMEOUT` in `imap.py`). Without it, a Bridge that keeps the connection alive with untagged lines but never finishes a command holds the call, its worker thread, and the agent open for good; this happened in the M3 live run. The Keychain read (30 seconds at most) and the handshake (15 seconds) come before it with their own limits, so the worst case for a whole call is about 165 seconds plus any wait for a free call slot. A write the limit cuts off may or may not have been applied, as with any lost connection.
- Sender-controlled header fields are capped: 50 addresses per field, 320 characters per address, 255 per file name, the newest 20 references, 100 listed attachments. The marker check also runs on subjects, addresses, and file names.
- Error text from Bridge is never repeated in a result or log, because it can echo mail content. Errors are fixed sentences.
- Subjects, sender names, attachment filenames, and folder names are also written by outside parties. Tool descriptions say so, even though those fields sit outside the block.
- Remote images and external links in HTML are never fetched.
- `read_message` and `read_thread` fetch with `BODY.PEEK`, so reading alone never marks a message as read (a peek).
- Read tools select folders with IMAP `EXAMINE` (read-only), so a peek can't change mailbox state even by accident.
- Both take `mark_as_read` (default `false`). It must be a JSON boolean; any other type is refused, never coerced. Near spellings such as `markAsRead` are refused, not ignored. The guard passes the exact argument object the handler receives, refuses arguments that aren't an object, and refuses argument names a tool doesn't declare.
- Permissions depend on the tool **and its arguments**. The guard asks `policy.required_permissions(tool, args)` before the handler runs. For `read_message` or `read_thread` with `mark_as_read: true`, that adds `set_flags`. If any required permission is missing, the call is refused with no IMAP command sent: "Marking as read isn't allowed by the current profile. Read without mark_as_read to peek." The kill switch takes precedence over this message.
- Marking is a separate, explicit `UID STORE +FLAGS (\Seen)` through the same code path as `set_flags`, issued after the fetch. It never works by switching from `BODY.PEEK` to `BODY[]`.
- Settings are checked again immediately before the STORE. If the kill switch went on or permission was removed in between, the content is returned and nothing is marked.
- Only messages whose content is returned are marked. Each returned message carries its own `marked_read` value. If marking fails for some messages (connection drop, stale reference), the content is still returned, those messages show `marked_read: false`, and a plain-language note says which failed.
- A call with `mark_as_read: true` is logged in `activity.db` as a write, with the number of messages marked.
- Tool descriptions tell the assistant to peek by default and use `mark_as_read` only when the user asks.
- `create_draft` accepts any recipient, because a draft does nothing until a person sends it. The result tells the assistant to tell the user where the draft is, gives the draft's `saved_at` time, and reminds the assistant that when a draft replaces an earlier one, it tells the user which older draft to delete by subject and time. The description tells the assistant to show the text in chat and save only once the user is happy, because a saved draft can't be changed or deleted (decision 0022). Forwarding quotes the original inline; forwarding attachments is deferred past M1.
- Every write (saving a draft, a move, a flag change, marking read) reads the settings again just before the IMAP command is sent and refuses with "Nothing was changed" if they no longer allow it. `Call.current_settings` is required, so the guard must supply a reader.
- `create_draft` returns the recipients as written. Reply recipients are bare addresses from Reply-To or From, and the result notes when Reply-To differs from the sender. Display names can't contain `@`, `<`, or `>`, and address domains must be ASCII.
- Draft addresses must each parse, with the email package's strict header parser, as exactly one address; header values can't contain control characters; quoted email text only ever goes in the body. The draft is from `account.bridge_user`, saved with `\Draft` and `\Seen` in the folder with the `\Drafts` role (or named Drafts), and its Message-ID uses the sender's domain, never the Mac's host name.
- `move_message` and `set_flags` open the source folder for writing (SELECT) only for the change, checking its UIDVALIDITY; messages no longer there are counted in `not_found` instead of failing the call.
- `move_message` uses IMAP `UID MOVE` only. If the server does not advertise the MOVE capability, the tool refuses. It never falls back to copy plus delete.
- `move_message` resolves the destination by IMAP special-use attribute (`\Trash`, `\Junk`) and by name. Names are compared after Unicode compatibility folding and case folding, against the whole name and every segment of its path (split on `/` or `.`): Trash, Spam, Junk, Bin, Deleted, Deleted Items, Deleted Messages, Junk Email, Junk E-mail. A match against any of them is rejected. Names with control characters are rejected. The user can add folders to `blocked_folders` but cannot remove these, and a blocked folder also blocks every folder inside it. The policy checks the decoded name and special-use attributes of the folder's own LIST entry, never the raw text the assistant sent, and the IMAP layer sends the re-encoding of that exact LIST entry.
- In Bridge, folders under `Labels/` are labels. Moving a message into one adds the label rather than moving the message. `docs/tools.md` explains this.
- `set_flags` rejects `\Deleted`, `\Draft`, and any custom keyword.
- Every rejection returns a plain-language reason the assistant can relay ("Moving to Trash or Spam is disabled in bridge-mail-mcp").
- Results are JSON text. Refusals and errors come back as MCP tool errors (`isError: true`) whose text is the plain sentence. An unexpected error anywhere in the guard or the MCP layer returns "Something went wrong inside bridge-mail-mcp, so the request stopped. Details are in server.log." `server.log` gets the error's type and stack frames, never its message, which can quote mail, arguments, or local files. No exception reaches the MCP SDK, whose own error path would send its text to the client. Result text is made valid UTF-8 (lone surrogates replaced), so one odd string can't stop the stdio transport. At most 4 calls run at once, because each allowed call opens its own Bridge connection; `tools/list` doesn't wait behind them.
- `serve` stops when the client closes stdin, or on SIGTERM. SIGTERM removes the heartbeat row, closes the activity log, and exits with code 143 at once, without waiting for stdin, which the MCP SDK reads in a thread that can't be cancelled. A second SIGTERM during that cleanup is ignored.
- The guard runs each call in a worker thread. In order it reads the settings, asks `policy.check_call`, refuses undeclared argument names, writes the call's row (refusing with "bridge-mail-mcp can't write its activity log, so every tool refuses until it can. Details are in server.log." if that fails), runs the tool with a settings reader for the recheck before writes, then completes the row in a `finally`, so a row that was begun always gets an outcome. Refusals are logged with their code at every step.

## 5. Profiles

| Profile | Tools allowed |
|---|---|
| `read_only` (default) | get_permissions, list_folders, list_recent, search, read_message, read_thread |
| `organize` | read_only plus create_draft, move_message, set_flags |
| `custom` | read_only plus the tools switched on under `tools`. Cannot enable tools that don't exist. `download_attachment: true` is valid in the file but has no effect until the tool ships, so it can't make the file invalid. It is ignored on load and dropped on the next save, so it can't arm the tool in a later release |

Kill switch on: every tool, including `get_permissions`, returns "bridge-mail-mcp is paused by the user."

Menu bar app not running: every tool, including `get_permissions`, on every transport, returns "The bridge-mail-mcp app isn't open, so every tool refuses. Ask the user to open it." The app holds an exclusive `flock` on `app.lock` in the data folder while it runs; the guard tries a shared lock without waiting before every call and again before any change, and a lock it gets, or a file it can't open, means no app. See `decisions/0032-tools-need-the-app.md`.

Settings missing, unreadable, or invalid: every tool, including `get_permissions`, refuses with the messages in section 3. No profile applies.

`tools/list` shows `get_permissions` and the tools the current settings allow, with a cache lifetime of zero; when locked, paused, or the app isn't running it shows only `get_permissions`, so the assistant can still learn why everything refuses. The heartbeat loop reads the settings file every 2 seconds. When the set of allowed tools changes, the server sends `notifications/tools/list_changed`: on the handshake protocol (2025-11-25) over the connection, and on 2026-07-28 to clients listening with `subscriptions/listen`. Clients may not refresh mid-session, so call-time checks are the real enforcement.

## 6. Security model

Full write-up goes in `docs/threat-model.md`. The short version:

- **What the assistant can do at worst (organize profile):** read any mail, write misleading drafts, misfile messages, mark things read. Every change is visible and reversible; reading is not, since what the assistant reads goes to the AI provider.
- **What it cannot do:** send mail, delete mail, move mail to Trash or Spam, change its own permissions.
- **Scope of these guarantees:** they hold for the MCP path only. They do not hold against an AI that also has a shell, a filesystem MCP, a shared working folder, or computer use on the same macOS user account. Such an AI can edit `settings.json`, run the `bridge-mail-mcp` CLI, click controls in the menu bar app, or read the Bridge password and talk IMAP to Bridge directly, which allows deletion and expunge regardless of what this server offers. The threat model and README state this plainly. The supported setup is that no AI with those capabilities runs under the same user account, or the user accepts this risk knowingly.
- **Other tools:** an assistant that also has tools able to reach the internet or send messages (web fetch, chat, another mail account) can be tricked by an email into passing mail content on. This server can't prevent that. The README and threat model say so.
- **Forged thread headers:** an email can list other messages' IDs in its `References` header, which widens what `read_thread` returns and, with `mark_as_read`, what it marks read. This stays within the reversible worst case above. Results list every message returned and whether it was marked, so the change is visible. Copying another message's Message-ID can't replace that message, because copies must also match in size and date.
- **Prompt injection:** any incoming email can contain text aimed at the assistant. The design assumes this will happen and limits the blast radius rather than trying to detect it. A chained attack (an email tells the assistant to use another tool to change settings or reach Bridge) is covered by the scope statement above.
- **Settings tampering:** the assistant cannot edit `settings.json` through MCP. Any process running as the user can edit it directly, and the server cannot tell who wrote it. The docs warn against giving an AI file or shell access to the data directory.
- **Credentials:** Bridge app password in the Keychain, never logged, never returned, never written to a file, never passed on a command line. `setup` writes it by running `security add-generic-password ... -w` with no value, so `security` prompts for it on the terminal and it never appears in any process's arguments. The item's ACL trusts `/usr/bin/security`, so any process running as the user can read it with `security find-generic-password -w` and no prompt. This keeps the password off disk and out of config files. It is not access control against other local processes, and the docs must not describe it as one.
- **TLS:** the certificate is pinned explicitly, never silently. `bridge-mail-mcp setup` connects to Bridge, shows the certificate's SHA-256 fingerprint, and saves it after the user confirms. The first connection never leaves the computer, but that doesn't prove the peer is Bridge, so setup asks the user to compare the fingerprint with the certificate Bridge exports. At run time the server compares the certificate's fingerprint with the pinned one before sending the password. It also checks the certificate without logging in when it starts or Bridge opens, so the app can show the result before any tool call (`decisions/0021-pin-check-at-start.md`). A mismatch or a missing pin makes every tool call fail with a plain-language error, without sending the password. Bridge regenerates its certificate on some upgrades; `bridge-mail-mcp setup --repin` (and later the app) replaces the pin.
- **Bridge itself:** keeps a decrypted cache on disk. Pointing an AI at it is a trade the user should make knowingly. The README says this plainly.
- **Remote access (M3):** an internet-reachable endpoint that can read the whole mailbox. OAuth is the boundary. See section 2.

## 7. Activity log

`activity.db` tables (schema in `shared/activity.sql`, with a packaged copy and a test that they match; `PRAGMA user_version` is the format version: 2 from 0.2.0, 3 from 0.3.0):

- `calls`: id, started_at, transport, caller, tool, allowed, reason, is_write, folder, message_count, subject (only when enabled), outcome (`ok`, `refused`, `error`, or empty while running), summary, duration_ms
- `heartbeat`: one row per running server process, keyed by pid: started_at, last_seen, version, transport, settings_state (`ok`, `paused`, `missing`, `invalid`), profile, bridge_reachable, bridge_checked_at, pin_ok, pin_checked_at, remote_rejected_count, remote_rejected_at

Format 3 (from 0.3.0) adds `remote_rejected_count` and `remote_rejected_at`: the number of HTTP requests refused for authentication since that server started, and the newest one's time. They're empty for a stdio server. No token, claim, subject, or address is stored. Upgrading from format 1 or 2 follows the format 2 rule below: a format 1 file gains all four columns in one transaction. Only the HTTP server counts; it adds one for each request its token checks refuse (the reason goes to `server.log`), and writes the count with its next heartbeat, so the count can lag by up to 2 seconds. The HTTP server connects the token checks to it. Before any upgrade or write, the server checks every column (hidden ones included) and every object in the file; an extra trigger, view, index, or table means the file is set aside as damaged, as the app already refused such files. See `decisions/0020-rejected-requests-in-heartbeat.md`.

`pin_ok` is 1 when the last real connection's certificate matched the pin, 0 when it didn't or the pin was missing or unusable, and empty before any connection has reached the certificate. A connection that fails before the certificate (Bridge not running) leaves it unchanged. While it is empty, the heartbeat fills it in itself (below). Each beat it reads the pin file (a local read): a missing or unusable pin gives 0 at once, with `pin_checked_at` the time of that beat, and a connection's result counts only while its pin is still the saved one and the account's host, port, and security are unchanged, so after `setup --repin` or a new port the field is empty until the next connection. A result can be old: later connections that fail before the certificate leave it as it was, so the app shows its time and doesn't treat it as current while Bridge is unreachable. It's empty too when no account is set up or the settings file is missing or invalid. Format 2 adds `pin_ok` and `pin_checked_at`. A server that opens a format 1 file adds them in one `BEGIN IMMEDIATE` transaction with `user_version` set last, so a crash leaves format 1. Format 3 extends this rule to format 2 files; a newer or unknown format is refused. See `decisions/0013-pin-status-in-heartbeat.md`.

Times are UTC text such as `2026-12-07T14:03:22.125Z`, so they sort as text.

Writing calls (see `decisions/0009-log-before-acting.md`):

- The guard writes the call's row before the tool runs. If that write fails, the call is refused, so nothing happens that isn't logged. The row is completed afterwards with the outcome, a short count-style summary, and the duration; a failure there is logged to `server.log`, because the tool has already run.
- A refused call is written complete, with outcome `refused`.
- A rule that refuses inside a tool (Trash or Spam, a blocked folder, a listed folder whose name has a control character, a flag other than `\Seen` and `\Flagged`, no flags given, or the settings recheck before a write) raises `RefusedError` with the policy's code. The guard completes that row with outcome `refused`, `allowed` 0, and the code in `reason`, so the activity feed shows a blocked move as a refusal, not a failure. For a move, `folder` is the destination as the IMAP server listed it, whether or not the move went ahead. A refusal without a valid code is stored as `error`, with a warning in `server.log`. The recheck runs once per call, before the first write, so a refused row never follows a partial change. `allowed` 0 means no change was made, not that no IMAP command ran: an in-tool refusal can come after the server listed or opened folders. Argument checks inside a tool, such as a `limit` that isn't a number, stay `error`; only the guard's argument check before the tool runs is logged as a `bad_argument` refusal.
- `reason` holds a refusal code such as `trash_or_spam`, never free text: lowercase letters and underscores, starting with a letter, at most 40 characters. Text from outside the server (caller, tool name, folder, subject, summary) is escaped and capped at 200, 100, 512, 200, and 200 characters, including the "..." that marks a cut.
- `is_write` is 1 for `create_draft`, `move_message`, `set_flags`, and reads with `mark_as_read: true`.
- Escaping covers backslashes too, so stored text can't imitate an escape, and text is cut between escapes, never inside one. Counts and durations are clamped to 0 through 2^63 - 1, so a huge number can't break a write. Any error while writing a call's row, including a wrong argument type, refuses the call; completing a row never raises.
- `folder` is stored only when the IMAP server listed or opened that folder for the call (a name the IMAP server rejected, such as one that doesn't exist, is never stored), and `summary` is built by the guard from a fixed set of named counts (such as "3 matches, 2 marked read"), never from message text. Tools fill both in through the call's `Audit`; the canary test covers them.

The heartbeat thread runs every 2 seconds, so an idle server still shows as alive. Each tick it re-reads the settings, writes its row, sends `tools/list_changed` when the allowed tools change (the callback runs on the heartbeat thread, so the server hands it to its event loop), and logs to `server.log` when the settings become invalid, paused, or valid again. Bridge reachability is a TCP connect to the IMAP port, not a login, at most every 10 seconds by the monotonic clock, only to a loopback address, and only when an account is set up and the settings are usable. A server removes its row when it stops cleanly and never writes it again after that; a reused pid gets the new start time. At startup, rows whose process is gone are removed. Two MCP clients each run their own server, so each has its own row. A failing tick is logged with its traceback once per kind of error, in `server.log` only (stderr gets a fixed line naming the error type), then at most every 5 minutes without one, and recovery is logged. A failed daily prune is logged and retried after 5 minutes, and the beat is still written.

While the certificate status is empty for the pin and address saved now (or Bridge has just become reachable again, or the server has just been resumed), the settings are usable and not paused, and the last reachability probe found Bridge listening, the heartbeat checks the certificate with `tls.check_pin`: `open_verified`, then close, sending nothing over TLS, with no login and no Keychain read. It runs on its own thread, one at a time, at most once a minute for the same pin and address apart from once each time Bridge comes back or the server resumes, and its result is recorded like a tool call's. A match is logged at info level; a mismatch is a warning on stderr and in `server.log`, with the fingerprints in `server.log` only; a check that fails before the certificate is logged once until its reason changes. It never stops the server, and tools still check the pin on every connection. See `decisions/0021-pin-check-at-start.md`.

The database is created with mode 0600 in the 0700 data folder, in WAL mode so the app can read while the server writes. The data folder must be a real folder, not a symlink, owned by the user. The database, `-wal`, and `-shm` files must be regular files owned by the user with no second name: a symlink, folder, FIFO, hard link, or another user's file is refused, never followed, and loose modes are tightened. These checks use `lstat` and `chmod` without following links and never open an existing file, because closing any descriptor on a file drops the process's SQLite locks on it. SQLite itself follows symlinks and Python can't tell it not to, so the server checks that the file's device and inode are the same just before and just after SQLite opens it. A same-user process that swaps the file in that instant isn't caught; it could equally edit the database directly, so this is hygiene rather than a boundary.

Opening runs under an exclusive lock on `.activity.db.lock` in the data folder, held for at most 10 seconds of waiting, so only one server at a time checks, sets aside, or creates the database. The schema is applied in one `BEGIN IMMEDIATE` transaction with `user_version` set last, so a crash leaves an empty database rather than a half-made one. The switch to WAL is retried while another process holds the database. Before each write, the server checks that `activity.db` is still the file it opened; if another server set it aside and started a new one, it opens the new one, so its calls stay where the app reads them. If an open fails, the log stays wanted and the next write tries again, so a passing problem doesn't refuse calls until restart. A row begun before a reopen is never completed afterwards, because in the new file its id belongs to another call; the server logs that instead. Calls begun but never finished are forgotten after 10,000.

A database is damaged when SQLite reports it corrupt or not a database, when `PRAGMA quick_check` fails at open, or when it says format 1 but its tables aren't the expected ones. A damaged database is renamed to `activity.db.damaged-<time>` (with its `-wal` and `-shm`) and a new one is started; only the newest 3 damaged copies are kept. A database with a different format version is not touched, and the server can't log calls, so it refuses them. Every failure while opening becomes one error, "the activity log can't be opened (cause)", and the server refuses calls. Damaged copies are recognized only by the time stamp the server gives them, so a file the user renamed is never deleted.

The log never stores message bodies, attachment contents, passwords, or the text of settings problems. Subjects are off by default (`activity.include_subjects`), because the activity log is readable by any process running as the user. Rows older than 30 days are pruned at startup and once a day, and at most 100,000 calls are kept. Past that, calls are removed least useful first, oldest first within each kind (`PRUNE_ORDER` in `activity.py`): refusals for coming too fast or too many at once, then allowed calls that touch no mail (`get_permissions`, `list_folders`), then other refusals, and only then calls that read or change mail. A caller can make the early kinds far faster and more cheaply, so this keeps a flood from pushing out the record of what it read. Evicting reads takes 100,000 more reads, each one logged.

The menu bar app (M2) treats `activity.db` as untrusted input, because any process running as the user can write it: it opens the file read-only, escapes text again before showing it, and keeps no long read transactions, which would stop WAL checkpoints.

`logs/server.log` is mode 0600, rotated at 1 MB with 3 old copies. It's opened with `O_NOFOLLOW` and checked on the open descriptor, and `logs/` must be a real folder. Several servers can share it: each write takes a lock on `logs/.server.log.lock`, reopens the file if another process rotated it, and checks its size at the end of the file, so rotation happens once and no lines are lost. A write waits at most half a second for the lock; after that it writes without rotating, so a stuck process can't stall tool calls. If `server.log` can't be used safely, the server still starts and logs only to stderr, saying why.

A failed reopen of `server.log` is retried on the next write. Until `setup_logging` runs, the package logger has a null handler, so Python's last-resort handler never prints its records to stderr; setting up logging adds the new handlers before removing the old ones for the same reason.

Nothing is ever written to stdout except the MCP protocol. Warnings also go to stderr, which MCP clients keep in their own logs, except detail that can quote a local file: the text of a settings problem and heartbeat tracebacks go only to `server.log`, and stderr gets a fixed line such as "Every tool refuses: the settings file is invalid." followed by where to see why (or how to set up, when the file is missing). A failed write to `server.log` puts one fixed line on stderr, never the record itself.

## 8. Menu bar app

Requires macOS 15 (`decisions/0011-minimum-macos-15.md`). Built in M2 except where marked M4 (`decisions/0014-m2-window-scope.md`).

### Status icon

The app reads `activity.db` and `settings.json` every second, so the icon is never more than a few seconds behind. A heartbeat row is fresh when its `last_seen` is within 10 seconds.

- Green: a fresh heartbeat, Bridge reachable, the certificate matched or not checked yet, settings valid and not paused, a profile other than `read_only`, and no refusal in the last 5 minutes
- Yellow: read-only profile, paused (`settings_state` is `paused`), or a call was refused in the last 5 minutes
- Red: no fresh heartbeat row (MCP client closed or server crashed), Bridge unreachable, certificate mismatch (`pin_ok` is 0), or a locked server (`settings_state` is `missing` or `invalid`, so every tool refuses)

Red wins over yellow. The icon has an accessibility label that says the color's meaning in words.

### Menu

A status line, Status and Activity, Pause or Resume, Settings (Command-Comma), and Quit.

### Windows

Two windows, from 0.3.1. **Status and Activity** shows what's happening, with no tabs: the status lines above the live feed. **Settings** holds everything the user can change or look up, in three tabs (Permissions, Remote, Account). It's titled "Settings" on every tab and reopens on the last one used, which is kept in the app's preferences, not in `settings.json`.

Status and Activity:

- **Status:** Bridge, server, MCP client, cert, permissions. Each with a plain-language fix when it's red. The Permissions line shows what local and remote callers can do now ("Local: Organize · Remote: Read only"), or only the profile when there's no `remote` section; its color, and the menu's one-line status, are about the profile alone. A certificate not checked yet says that the server checks it as soon as Bridge is open, unless paused, and that the app never does
- **Activity:** live feed from `activity.db`, rejected calls highlighted, with a filter to show only refusals. The newest 500 calls are kept in memory

Settings:

- **Permissions:** profile picker (with a note that it applies to local and remote callers), per-tool toggles under Custom, which folders the assistant can read (from M4: the `read` mode, and a sheet that lists Bridge's folders through `app folders` to tick; it warns about chosen folders Bridge no longer has and about Starred or labels in `only` mode, asks before any change that lets the assistant read more, and compares names by code point, as Python does), "Don't move mail into these folders" (`move.blocked_folders`, a list with + and -, Trash and Spam always on it, and a note that it doesn't stop reading; names compared as `policy.normalize_folder_name` compares them, kept in step by `shared/folder-names.json` and case-folding and unassigned-character tables generated from Python), kill switch (with a settings file that has a problem, Pause offers Repair, which runs `app repair` after asking; a build from source gives the `bridge-mail-mcp pause` command instead), subjects in the activity log, and Open at Login (off by default)
- **Remote (M3):** whether remote access is on, whether the HTTP server is running (a fresh heartbeat with transport `http`; "starting" for 20 seconds after the switch turns it on), the public URL, the last remote call (time, tool, caller; looked up once per log file, however old, then kept current from new calls), and requests refused for authentication (summed over running HTTP servers, capped at 1,000,000, a time in the future not shown). A **Remote access** switch and the remote ceiling picker, whose choices are "Same as Permissions tab" (`organize`, with what the profile allows now) and "Read only" (`read_only`), with a line saying what remote callers can do now. From M4, the public URL, issuer, allowed subjects (add and remove), and port are edited on the tab. Each is checked as the `settings remote` commands check it (`is_https_url`, 1024 to 65535, spaces around a subject dropped, the last subject kept while remote access is on), and saved through `SettingsStore.update`, which validates the whole file again. Saving the URL or port restarts a running remote server, since it reads them only at start. The switch registers the remote server with the runtime's `remote register` the first time it is turned on, when the app carries the server and uses the default data folder. The version of a running remote server comes from its heartbeat. The Status section gets a Remote line once the settings have a `remote` section; red while remote access is on and no HTTP server runs. The AI app line counts only stdio servers. While remote access is off or the settings can't be used, a fresh HTTP heartbeat gives a yellow "still running" line (not for 15 seconds after the app's own stop, while the last row ages out); with remote access on and the activity log unreadable, the line says the app can't tell. When the only running server is the HTTP one, the AI app line is grey rather than red, so remote-only use doesn't hide every other red line. The app reads only heartbeat rows seen up to 10 seconds ahead, so rows dated in the future can't push the real ones out of the read, and the newest remote call is looked up with the row checks in SQL, again after any read that brought 500 new calls. Refused requests don't change the icon, since anyone with the public address can cause them. The Activity feed marks remote calls with their caller and can show only remote calls
- **Account:** Bridge username, host, port, and connection security, read-only, with the `bridge-mail-mcp setup` command for changes. Replaced by Setup in M4
- **Setup (M4, replaces Account):** the server's version, the Bridge account and password, the certificate and its comparison with the exported one, a check of each part, adding the server to Claude Desktop or copying settings for another app, and repairing a damaged settings file. It opens by itself while nothing is set up
- **Other changes in M4:** the Remote tab's fields are editable, with buttons to register and remove the remote server; Permissions gets **Folders the assistant can read**; the menu shows a newer release and has **Check for Updates** (`decisions/0027-update-checks.md`); the AI app line is yellow while a running server is older than the installed one. No part of the app tells the user to run a command

### App rules

These describe the app as released. M4 changes four of them. The app also writes `runtime/` (`decisions/0023-app-carries-the-server.md`), and makes a Claude Desktop extension that Claude Desktop installs when the user confirms (`decisions/0030-claude-desktop-extension.md`). It also runs `bridge-mail-mcp app ...`, `remote register`, and, for a repair, `pause`, all from the runtime's fixed path (`decisions/0024-app-runs-server-commands.md`). It can create `settings.json`, always read-only. It makes one network request a day, to GitHub (`decisions/0027-update-checks.md`).

- The app never talks to IMAP or SMTP (hard rule 10). It never touches the Keychain or any MCP client config before M4. From M4, its Setup tab runs the server's `app` commands from the installed runtime for the password, the certificate, and the check, and its Save can create a missing `settings.json`, read-only (`decisions/0024-app-runs-server-commands.md`). Its only writes are to `settings.json`, and from M3 it runs `/bin/launchctl print`, `bootstrap`, or `bootout` with fixed arguments on the remote service's fixed label and plist path (`decisions/0019-app-starts-remote-service.md`), without a shell, with an empty environment and a 15-second limit. The switch does what `remote start` and `remote stop` do, in the same order (section 2), and refuses until the plist is a regular file the user owns and the remote setup is complete. A start that fails after the switch was put back also unloads the agent. With the settings missing or invalid, the Remote tab still offers to stop a registered server, and with remote access off it offers the same whenever an `http` heartbeat is fresh. The stop time that hides a server's last heartbeat for 15 seconds is set only when `bootout` worked, after a stop or a failed start. Every 10 seconds, in its own task so a slow launchctl can't hold up the status, and whether or not the plist still exists, the app runs `launchctl print` and reads `BRIDGE_MAIL_MCP_HOME` from the service's `environment` block, falling back to `inherited environment`; no other block counts. Output without an `environment` block leaves the last answer. When it names another folder than the app's, the Remote tab warns in every state that the app can't control that server and, after asking, runs the runtime's `remote unregister` then `remote register`, with no environment, so the default folder is registered. A build from source shows those commands instead. That value is launchctl output, so untrusted: compared after path standardizing and shown only through `DisplayText.clean`. The home folder comes from the user database (`getpwuid`), not `CFFIXED_USER_HOME`. A launchctl killed by a signal counts as not run, and one that ignores the 15-second limit's SIGTERM is killed after 2 more seconds. It never reads the plist's contents.
- Settings writes follow section 3: the writers' lock, atomic replace, mode 0600, validation before saving, the same `_about` note, `tools.download_attachment` dropped. The app refuses to edit a missing or invalid file and shows the command that fixes it (`bridge-mail-mcp setup` or `bridge-mail-mcp settings show`). It never creates the file.
- `activity.db` is untrusted input (section 7). The app opens it read-only, refuses a symlink or a file another user owns, reads formats 1 to 3, keeps read transactions short, and escapes and caps text again before showing it. With no server running, it reads the main file as unchanging, because a read-only connection can't create `-shm`. A certificate match is shown as not current while Bridge is unreachable. It reads only a file with the server's two tables and no views or triggers, with values capped at 64 KB and each read cut off after 2 seconds. Any running server's red result counts, including a server that says the settings are missing or invalid when the app's own read finds them valid.
- The app cannot restart the server directly. When the heartbeat goes stale, it offers to restart the MCP client (M4).
- Adding the server to an AI app (M4): the app never edits an MCP client's config file. For Claude Desktop it makes an extension holding only a manifest that starts `runtime/current/bin/python3` with fixed arguments, and opens it with Claude Desktop, which asks the user to confirm. Other apps get the same entry as settings to copy (`decisions/0030-claude-desktop-extension.md`).
- Not sandboxed (it needs Application Support, client configs, and process checks). No App Group, so anyone can build from source with their own signing team.
- Launch at login is opt-in, through `SMAppService`, on the Permissions tab.

## 9. Packaging and distribution

- From M4, the app carries Python, the packages, and the server, all signed, and copies them into `runtime/versions/<version>-<build>/` when it opens. `runtime/current` points at the version in use (`decisions/0023-app-carries-the-server.md`). The user installs nothing else, and putting the server in place needs no internet connection.
- `scripts/build-runtime.sh` builds that folder with a pinned `uv`, an exact Python version, and the hashes in `uv.lock`, and the release script puts it in the app at `Contents/Resources/runtime`. `scripts/test-runtime.sh` checks it works from a copy.
- The MCP client entry and the launchd agent both run `runtime/current/bin/python3 -I -B -m bridge_mail_mcp`.
- The app checks each copied file against `runtime.json` and runs the copy's `--version` before `current` changes. After an update it registers the remote server again from `current` and restarts it if it was loaded, unless the service uses another data folder.
- From 0.2.0, the app is attached to each GitHub release as a zip, signed with Developer ID and notarized, built by `scripts/release-app.sh` on the owner's Mac (`decisions/0015-signed-app-from-0-2-0.md`). No signing key or Apple credential is stored in CI.
- From M4: a signed, notarized disk image instead of the zip, for Apple silicon only, built by the same script (`decisions/0028-disk-image-apple-silicon.md`). From M5, CI builds it too. Homebrew cask after the first stable release.
- Minimum macOS version: 15 (`decisions/0011-minimum-macos-15.md`).

## 10. Testing

`docs/internal/testing.md` holds the full strategy. Summary:

- **Unit (Python):** settings parsing and fail-closed behavior, profile resolution, move blocking, flag filtering, MIME and header decoding, HTML to text, threading, draft building
- **Integration (Python, CI):** GreenMail in Docker with Trash, Spam, and Drafts folders. Covers every tool, every rejection path, and draft creation
- **Security invariants (Python, CI):** every tool passes through the guard; no delete or expunge route exists; random and corrupt settings make every tool refuse; a canary password and body never reach logs, the activity log, or error text; prompt-injection fixtures always come back inside the untrusted block; hostile MIME never crashes or hangs the server
- **Static checks (CI):** ruff with security rules, mypy strict, dependency audit, runtime license check (no GPL family), secret scanning, CodeQL
- **Unit (Swift):** settings read/write and validation against the shared vectors, the writers' lock and atomic save, activity log reading (both formats, hostile text), status derivation from heartbeat; config merge (including a config with other servers and odd formatting) from M4
- **Cross-check (CI):** the Python server validates settings files the Swift code wrote
- **Docs (CI):** markdown lint, link check, tool list in `docs/tools.md` matches registered tools, changelog updated
- **Manual pre-release checklist:** real Bridge, read-only then organize, cert re-pin, kill switch, client restart, a clean macOS user account following the README with no outside help

CI cannot run Bridge. The docs state what CI covers and what the manual checklist covers.

## 11. Decisions

### Decided

| Decision | Choice | Record |
|---|---|---|
| Final name | `bridge-mail-mcp` | `decisions/0001-name.md` |
| Python version | 3.13 | `decisions/0002-python-and-license.md` |
| License | MIT | `decisions/0002-python-and-license.md` |
| Vendor neutrality | LLM-agnostic, standard MCP only | `decisions/0003-llm-agnostic.md` |
| Cert pinning | Explicit at setup, never automatic | `decisions/0004-explicit-pinning.md` |
| Moving mail | UID MOVE only, never copy plus delete | `decisions/0005-move-only.md` |
| Remote access | M3: HTTP on loopback, tunnel, OAuth resource server, any OIDC provider | `decisions/0006-remote-access.md` |
| Subjects in activity log | Off by default | this section |
| HTML to text and dependency licenses | Python's built-in HTML parser; runtime dependencies permissive or MPL-2.0 only | `decisions/0007-html-to-text-and-licenses.md` |
| Bad or missing settings | Every tool refuses, rather than falling back to read-only | `decisions/0008-lock-on-bad-settings.md` |
| Activity log writes | Written before the tool runs; refuse the call if it can't be written. One heartbeat row per server process | `decisions/0009-log-before-acting.md` |
| Install screenshots | Text-only steps in 0.1.0; screenshots added in M4 with the app-based guide | `decisions/0010-screenshots-from-m4.md` |
| Minimum macOS | 15, for the menu bar app | `decisions/0011-minimum-macos-15.md` |
| App settings writes | Native Swift parser and validator, kept in step with Python by shared test vectors | `decisions/0012-swift-settings-writer.md` |
| Certificate status for the app | Server records the last pin check in its heartbeat; `activity.db` format 2 | `decisions/0013-pin-status-in-heartbeat.md` |
| M2 window scope | Status, Activity, Permissions; Account read-only; Account editing and Setup in M4 | `decisions/0014-m2-window-scope.md` |
| App distribution from 0.2.0 | Developer ID signed and notarized zip on GitHub Releases, built on the owner's Mac; disk image from 0.4.0, CI build in M5 | `decisions/0015-signed-app-from-0-2-0.md` |
| Remote OAuth client registration | The identity provider handles it; the server never registers clients; docs default to pre-registered | `decisions/0016-oauth-client-registration.md` |
| Worked example identity provider | Auth0, documented in full | `decisions/0017-auth0-worked-example.md` |
| Remote ceiling and scopes | Local settings, `remote.max_profile`, and `mail:read` / `mail:organize` scopes must all allow a remote call | `decisions/0018-remote-ceiling-and-scopes.md` |
| Running the remote service | CLI writes the launchd plist; app and CLI turn it on and off | `decisions/0019-app-starts-remote-service.md` |
| Rejected remote requests | Counted in the heartbeat, `activity.db` format 3, no token contents | `decisions/0020-rejected-requests-in-heartbeat.md` |
| Certificate check at start | The heartbeat checks the certificate (TLS, compare, close; no login) while the status is unknown and Bridge answers | `decisions/0021-pin-check-at-start.md` |
| Changing drafts | No delete or Trash for drafts; the tool description and result tell the assistant to show the text before saving and to name the older draft for the user to delete | `decisions/0022-draft-guidance.md` |
| Packaging | The app carries the server and installs one shared copy, used locally and remotely | `decisions/0023-app-carries-the-server.md` |
| Setup from the app | The app runs server commands; the password goes through a pipe | `decisions/0024-app-runs-server-commands.md` |
| Certificate in the app | Compared with the copy Bridge exports; trusted only on the user's click | `decisions/0025-compare-certificate-in-app.md` |
| Adding to Claude Desktop | An extension the user confirms; the config file is never edited | `decisions/0030-claude-desktop-extension.md` |
| Updates | A daily check that can be switched off; the user downloads the new app | `decisions/0027-update-checks.md` |
| Release format from 0.4.0 | Disk image, Apple silicon only | `decisions/0028-disk-image-apple-silicon.md` |
| Private folders | The user chooses which folders are readable; settings format 3 | `decisions/0029-private-folders.md` |
| Checks that need a Mac | `scripts/check-mac.sh` on the owner's Mac posts the required `mac (local)` check; GitHub's macOS jobs run only by hand | `decisions/0031-mac-checks-run-locally.md` |
| Tools need the app | Every tool refuses while the menu bar app isn't running; the app holds a lock on `app.lock` that the server checks before each call | `decisions/0032-tools-need-the-app.md` |

### Open

| Decision | Options | Notes |
|---|---|---|
| Send to self | Build or skip | Allowlist of the user's own addresses, enforced in Python, off by default. Lets the assistant email the user a summary |
| Optional high-risk tools | Never, or later behind a hardware-gated tier | Not for v1. Some users may want delete or send. If built: enabling them requires settings signed by the app with a Secure Enclave key that needs Touch ID, and the server refuses every tool on a missing or bad signature, so a hand-edited file or a computer-use click cannot turn them on. Delete would mean move to Trash, never EXPUNGE; send would have an allowlist, a daily cap, and a delayed send the user can cancel. Possibly a separate install option so default installs never contain the code. Does not address the Bridge password exposure in section 6 |

## 12. Documentation set

User-facing, in `docs/` unless noted:

- `README.md` (repo root): what it does, what it can't do, a 60-second overview, link to install. The threat model summary appears here, not buried
- `install.md`: from "I have a Mac and a Proton plan" to "my assistant listed my folders," with screenshots of every Bridge and app screen involved (from M4; 0.1.0 is text-only, see `decisions/0010-screenshots-from-m4.md`)
- `configuration.md`: every setting, its default, and what it changes
- `remote.md` (from M3): remote access, the Auth0 walkthrough, Cloudflare Tunnel and Tailscale Funnel, and connecting a client
- `app.md` (from M2): the menu bar app, every section of its windows, what each icon color means, and every message it shows
- `tools.md`: every tool, its inputs, its outputs, which profile allows it
- `threat-model.md`: section 6 expanded
- `troubleshooting.md`: every error message the server or app can produce, with its fix
- `CHANGELOG.md`, `SECURITY.md` (repo root)

Internal, in `docs/internal/`:

- `SPEC.md`: this file
- `architecture.md`: process diagram, shared state, why Swift stays out of the data path, transports
- `development.md`: building from source with your own signing team, running tests, the branch and PR workflow
- `testing.md`: test strategy and the manual checklist
- `security-review.md`: sensitive paths and the review checklist
- `releasing.md`: the release process
- `decisions/`: one short record per decision

## 13. Milestones

Each milestone ends with a release: M1 is `0.1.0`, M2 `0.2.0`, M3 `0.3.0`, M4 `0.4.0`, M5 `1.0.0`.

### M1: Python server, working in an MCP client over stdio

Done when:

- All section 4 tools exist (except `download_attachment`, which may wait) with section 4 and 5 rules enforced
- Settings load, reload on change, and fail closed; kill switch works
- Keychain credential and pinned TLS work against a real Bridge
- Activity log and heartbeat write correctly
- Unit, security invariant, and GreenMail integration tests pass in CI
- Manual setup works with MCP Inspector and with Claude Desktop; the assistant can list folders and create a draft
- `install.md` has a working manual-install path, `tools.md` and `configuration.md` are complete, and `threat-model.md` covers section 6
- `v0.1.0` released following `docs/internal/releasing.md`

### M2: Menu bar app

Done when:

- Status icon and window reflect real state within 5 seconds
- Profile, toggles, blocked folders, and kill switch write valid settings and take effect on the next tool call
- Activity feed shows calls and rejections
- The status shows a certificate mismatch, from the server's heartbeat
- Swift tests pass in CI; `architecture.md` complete
- `docs/app.md` covers every part of the app and `troubleshooting.md` every message it shows
- `v0.2.0` released following `docs/internal/releasing.md`, with the app attached as a signed, notarized zip that opens on a Mac that never built it

### M3: Remote access

Done when:

- Streamable HTTP transport listens on `127.0.0.1` only, run by a launchd agent
- The server behaves as an OAuth resource server under the MCP authorization spec: protected resource metadata, `401` with `WWW-Authenticate`, token checks for signature, issuer, audience, expiry, and subject allowlist
- Works with any standards-compliant OIDC provider by configuration; the docs walk through one example
- `remote.max_profile` caps remote callers, default `read_only`
- Docs for Cloudflare Tunnel and Tailscale Funnel; `threat-model.md` covers the identity provider, tunnel provider, and token theft
- The menu bar app shows remote status and the last remote call
- An independent security review of the remote and auth code is done and its findings resolved

### M4: Packaging and setup

Done when:

- A clean Mac with no Python and no Homebrew goes from disk image to working tools using only the app's Setup screen
- The local and remote servers run from one shared copy, and updating the app updates both
- The app says when a new release exists and when a running server is out of date
- The user can choose which folders the assistant can read, enforced in every tool
- The app never sends the user to Terminal
- MCP client config merge is backed up, preserves other servers, and is tested
- Account editing, the Bridge password, and cert re-pin work from the app
- `install.md` rewritten around the app; screenshots current

### M5: Release

Done when:

- The signed and notarized disk image also builds in CI
- `troubleshooting.md` covers every error string in both codebases
- A person who has never seen the project installs it from the README alone, and every place they got stuck has been fixed in the docs or the product
- v1.0.0 tagged, CHANGELOG written
