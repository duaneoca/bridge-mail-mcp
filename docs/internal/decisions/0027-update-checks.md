# 0027: The app checks for updates once a day

Status: accepted, 2026-12-21. Built in M4 step 7.

## Decision

The app asks GitHub once a day for the latest release, and shows a newer one in its menu. The user can switch this off, or check at any time. The user downloads and replaces the app, which then updates the server (0023).

The app also warns when a running server is older than the installed one, and offers to restart Claude Desktop after asking.

## Why

- The owner once had an old server running with no sign of it in the app, and every tool refused.
- A program that reads mail needs its security fixes noticed.
- Updating from inside the app, with a component such as Sparkle, would add a dependency, an update feed to publish, and another signing key to protect.

## Consequences

- The app itself makes a network connection off the Mac, which it never did before. It sends no account, address, or identifier. GitHub sees the Mac's internet address, as for any web request.
- The reply is untrusted. The app reads only the version number, refuses anything that isn't one, limits the size, and builds the download link itself.
- A failed check changes nothing and doesn't change the icon's color. The daily check tries again an hour later, not sooner.
- The request refuses redirects and sends a fixed `Accept-Language`, so it reaches only `api.github.com` and carries nothing about the user beyond the internet address.
