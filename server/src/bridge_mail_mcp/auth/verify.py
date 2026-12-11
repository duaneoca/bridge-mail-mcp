"""Check one access token, and the SDK's TokenVerifier built on it.

Order: size and shape before any parsing, then the header (algorithm on the
allowlist, a key ID, no header that changes how the token is read), then the
key (known, of the type the algorithm needs), then the signature and claims
with PyJWT, then the subject against the allowed list read from the settings
for this request. Any failure is a fixed reason code. The token itself and
its claims are never logged.
"""

import logging
import math
import re
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from typing import Any, Final, Literal

import httpx2
import jwt
from cryptography.hazmat.primitives.asymmetric import ec, ed25519, rsa
from mcp.server.auth.provider import AccessToken

from bridge_mail_mcp import logs
from bridge_mail_mcp.auth.fetch import new_client
from bridge_mail_mcp.auth.keys import ProviderKeys, ProviderUnavailableError, SigningKey
from bridge_mail_mcp.settings import Remote

_log = logging.getLogger(__name__)

MAX_TOKEN_BYTES: Final = 8 * 1024
LEEWAY_SECONDS: Final = 60
MIN_RSA_BITS: Final = 2048
ALGORITHMS: Final = ("RS256", "PS256", "ES256", "EdDSA")
REQUIRED_CLAIMS: Final = ("iss", "aud", "exp", "iat", "sub")
# Headers that change how a token is read, or point at keys of the sender's
# choosing. Keys only ever come from the provider's key set.
REFUSED_HEADERS: Final = frozenset({"crit", "b64", "jku", "jwk", "x5u", "x5c"})
MAX_SCOPES: Final = 64
MAX_SCOPE_LENGTH: Final = 128
MAX_CLIENT_ID: Final = 255
# The most a token may be issued for (exp - iat), and the most it may have
# left. A stolen token can't be withdrawn here, so it must run out soon.
# Auth0's default is 24 hours; the guide sets one hour.
MAX_LIFETIME_SECONDS: Final = 24 * 3600
# Scopes this server knows. A `scope` claim that names none of them says
# nothing about mail, like "openid profile", and isn't used to narrow.
MAIL_SCOPES: Final = frozenset({"mail:read", "mail:organize"})
_COMPACT_JWT: Final = re.compile(r"[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+")

Reason = Literal[
    "remote_off",
    "too_large",
    "malformed",
    "algorithm",
    "header",
    "unknown_key",
    "key_mismatch",
    "provider_unreachable",
    "bad_signature",
    "expired",
    "not_yet_valid",
    "wrong_issuer",
    "wrong_audience",
    "missing_claim",
    "invalid_claim",
    "too_long_lived",
    "subject_not_allowed",
    "internal_error",
]


class Rejected(Exception):  # noqa: N818 - a result, not a failure of the server
    def __init__(self, reason: Reason) -> None:
        super().__init__(reason)
        self.reason: Reason = reason


@dataclass(frozen=True)
class VerifiedToken:
    subject: str
    scopes: frozenset[str]
    expires_at: int
    client_id: str


def _key_fits(algorithm: str, key: SigningKey) -> bool:
    """The key's type must be the one the algorithm needs, so no key is used two ways."""
    if key.algorithm is not None and key.algorithm != algorithm:
        return False
    public = key.key
    if algorithm in ("RS256", "PS256"):
        return isinstance(public, rsa.RSAPublicKey) and public.key_size >= MIN_RSA_BITS
    if algorithm == "ES256":
        return isinstance(public, ec.EllipticCurvePublicKey) and isinstance(
            public.curve, ec.SECP256R1
        )
    return algorithm == "EdDSA" and isinstance(public, ed25519.Ed25519PublicKey)


def _scope_names(values: Iterable[Any]) -> set[str]:
    return {
        value
        for value in values
        if isinstance(value, str) and 0 < len(value) <= MAX_SCOPE_LENGTH and value.isprintable()
    }


def scopes_of(claims: dict[str, Any]) -> frozenset[str]:
    """Mail scopes the token grants: those every claim present agrees on.

    The claims are `scope` (space-separated), `scp` and `permissions` (lists or
    strings). Providers put different things in each: with Auth0's RBAC,
    `permissions` holds everything the user may have (empty: nothing), and
    `scope` what the client asked for this time. A scope must be in each claim
    present, so a client that asked only for mail:read gets only mail:read, and
    a user granted nothing gets nothing. One exception: a `scope` naming no mail
    scope (`"openid offline_access"`) is about sign-in, not mail, and is left
    out, so a client that asks only for sign-in still gets the user's
    `permissions`. Exact names only; anything that isn't a short printable
    string is ignored.
    """
    granted: frozenset[str] | None = None
    every: set[str] = set()
    for name in ("scope", "scp", "permissions"):
        value = claims.get(name)
        if isinstance(value, str):
            names = _scope_names(value.split(" "))
        elif isinstance(value, list):
            names = _scope_names(value)
        else:
            continue
        every |= names
        mail = frozenset(names) & MAIL_SCOPES
        if name == "scope" and not mail:
            continue
        granted = mail if granted is None else granted & mail
    if len(every) > MAX_SCOPES:
        raise Rejected("invalid_claim")
    return granted or frozenset()


def _decode(token: str, algorithm: str, key: SigningKey, remote: Remote) -> dict[str, Any]:
    try:
        claims: dict[str, Any] = jwt.decode(
            token,
            key.key,
            algorithms=[algorithm],
            audience=remote.public_url,
            issuer=remote.issuer,
            leeway=LEEWAY_SECONDS,
            options={"require": list(REQUIRED_CLAIMS), "strict_aud": False},
        )
    except jwt.InvalidSignatureError:
        raise Rejected("bad_signature") from None
    except jwt.ExpiredSignatureError:
        raise Rejected("expired") from None
    except jwt.ImmatureSignatureError:
        raise Rejected("not_yet_valid") from None
    except jwt.InvalidIssuerError:
        raise Rejected("wrong_issuer") from None
    except jwt.InvalidAudienceError:
        raise Rejected("wrong_audience") from None
    except jwt.MissingRequiredClaimError:
        raise Rejected("missing_claim") from None
    except jwt.DecodeError:
        raise Rejected("malformed") from None
    except jwt.InvalidTokenError:
        raise Rejected("invalid_claim") from None
    return claims


def _seconds(value: Any) -> float:
    """A NumericDate. PyJWT has checked it's a number; it may have a fraction.

    Python's JSON reader accepts NaN and Infinity, which every comparison
    would let through, so only finite numbers count.
    """
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise Rejected("invalid_claim")
    try:
        seconds = float(value)  # an int past 1e308 overflows
    except OverflowError:
        raise Rejected("invalid_claim") from None
    if not math.isfinite(seconds):
        raise Rejected("invalid_claim")
    return seconds


def _header(token: str) -> tuple[str, str]:
    """The algorithm and key ID, after the size, shape, and header checks."""
    if len(token) > MAX_TOKEN_BYTES:
        raise Rejected("too_large")
    if not _COMPACT_JWT.fullmatch(token):
        raise Rejected("malformed")
    try:
        header = jwt.get_unverified_header(token)
    except jwt.InvalidTokenError:
        raise Rejected("malformed") from None
    algorithm = header.get("alg")
    if algorithm not in ALGORITHMS:
        raise Rejected("algorithm")
    kid = header.get("kid")
    if REFUSED_HEADERS & header.keys() or not isinstance(kid, str) or not kid:
        raise Rejected("header")
    return str(algorithm), kid


async def check_token(
    token: str, remote: Remote | None, keys: ProviderKeys | None
) -> VerifiedToken:
    """Every check on one token. Raises Rejected with the first reason found."""
    if (
        remote is None
        or keys is None
        or not remote.enabled
        or remote.missing_for_start
        or remote.issuer != keys.issuer
    ):
        raise Rejected("remote_off")
    algorithm, kid = _header(token)
    try:
        key = await keys.key(kid)
    except ProviderUnavailableError:
        raise Rejected("provider_unreachable") from None
    if key is None:
        raise Rejected("unknown_key")
    if not _key_fits(algorithm, key):
        raise Rejected("key_mismatch")
    claims = _decode(token, algorithm, key, remote)
    subject = claims.get("sub")
    if not isinstance(subject, str) or not subject:
        raise Rejected("invalid_claim")
    expires, issued = _seconds(claims.get("exp")), _seconds(claims.get("iat"))
    if (
        expires - issued > MAX_LIFETIME_SECONDS + LEEWAY_SECONDS
        or expires > time.time() + MAX_LIFETIME_SECONDS + LEEWAY_SECONDS
    ):
        raise Rejected("too_long_lived")
    if subject not in remote.allowed_subjects:
        raise Rejected("subject_not_allowed")
    client_id = next(
        (
            value
            for value in (claims.get("client_id"), claims.get("azp"))
            if isinstance(value, str) and 0 < len(value) <= MAX_CLIENT_ID and value.isprintable()
        ),
        "unknown",
    )
    return VerifiedToken(
        subject=subject,
        scopes=scopes_of(claims),
        expires_at=int(expires),
        client_id=client_id,
    )


@dataclass
class RemoteTokenVerifier:
    """The SDK's TokenVerifier for the HTTP server.

    `remote` reads the current remote settings; it's called for every token,
    so a changed issuer, address, or subject list applies to the next request.
    `on_rejected` is told each rejection's reason, for the heartbeat's count.
    """

    remote: Callable[[], Remote | None]
    on_rejected: Callable[[Reason], None] | None = None
    transport: httpx2.AsyncBaseTransport | None = None
    _http: httpx2.AsyncClient | None = field(default=None, init=False)
    _keys: ProviderKeys | None = field(default=None, init=False)

    def _keys_for(self, remote: Remote | None) -> ProviderKeys | None:
        issuer = remote.issuer if remote is not None else None
        if issuer is None:
            return None
        if self._http is None:
            self._http = new_client(self.transport)
        if self._keys is None or self._keys.issuer != issuer:
            self._keys = ProviderKeys(issuer, self._http)
        return self._keys

    async def verify_token(self, token: str) -> AccessToken | None:
        """Never raises: the SDK turns an exception into a 500, not a 401."""
        try:
            remote = self.remote()
            verified = await check_token(token, remote, self._keys_for(remote))
        except Rejected as rejected:
            self._refused(rejected.reason)
            return None
        except Exception as exc:  # noqa: BLE001 - refuse; the type is enough to find the bug
            _log.error("Checking a remote token failed unexpectedly (%s)", type(exc).__name__)
            self._refused("internal_error")
            return None
        return AccessToken(
            token=token,
            client_id=verified.client_id,
            scopes=sorted(verified.scopes),
            expires_at=verified.expires_at,
            resource=remote.public_url if remote is not None else None,
            subject=verified.subject,
        )

    def _refused(self, reason: Reason) -> None:
        logs.repeats.info(_log, f"Refused a remote request: {reason}")
        if self.on_rejected is None:
            return
        try:
            self.on_rejected(reason)
        except Exception as exc:  # noqa: BLE001 - verify_token never raises
            _log.error("Counting a refused remote request failed (%s)", type(exc).__name__)

    async def close(self) -> None:
        if self._http is not None:
            await self._http.aclose()
            self._http = None
            self._keys = None
