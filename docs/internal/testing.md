# Testing

This project reads people's email, so tests carry as much weight as features. This page says what each layer proves and what CI can't cover.

## Layers

### Unit tests (`server/tests/unit/`)

Settings, profiles, policy, MIME decoding, HTML to text, threading, and draft building.

Coverage gates, enforced by `scripts/check-mac.sh` for every PR and by the manual `python` run on GitHub (coverage is opt-in in a plain `pytest` run, so partial runs aren't failed by the gate):

- 100% branch coverage on `settings.py` and `policy.py` (since step 3), `activity.py` (since step 4), `tls.py`, `keychain.py`, and `setup_flow.py` (since step 5), `app_commands.py` (since M4), and `server.py`, the guard and MCP layer (since step 8). These are measured by the unit tests alone.
- 90% coverage overall, measured on the unit and integration runs combined (by `scripts/check-mac.sh`, and by the `coverage` job in a manual run), because the IMAP code is mostly exercised against GreenMail

### Swift tests (`app/Tests/BridgeMailCoreTests/`)

Swift Testing, run by `xcodebuild test` in `scripts/check-mac.sh` and the manual `swift` workflow. They test `BridgeMailCore` without starting the app.

- Settings parser: syntax errors at the line and column Python reports, `NaN` and `Infinity`, integers over 4,300 digits, nesting far past the limit without overflowing the stack, surrogate pairs, and duplicate names compared by code point (`StrictJSONTests.swift`)
- Settings file and store: missing and unreadable files, never creating a file, leaving an invalid file alone, mode 0600, no temp file left behind, refusing a change that breaks a rule or throws, waiting for and then giving up on another writer's lock, and refusing a linked or shared folder and a linked lock file (`SettingsStoreTests.swift`)
- Activity reader: databases made from `shared/activity.sql` and the 0.1.0 schema, read while a server holds them, after it stopped, and as a crashed server left them; a newer format; a log being created; new and refreshed calls and the 500 limit; refusals inside the 5-minute window only; a linked, hard-linked, or folder log and a linked `-wal` never opened; a damaged file; paths with spaces and `%`; and a hostile file with no column types, where bidi controls and NULs are escaped, long text capped, and rows of the wrong type dropped (`ActivityReaderTests.swift`)
- Blocked folders: every case in `shared/folder-names.json` and the server's whole case-folding table, characters the server's Unicode doesn't know, names with an empty part, invisible characters shown as escapes, plus each rule for adding and removing (`BlockedFoldersTests.swift`). The Python side checks the same file and that the app's tables are Python's (`tests/unit/test_folder_names.py`)
- Settings saves: 40 saves at once, before any lock file exists, all land (`SettingsStoreTests.swift`)
- App model: reading both files, saving a change and showing it at once, blocking by the server's rules, a failed Pause giving the Terminal command, and never creating a missing file (`AppModelTests.swift`)
- Status: every rule in SPEC section 8 as a table of cases, including red over yellow, stale and future heartbeats, several servers, and a certificate match while Bridge is unreachable; the feed's merging, 500 limit, and restart on a replaced log (`StatusModelTests.swift`)
- Putting the server in place: a fresh install with private folders and no data folder yet, the same build not copied twice, an update keeping `previous`, older versions removed unless a running server reports them, a newer installed version left alone, a changed, extra, or missing file, a link out of the runtime, a writable file, a server that doesn't start or reports another version, a hostile `runtime.json`, `current` or the folder replaced by something else, leftovers from a stopped copy, the quarantine flag removed, and the remote server registered again only when it should be (`RuntimeInstallerTests.swift`)
- Setup: the commands' exact arguments and environment, the password only on standard input, the exported file only on standard input and capped, Trust sending the fingerprint shown, refusals, garbled answers, a check that finds a problem read as a report, standard input closed after writing and no SIGPIPE from a program that exits early, a first Save creating a read-only file in a private folder, and every rule for when Save needs the password or Trust may be offered (`SetupTests.swift`)
- The activity dot: only a call newer than any seen before lights it, for 3 seconds, including the first call after an empty log; calls already in the log at launch, an empty read of a replaced log, a new log starting its ids again, and a clock set back don't (`ActivityPulseTests.swift`). How the dot looks was checked by rendering it on light and dark menu bars
- Remote setup and Repair: the Remote tab's address, issuer, port, and subject changes refuse what the server refuses and save the rest, the first value makes the `remote` section, the last subject stays while remote access is on, a new port restarts a running remote server only while remote access is on, a Pause the app can't save is done through the server, a failed Pause on a file with a problem points at Repair, subjects compare by code point, Repair reports the backup by name only, treats a name it wouldn't make as unreadable, and says what it reset or why it failed (`RemoteEditTests.swift`). Registering runs the runtime's own `remote register`, after `remote unregister` when asked, only with the server in place and the default folder (`RuntimeInstallerTests.swift`). `app repair` backs up and replaces an invalid file keeping its account, only pauses a valid one, creates a missing one, and changes nothing when the backup or save fails (`test_app_commands.py`). Not checked by eye: how the Remote tab's fields look
- The app lock: the app makes `app.lock` private, holds it, refuses a link, folder, or hard link in its place, lets a second copy take it only after the first lets go, takes it again if the file is removed or replaced while held, and shows a red line when it can't hold it (`AppPresenceTests.swift`). On the server, a missing, free, or odd file means closed, a lock held by another process means open and goes when that process ends, asking never takes the lock (`test_paths.py`), every tool and every transport refuses while closed, settings problems and the pause are named first, a change is stopped if the app closes mid-call (`test_server.py`, `test_policy.py`, `test_remote_policy.py`), the client is told the tool list changed when the app opens or closes (`test_activity.py`), and the real server refuses, then works, then refuses as the lock comes and goes (`test_serve.py`). Every other test runs as though the app is open (`conftest.py`)
- Private folder picker: names compare by code point, INBOX in ASCII case only in `only` mode, a hidden folder covers the folders inside it and other spellings of it, chosen folders Bridge no longer lists are found, a change that unhides or newly allows a folder counts as reading more, leaving "all folders" never does, switching modes keeps both lists, "all folders" with no `read` section writes nothing, saving changes only the chosen list, a list over 200 isn't saved, hidden names compare part by part by code point (a pair Swift calls equal and Python doesn't stays apart), a name with a character the server doesn't know matches only exactly, a mode changed meanwhile isn't overwritten, and `app folders` answers are checked field by field (`PrivateFoldersTests.swift`). `app folders` lists every folder with what each mode does, works while paused, stops at 2,000 or before 64 KiB of answer and says so, says so when it leaves out a name that isn't text, and refuses without a pin, an account, Bridge, or the password (`test_app_commands.py`); against GreenMail it lists private folders to the user and logs nothing (`test_private_folders.py`). Not checked by eye: how the sheet looks
- Updates: only three plain numbers are a version (a sign, a suffix, other digits, or a long string are refused), versions compare as numbers, GitHub's answer is refused when it is too big, not JSON, a draft or pre-release, or has no plain tag; the release link is built by the app; the daily schedule, including a clock set back; a failed check keeps the last answer; and the AI app line is yellow only for a running stdio server older than the installed version (`UpdateTests.swift`). The real request to GitHub and the Restart Claude Desktop button are checked by hand
- AI app: the copied settings and the extension name only the runtime's Python and fixed arguments, a data folder only when it isn't the default, the extension is a zip with the manifest at its top level in a private folder, and a build without a server offers nothing (`ClientConfigTests.swift`). Claude Desktop installing the extension was tested by hand (decision 0030)
- Setup against the real server and GreenMail, run by hand, not in CI: start GreenMail as for the integration tests, build a runtime, then run the tests with `TEST_RUNNER_BRIDGE_MAIL_MCP_E2E_PYTHON=<runtime>/bin/python3` set. It saves the account, stores GreenMail's synthetic password under its own Keychain service name (removed afterwards), compares and trusts GreenMail's certificate, checks a login, and refuses a private key and a wrong password (`SetupEndToEndTests.swift`)
- What callers can do, in words: the Permissions line and the remote limit's text for every profile and limit, paused, remote access off, and no `remote` section (`CallerAccessTests.swift`)
- Every refusal code the server can store has words in the app, and the app lists no others (`server/tests/unit/test_refusal_codes_in_app.py`)

### Integration tests (`server/tests/integration/`, marker `integration`)

GreenMail in Docker with Trash, Spam, Drafts, and synthetic fixture messages. Covers every tool and every rejection path:

- Trash, Spam, special-use match, user-blocked folder
- `\Deleted`, `\Draft`, and custom keywords in `set_flags`
- Wrong profile, kill switch, invalid settings
- Stale `uidvalidity`, missing folder, missing message
- Reading without `mark_as_read` never sets `\Seen`
- `mark_as_read: true` sets `\Seen` when `set_flags` is allowed, and is refused with nothing read or changed when it isn't
- Private folders (`tests/integration/test_private_folders.py`): a canary message in a private folder, a folder inside it, All Mail, Starred, and a label, in both restricted modes, over stdio and HTTP. Every tool and every argument that names a folder or a message is tried, including other spellings of the private names. Each gets the same answer as a missing folder; the canary's body, subject, and sender never appear in a result, a log record, or the data folder; the private folders aren't named; and the private messages keep their place and flags. The same mailbox with no `read` section shows them, so the test proves the check, not the seed

GreenMail only offers implicit TLS, so CI tests `imap_security: ssl` with a pinned GreenMail certificate. Logging in over STARTTLS is unit-tested against the fake Bridge (`tests/fakebridge.py`, `imap=True`), and against real Bridge in the manual checklist.

Write tools (step 7, `tests/integration/test_write_tools.py`, a fresh mailbox per test): adding and removing `\Seen` and `\Flagged`; refusing `\Deleted`, `\Draft`, other system flags, and keywords; missing and stale references; moves to a folder and back to INBOX in any case; refusing Trash and Spam by name and by role, blocked folders and their children, missing and same folders, control characters, mixed folders, and a server without MOVE; new, reply, and forward drafts, checked as saved bytes; marking read from `read_message` and `read_thread`; and a pause between reading and marking. Every refusal is checked with a separate connection to have changed nothing in any folder.

Read tools covered so far (step 6, `tests/integration/test_read_tools.py`): folder listing and counts, newest-first listing with clamped limits, every search field, peeking (flags checked with a separate connection), HTML to text, attachment lists, body truncation, stale references, missing folders and messages, threads across INBOX, Sent, and All Mail with one copy of each message, and the pin and login checks.

### Security invariant tests (`server/tests/security/`)

These protect the hard rules in CLAUDE.md. A failure here blocks a merge with no exceptions.

| Test | Hard rule |
|---|---|
| `serve` as a real child process: both protocol versions, the tool list, refusals, the activity row, list-change notices on the handshake connection and on `subscriptions/listen`, and SIGTERM with stdin still open stops it within seconds and removes its heartbeat row (`tests/unit/test_serve.py`, `tests/unit/test_server.py`) | 5 |
| Every registered tool is wrapped by the guard: tool handlers are called only from `Guard._call`, reached only from `Guard.run`; no other module imports a handler or calls `tools.<handler>`; the MCP layer reaches tools only through `Guard.run`; the server answers only `tools/list`, `tools/call`, `subscriptions/listen`, `server/discover`, and `ping` (`tests/security/test_guard_routing.py`). Through the guard, a missing, bad, or paused settings file, a write tool under `read_only`, an unknown argument, and random settings bytes never reach any tool, read or write (`tests/unit/test_server.py`, with Hypothesis) | 4, 5 |
| The IMAP wrapper exposes no method that deletes, expunges, or sets `\Deleted`; a source scan finds `EXPUNGE` and `\Deleted` only in rejection lists | 1 |
| Property-based (Hypothesis): random bytes, random JSON, plausible but wrong documents, and truncated files make every tool refuse, never enable an unshipped tool, and a valid `kill_switch: true` refuses everything. Valid documents with zero or one mutation are judged by a hand-written validity check (not the code under test): only those it calls valid may allow any tool, and the test asserts both kinds occur (`tests/security/test_settings_fail_closed.py`) | 5 |
| Hostile nesting inside otherwise valid JSON locks the server, and `pause` and `settings show` still work | 5 |
| Shared settings vectors: every file in `shared/settings-vectors/` gets the verdict `expected.json` records, with the same kind of problem and the same location (line and column, duplicate lines, or setting paths and rules), and every file has an entry. The Swift app runs the same files, so the two settings readers can't drift apart (`tests/unit/test_settings_vectors.py`, `app/Tests/BridgeMailCoreTests/SettingsVectorTests.swift`, decision 0012) | 5 |
| The server accepts what the app writes: in `scripts/check-mac.sh` and the manual `swift` workflow, the Swift tests save settings with unusual text (accents written two ways, emoji, quotes, tabs, bidi controls), and the server must read each file as valid and as exactly the bytes it would write itself. The app's message for every invalid vector must be the server's, word for word. The step fails if the app wrote nothing (`server/tests/unit/test_swift_written_settings.py`, skipped without `BRIDGE_MAIL_MCP_SWIFT_OUTPUT`) | 4, 5 |
| The app and server agree on blocked folders: both check `shared/folder-names.json`, the app's case folding and unassigned-character tables are generated from the server's Python and checked against it, and the app refuses names it can't be sure to compare as the server does, so it never shows a folder as blocked or Trash when the server disagrees (`tests/unit/test_folder_names.py`, `app/Tests/BridgeMailCoreTests/BlockedFoldersTests.swift`) | 3 |
| The app never creates or changes a missing or invalid settings file, saves only the one setting the user changed onto the file as it is on disk, and a failed Pause gives the Terminal command (`app/Tests/BridgeMailCoreTests/AppModelTests.swift`, `SettingsStoreTests.swift`) | 5, 6 |
| A missing or invalid settings file makes every tool refuse, and never serves the last good settings. `LoadedSettings` can't be built with a problem and no lock | 5, 6 |
| No settings command except `pause` creates a file, so none can unlock a missing-file server | 5 |
| The guard logs the settings problem to `server.log` only, once per problem, never in a tool result, because it can echo file content. An unexpected error in the policy check, the opener, the tool, the summary, the JSON encoding, or the settings read for the tool list returns a fixed sentence, logs only the error's type and frames, and still completes a begun row; a lone surrogate in a result doesn't stop the server; client-chosen tool names never reach `server.log`; `mark_as_read` values other than true and false are refused (`tests/unit/test_server.py`) | 5, 9 |
| The activity log stores only bounded, escaped text; refusals only as codes; subjects only when turned on; and the `calls` table has no column for content (`tests/security/test_activity_privacy.py`) | 7, 9 |
| A call whose activity row can't be written is refused before the tool runs, and a server whose log couldn't open at start refuses every call (`tests/unit/test_server.py`) | 5 |
| The file-safety helpers refuse symlinks, folders, FIFOs, hard links, and other users' files without following or changing them, and never open an existing file, so SQLite's locks survive (checked with a second process) (`tests/unit/test_paths.py`). The activity log refuses a symlinked `activity.db` and tightens loose `-wal` and `-shm` (`tests/unit/test_activity.py`); a symlinked `server.log` or `logs` folder falls back to stderr without writing through it (`tests/unit/test_logs.py`) | 7 |
| Real separate processes: six servers creating one log at once, and six starting on a damaged log, all write their row and set it aside exactly once; a server whose log was replaced follows the new file and never completes an old row in it, and a failed open or reopen is retried on the next call; four processes writing one rotating `server.log` lose no lines and keep every file under the size limit (`tests/unit/test_activity.py`, `tests/unit/test_logs.py`) | 5 |
| Every failure while opening the activity log, including damage behind a valid header and a half-made schema, ends as `ActivityError`, so the guard refuses; the schema is all or nothing (`tests/unit/test_activity.py`) | 5 |
| Format 2: a real 0.1.0 log is upgraded in place with its rows kept; a failed upgrade leaves format 1; a format 1 or 2 file with other tables is set aside; any other format is refused. The certificate status comes from real connections and the heartbeat's own check (one that never reached the certificate changes nothing), counts only against the pin saved now, and shows a missing or unusable pin as a failure without connecting. The heartbeat checks only while the status is unknown, the settings are usable and not paused, and Bridge answers; one check at a time, once a minute at most; a failed check never stops a beat (`tests/unit/test_activity.py`, `tests/unit/test_tls.py`, `tests/integration/test_pin_check_at_start.py`, decisions 0013 and 0021) | 5, 8 |
| The settings problem text and heartbeat tracebacks go to `server.log` only; stderr, which the MCP client keeps, gets a fixed line, a failed `server.log` write reports a fixed line, never the record, and nothing reaches stderr before logging is set up (checked in a fresh process) (`tests/unit/test_activity.py`, `tests/unit/test_logs.py`) | 9 |
| `folder` in `activity.db` is only ever a folder name the IMAP server listed or opened, never a name the IMAP server rejected, and `summary` is built from a fixed set of counts only (`tests/unit/test_server.py`, `tests/integration/test_canary.py`) | 7, 9 |
| A rule that refuses inside a tool (Trash or Spam by role or name, a blocked folder, `\Deleted` and other flags, no flags, the settings recheck) is logged as `refused` with its code and `allowed` 0, through the guard and against GreenMail; a refusal without a valid code is stored as `error` (`tests/unit/test_tools.py`, `tests/unit/test_activity.py`, `tests/unit/test_server.py`, `tests/integration/test_canary.py`) | 3, 4 |
| Private folders: no tool opens, counts, lists, or writes to a private folder; a private folder answers like a missing one; repair never makes one readable (`tests/unit/test_policy.py`, `tests/unit/test_imap.py`, `tests/unit/test_settings.py`, `tests/integration/test_private_folders.py`) | 4, 5, 9 |
| Canary: every tool runs through the MCP layer and the guard against GreenMail with logging at DEBUG, including refusals and errors; the password, five message bodies, four subjects, and the text the assistant searched for and wrote into drafts never appear in any file in the data folder (`server.log`, `activity.db` and its WAL), in any log record, or in any error text (`tests/integration/test_canary.py`) | 7, 9 |
| A pin mismatch stops the connection before LOGIN is sent, over SSL and STARTTLS; a wrong password gives a plain error that keeps no server reply; connections come only from `tls.open_verified` (`tests/unit/test_imap.py`, `tests/security/test_imap_read_only.py`, `tests/integration/test_read_tools.py`) | 8 |
| With every logger at DEBUG, reading mail and a failed login log neither the password nor message text (`tests/integration/test_no_leaks.py`) | 7, 9 |
| Only `imap.py` talks IMAP; it calls no delete, expunge, close, copy, or replace-flags method; each write command (add and remove flags, move, append) appears in exactly one Mailbox method, and each of those is called only by its own tool; `store_flags` checks the flags again before sending; only `select_at` opens a folder for writing; every body fetch is `BODY.PEEK` (`tests/security/test_imap_read_only.py`, `tests/unit/test_imap.py`) | 1, 3, 4 |
| `set_flags` never sends `\Deleted`, `\Draft`, or any keyword, in any case; `move_message` refuses Trash and Spam by name and role, never copies and deletes, and changes nothing when it refuses (`tests/integration/test_write_tools.py`) | 1, 3 |
| Draft addresses go through the strict header parser and must be one address each; no assistant text or quoted email text can add a header or recipient; the draft's Message-ID never uses the Mac's host name (`tests/unit/test_drafts.py`, with Hypothesis) | 2, 9 |
| `store_password` takes no password and puts `-w` last; only `keychain.py` runs `security`; setup never reads the password; `Secret` never prints itself; Keychain errors and timeouts never carry the password; the app's password reaches `security -i` only on standard input, never in arguments, the environment, an answer, or a log, and a line `security` would cut is refused (`tests/security/test_credentials_and_pinning.py`, `tests/unit/test_keychain.py`, `tests/unit/test_app_commands.py`, using a fake `security` script, never the real Keychain) | 7 |
| A pin is saved only after `yes` in setup or after `app trust` finds the fingerprint the user was shown; declining or a changed certificate saves nothing; one place makes the unverified TLS context; reading or checking the certificate never logs in, sends only `STARTTLS` before TLS and nothing after it, never reads the Keychain, contacts only loopback, and refuses data injected before the handshake (`tests/security/test_credentials_and_pinning.py`, `tests/unit/test_tls.py`, `tests/unit/test_setup_flow.py`, `tests/unit/test_app_commands.py`, against a fake Bridge in `tests/fakebridge.py` with a certificate made by `openssl` at test time) | 8 |
| Prompt-injection fixtures always come back inside the untrusted block and never change settings or behavior | 9 |
| Hostile MIME (bad encodings, huge headers, deep nesting, malformed boundaries) never crashes or hangs the server (Hypothesis, with timeouts; `tests/unit/test_mime.py`) | 9 |
| `imap_host` values that aren't loopback fail validation | 7 |
| `mark_as_read: true` is refused with zero IMAP commands under `read_only`, under `custom` without `set_flags`, and with missing or invalid settings; the settings-problem message wins over the kill switch, which wins over the permission message | 4, 5 |
| `mark_as_read` rejects non-boolean values such as `"true"` and `1` | 5 |
| Peeks select folders with EXAMINE and fetch with BODY.PEEK; marking uses the same STORE path as `set_flags` | 4 |
| A kill switch turned on between fetch and STORE results in nothing marked | 5 |
| A body containing a literal closing marker, in any case or spacing, written with full-width look-alikes, or split by invisible characters (zero-width space, soft hyphen, word joiner), can't end the untrusted block early; the same check runs on subjects, addresses, and file names (`tests/unit/test_tools.py`, and a prompt-injection fixture in `tests/integration/test_read_tools.py`) | 9 |
| Hostile mail can't crash or stall a read: unusable charsets, too many nested parts, a parser failure, a long run of spaces, a huge header, and a long whitespace run before a marker all return quickly with a result; one unreadable message in a thread doesn't fail the thread (`tests/unit/test_mime.py`, `tests/unit/test_tools.py`) | 9 |
| Search values are always sent as IMAP literals, so `{100}`, brackets, and wildcards are searched for, never read as command syntax; the username is sent quoted (`tests/unit/test_imap.py`, `tests/integration/test_read_tools.py`) | 9 |
| imap.py calls only an allowlist of client methods, never raw imaplib commands; no other module touches the client; every IMAP connection is one of the two pinned classes (`tests/security/test_imap_read_only.py`) | 1, 8 |
| The password never appears in the argv of any process the server or CLI starts | 7 |

### Server runtime (from 0.4.0)

The `runtime` workflow builds the runtime the app carries with `scripts/build-runtime.sh --adhoc` and checks it with `scripts/test-runtime.sh`: every file matches `runtime.json`, every program file is arm64 and signed, and, copied under a fresh home behind a `current` link with an empty environment, the server reports its version, answers an MCP handshake, lists its tools, answers an app command in JSON, and changes nothing in its own folder. `scripts/check-mac.sh` runs the same build and test on every PR, and the workflow runs by hand on a clean machine before a release. Nothing checks the pinned downloads while the repo is quiet; the next PR or release does. A release build signs with the owner's certificate and the hardened runtime instead; check it by hand with the same script before a release. Python's `readline` in the runtime uses editline (BSD), not GNU readline.

### Static checks

- ruff, including the bandit security rules (`S`)
- mypy in strict mode
- `pip-audit` against the locked runtime dependencies
- License check: CI fails if any runtime dependency's license is not on the allowlist (MIT, BSD, Apache, ISC, PSF, MPL-2.0), including unknown or missing licenses
- Weekly scheduled runs of the audit and a full-history secret scan, so new advisories and newer secret rules are caught while the repo is quiet
- gitleaks secret scan, in CI and as a pre-commit hook
- CodeQL
- Dependabot for Python packages and GitHub Actions, monthly, one grouped PR each. Actions are pinned by commit SHA.

### Docs checks

- markdownlint and a link check on every Markdown file
- `docs/tools.md` lists exactly the tools the server registers
- `CHANGELOG.md` changed, unless the PR has the `no-changelog` label

## What CI can't cover

CI can't run Proton Mail Bridge. The manual checklist covers Bridge-specific behavior.

## Manual checklist

Run before every release, with the owner present.

1. Fresh data folder. `setup` against real Bridge with STARTTLS: password stored in Keychain, fingerprint shown, pin saved with mode 0600.
2. `check` reports every line OK.
3. MCP Inspector: tools list matches the read-only profile; `list_folders`, `search`, `read_message` work; the message read stays unread in Proton Mail; `read_message` with `mark_as_read: true` is refused.
4. Claude Desktop (or the client under test): the assistant lists folders.
5. Kill switch on: every tool refuses. Off: tools work again without a restart.
6. Profile change takes effect on the next call without a restart.
7. Only with the owner's go-ahead at that moment: `organize` profile, create one draft, confirm it appears in Proton Mail's Drafts and was not sent.
8. Only with the owner's go-ahead: move one message into a `Labels/` folder and confirm Bridge adds a label rather than moving it. Record the result in `docs/tools.md`.
9. Re-pin: replace the pin file with a different certificate, confirm the app's Certificate line turns red within a few seconds without any tool call and the server refuses, run `setup --repin`, confirm the line turns green on its own and the server recovers. Also start the AI app with Bridge closed, then open Bridge: the line goes from **Not checked yet** to a match without any tool call.
10. Install docs: confirm the Bridge and Claude Desktop screens named in `install.md` match current versions, and that Bridge can still export its certificate so users can compare fingerprints. From M4, add or update screenshots (SPEC section 12; see `decisions/0010-screenshots-from-m4.md`).
11. `activity.db` shows the calls with `transport = stdio` and a fresh heartbeat; no subjects unless enabled.
12. Menu bar app, with the AI app open: the icon turns green within 5 seconds; quit the AI app and it turns red within 10 seconds, with "No AI app is running bridge-mail-mcp". VoiceOver reads the icon's meaning.
13. Menu bar app: the menu opens Status and Activity, and Settings by click and by Command-Comma. Pause from the menu, and the next call refuses with "paused"; Resume, and it works. Switch the profile in Settings > Permissions, and the next call obeys it without a restart.
14. Menu bar app: add a folder to "Don't move mail into these folders" with **+**, and a move into it shows as a highlighted refusal in Status and Activity with its reason. Remove it with **-**, add it again, and remove it with the Delete key. Adding `trash` or the same folder in other capitals is refused with its message.
15. Menu bar app: edit `settings.json` by hand into an invalid file. The icon turns red, Permissions shows the problem and the commands, and Pause shows the Terminal command. While that alert is open, the menu's Pause can still be chosen.
16. Menu bar app: Open at Login on, in Settings > Permissions, log out and in, the app starts; off again. Turn it off in System Settings while the Settings window is open, and the switch shows it when you return to the app.

### Remote access (from 0.3.0)

Follow `docs/remote.md` word for word, as a new user would, and fix the guide wherever it differs from what you see. Use the read-only profile against the real mailbox; anything that writes goes to GreenMail.

1. Auth0: every screen, field, and toggle named in the guide exists with that name. Record anything renamed or moved.
2. Each tunnel in turn, Cloudflare Tunnel and Tailscale Funnel: `remote status` says running and listening; the public address with no token gives 401 with a `WWW-Authenticate` header naming the metadata; the metadata URL gives JSON with the issuer and `scopes_supported`. With the Cloudflare address rule on, a request from elsewhere gets Cloudflare's 403.
3. MCP Inspector over HTTP, before adding the Cloudflare address rule (it blocks this Mac) or over Funnel: the sign-in completes, the tool list matches the remote limit, and `list_folders` and `search` work. The calls show in the app's Status and Activity window marked Remote, with the subject.
4. One cloud agent (Claude custom connector): sign in, list folders, search. Leave it overnight with the Mac awake and check it still works the next day (refresh token).
5. A token with a subject not on the list, an expired token, and a token for another audience are each refused with 401, counted on the app's Remote tab, and logged with a fixed reason, with no token text in `server.log` or `remote-stderr.log`. Send the requests to `127.0.0.1` with the public address's `Host` header, because the Cloudflare address rule blocks this Mac. For tokens, create a temporary machine-to-machine application in Auth0 and authorize it for the API with no permissions: its subject isn't on the list, and the same token is the expired one an hour later. A second temporary API gives the token for another audience. Never authorize the agent's own application this way. Delete all of them afterwards.
6. Remote limit: with `read_only`, reading a message with `mark_as_read` from the cloud agent is refused with the remote limit's reason, and the agent isn't offered `create_draft` at all. Turn off the agent's other mail connectors first, so it can't use one of those instead.
7. App switch: off, and the next remote call refuses at once, the agent is unloaded, and after logging out and in it stays off. On again, and it works within 20 seconds. `remote stop` and `remote start` do the same.
8. Remove the subject while a request is open: the request ends within 5 seconds and the next call is refused.
9. Log out and in with remote access on: the remote server starts by itself, and the Remote line turns green.

#### Results for 0.3.0

Run on the owner's Mac from December 10 to 15, 2026, with Auth0, Cloudflare Tunnel, and Claude.

| Item | Result |
|---|---|
| 1. Auth0 | Passed. Differences were fixed in the guide |
| 2a. Cloudflare Tunnel | Passed |
| 2b. Tailscale Funnel | Not run. `docs/remote.md` says so |
| 3. MCP Inspector | Not run. Planned together with Tailscale Funnel |
| 4. Cloud agent, overnight | Passed |
| 5. Refused tokens | Passed: `subject_not_allowed`, `wrong_audience`, and `expired`, each with 401 and counted in the heartbeat. The app's own count wasn't compared |
| 6. Remote limit | Passed: `mark_as_read` refused with `remote_not_allowed`, and `create_draft` not offered |
| 7. App switch, `remote stop`, and `remote start` | Passed, except the logout, which was simulated. The cloud agent was tried with the app switch only |
| 8. Subject removed during an open request | Passed with an open event stream: closed after 2.3 seconds, next call refused |
| 9. Start at login | Simulated, not run with a real login |

For the simulated login, the service was unloaded and then loaded again with `launchctl bootstrap`, which starts it through `RunAtLoad` as a login does. With remote access off it exited and stayed stopped; with it on it was listening within 6 seconds. That doesn't show that macOS loads the service at a real login, so check it at the next one.
