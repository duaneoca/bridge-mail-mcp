# 0023: The app carries the server and installs one shared copy

Status: accepted, 2026-12-21. The runtime build was added in M4 step 3, and the app's copying in step 4. Changes the packaging in SPEC section 9 and amends 0019.

## Decision

The app contains a complete, signed copy of the server: Python, the packages, and the server itself. When the app opens and the installed copy is missing, older, or a different build of the same version, it copies this into `~/Library/Application Support/BridgeMailMCP/runtime/versions/<version>-<build>/` and points the link `runtime/current` at it. The user downloads nothing else and doesn't need `uv`.

Every program that runs the server uses `runtime/current/bin/python3 -I -B -m bridge_mail_mcp`, local and remote alike. `-B` keeps Python from writing compiled files into the checked copy.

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

## Built in M4 step 4

`RuntimeInstaller` in the app does the copying, once each time the app opens.

- `version` and `build` in `runtime.json` must be plain numbers before they become a folder name, and every listed path must stay inside the runtime.
- The data folder, `runtime`, and `runtime/versions` are created with mode 0700 and must be real folders the user owns. `current` must be a link to `versions/<version>-<build>`; anything else at that path is left alone and reported.
- The copy is made in a hidden folder in `versions`. Every file must match `runtime.json`'s SHA-256, with none missing or extra. A link may not be absolute or contain `..`, and nothing may be writable by others, setuid, or owned by another user. The quarantine flag is removed from each file, since the copy has just been checked. Then the copy's server must report the manifest's version with `--version`. Only then is it renamed into place and `current` replaced by renaming a new link over it.
- `current` already naming this build, with the same `runtime.json`, means nothing to do. A newer version in `current`, from a newer app, is left alone.
- The previous version is kept as the link `previous`. Other versions are removed unless a server with a fresh heartbeat reports that version. Heartbeats carry the version, not the build, so a running server keeps every build of its version.
- The remote server: before `current` changes, the app writes `runtime/remote-refresh-pending`. While that file exists and the plist is registered, the app runs `current/bin/python3 -I -B -m bridge_mail_mcp remote register` with an empty environment, then unloads and loads the agent if launchd had it loaded. The file is removed only once that worked, so an update interrupted part way is finished the next time the app opens. A service whose launchd environment or plist sets `BRIDGE_MAIL_MCP_HOME` is left alone, because registering with an empty environment would move it to the default data folder. So is everything when the app's own data folder isn't the default one, as in a debug build with `BRIDGE_MAIL_MCP_HOME` set.
- Two copies of the app opening at once take turns through an exclusive lock on `runtime/install.lock`, held for the install and for the remote refresh, so one's cleanup can't remove the other's copy half way. A copy that waits 3 minutes gives up and says so.
- A folder of the same name being replaced, even the one `current` uses, is set aside and removed only after the new copy has its name, and put back if that fails.
- The remote refresh runs `current/bin/python3` only when `current` is a link this app made.
- The check proves the copy matches the app's own files, not that the app is genuine; that is Gatekeeper's job when the app first opens. Something running as the user could change the app or the installed copy afterwards, which SPEC section 6 leaves out of scope.
- A problem shows as a **Server** line in Status and Activity, and the runtime in use stays as it was.
- Running as root, the app does nothing, since the files would be root's.

## Tested in M4 step 3

- Python 3.13 from uv, with the server's packages and the server, signed file by file with the owner's Developer ID, the hardened runtime, and a timestamp, runs the server from a copied folder with no entitlements. It loads OpenSSL, `cryptography`, `pydantic_core`, and the other compiled packages, answers an MCP handshake, and refuses every tool when there are no settings.
- The same runtime signed ad hoc with the hardened runtime doesn't start: macOS refuses to load Python's own library, because neither signature has a team. So releases must be signed with a team, and CI signs ad hoc without the hardened runtime.
- `sys.executable` is the path through `current`, not the `versions` folder it points to, so a remote server registered from it keeps working across updates.
- The runtime sits in the app at `Contents/Resources/runtime`. It is about 78 MB on disk, and the whole disk image is about 24 MB. The compiled Python files are 23 MB of that; they stay, so the server never writes into its own folder.
- `runtime.json` in the runtime holds the version, the build number, and every file's SHA-256, for the app to name the installed folder and check a copy is complete.
- Still to check with a notarized trial build: that a runtime copied out of an app that came from a download runs. Files copied from a downloaded app can carry its quarantine flag; if they do, the app removes the flag from the copy it made.
