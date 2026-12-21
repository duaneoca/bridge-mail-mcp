# 0012: The menu bar app validates and writes settings in Swift

Status: accepted, 2026-12-08. Amended by 0024.

## Decision

The menu bar app reads, validates, and writes `settings.json` with its own Swift code. It does not run the `bridge-mail-mcp` command to change settings. A shared set of test files in `shared/settings-vectors/` keeps the Swift and Python rules the same: each file is marked valid or invalid with the kind and place of its problem, and both test suites must agree with every mark.

## Why

- The app has to work without knowing where the Python command is installed. In 0.2.0 that is wherever the user downloaded the source; from M4 it is the app's own runtime folder. A settings change shouldn't depend on finding it.
- Settings changes need to be fast and to fail with a plain message the app can show, not with output parsed from another program.
- JSON Schema libraries for Swift don't match Python's strict rules (duplicate keys, `1143.0` for a port, nesting depth, size). Checking those needs a strict parser of our own on either side, and the schema is small enough to check by hand.

## What the app must match

Everything in SPEC section 3: the 64 KB limit, strict UTF-8, no duplicate keys, no `NaN` or `Infinity`, nesting no deeper than 8, no unknown keys, integers written without a decimal point or exponent, booleans as `true` and `false`, loopback hosts only, the `keychain_service` pattern with no trailing newline, and no control characters in `bridge_user`. It writes atomically under the same `.settings.lock`, with mode 0600, sets the same `_about` note, and drops `tools.download_attachment` on save. It refuses to edit a missing or invalid file.

## Consequences

- There are two validators to keep in step. The shared vectors are the contract; a rule added to one side without a vector is a review finding.
- CI also has Python check files the Swift code wrote, so the server accepts whatever the app saves.
- The Swift settings code is a sensitive path and gets the security review.
- If the vectors prove too hard to keep in step, a later record can move the app to the command line once M4 gives it a known runtime path.
