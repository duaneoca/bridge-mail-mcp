# 0025: The app compares Bridge's certificate with the exported one

Status: accepted, 2026-12-21. Built in M4 step 5. Extends 0004.

## Decision

In Setup, the user exports Bridge's certificate and picks the file. The app says whether it matches the one Bridge presents. The certificate is trusted only when the user clicks **Trust**. Trusting without comparing is possible, after a warning.

**Trust** sends the fingerprint the user was shown. The server command reads the certificate from Bridge again and saves it only if the fingerprint is the same.

## Why

- Today the user compares 32 pairs of characters by eye, using a Terminal command. Comparing files needs no Terminal, and can't be skimmed.
- Any program can listen on Bridge's port while Bridge is closed, so the comparison is the real check, and it is worth keeping.
- Sending the fingerprint means the certificate that gets saved is the one the user agreed to, even if Bridge's answer changes in between.

## Consequences

- Hard rule 8 holds: nothing is trusted without the user's click.
- Bridge exports its private key alongside the certificate. The app never opens it, and the guide says to delete it.
