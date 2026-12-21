# 0028: From 0.4.0 the app is a disk image for Apple silicon

Status: accepted, 2026-12-21. To be built in M4. Amends 0015.

## Decision

- The release is a signed, notarized disk image instead of a zip, built by `scripts/release-app.sh` on the owner's Mac. Building it in CI stays in M5.
- The app runs only on Macs with Apple silicon.

## Why

- With a disk image, the user drags the app to Applications in one window. A zip leaves it in Downloads, where macOS can run it from a temporary place.
- SPEC listed the disk image under both M4 and M5. M4's done criteria start from it.
- `cryptography`, which the server needs to check certificates and sign-in tokens, has no ready-made package for Intel Macs in the version we use (51.0.1). Supporting Intel would mean building our own or using an old version.

## Consequences

- Intel Macs can't use the app from 0.4.0 on. The install guide says so first.
- The download is smaller than one that supports both.
