# 0007: Convert HTML with the standard library; no GPL-family dependencies

Status: accepted, 2026-12-07

## Decision

- HTML email is converted to plain text with Python's built-in `html.parser`, in `mime.py`. The project does not depend on `html2text`.
- Runtime dependencies must use a permissive license (MIT, BSD, Apache, ISC, PSF) or MPL-2.0. GPL, LGPL, and AGPL dependencies are not allowed. CI fails if one appears.

## Why

- `html2text` is GPL-3.0. This project is MIT and will ship a bundled runtime in a DMG (M4), so a GPL dependency would put conditions on the whole distribution.
- HTML parsing of untrusted email is a security-sensitive path. A small converter built on the standard library is easier to review, has no extra supply-chain risk, and never fetches anything.
- MPL-2.0 (for example `certifi`) is file-level copyleft and fine to ship unmodified.

## Consequences

- `mime.py` owns HTML to text, including dropping scripts, styles, and images, and keeping link text without following links. It is covered by the hostile MIME fuzz tests.
- Adding a dependency means checking its license and its own dependencies' licenses. The `audit` CI job checks every runtime Python dependency in the locked macOS resolution against an allowlist, so an unknown or missing license fails too. It does not cover the Python interpreter or other files bundled in the M4 DMG; M4 adds that.
