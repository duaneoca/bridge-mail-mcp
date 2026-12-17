# 0021: The server checks Bridge's certificate when it starts

Status: accepted, 2026-12-17. Amends 0013. No change to `settings.json` or `activity.db`.

## Context

Decision 0013 put the certificate status in the heartbeat, filled only from real tool calls, so the app said **Not checked yet** until the assistant first read or changed mail. A changed certificate went unnoticed until then, and a user who had just set things up couldn't see that the pin was right.

## Decision

- The heartbeat checks the certificate itself when the settings are usable and not paused, an account is set up, the pin file can be used, the last reachability probe found Bridge listening, and either no connection has answered for the pin and Bridge address saved now, or Bridge has just become reachable again, or the server has just been resumed or its settings have just become usable. Bridge can restart with a new certificate, so an earlier match isn't trusted across a restart.
- The check is `tls.check_pin`: `open_verified` (loopback only, STARTTLS when set, TLS, compare with the pin), then close. Nothing is sent over TLS. No login, and the Keychain is never read.
- It runs on its own thread, one at a time, so a slow Bridge can't hold up the heartbeat. For the same pin and address it is tried at most once a minute, apart from once each time Bridge comes back or the server resumes. A match or a mismatch is an answer, so in practice the server connects once after it starts, once each time Bridge opens again, once on resume, and once after `setup --repin` or an address change.
- The result is recorded the way a tool call's is, so it reaches the app through the existing `pin_ok` and `pin_checked_at` columns.
- A match is logged at info level. A mismatch is a warning, with the fingerprints in `server.log` only. A check that fails before the certificate is logged once until its reason changes. None of them stops the server.
- Tools still check the pin on every connection. This check only tells the app sooner.

## Why

- The owner wanted **Not checked yet** to be rare and a changed certificate to show before the assistant hits it.
- Reusing `open_verified` means no new code compares certificates or decides what is trusted.
- Waiting for the reachability probe keeps the check from running while Bridge is closed, and checking again only while the status is unknown keeps the extra connections to a handful.

## Consequences

- The server makes connections to Bridge that no tool asked for. Each one stops after the TLS handshake.
- While paused, the server doesn't start this check, so the line can say **Not checked yet** while paused. A check that had already started when the user paused finishes (at most 15 seconds, nothing sent over TLS).
- 0013's statement that the server makes no extra connections no longer holds. Its other rules stand.
