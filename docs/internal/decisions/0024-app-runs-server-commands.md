# 0024: The app runs server commands for setup, and passes the password through a pipe

Status: accepted, 2026-12-21. Server commands built in M4 step 2; the app's Setup tab runs them from step 5. Changes the app rules in 0012, 0014, and 0019.

## Decision

For anything that needs Bridge or the Keychain, the app runs `bridge-mail-mcp app ...` from the installed runtime. These commands answer in JSON: check the setup, read Bridge's certificate, trust it, store the password, and list folders. The app itself still never talks to IMAP or SMTP (hard rule 10).

The user types the Bridge password in the app. It goes to the server command on standard input, and from there to `/usr/bin/security -i` on standard input, written as hex. It is never in a process's arguments, the environment, a file, a log, or a result (hard rule 7).

The app keeps writing `settings.json` with its own Swift code (0012). It can now also create the file, always read-only.

## Why

- One implementation of the certificate check, the Keychain, and the IMAP login, already reviewed and tested, instead of a second one in Swift.
- `/usr/bin/security` should create the Keychain item, as it does today. The server reads the password through that program, and macOS could ask for permission if the app had created the item.
- `security` normally asks for the password on a terminal, which an app doesn't have.

## Consequences

- The app runs programs other than `launchctl`: the runtime's Python, by its fixed path, without a shell, with fixed arguments and a time limit.
- The password passes through the memory of the app and the server command, which it didn't before. Both drop it as soon as it is stored.
- Repairing a damaged settings file runs `app repair`, which does what the existing `pause` command does and answers in JSON (M4 step 8).
- The private folder picker lists Bridge's folders with `app folders` (M4 step 10). The names go only to the app.

## Built in M4 step 5

- `ServerCommands` runs `runtime/current/bin/python3 -I -B -m bridge_mail_mcp app <command>` with no shell, from `/`, with only `HOME`, `PATH=/usr/bin:/bin`, `LANG`, and `BRIDGE_MAIL_MCP_HOME` set to the app's data folder, so the commands use the app's settings. Time limits: 45 seconds for the certificate and trust, 120 for the check, and 200 for the password, which can wait for the Keychain to unlock: more than the server's own worst case, so a password stored late isn't reported as a failure.
- Standard input carries the password or the exported certificate, and is then closed, so a command never waits for more. Otherwise it is empty. The input pipe doesn't raise SIGPIPE, so a command that exits early can't end the app. The app reads at most 64 KB plus one byte of the chosen file, off the main thread, and never shows it. A file containing `PRIVATE KEY` is refused in the app and never sent.
- The typed password is cleared once it is stored and when the Settings window closes. Clearing the buffers is best effort: copies may stay in the app's memory until reused, but the password leaves the process only on the pipe.
- Trusting asks for confirmation when it skips the comparison, and, in its own words, whenever it replaces a certificate trusted earlier. A fingerprint once found not to match the exported file can't be trusted later without the file.
- The answer is the first line of output, as one JSON object. A refusal's code and message (capped) are shown after `DisplayText.clean`. A check that finds a problem answers `ok: false` with its results and no `error`, and is shown as results.
- `SettingsStore.update(creating:)` makes a missing data folder (0700) and settings file, from the defaults a new install gets (read-only), under the same lock and checks as every save. Only Setup's Save uses it.
- A test that runs the real commands against GreenMail is opt-in (`testing.md`). It stores GreenMail's synthetic password under its own Keychain service name and removes it.

## Tested on a throwaway keychain

`security -i` was tried on 2026-12-21 against keychains made for the test with `security create-keychain`. It works: `add-generic-password -U -s "<service>" -a "<account>" -X <hex>` stores the password, `-U` replaces an earlier one, and double quotes carry spaces in the names. Backslash escapes also worked for quotes and backslashes, but the command refuses names with either, so it doesn't depend on `security`'s escaping, which tests can't check without the real Keychain. Invalid hex makes it exit 2. No private terminal session is needed.

Three things it showed or confirmed, which the server command guards against:

- `security -i` reads about 4096 characters at a time and runs the rest of a longer line as a separate command. The first part of a cut line can store a shortened password in the default keychain. The command limits the password to 1024 bytes and refuses any line over 3000 characters before running `security`.
- Naming a keychain file that doesn't exist made `security -i` store the item in the default keychain and exit 0. The command names no keychain, and reads the password back and compares it instead of trusting the exit status. An older password left in place therefore counts as a failure.
- `find-generic-password -w` prints a password that isn't printable ASCII as hex. The command accepts only printable ASCII, which is what Bridge generates.
