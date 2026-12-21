# 0023: The app carries the server and installs one shared copy

Status: accepted, 2026-12-21. To be built in M4. Changes the packaging in SPEC section 9 and amends 0019.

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
