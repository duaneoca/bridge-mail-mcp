# 0023: The app carries the server and installs one shared copy

Status: accepted, 2026-12-21. The runtime build was added in M4 step 3; the app's copying follows. Changes the packaging in SPEC section 9 and amends 0019.

## Decision

The app contains a complete, signed copy of the server: Python, the packages, and the server itself. When the app opens and the installed copy is missing, older, or a different build of the same version, it copies this into `~/Library/Application Support/BridgeMailMCP/runtime/versions/<version>-<build>/` and points the link `runtime/current` at it. The user downloads nothing else and doesn't need `uv`.

Every program that runs the server uses `runtime/current/bin/python3 -I -m bridge_mail_mcp`, local and remote alike.

## Why

- SPEC first had the app download Python and the packages with a bundled `uv`. Carrying them removes an install step, the need for the internet, and a set of errors.
- In 0.3.1, two copies of the code were on one Mac, and the remote server kept running the old one after an update. One path that never changes prevents that.
- The server runs from the copy, not from inside the app, because replacing the app would otherwise change files under a running server. The server also keeps working if the app is moved or deleted.

## How

- The release script builds the copy with a pinned `uv`. Python is an exact version checked against uv's checksums. Packages are checked against the hashes in `uv.lock`, and none is built from source.
- Each copy carries a build identifier. Trial builds have the same version number as the release that follows them, so the version alone can't tell them apart. A different build of the same version gets its own folder, `<version>-<build>`.
- A new version is copied beside the old one and tested. Only then does `current` change, in one step. If anything fails, the old one stays in use.
- The previous version is kept. Older ones are removed at a later install if no running server reports that version.
- After each install, the app registers the remote server again if it was registered, and restarts it if remote access is on. It checks this every time it opens too, and finishes the job if an earlier update stopped part way, so an old remote server can't stay in use unnoticed.

## Consequences

- The app is a bigger download, and the release script signs every program file in it.
- A security fix in Python or a package needs a new release of the app.
- If the signed Python can't run without extra entitlements, this decision is reopened. That is tested first.

## Tested in M4 step 3

- Python 3.13 from uv, with the server's packages and the server, signed file by file with the owner's Developer ID, the hardened runtime, and a timestamp, runs the server from a copied folder with no entitlements. It loads OpenSSL, `cryptography`, `pydantic_core`, and the other compiled packages, answers an MCP handshake, and refuses every tool when there are no settings.
- The same runtime signed ad hoc with the hardened runtime doesn't start: macOS refuses to load Python's own library, because neither signature has a team. So releases must be signed with a team, and CI signs ad hoc without the hardened runtime.
- `sys.executable` is the path through `current`, not the `versions` folder it points to, so a remote server registered from it keeps working across updates.
- The runtime sits in the app at `Contents/Resources/runtime`. It is about 78 MB on disk, and the whole disk image is about 24 MB. The compiled Python files are 23 MB of that; they stay, so the server never writes into its own folder.
- `runtime.json` in the runtime holds the version, the build number, and every file's SHA-256, for the app to name the installed folder and check a copy is complete.
- Still to check with a notarized trial build: that a runtime copied out of an app that came from a download runs. Files copied from a downloaded app can carry its quarantine flag; if they do, the app removes the flag from the copy it made.
