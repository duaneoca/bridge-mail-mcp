# 0024: The app runs server commands for setup, and passes the password through a pipe

Status: accepted, 2026-12-21. Server commands built in M4 step 2; the app's side follows in later steps. Changes the app rules in 0012, 0014, and 0019.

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
- Repairing a damaged settings file runs the existing `pause` command.

## Tested on a throwaway keychain

`security -i` was tried on 2026-12-21 against keychains made for the test with `security create-keychain`. It works: `add-generic-password -U -s "<service>" -a "<account>" -X <hex>` stores the password, `-U` replaces an earlier one, and double quotes carry spaces in the names. Backslash escapes also worked for quotes and backslashes, but the command refuses names with either, so it doesn't depend on `security`'s escaping, which tests can't check without the real Keychain. Invalid hex makes it exit 2. No private terminal session is needed.

Three things it showed or confirmed, which the server command guards against:

- `security -i` reads about 4096 characters at a time and runs the rest of a longer line as a separate command. The first part of a cut line can store a shortened password in the default keychain. The command limits the password to 1024 bytes and refuses any line over 3000 characters before running `security`.
- Naming a keychain file that doesn't exist made `security -i` store the item in the default keychain and exit 0. The command names no keychain, and reads the password back and compares it instead of trusting the exit status. An older password left in place therefore counts as a failure.
- `find-generic-password -w` prints a password that isn't printable ASCII as hex. The command accepts only printable ASCII, which is what Bridge generates.
