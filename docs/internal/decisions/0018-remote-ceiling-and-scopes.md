# 0018: Remote calls are capped by a ceiling and by token scopes

Status: accepted, 2026-12-09.

## Decision

- A call over HTTP may use a tool only if all three allow it: the local settings (profile and tool switches), the remote ceiling `remote.max_profile` (`read_only` or `organize`, default `read_only`), and the token's scopes.
- Two scopes: `mail:read` covers `get_permissions` and the read tools; `mail:organize` covers `create_draft`, `move_message`, `set_flags`, and reading with `mark_as_read`. A token without `mail:read` can call nothing. The scopes are listed in the protected resource metadata.
- Scopes and the ceiling only narrow. Nothing remote can allow a tool the local settings don't.
- `remote.enabled: false` refuses every HTTP call at call time, even if the HTTP server is still running.
- `tools/list` over HTTP is filtered the same way, for display. The call-time check is the enforcement (hard rule 4).

## Why

- A stolen token should be able to do no more than the user chose for remote use, which by default is reading.
- Requiring a scope fails closed: a token from a misconfigured provider that carries no scopes gets nothing.
- Two scopes match the two profiles, so the user has one idea to learn.

## Consequences

- `policy.check_call` takes the call context and the token's scopes. The stdio path passes the local context and no scope limit, so local behavior doesn't change.
- The Auth0 walkthrough creates both scopes as API permissions.
