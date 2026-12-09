# 0016: Client registration is the identity provider's job

Status: accepted, 2026-12-09. Closes the open "Remote OAuth client registration" row in SPEC section 11.

## Context

Under the MCP authorization spec, an AI client has to be registered with the identity provider before it can get a token. There are three ways: the user registers it by hand (pre-registered), the client registers itself (dynamic client registration), or the client publishes a metadata document the provider reads (client ID metadata documents). Some cloud clients only support one of these.

## Decision

- bridge-mail-mcp is a resource server only. It never issues tokens, never registers clients, and offers no registration endpoint.
- Its protected resource metadata names the identity provider. How clients register is decided by what that provider allows.
- The docs default to a pre-registered client: the user creates one application in the provider for each AI client and gives the client its ID.
- The docs explain when a client needs dynamic registration and how to turn it on in the worked example provider, with its risks.

## Why

- Registration is part of the authorization server, which this project decided not to write (`0006-remote-access.md`).
- Pre-registration is the smallest surface: only applications the user created can ask for tokens.
- Leaving it to the provider means a client that needs dynamic registration still works, without any code here.

## Consequences

- The server's token checks don't change with the registration method. A token from any registered client is checked the same way: signature, issuer, audience, expiry, subject.
- Open dynamic registration at the provider lets anyone create a client. That alone doesn't grant access, because the subject allowlist still applies, but the threat model says so.
