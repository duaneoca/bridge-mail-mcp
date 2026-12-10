"""Checks the OAuth access tokens of remote callers (SPEC section 6, token checks).

The server is a resource server only: it never issues tokens or registers
clients. It fetches the identity provider's discovery document and keys over
verified HTTPS, and checks each token's signature and claims locally.

- `fetch`: size-capped, redirect-free HTTPS GETs of JSON.
- `keys`: OIDC discovery and the key set, cached, with a refetch limit.
- `verify`: the checks on one token, and the SDK's `TokenVerifier`.
"""
