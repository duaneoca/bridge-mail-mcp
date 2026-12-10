"""The identity provider's signing keys: OIDC discovery, then the key set.

Keys are cached for an hour. A token naming a key ID the cache doesn't have
causes a refetch at most once a minute, so a stream of bad tokens can't make
the server hammer the provider. If a refetch fails, the keys already fetched
stay in use for up to four hours, then every token is refused until a fetch
works. Ages count time the Mac spends asleep.
"""

import logging
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any, Final

import anyio
import httpx2
from jwt import PyJWK

from bridge_mail_mcp.auth.fetch import (
    DISCOVERY_MAX_BYTES,
    KEYS_MAX_BYTES,
    FetchError,
    fetch_json,
)
from bridge_mail_mcp.settings import is_https_url

_log = logging.getLogger(__name__)

KEYS_FRESH_FOR: Final = 3600.0
REFETCH_AT_MOST_EVERY: Final = 60.0
KEYS_USABLE_FOR: Final = 4 * 3600.0
MAX_KEYS: Final = 50
MAX_KEY_ID: Final = 256
SIGNING_KEY_TYPES: Final = frozenset({"RSA", "EC", "OKP"})
# Members only a private or symmetric key has. A provider that publishes one
# has made a serious mistake, and its key set isn't trusted at all.
PRIVATE_MEMBERS: Final = frozenset({"d", "p", "q", "dp", "dq", "qi", "oth", "k"})


class ProviderUnavailableError(Exception):
    """No usable keys: the provider couldn't be reached, or its answers were refused."""


def awake_or_asleep() -> float:
    """Seconds on a clock that keeps counting while the Mac sleeps.

    time.monotonic stops during sleep on macOS, so a key set an hour old by
    the wall could still look fresh after a night asleep.
    """
    return time.clock_gettime(time.CLOCK_MONOTONIC)


@dataclass(frozen=True)
class SigningKey:
    key: Any  # a cryptography public key object
    algorithm: str | None  # the key's own "alg", when the provider gives one


def discovery_url(issuer: str) -> str:
    """OpenID Connect Discovery: the issuer without a trailing slash, then the well-known path."""
    return issuer.rstrip("/") + "/.well-known/openid-configuration"


def parse_key_set(document: Mapping[str, Any]) -> dict[str, SigningKey]:
    """The usable signing keys by key ID. Raises FetchError for a set that can't be trusted."""
    entries = document.get("keys")
    if not isinstance(entries, list) or len(entries) > MAX_KEYS:
        raise FetchError("the key set isn't a list of at most 50 keys")
    found: dict[str, SigningKey] = {}
    repeated: set[str] = set()
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        if PRIVATE_MEMBERS & entry.keys():
            raise FetchError("the key set contains a private or symmetric key")
        kid = entry.get("kid")
        if not isinstance(kid, str) or not 1 <= len(kid) <= MAX_KEY_ID:
            continue
        if entry.get("kty") not in SIGNING_KEY_TYPES or entry.get("use", "sig") != "sig":
            continue
        algorithm = entry.get("alg")
        if algorithm is not None and not isinstance(algorithm, str):
            continue
        try:
            parsed = PyJWK(entry)
        except Exception:  # noqa: BLE001, S112 - PyJWK raises many types (alg "none" raises NotImplementedError); such a key is skipped
            continue
        if kid in found or kid in repeated:
            # Two keys with one ID: neither can be chosen safely.
            repeated.add(kid)
            found.pop(kid, None)
            continue
        found[kid] = SigningKey(parsed.key, algorithm)
    return found


@dataclass
class ProviderKeys:
    """The keys of one issuer. One per issuer: a changed issuer gets a new one."""

    issuer: str
    client: httpx2.AsyncClient
    monotonic: Callable[[], float] = awake_or_asleep
    _keys: dict[str, SigningKey] | None = field(default=None, init=False)
    _fetched_at: float = field(default=0.0, init=False)
    _last_attempt: float | None = field(default=None, init=False)
    _lock: anyio.Lock = field(default_factory=anyio.Lock, init=False)

    async def key(self, kid: str) -> SigningKey | None:
        """The key with this ID, or None if the provider has none.

        Raises ProviderUnavailableError when there are no usable keys at all.
        """
        known = self._fresh_key(kid)
        if known is not None:
            # No lock: a refetch in progress never holds up a key already known.
            return known
        async with self._lock:
            known = self._fresh_key(kid)
            if known is not None:
                return known
            now = self.monotonic()
            if self._last_attempt is None or now - self._last_attempt >= REFETCH_AT_MOST_EVERY:
                self._last_attempt = now
                await self._refresh()
            now = self.monotonic()
            if self._keys is None or now - self._fetched_at >= KEYS_USABLE_FOR:
                raise ProviderUnavailableError
            return self._keys.get(kid)

    def _fresh_key(self, kid: str) -> SigningKey | None:
        keys = self._keys
        if keys is None or self.monotonic() - self._fetched_at >= KEYS_FRESH_FOR:
            return None
        return keys.get(kid)

    async def _fetch_keys(self) -> dict[str, SigningKey]:
        discovery = await fetch_json(self.client, discovery_url(self.issuer), DISCOVERY_MAX_BYTES)
        # Exactly equal, as OpenID Connect Discovery requires, so a document
        # served for another issuer is never used for this one.
        if discovery.get("issuer") != self.issuer:
            raise FetchError("the discovery document names a different issuer")
        jwks_uri = discovery.get("jwks_uri")
        if not isinstance(jwks_uri, str) or not is_https_url(jwks_uri):
            raise FetchError("the discovery document has no usable https:// jwks_uri")
        keys = parse_key_set(await fetch_json(self.client, jwks_uri, KEYS_MAX_BYTES))
        if not keys:
            # Keep the keys already fetched rather than refuse every token.
            raise FetchError("the key set has no usable signing keys")
        return keys

    async def _refresh(self) -> None:
        try:
            keys = await self._fetch_keys()
        except FetchError as exc:
            _log.warning("Couldn't fetch the identity provider's keys: %s", exc)
            return
        except Exception as exc:  # noqa: BLE001 - the type is enough; keep the old keys
            _log.warning("Couldn't fetch the identity provider's keys: %s", type(exc).__name__)
            return
        self._keys, self._fetched_at = keys, self.monotonic()
