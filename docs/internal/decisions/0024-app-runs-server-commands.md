# 0024: The app runs server commands for setup, and passes the password through a pipe

Status: accepted, 2026-12-21. To be built in M4. Changes the app rules in 0012, 0014, and 0019.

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
- `security -i` is tested on a throwaway keychain first. If it can't do this safely, the server command gives `security` a private terminal session instead, and this record is updated.
- Repairing a damaged settings file runs the existing `pause` command.
