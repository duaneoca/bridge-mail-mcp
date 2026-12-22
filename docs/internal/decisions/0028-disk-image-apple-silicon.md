# 0028: From 0.4.0 the app is a disk image for Apple silicon

Status: accepted, 2026-12-21. Built in M4 step 3. Amends 0015.

## Decision

- The release is a signed, notarized disk image instead of a zip, built by `scripts/release-app.sh` on the owner's Mac. Building it in CI stays in M5.
- The app runs only on Macs with Apple silicon.

## How

- The app is built for arm64 only, and the server runtime it carries is checked to be arm64 only.
- The script notarizes and staples the app, then puts it in a disk image with a link to Applications, signs the image, and notarizes and staples that too. Both open without an internet connection.
- The image is HFS+ with ULMO (LZMA) compression: about 24 MB, against about 39 MB for APFS with the same compression and 54 MB with the usual UDZO. Every Mac the app supports (macOS 15 or later) opens it.

## Why

- With a disk image, the user drags the app to Applications in one window. A zip leaves it in Downloads, where macOS can run it from a temporary place.
- SPEC listed the disk image under both M4 and M5. M4's done criteria start from it.
- `cryptography`, which the server needs to check certificates and sign-in tokens, has no ready-made package for Intel Macs in the version we use (51.0.1). Supporting Intel would mean building our own or using an old version.

## Consequences

- Intel Macs can't use the app from 0.4.0 on. The install guide says so first.
- The download is smaller than one that supports both.
