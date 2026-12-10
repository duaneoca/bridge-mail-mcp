"""Fetch a JSON object from the identity provider, with hard limits.

Every request: https only, certificate verified, no redirects, no proxy or
netrc from the environment, a time limit on the whole request, and a size
cap on the bytes as they arrive, uncompressed (a compressed answer is
refused), so a huge, endless, or slow response can't fill memory or hold
the key cache.
"""

import json
from typing import Any, Final

import anyio
import httpx2

from bridge_mail_mcp.settings import is_https_url

# httpx2's timeouts apply to each step (connect, each read), so the whole
# request also has its own limit.
TIMEOUT: Final = httpx2.Timeout(5.0)
TOTAL_SECONDS: Final = 10.0
DISCOVERY_MAX_BYTES: Final = 64 * 1024
KEYS_MAX_BYTES: Final = 256 * 1024


class FetchError(Exception):
    """A fetch failed. The message is a fixed sentence, safe for server.log."""


def new_client(transport: httpx2.AsyncBaseTransport | None = None) -> httpx2.AsyncClient:
    """The one client the verifier uses. `transport` is for tests."""
    return httpx2.AsyncClient(
        timeout=TIMEOUT,
        follow_redirects=False,
        trust_env=False,
        transport=transport,
        limits=httpx2.Limits(max_connections=4, max_keepalive_connections=2),
        headers={"Accept": "application/json", "Accept-Encoding": "identity"},
    )


async def fetch_json(client: httpx2.AsyncClient, url: str, max_bytes: int) -> dict[str, Any]:
    """GET `url` and return its JSON object. Raises FetchError for anything else."""
    if not is_https_url(url):
        raise FetchError("the address isn't a usable https:// address")
    try:
        with anyio.fail_after(TOTAL_SECONDS):
            body = await _read(client, url, max_bytes)
    except TimeoutError:
        raise FetchError(f"the provider didn't answer within {TOTAL_SECONDS:g} seconds") from None
    except httpx2.HTTPError as exc:
        raise FetchError(f"the request failed ({type(exc).__name__})") from None
    try:
        document = json.loads(bytes(body))
    except (ValueError, UnicodeDecodeError):
        raise FetchError("the response wasn't JSON") from None
    if not isinstance(document, dict):
        raise FetchError("the response wasn't a JSON object")
    return document


async def _read(client: httpx2.AsyncClient, url: str, max_bytes: int) -> bytes:
    async with client.stream("GET", url) as response:
        if response.status_code != 200:  # noqa: PLR2004 - redirects are refused too
            raise FetchError(f"the provider answered with HTTP {response.status_code}")
        # A compressed answer could expand far past the cap in one piece, so
        # it's refused; for the rest, the bytes counted are the bytes sent.
        if response.headers.get("Content-Encoding", "identity").lower() != "identity":
            raise FetchError("the response was compressed, which isn't accepted")
        body = bytearray()
        async for chunk in response.aiter_bytes():
            body.extend(chunk)
            if len(body) > max_bytes:
                raise FetchError(f"the response was larger than {max_bytes} bytes")
    return bytes(body)
