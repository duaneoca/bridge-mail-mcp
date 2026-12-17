# 0013: The server reports certificate pin status in its heartbeat

Status: accepted, 2026-12-08. Amended by [0021](0021-pin-check-at-start.md): the server also checks the certificate on its own while the status is unknown.

## Decision

Each server's heartbeat row records the result of the last time it checked Bridge's certificate against the pin: `pin_ok` (1, 0, or empty when it hasn't checked yet) and `pin_checked_at`. The result comes from the server's own real connections only, that is tool calls; the server makes no extra connections to find out. (`check` runs in its own process, which has no heartbeat row, so its result isn't recorded.) Each beat the server also reads the pin file, which is a local read: a missing or unusable pin shows as 0 straight away, and a connection's result counts only while the pin it was checked against is still the saved one and the Bridge address is unchanged, so after `setup --repin` the status goes back to not checked yet. This changes `activity.db` to format 2. A server that finds a format 1 file adds the two columns in one transaction, setting the format version last.

## Why

- SPEC section 8 shows the menu bar icon red when the certificate doesn't match the pin. The app can't find this out itself: hard rule 10 keeps it away from IMAP, and the heartbeat had no field for it.
- Reusing real connections adds no network traffic and no new code that connects to Bridge.

## Consequences

- Until the assistant makes a call, the app shows the certificate as not checked yet, not as good or bad.
- A failed connection that never reached the certificate (Bridge not running) leaves the last result as it was. The Bridge reachable field covers that case.
- An older server (0.1.0) refuses a format 2 activity log, because it refuses any format it doesn't know. The upgrade note in `CHANGELOG.md` says to update the server before or with the app.
- The app reads both formats, and treats the pin as unknown on format 1.
