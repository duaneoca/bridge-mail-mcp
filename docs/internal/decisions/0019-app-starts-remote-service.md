# 0019: The CLI registers the remote service and the app turns it on and off

Status: accepted, 2026-12-09. Changes the app rules in SPEC section 8. Amended by 0023 and 0024.

## Context

The remote server runs as a launchd agent. Its plist must name the absolute path of the `bridge-mail-mcp` command. Until M4 bundles a runtime, that command lives wherever the user installed it, which the app can't know.

## Decision

- `bridge-mail-mcp remote register` writes `~/Library/LaunchAgents/io.github.duaneoca.bridge-mail-mcp.remote.plist` with the absolute path of the Python that ran it, running `-m bridge_mail_mcp serve --http --service`. It doesn't start the service. (Built in step 7 of M3: the Python path is used rather than the `bridge-mail-mcp` script, because `sys.executable` is always absolute, while the script's path depends on how it was started.)
- The menu bar app's **Remote access** switch sets `remote.enabled` and runs `/bin/launchctl bootstrap` or `bootout` on that fixed plist path, with fixed arguments, plus `print` to see whether the agent is loaded. It follows the CLI's steps exactly: unloading waits until launchd lets the agent go, a loaded agent that isn't running is reloaded rather than kickstarted, a failed start puts the switch back, and stopping tries both steps. If the plist isn't there, the app shows the `remote register` command instead. (Built in step 8 of M3.)
- The CLI also has `remote start` and `remote stop`, which do exactly what the switch does (set `remote.enabled`, then load or unload the agent), plus `remote status` and `remote unregister`, for users without the app.
- The switch and `remote start` refuse until `remote.public_url`, `remote.issuer`, and at least one allowed subject are set.

## Why

- The CLI knows its own path for certain. The app never builds a command line from anything it read, so no path comes from untrusted input.
- The owner wanted a button in the app. This gives one without pulling M4's runtime setup into M3.

## Consequences

- The app now runs `launchctl`, which it didn't in M2. It still never talks to IMAP or SMTP and never touches the Keychain or MCP client configs.
- Any process running as the user can write a LaunchAgent. This is the same same-account limit the threat model already states.
- M4 replaces the `register` step with the bundled runtime's path.
