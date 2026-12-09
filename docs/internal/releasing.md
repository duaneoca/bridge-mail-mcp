# Releasing

Each milestone ends with a release. M1 is `0.1.0`, M2 `0.2.0`, M3 `0.3.0`, M4 `0.4.0`, and M5 `1.0.0`. Patch releases (`0.1.1`) fix bugs between milestones.

## Before you start

- Every done criterion for the milestone in `SPEC.md` section 13 is met.
- CI is green on `main`.
- No open PRs that should be in this release.
- The Xcode and XcodeGen pins in `.github/workflows/swift.yml` are current. Dependabot doesn't update them; see [development.md](development.md#updating-xcode-or-xcodegen-in-ci).
- Private vulnerability reporting is on (repo Settings > Code security), because SECURITY.md relies on it.
- From 0.2.0: the one-time setup in [the signed app](#the-signed-app) is done on the Mac you release from.

## Steps

1. **Run the manual checklist** in [testing.md](testing.md) for the parts that exist in this release. Note anything that failed and fix it before continuing.

2. **Prepare the release PR** on a branch named `release/vX.Y.Z`:
   - In `CHANGELOG.md`, rename `## [Unreleased]` to `## [X.Y.Z] - YYYY-MM-DD` and add a new empty `## [Unreleased]` above it.
   - Set `version = "X.Y.Z"` in `server/pyproject.toml` and run `uv lock`.
   - From 0.2.0: set `MARKETING_VERSION` to `"X.Y.Z"` in `app/project.yml`, and add 1 to `CURRENT_PROJECT_VERSION`.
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

   From 0.2.0, build the signed app from the tag and attach it (see [the signed app](#the-signed-app)), then add its SHA-256 to the top of the release notes:

   ```bash
   BRIDGE_MAIL_MCP_TEAM_ID=YOUR_TEAM_ID scripts/release-app.sh
   ```

   ```bash
   gh release upload vX.Y.Z app/build/release/BridgeMailMCP-X.Y.Z.zip app/build/release/BridgeMailMCP-X.Y.Z.zip.sha256
   ```

5. **Check the release.** On a clean checkout of the tag, follow `docs/install.md` from the start and confirm the assistant lists folders. From 0.2.0, download the app from the release page in a browser, on a Mac or user account that never built it, and confirm it opens with only the "downloaded from the internet" prompt.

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

`scripts/release-app.sh` refuses to start without a team ID, XcodeGen, `notarytool`, a clean checkout, a Developer ID certificate for that team, and `HEAD` tagged with the version in `app/project.yml` (for example `v0.2.0`), so a release zip always matches the tagged source. It then builds the Release configuration with Developer ID signing and a secure timestamp, and checks the signature (authority, team, hardened runtime, timestamp, no entitlements) before uploading anything. It submits to Apple and waits, fails unless Apple's status is Accepted (with the command to read Apple's log), staples the ticket to the app, checks that Gatekeeper accepts it as notarized, and writes `app/build/release/BridgeMailMCP-X.Y.Z.zip` and its `.sha256`.

To use a different notary profile name, set `BRIDGE_MAIL_MCP_NOTARY_PROFILE`. For a trial run from an untagged commit or a checkout with uncommitted changes, set `BRIDGE_MAIL_MCP_TRIAL=1`. It still signs and notarizes, but names the output `BridgeMailMCP-X.Y.Z-trial.zip`; never upload it to a release.

If notarization fails, the script prints the command, with the submission id, to see Apple's log. The usual causes are a missing secure timestamp, a missing hardened runtime, or an unsigned file inside the app; the script checks the first two before uploading.

## If something goes wrong

- A bad release is never deleted or retagged. Fix it in a patch release and note the problem in the changelog.
- If a release has a security problem, mark the GitHub release as a pre-release with a warning at the top of its notes, and publish the fix as soon as possible.
