# 0004: Pin Bridge's certificate only when the user confirms

Status: accepted, 2026-12-07. Extended by 0025.

## Decision

The server never pins a certificate on its own. `bridge-mail-mcp setup` connects to Bridge, shows the certificate's SHA-256 fingerprint, and saves it only after the user types `yes`. At run time, the server compares the certificate's fingerprint with the pin before sending the password. A missing pin or a mismatch stops the connection with a plain-language error. `setup --repin` replaces the pin.

## Why

- Hard rule 8: never fall back to unverified TLS silently. Pinning automatically on first run would trust whatever answered first, without the user knowing.
- Bridge uses a self-signed certificate, so ordinary certificate validation doesn't apply. Pinning is the check.
- Bridge regenerates its certificate on some upgrades. Making re-pinning a deliberate step means a changed certificate is noticed, not absorbed.

## Consequences

- A Bridge upgrade can stop the server until the user re-pins. This breaks remote use until someone is at the Mac (or, from M2, the app). The troubleshooting guide covers it.
- The first pin relies on Bridge running on the same Mac. The connection never leaves the computer, which makes interception at setup unlikely.
