# 0015: Ship the menu bar app signed and notarized from 0.2.0

Status: accepted, 2026-12-09. Changes the M2 install path in 0014 and the packaging timeline in SPEC section 9. Amended by 0028.

## Decision

From release 0.2.0, the menu bar app is attached to each GitHub release as a zip, signed with the owner's Developer ID and notarized by Apple. `scripts/release-app.sh` builds, signs, notarizes, staples, and zips it on the owner's Mac. Users download it, unzip it, and move it to Applications.

Building from source stays possible for anyone, with or without an Apple account (`docs/internal/development.md`). The disk image, building the release in CI, and the Homebrew cask stay in M5.

## Why

- The owner has an Apple developer account, so signing costs nothing extra.
- Building from source needs Xcode (several GB) and Homebrew. That is too much for the reader the docs are written for: someone with a Mac and a Proton plan who isn't a developer.
- A notarized app opens without Gatekeeper warnings. An unsigned or ad-hoc download would teach users to click past security prompts.

## How

- Signing happens on the owner's Mac, not in CI, so no signing key or Apple credential is stored in GitHub. The script names a `notarytool` keychain profile and reads the team ID from an environment variable; it contains no secrets.
- Before submitting to Apple, the script checks the signature: Developer ID authority, the expected team, hardened runtime, a secure timestamp, and no entitlements. After notarization it staples the ticket and checks that Gatekeeper accepts the app.
- The script builds from a fresh checkout of the tagged commit, so nothing uncommitted on the owner's Mac reaches the app, and refuses an untagged commit unless it is a trial run, whose output is named `-trial`.
- The release notes give the commit, the signer with its team ID, and the zip's SHA-256. The install guide shows users how to check the team ID with `spctl`.

## Consequences

- Each release needs the owner at the Mac to run the script. `docs/internal/releasing.md` lists the one-time setup and the step.
- A fork can't ship under the owner's identity. Forks build from source or sign with their own team.
- The `install.md` app section becomes download, unzip, move. The build-from-source steps move to `development.md`.
- If the Developer ID certificate expires, apps already signed keep working, because their signatures are timestamped; new releases need a renewed certificate. If Apple revokes it, apps signed with it stop opening.
