# Development

## Prerequisites

- macOS with Git
- [uv](https://docs.astral.sh/uv/) (installs Python 3.13 for you)
- Docker Desktop, for integration tests
- GitHub CLI (`gh`), for PRs
- For the Swift app: Xcode 26 or later (CI uses 27.2), which the app icon needs, and [XcodeGen](https://github.com/yonaskolb/XcodeGen)

## Python server

```bash
cd server
uv sync
uv run ruff check .
uv run ruff format --check .
uv run mypy
uv run pytest
```

Coverage is off by default so partial runs work. To run with the same coverage gates as CI:

```bash
uv run pytest --cov=bridge_mail_mcp --cov-branch --cov-report=term-missing
uv run coverage report --include='*/settings.py,*/policy.py' --fail-under=100
```

Integration tests run against GreenMail, a fake mail server, in Docker:

```bash
docker compose -f server/tests/docker-compose.yml up -d
cd server && uv run pytest -m integration
docker compose -f server/tests/docker-compose.yml down
```

Install the pre-commit hooks once per clone. They run ruff and a secret scan before each commit:

```bash
uv tool install pre-commit && pre-commit install
```

To run the server against a test data folder instead of your real one, set `BRIDGE_MAIL_MCP_HOME`:

```bash
BRIDGE_MAIL_MCP_HOME=/tmp/bmm-dev uv run bridge-mail-mcp check
```

## Continuous integration

Every PR and every push to `main` runs the Linux jobs below. The macOS jobs run only when started by hand, because GitHub's macOS runners are often unavailable. Instead, the checks that need a Mac run on the owner's Mac and post the required `mac (local)` check; see [the Mac checks](#the-mac-checks) (decision 0031).

| Workflow | Jobs | What it checks |
|---|---|---|
| `python` | `lint`, `integration`, `audit` on every PR; `test` and `coverage` by hand | ruff, ruff format, mypy strict; integration tests against GreenMail in a Linux service container; known vulnerabilities and an allowlist of licenses for runtime dependencies. By hand, on macOS: unit tests with the 100% gate on the permission code, and the 90% overall gate on both runs combined. Also runs weekly |
| `docs` | `markdown-lint`, `style`, `links`, `changelog` | Markdown lint; no em or en dashes; local links and anchors (external links weekly, except Cloudflare's dashboard, which blocks automated visitors); `CHANGELOG.md` updated unless the PR is labeled `no-changelog` |
| `codeql` | `analyze` | CodeQL security queries for Python and GitHub Actions |
| `swift` | `app`, by hand | On the pinned Xcode with a pinned, checksum-verified XcodeGen: generate the project, `swift-format lint --strict`, run the tests with warnings as errors, build Release with the install guide's command, check that `app/Config/Local.xcconfig` isn't committed, and check the built app has the hardened runtime, no entitlements, and launches and stays running |
| `runtime` | `runtime`, by hand | Builds the server runtime the app carries, signed ad hoc, and checks it with `scripts/test-runtime.sh`. See [the server runtime](#the-server-runtime) |
| `secrets` | `gitleaks` | Secret scan of the commits in each PR or push; the full history weekly and on manual runs. Accepted false positives: an inline `gitleaks:allow` comment, or a fingerprint with a reason in `.gitleaksignore` for findings already in history |

To start a manual run, open the workflow under **Actions** and choose **Run workflow**, or:

```bash
gh workflow run swift.yml --ref main
```

The required checks on `main` are never filtered by path, because a required check that doesn't run blocks the PR. The audit runs on Linux and fails if `uv.lock` gains a package that installs only on macOS, because Linux would skip it; then move the audit to the Mac checks. Actions are pinned by commit SHA. Dependabot proposes updates monthly, in one PR for all Python packages and one for all actions. The weekly `python` run still audits the lock file for new advisories. Grouping all actions also keeps the CodeQL steps on one version, which CodeQL needs.

The owner sets the required checks on `main`: `lint`, `audit`, `markdown-lint`, `style`, `links`, `changelog`, `analyze (python)`, `analyze (actions)`, `gitleaks`, and `mac (local)`.

### The Mac checks

`scripts/check-mac.sh` runs everything the macOS jobs run, except launching the app, on one commit, then records the result on GitHub as the `mac (local)` check. Run it on a PR's head before asking for review, and again after every push, because the result belongs to one commit. Also run it on `main` after each merge (`scripts/check-mac.sh origin/main`, after `git fetch`), because two PRs that each passed can still break `main` together.

Run it from an up-to-date checkout of `main`, naming the PR or commit to check, so a PR can't change the script that judges it. When a PR changes the script itself, also run the PR's own version, and review the change like any change to a required check. The script copies the steps of the macOS jobs in `swift.yml` and `python.yml`; when you change one of those jobs, change the script the same way. It takes about 6 minutes.

It needs XcodeGen, uv, Docker running (for GreenMail), and `gh` signed in. Push the commit first.

```bash
scripts/check-mac.sh
```

To check a pull request's head without checking it out, give its number:

```bash
scripts/check-mac.sh --pr 68
```

To try the checks without posting a result, add `--no-post`. A failure names the step that failed, on GitHub and at the end of the output. The script works in a temporary checkout, so your own checkout, uncommitted changes included, is never touched or checked. If GreenMail is already running on ports 3993 and 8080, as it is after the integration-test setup above, the script uses it and leaves it running. Otherwise it starts its own and removes it at the end.

For a Dependabot pull request, it waits until the Linux `audit` check has passed on that commit, because the run installs and runs the new packages on your Mac. Read the lock file diff before running it. It also warns when the commit doesn't include the latest `main`, and when this copy of the script differs from `main`'s; a passing result then says so on GitHub. The server tests run with `BRIDGE_MAIL_MCP_HOME` set to a temporary folder, so a test that forgets its own folder can't touch your real settings.

It refuses a pull request from a fork, because it would run that code on your Mac. Read the change first. If it is safe, fetch it and push the same commit to a branch here, then run `scripts/check-mac.sh <commit>`. The result lands on the same commit, so the fork's PR shows it.

It never launches the app, because a Release build always uses your real data folder and registers the remote server again when it opens. Before a release, run the `swift`, `python`, and `runtime` workflows by hand on `main`; [releasing.md](releasing.md) lists them.

## Rules for working on this repo

- Never point the server at a real mailbox with any profile other than `read_only`. Use GreenMail for anything that writes.
- The repo is public. Fixtures are synthetic. Never commit real mail, real addresses, or anything from a real mailbox.
- Back up any MCP client config before changing it, and keep every other server entry.

## Branches and pull requests

`main` is protected: every change goes through a PR, and the owner merges.

1. Branch from `main`: `git checkout -b <area>/<short-description>`.
2. Commit in small working steps. Subject in the imperative ("Add settings loader"), body says why.
3. Update tests, user docs, internal docs, and `CHANGELOG.md` in the same PR.
4. Open the PR with `gh pr create`. Fill in the template.
5. Run `/code-review` on the PR. Fix or answer every finding.
6. If the PR touches a sensitive path, run the security review in [security-review.md](security-review.md).
7. The owner reviews and merges.

## Swift app

The menu bar app lives in `app/`. `app/project.yml` describes it for XcodeGen, which generates `BridgeMailMCP.xcodeproj`. The generated project is gitignored; never commit it. Run `xcodegen generate` again after pulling or after adding, removing, or renaming a Swift file.

| Target | What it is |
|---|---|
| `BridgeMailMCP` | The app: SwiftUI, a `MenuBarExtra` and two windows. Keep it thin |
| `BridgeMailCore` | A static framework with no UI. Settings, activity, and status logic go here |
| `BridgeMailCoreTests` | Tests for `BridgeMailCore`, with Swift Testing. They run without starting the app |

The app targets macOS 15, builds with Swift 6 and complete concurrency checking, and runs with the hardened runtime. CI also treats warnings as errors; the project itself doesn't, so a newer Xcode can still build it from source. It is not sandboxed (SPEC section 8).

### Set up once

Point the command line tools at Xcode, and install XcodeGen:

```bash
sudo xcode-select -s /Applications/Xcode.app
```

```bash
brew install xcodegen
```

### Build and test

Each command below runs from the repo root and leaves you there.

```bash
(cd app && xcodegen generate && xcodebuild -scheme BridgeMailMCP -destination 'platform=macOS' test)
```

To fail on warnings the way CI does, add the two settings at the end:

```bash
(cd app && xcodebuild -scheme BridgeMailMCP -destination 'platform=macOS' test SWIFT_TREAT_WARNINGS_AS_ERRORS=YES GCC_TREAT_WARNINGS_AS_ERRORS=YES)
```

To also check that the server accepts the settings the app writes, as CI does, have the tests write their files to a folder, then run the server's check on it:

```bash
(cd app && TEST_RUNNER_BRIDGE_MAIL_MCP_SWIFT_OUTPUT=/tmp/bridge-mail-mcp-swift xcodebuild -scheme BridgeMailMCP -destination 'platform=macOS' test)
```

```bash
(cd server && BRIDGE_MAIL_MCP_SWIFT_OUTPUT=/tmp/bridge-mail-mcp-swift uv run pytest tests/unit/test_swift_written_settings.py)
```

The settings code in `app/Sources/BridgeMailCore/Settings/` copies the server's rules, messages, and file format exactly. Change a rule on both sides in one PR, with a vector in `shared/settings-vectors/` that pins it.

Blocked folder names are compared as the server's `policy.normalize_folder_name` does. The app's case folding and its list of characters the server's Unicode doesn't know are generated from the server's Python into `app/Sources/BridgeMailCore/Settings/PythonUnicode.swift`. When the server moves to a new Python version, regenerate it, and commit the result with the version change:

```bash
(cd server && uv run python tests/unit/test_folder_names.py)
```

`tests/unit/test_folder_names.py` fails if the file and the server's Python disagree.

Check formatting the way CI does. `swift-format` comes with Xcode:

```bash
(cd app && xcrun swift-format lint --strict --recursive Sources Tests)
```

To fix formatting in place:

```bash
(cd app && xcrun swift-format format --in-place --recursive Sources Tests)
```

Users download the signed release (see the [install guide](../install.md#optional-install-the-menu-bar-app)). To build a Release copy from source and run it, signed ad hoc or with your team:

```bash
(cd app && xcodebuild -scheme BridgeMailMCP -configuration Release -derivedDataPath build build && open build/Build/Products/Release/BridgeMailMCP.app)
```

You can also open `app/BridgeMailMCP.xcodeproj` in Xcode after generating it, and run the `BridgeMailMCP` scheme.

### App icon

The app icon is `app/Sources/BridgeMailMCP/AppIcon.icon`, an Icon Composer file. Each layer (the plug and cord, the spark, and the envelope) is an SVG in its `Assets` folder, and `icon.json` holds the teal background, the layer order, and the shadow. macOS adds the shape, the glass, and the dark and tinted versions itself. Xcode also builds a plain `AppIcon.icns` from it for macOS 15.

To change it, open `AppIcon.icon` in Icon Composer, which is in Xcode (**Xcode > Open Developer Tool > Icon Composer**), or edit the SVG files directly. Then build, and check the icon in Finder. Finder caches icons by path, so look at a copy of the app in a new folder.

### Signing

By default every target is signed ad hoc (`CODE_SIGN_IDENTITY = -`), which needs no Apple account. An ad-hoc build runs on the Mac that built it. The settings are in `app/Config/Signing.xcconfig`.

To sign with your own Apple developer team, copy the example override and put your team ID in it:

```bash
cp app/Config/Local.xcconfig.example app/Config/Local.xcconfig
```

```bash
open -e app/Config/Local.xcconfig
```

Replace `YOUR_TEAM_ID` with the 10-character team ID from [your Apple developer account](https://developer.apple.com/account) (Membership details), save, then run `(cd app && xcodegen generate)` and build again. `Local.xcconfig` is gitignored. Delete it to go back to ad-hoc signing.

Don't put signing settings in `project.yml`: target settings there would override `Local.xcconfig`.

Release builds have no entitlements at all. `project.yml` turns off the `get-task-allow` entitlement that Xcode adds by default, which would let any debugger attach to the app. Debug builds keep it. CI fails if a Release build has any entitlement or lacks the hardened runtime.

Release downloads are signed with the owner's Developer ID and notarized by `scripts/release-app.sh`; see [releasing.md](releasing.md#the-signed-app). Command-line settings in that script override `Signing.xcconfig` and any `Local.xcconfig`.

`BridgeMailCore` is static because the hardened runtime refuses to load a dynamic framework whose signature has no team, which is every ad-hoc build. See [architecture.md](architecture.md#menu-bar-app-m2).

### Updating Xcode or XcodeGen in CI

The `swift` workflow pins both. To move to a newer Xcode, check that the runner image lists it, then change `XCODE_APP` (and `runs-on` for a new major version) in `.github/workflows/swift.yml`. To move to a newer XcodeGen, change `XCODEGEN_VERSION` and `XCODEGEN_SHA256`, taking the checksum from GitHub's own record of the release:

```bash
gh release view 2.49.0 -R yonaskolb/XcodeGen --json assets --jq '.assets[] | [.name, .digest] | @tsv'
```

## The server runtime

From 0.4.0 the app carries the server: Python, the server's packages, and the server, in one folder the app copies to `~/Library/Application Support/BridgeMailMCP/runtime/versions/<version>-<build>/` (decision 0023). Two scripts build and check it, on a Mac with Apple silicon.

```bash
out="$(mktemp -d)/runtime" && scripts/build-runtime.sh --adhoc --out "$out" && scripts/test-runtime.sh "$out"
```

`build-runtime.sh`:

- Downloads uv at the version pinned in the script, checked against its SHA-256, and runs it with an empty environment, so your uv, its settings, and any mirror or index setting can't change what it downloads.
- Installs the exact Python version pinned in the script; uv checks it against its own checksums.
- Installs the packages in `server/uv.lock` with their hashes required, as ready-made wheels only.
- Builds the server from source, with its build backend (`hatchling`, in the `build` group of `uv.lock`) also hash-checked.
- Leaves out what the server doesn't use, such as pip, Tcl/Tk, headers, and the packages' command scripts.
- Compiles every Python file, so the server never writes into its own folder.
- Fails if any file names the build folder, the source checkout, or (for a release) your home folder; if any file is writable by others, setuid, or setgid; if a link points outside the runtime; if a `.pth`, `sitecustomize.py`, or `pyvenv.cfg` file would run code when Python starts; or if any program file isn't arm64 only or needs a macOS newer than 15.
- Signs every program file, libraries first, and checks each signature. For a release, it checks each one has the team, the hardened runtime, and a timestamp, because the files come from uv already signed ad hoc and a failed signing would leave a signature that still verifies. Then it checks the server starts from a copy.
- Writes `runtime.json`, with the server's version, the build number from `app/project.yml`, the Python and uv versions, and the SHA-256 of every file.

`--sign` signs with a certificate, the hardened runtime, and a secure timestamp; the release script uses it. `--adhoc` signs without the hardened runtime, because the hardened runtime only loads a library signed by the same team, and an ad-hoc signature has no team: Python wouldn't load its own library.

`test-runtime.sh` copies the runtime into a fresh home's `versions` folder behind a `current` link, the way the app will, and runs it with an empty environment. It checks the files against `runtime.json`, the program files' architecture and signatures, the server's version, an MCP handshake and tool list, an app command's JSON answer, and that running the server changed nothing in the runtime.

### Updating uv or Python in the runtime

Dependabot doesn't update these pins. To move to a newer uv, change `UV_VERSION` and `UV_SHA256` in `scripts/build-runtime.sh`, taking the checksum from GitHub's own record of the release:

```bash
gh release view 0.14.0 -R astral-sh/uv --json assets --jq '.assets[] | select(.name == "uv-aarch64-apple-darwin.tar.gz") | .digest'
```

To move to a newer Python 3.13, change `PYTHON_VERSION`; the pinned uv must know that version. Run both scripts afterwards. A security fix in Python or a package reaches users only in a new release of the app.

## Releasing

See [releasing.md](releasing.md).
