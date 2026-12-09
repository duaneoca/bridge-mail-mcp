# 0011: The menu bar app requires macOS 15

Status: accepted, 2026-12-08

## Decision

The menu bar app's minimum macOS version is 15 (Sequoia). The Python server has no separate minimum beyond what Python 3.13 and Proton Mail Bridge need.

## Why

- macOS 27 is current. macOS 15 is two releases behind it, so most Macs that run current Proton Mail Bridge also run 15 or later.
- macOS 15 has the SwiftUI APIs the app needs (the Observation framework, `MenuBarExtra`, window management, and `SMAppService` for launch at login) without fallbacks for older systems. Fewer code paths means less to test.
- The project has one maintainer. Supporting macOS 14 would add a second set of behaviors to check before every release.

## Consequences

- People on macOS 14 or earlier can still use the server and the `bridge-mail-mcp` commands, but not the app. `docs/app.md` and `docs/install.md` say so.
- The app's Xcode project sets the deployment target to 15.0, and CI builds against it.
- Raising the minimum later needs a new record.
