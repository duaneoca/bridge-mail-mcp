# Releasing

Each milestone ends with a release. M1 is `0.1.0`, M2 `0.2.0`, M3 `0.3.0`, M4 `0.4.0`, and M5 `1.0.0`. Patch releases (`0.1.1`) come between milestones. They fix bugs, and can include small improvements that change no file format and need no new setup, such as clearer wording in the app.

## Before you start

- Every done criterion for the milestone in `SPEC.md` section 13 is met.
- CI is green on `main`, and `scripts/check-mac.sh` passes on its head.
- The macOS workflows pass when run by hand on `main`, on GitHub's clean machines. They don't run on PRs (decision 0031), and only the `swift` workflow launches the app. Start all three, then wait for them; a runner can take a while to come:

  ```bash
  gh workflow run swift.yml --ref main && gh workflow run python.yml --ref main && gh workflow run runtime.yml --ref main
  ```

- No open PRs that should be in this release.
- The Xcode and XcodeGen pins in `.github/workflows/swift.yml` are current. Dependabot doesn't update them; see [development.md](development.md#updating-xcode-or-xcodegen-in-ci).
- From 0.4.0: the uv and Python pins in `scripts/build-runtime.sh` are current. Dependabot doesn't update them either; see [development.md](development.md#the-server-runtime).
- Private vulnerability reporting is on (repo Settings > Code security), because SECURITY.md relies on it.
- From 0.2.0: the one-time setup in [the signed app](#the-signed-app) is done on the Mac you release from.

## Steps

1. **Run the manual checklist** in [testing.md](testing.md) for the parts that exist in this release. Note anything that failed and fix it before continuing.

2. **Prepare the release PR** on a branch named `release/vX.Y.Z`:
   - In `CHANGELOG.md`, rename `## [Unreleased]` to `## [X.Y.Z] - YYYY-MM-DD` and add a new empty `## [Unreleased]` above it.
   - Set `version = "X.Y.Z"` in `server/pyproject.toml` and run `uv lock`.
   - From 0.2.0: set `MARKETING_VERSION` to `"X.Y.Z"` in `app/project.yml`, and add 1 to `CURRENT_PROJECT_VERSION`. From 0.4.0 the app carries the server, and the release script stops if the two versions differ.
   - Open the PR. The owner reviews and merges.

3. **Tag the merged commit** on `main`:

   ```bash
   git checkout main && git pull
   git tag -a vX.Y.Z -m "bridge-mail-mcp X.Y.Z"
   git push origin vX.Y.Z
   ```

   Use `git tag -s` instead of `-a` once the owner has set up commit signing.

4. **Create the GitHub release** from the tag, using that version's changelog section as the notes:

   ```bash
   gh release create vX.Y.Z --title "bridge-mail-mcp X.Y.Z" --notes-file <(awk '/^## \[X.Y.Z\]/{f=1;next} /^## \[/{f=0} f' CHANGELOG.md)
   ```

   From 0.2.0, build the signed app from the tag and attach it (see [the signed app](#the-signed-app)), then paste the contents of `BridgeMailMCP-X.Y.Z.build-info.txt` at the top of the release notes:

   ```bash
   BRIDGE_MAIL_MCP_TEAM_ID=YOUR_TEAM_ID scripts/release-app.sh
   ```

   ```bash
   gh release upload vX.Y.Z app/build/release/BridgeMailMCP-X.Y.Z.dmg app/build/release/BridgeMailMCP-X.Y.Z.dmg.sha256
   ```

   Releases 0.2.0 to 0.3.1 attached a zip instead; from 0.4.0 it is a disk image.

5. **Check the release.** On a clean checkout of the tag, follow `docs/install.md` from the start and confirm the assistant lists folders. From 0.2.0, download the app from the release page in a browser, on a Mac or user account that never built it, and confirm it opens with only the "downloaded from the internet" prompt. From 0.4.0, open the disk image, drag the app to Applications, and open it from there.

## The signed app

From 0.2.0 the menu bar app is signed with the owner's Developer ID and notarized by Apple (`decisions/0015-signed-app-from-0-2-0.md`). Signing runs on the owner's Mac; no signing key or Apple credential goes into CI or the repo.

### Set up once

1. **Developer ID certificate.** In Xcode, open **Settings > Accounts**, select the team, choose **Manage Certificates**, click **+**, and choose **Developer ID Application**. Only the team's Account Holder can create one. Check it's in the keychain:

   ```bash
   security find-identity -v -p codesigning | grep "Developer ID Application"
   ```

2. **Notary credentials.** Create an app-specific password at [account.apple.com](https://account.apple.com) (Sign-In and Security > App-Specific Passwords), then store it in the keychain under the profile name the script uses. `notarytool` prompts for the password, so it never appears in your shell history:

   ```bash
   xcrun notarytool store-credentials bridge-mail-mcp-notary --apple-id YOUR_APPLE_ID --team-id YOUR_TEAM_ID
   ```

3. **XcodeGen**, if it isn't installed: `brew install xcodegen`.

### What the script does

`scripts/release-app.sh` refuses to start without a Mac with Apple silicon, a team ID, XcodeGen, `notarytool`, a Developer ID certificate for that team, and `HEAD` tagged with the version in `app/project.yml` (for example `v0.2.0`). It then:

1. Checks out `HEAD` into a temporary folder with `git worktree`, and builds there. Uncommitted edits, a `Local.xcconfig`, and other ignored files in your checkout can't reach the signed app.
2. Warns if your Xcode or XcodeGen version differs from the pins in `.github/workflows/swift.yml`.
3. Builds the Release configuration for Apple silicon only, with Developer ID signing, a secure timestamp, and entitlements forced off.
4. From 0.4.0, builds the server runtime with `scripts/build-runtime.sh` into the app's `Contents/Resources/runtime`, signing each program file in it with the same certificate. It stops if the server's version differs from the app's. Then it signs the app again, because its contents changed. See [development.md](development.md#the-server-runtime).
5. Checks the signature (authority, team, hardened runtime, timestamp, no entitlements) before uploading anything.
6. Submits the app to Apple, waits, and fails unless Apple's status is Accepted, printing the command, with the submission id, to read Apple's log.
7. Staples the ticket to the app and checks that Gatekeeper accepts it as notarized.
8. Puts the app and a link to Applications in a disk image, signs it, has Apple notarize it too, staples it, and checks that Gatekeeper accepts it. Both are stapled, so the disk image and the app open without an internet connection.
9. Writes to `app/build/release/`: `BridgeMailMCP-X.Y.Z.dmg`, its `.sha256`, and `BridgeMailMCP-X.Y.Z.build-info.txt` (commit, tag, signer with team ID, both notarization submissions, tool versions, the runtime's Python and uv versions, SHA-256). Paste the build info into the release notes.

To use a different notary profile name, set `BRIDGE_MAIL_MCP_NOTARY_PROFILE`. For a trial run from an untagged commit, set `BRIDGE_MAIL_MCP_TRIAL=1`. It still signs and notarizes, but names the output `BridgeMailMCP-X.Y.Z-trial.dmg`; never upload it to a release.

To check a build without sending anything to Apple, set `BRIDGE_MAIL_MCP_NO_NOTARIZE=1`. It does every step except notarizing and stapling, and names the output `BridgeMailMCP-X.Y.Z-unnotarized.dmg`. It opens on the Mac that built it, but Gatekeeper refuses it anywhere else.

If notarization fails, the usual causes are a missing secure timestamp, a missing hardened runtime, or an unsigned file inside the app; the script checks the first two before uploading, and `build-runtime.sh` checks every file in the runtime.

## If something goes wrong

- A bad release is never deleted or retagged. Fix it in a patch release and note the problem in the changelog.
- If a release has a security problem, mark the GitHub release as a pre-release with a warning at the top of its notes, and publish the fix as soon as possible.
