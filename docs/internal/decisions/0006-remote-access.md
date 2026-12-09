# 0006: Remote access through HTTP, a tunnel, and OAuth

Status: accepted, 2026-12-07. Built in milestone 3.

## Context

The owner wants cloud agents, which run while the Mac is unattended, to read mail. Those agents call remote MCP servers by URL from the vendor's cloud. Client relays, like Claude Desktop's, need the desktop app running and don't reach every cloud agent.

## Decision

- The server gains a Streamable HTTP transport that listens on `127.0.0.1` only, run by a launchd agent.
- The user exposes it through a tunnel. The docs cover Cloudflare Tunnel and Tailscale Funnel. A tailnet without Funnel doesn't work, because cloud clients aren't on it.
- The server is an OAuth resource server under the MCP authorization spec. It never issues tokens. Any standards-compliant OpenID Connect provider does, configured by issuer URL.
- Every request is checked before MCP handling: signature against the provider's keys, issuer, audience equal to the server's URL, expiry, and the subject in an allowlist.
- Remote callers have their own ceiling, `remote.max_profile`, default `read_only`.
- The milestone order puts this after the menu bar app (M2), so the app can manage and show the remote service.

## Why

- Writing an authorization server is where these projects usually go wrong. A mature identity provider handles sign-in, MFA, and token issuing.
- Binding to loopback means the only way in is through the tunnel, which the user controls.
- A separate remote ceiling limits what a stolen token can do.
- Supporting both tunnels lets users choose: Cloudflare offers edge filtering but can read traffic at its edge; Funnel ends TLS on the Mac but has fewer edge controls.

## Consequences

- This reverses "no network listener" from the original spec, from M3 onward.
- The threat model must cover the identity provider, the tunnel provider, and token theft.
- The remote and auth code gets an independent security review before release.
- Client registration was left open here and decided in `0016-oauth-client-registration.md`.
