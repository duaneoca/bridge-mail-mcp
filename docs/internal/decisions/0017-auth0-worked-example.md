# 0017: Auth0 is the worked example identity provider

Status: accepted, 2026-12-09.

## Context

The server works with any OpenID Connect provider that issues signed JWT access tokens. The docs need one complete, tested walkthrough. The provider must be reachable from the internet, because the AI vendor's cloud talks to it directly.

## Decision

- `docs/remote.md` walks through Auth0 in full: every screen, field, and value, what each setting does, how to check it worked, and every error the reader can hit.
- The walkthrough uses Auth0's Resource Parameter Compatibility Profile, so the `resource` parameter MCP clients send sets the token's audience to the server's public URL.
- Other providers get a short checklist of what they must support, not a walkthrough.

## Why

- Auth0 is hosted, so the reader has nothing else to run or expose. Self-hosted providers (Keycloak, Pocket ID) need their own server and tunnel, which is too much for the reader the docs are written for.
- It has a free tier, MFA and passkeys, JWT access tokens per API, and both pre-registered and dynamic registration.
- The owner chose it on the condition that the documentation is very thorough.

## Consequences

- Auth0's dashboard changes over time. The manual release checklist includes following the walkthrough word for word against a real tenant.
- Choosing Auth0 for the docs doesn't tie the code to it. Tests use locally generated keys, and nothing in the server names a provider.
