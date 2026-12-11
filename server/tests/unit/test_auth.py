"""The remote token verifier (SPEC section 6, token checks).

Keys are generated here; the provider is a fake served through an httpx
mock transport, so nothing leaves the machine. Every hostile token must be
refused before any MCP handling, with its own reason code.
"""

import base64
import json
import time
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from typing import Any

import anyio
import httpx2
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import ec, ed25519, rsa
from jwt.algorithms import ECAlgorithm, OKPAlgorithm, RSAAlgorithm

from bridge_mail_mcp.auth import fetch, keys
from bridge_mail_mcp.auth.verify import (
    MAX_TOKEN_BYTES,
    Reason,
    RemoteTokenVerifier,
    scopes_of,
)
from bridge_mail_mcp.settings import Remote

ISSUER = "https://idp.example.com/"
AUDIENCE = "https://mail.example.com/mcp"
JWKS_URI = "https://idp.example.com/.well-known/jwks.json"
SUBJECT = "auth0|1"
REMOTE = Remote(enabled=True, public_url=AUDIENCE, issuer=ISSUER, allowed_subjects=(SUBJECT,))

RSA_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
# A 1024-bit RSA public key, built from numbers: only its size matters, since
# the size check comes before the signature. No weak key is generated.
SMALL_RSA_PUBLIC = rsa.RSAPublicNumbers(65537, (1 << 1023) | 1).public_key()
EC_KEY = ec.generate_private_key(ec.SECP256R1())
EC384_KEY = ec.generate_private_key(ec.SECP384R1())
ED_KEY = ed25519.Ed25519PrivateKey.generate()


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


def public_jwk(private: Any, kid: str, **extra: Any) -> dict[str, Any]:
    public = private.public_key()
    if isinstance(public, rsa.RSAPublicKey):
        data = json.loads(RSAAlgorithm.to_jwk(public))
    elif isinstance(public, ec.EllipticCurvePublicKey):
        data = json.loads(ECAlgorithm.to_jwk(public))
    else:
        data = json.loads(OKPAlgorithm.to_jwk(public))
    return {**data, "kid": kid, **extra}


DEFAULT_KEYS = [
    public_jwk(RSA_KEY, "rsa"),
    public_jwk(EC_KEY, "ec"),
    public_jwk(ED_KEY, "ed"),
    {**json.loads(RSAAlgorithm.to_jwk(SMALL_RSA_PUBLIC)), "kid": "small"},
    public_jwk(EC384_KEY, "ec384"),
]


def claims(**changes: Any) -> dict[str, Any]:
    now = int(time.time())
    base: dict[str, Any] = {
        "iss": ISSUER,
        "aud": AUDIENCE,
        "sub": SUBJECT,
        "exp": now + 600,
        "iat": now,
        "scope": "openid mail:read",
        "azp": "client-1",
    }
    base.update(changes)
    return {name: value for name, value in base.items() if value is not None}


def token(
    body: dict[str, Any] | None = None,
    key: Any = RSA_KEY,
    algorithm: str = "RS256",
    kid: str | None = "rsa",
    **headers: Any,
) -> str:
    extra = dict(headers)
    if kid is not None:
        extra["kid"] = kid
    return jwt.encode(body if body is not None else claims(), key, algorithm, headers=extra)


async def drip() -> Any:
    """A body that never finishes: one byte now and then."""
    while True:
        yield b" "
        await anyio.sleep(0.05)


@dataclass
class Provider:
    """A fake identity provider. Counts requests, and can be told to misbehave."""

    discovery: dict[str, Any] = field(
        default_factory=lambda: {"issuer": ISSUER, "jwks_uri": JWKS_URI}
    )
    key_set: Any = field(default_factory=lambda: {"keys": list(DEFAULT_KEYS)})
    status: int = 200
    raw: bytes | None = None
    headers: dict[str, str] = field(default_factory=dict)
    slow: bool = False
    requests: list[str] = field(default_factory=list)

    def handle(self, request: httpx2.Request) -> httpx2.Response:
        url = str(request.url)
        self.requests.append(url)
        if self.status != 200:
            return httpx2.Response(self.status, headers={"Location": "https://evil.example/"})
        if self.slow:
            return httpx2.Response(200, content=drip())
        if self.raw is not None:
            return httpx2.Response(200, content=self.raw, headers=self.headers)
        if url == keys.discovery_url(ISSUER):
            return httpx2.Response(200, json=self.discovery)
        if url == JWKS_URI:
            return httpx2.Response(200, json=self.key_set)
        return httpx2.Response(404)


@dataclass
class Setup:
    provider: Provider
    verifier: RemoteTokenVerifier
    rejected: list[Reason]
    remote: list[Remote | None]


@pytest.fixture
def setup() -> Setup:
    provider = Provider()
    rejected: list[Reason] = []
    remote: list[Remote | None] = [REMOTE]
    verifier = RemoteTokenVerifier(
        remote=lambda: remote[0],
        on_rejected=rejected.append,
        transport=httpx2.MockTransport(provider.handle),
    )
    return Setup(provider, verifier, rejected, remote)


async def reason(setup: Setup, value: str) -> Reason:
    assert await setup.verifier.verify_token(value) is None
    return setup.rejected[-1]


# Good tokens


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("key", "algorithm", "kid"),
    [
        (RSA_KEY, "RS256", "rsa"),
        (RSA_KEY, "PS256", "rsa"),
        (EC_KEY, "ES256", "ec"),
        (ED_KEY, "EdDSA", "ed"),
    ],
)
async def test_each_allowed_algorithm_is_accepted(
    setup: Setup, key: Any, algorithm: str, kid: str
) -> None:
    access = await setup.verifier.verify_token(token(key=key, algorithm=algorithm, kid=kid))
    assert access is not None
    assert access.subject == SUBJECT
    assert access.scopes == ["mail:read"]  # only the mail scopes are kept
    assert access.resource == AUDIENCE
    assert access.client_id == "client-1"
    assert setup.rejected == []


@pytest.mark.anyio
async def test_an_audience_list_containing_the_address_is_accepted(setup: Setup) -> None:
    body = claims(aud=["https://idp.example.com/userinfo", AUDIENCE])
    assert await setup.verifier.verify_token(token(body)) is not None


@pytest.mark.anyio
async def test_leeway_is_sixty_seconds(setup: Setup) -> None:
    now = int(time.time())
    assert await setup.verifier.verify_token(token(claims(exp=now - 30))) is not None
    assert await reason(setup, token(claims(exp=now - 120))) == "expired"


# Hostile tokens


def unsigned(body: dict[str, Any], header: dict[str, Any]) -> str:
    def part(value: dict[str, Any]) -> str:
        raw = json.dumps(value).encode()
        return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()

    return f"{part(header)}.{part(body)}.c2ln"


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("make", "code"),
    [
        (lambda: unsigned(claims(), {"alg": "none", "kid": "rsa"}), "algorithm"),
        (lambda: unsigned(claims(), {"alg": "HS256", "kid": "rsa"}), "algorithm"),
        (lambda: token(algorithm="RS512"), "algorithm"),
        (lambda: token(key=EC384_KEY, algorithm="ES384", kid="ec384"), "algorithm"),
        (lambda: token(kid=None), "header"),
        (lambda: token(kid=""), "header"),
        (lambda: token(jku="https://evil.example/keys"), "header"),
        (lambda: token(jwk=public_jwk(RSA_KEY, "x")), "header"),
        (lambda: token(x5u="https://evil.example/cert"), "header"),
        # PyJWT refuses these two while reading the header.
        (lambda: token(crit=["exp"]), "malformed"),
        (lambda: token(b64=False), "malformed"),
        (lambda: token(x5c=["MIIB"]), "header"),
        (lambda: token(kid="nope"), "unknown_key"),
        (lambda: token(key=EC_KEY, algorithm="ES256", kid="rsa"), "key_mismatch"),
        (lambda: token(key=RSA_KEY, algorithm="RS256", kid="ec"), "key_mismatch"),
        (lambda: token(kid="small"), "key_mismatch"),
        (lambda: token(key=EC_KEY, algorithm="ES256", kid="ec384"), "key_mismatch"),
        (lambda: token(key=rsa.generate_private_key(65537, 2048)), "bad_signature"),
        (lambda: token(claims(exp=int(time.time()) - 3600)), "expired"),
        (lambda: token(claims(nbf=int(time.time()) + 3600)), "not_yet_valid"),
        (lambda: token(claims(iat=int(time.time()) + 3600)), "not_yet_valid"),
        (lambda: token(claims(iss="https://other.example.com/")), "wrong_issuer"),
        (lambda: token(claims(iss="https://idp.example.com")), "wrong_issuer"),
        (lambda: token(claims(aud="https://mail.example.com/mcp/")), "wrong_audience"),
        (lambda: token(claims(aud="https://mail.example.com")), "wrong_audience"),
        (lambda: token(claims(aud=["https://other.example.com"])), "wrong_audience"),
        (lambda: token(claims(aud=None)), "missing_claim"),
        (lambda: token(claims(exp=None)), "missing_claim"),
        (lambda: token(claims(sub=None)), "missing_claim"),
        (lambda: token(claims(iss=None)), "missing_claim"),
        (lambda: token(claims(sub="")), "invalid_claim"),
        (lambda: token(claims(iat="yesterday")), "invalid_claim"),
        (lambda: token(claims(sub=7)), "invalid_claim"),
        (lambda: token(claims(sub="auth0|2")), "subject_not_allowed"),
        (lambda: token(claims(sub="AUTH0|1")), "subject_not_allowed"),
        (lambda: token(claims(sub="auth0|1 ")), "subject_not_allowed"),
        (lambda: "a" * (MAX_TOKEN_BYTES + 1), "too_large"),
        (lambda: token(claims(pad="x" * MAX_TOKEN_BYTES)), "too_large"),
        (lambda: "not a token", "malformed"),
        (lambda: "a.b", "malformed"),
        (lambda: "a.b.c.d.e", "malformed"),
        (lambda: "@@@.@@@.@@@", "malformed"),
        (lambda: token() + "\n", "malformed"),
        (lambda: "eyJ.eyJ.sig", "malformed"),
        # Correctly signed, but the body isn't JSON.
        (lambda: jwt.api_jws.encode(b"not json", RSA_KEY, "RS256", {"kid": "rsa"}), "malformed"),
        (lambda: unsigned(claims(), {"alg": "RS256", "kid": "rsa"}), "bad_signature"),
    ],
)
async def test_hostile_tokens_are_refused(
    setup: Setup, make: Callable[[], str], code: Reason
) -> None:
    assert await reason(setup, make()) == code


@pytest.mark.anyio
async def test_hs256_signed_with_the_public_key_is_refused(setup: Setup) -> None:
    """The classic key-confusion attack: an HMAC keyed with the published RSA key."""
    from cryptography.hazmat.primitives import serialization  # noqa: PLC0415

    pem = RSA_KEY.public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
    )
    header = {"alg": "HS256", "kid": "rsa", "typ": "JWT"}

    def part(value: Any) -> bytes:
        return base64.urlsafe_b64encode(json.dumps(value).encode()).rstrip(b"=")

    import hashlib  # noqa: PLC0415
    import hmac  # noqa: PLC0415

    signing = part(header) + b"." + part(claims())
    signature = base64.urlsafe_b64encode(hmac.new(pem, signing, hashlib.sha256).digest())
    forged = (signing + b"." + signature.rstrip(b"=")).decode()
    assert await reason(setup, forged) == "algorithm"


@pytest.mark.anyio
async def test_a_key_with_its_own_algorithm_is_used_only_for_it(setup: Setup) -> None:
    setup.provider.key_set = {"keys": [public_jwk(RSA_KEY, "rsa", alg="PS256")]}
    assert await reason(setup, token(algorithm="RS256")) == "key_mismatch"
    assert await setup.verifier.verify_token(token(algorithm="PS256")) is not None


# Remote settings, read for every token


@pytest.mark.anyio
@pytest.mark.parametrize(
    "remote",
    [
        None,
        replace(REMOTE, enabled=False),
        replace(REMOTE, allowed_subjects=()),
        replace(REMOTE, issuer=None),
    ],
)
async def test_remote_off_refuses_every_token(setup: Setup, remote: Remote | None) -> None:
    setup.remote[0] = remote
    assert await reason(setup, token()) == "remote_off"
    assert setup.provider.requests == []


@pytest.mark.anyio
async def test_a_removed_subject_is_refused_at_once(setup: Setup) -> None:
    good = token()
    assert await setup.verifier.verify_token(good) is not None
    setup.remote[0] = replace(REMOTE, allowed_subjects=("auth0|2",))
    assert await reason(setup, good) == "subject_not_allowed"


@pytest.mark.anyio
async def test_a_changed_issuer_fetches_the_new_providers_keys(setup: Setup) -> None:
    assert await setup.verifier.verify_token(token()) is not None
    setup.remote[0] = replace(REMOTE, issuer="https://other.example.com/")
    # The old provider's token is now for the wrong issuer, and the new
    # provider isn't reachable through the fake, so no keys are usable.
    assert await reason(setup, token()) == "provider_unreachable"


# The provider's answers


@pytest.mark.anyio
@pytest.mark.parametrize(
    "discovery",
    [
        {"issuer": "https://idp.example.com", "jwks_uri": JWKS_URI},
        {"issuer": "https://evil.example.com/", "jwks_uri": JWKS_URI},
        {"issuer": ISSUER, "jwks_uri": "http://idp.example.com/jwks.json"},
        {"issuer": ISSUER, "jwks_uri": "https://127.0.0.1/jwks.json"},
        {"issuer": ISSUER},
        {"jwks_uri": JWKS_URI},
    ],
)
async def test_an_untrusted_discovery_document_gives_no_keys(
    setup: Setup, discovery: dict[str, Any]
) -> None:
    setup.provider.discovery = discovery
    assert await reason(setup, token()) == "provider_unreachable"


@pytest.mark.anyio
@pytest.mark.parametrize(
    "key_set",
    [
        {"keys": [public_jwk(RSA_KEY, "rsa", d="AQAB")]},
        {"keys": [{"kty": "oct", "kid": "rsa", "k": "c2VjcmV0"}]},
        {"keys": [public_jwk(RSA_KEY, "other")] * 51},
        {"keys": "nope"},
        [public_jwk(RSA_KEY, "rsa")],
    ],
)
async def test_an_untrusted_key_set_gives_no_keys(setup: Setup, key_set: Any) -> None:
    setup.provider.key_set = key_set
    assert await reason(setup, token()) == "provider_unreachable"


@pytest.mark.anyio
@pytest.mark.parametrize(
    "key_set",
    [
        {"keys": [public_jwk(RSA_KEY, "rsa", use="enc")]},
        {"keys": [public_jwk(RSA_KEY, "rsa"), public_jwk(EC_KEY, "rsa")]},
        {"keys": [{**public_jwk(RSA_KEY, "rsa"), "n": "!!"}]},
        {"keys": [{**public_jwk(RSA_KEY, "x"), "kid": "rsa" * 100}]},
        {"keys": [1, "rsa", None]},
        {"keys": [public_jwk(RSA_KEY, "rsa", alg=256)]},
        {"keys": [public_jwk(RSA_KEY, "rsa", alg="none")]},
        {"keys": [public_jwk(RSA_KEY, "rsa", alg="HS256")]},
    ],
)
async def test_unusable_keys_are_skipped(setup: Setup, key_set: Any) -> None:
    """Each set below has one good key, "other", so only the unusable ones are skipped."""
    setup.provider.key_set = {"keys": [*key_set["keys"], public_jwk(EC_KEY, "other")]}
    assert await reason(setup, token()) == "unknown_key"


@pytest.mark.anyio
@pytest.mark.parametrize("status", [301, 302, 404, 500])
async def test_redirects_and_errors_are_not_followed(setup: Setup, status: int) -> None:
    setup.provider.status = status
    assert await reason(setup, token()) == "provider_unreachable"
    assert setup.provider.requests == [keys.discovery_url(ISSUER)]


@pytest.mark.anyio
@pytest.mark.parametrize(
    "raw", [b"x" * (fetch.DISCOVERY_MAX_BYTES + 1), b"not json", b"[1, 2]", b"\xff\xfe"]
)
async def test_oversized_or_malformed_answers_give_no_keys(setup: Setup, raw: bytes) -> None:
    setup.provider.raw = raw
    assert await reason(setup, token()) == "provider_unreachable"


@pytest.mark.anyio
async def test_a_network_failure_gives_no_keys() -> None:
    def fail(_request: httpx2.Request) -> httpx2.Response:
        raise httpx2.ConnectError("unreachable")

    rejected: list[Reason] = []
    verifier = RemoteTokenVerifier(
        remote=lambda: REMOTE, on_rejected=rejected.append, transport=httpx2.MockTransport(fail)
    )
    assert await verifier.verify_token(token()) is None
    assert rejected == ["provider_unreachable"]
    await verifier.close()


@pytest.mark.anyio
async def test_only_https_addresses_are_fetched() -> None:
    client = fetch.new_client(httpx2.MockTransport(lambda _r: httpx2.Response(200, json={})))
    with pytest.raises(fetch.FetchError, match="https"):
        await fetch.fetch_json(client, "http://idp.example.com/x", 100)
    await client.aclose()


# The key cache


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


@pytest.mark.anyio
async def test_unknown_key_ids_refetch_at_most_once_a_minute() -> None:
    provider = Provider()
    clock = Clock()
    client = fetch.new_client(httpx2.MockTransport(provider.handle))
    cache = keys.ProviderKeys(ISSUER, client, monotonic=clock)
    assert await cache.key("rsa") is not None
    assert len(provider.requests) == 2  # discovery, then keys
    for _ in range(100):
        assert await cache.key("unknown") is None
    assert len(provider.requests) == 2
    clock.now += keys.REFETCH_AT_MOST_EVERY
    assert await cache.key("unknown") is None
    assert len(provider.requests) == 4
    await client.aclose()


@pytest.mark.anyio
async def test_keys_are_refetched_after_an_hour_and_kept_if_that_fails() -> None:
    provider = Provider()
    clock = Clock()
    client = fetch.new_client(httpx2.MockTransport(provider.handle))
    cache = keys.ProviderKeys(ISSUER, client, monotonic=clock)
    assert await cache.key("rsa") is not None
    clock.now += keys.KEYS_FRESH_FOR - 1
    assert await cache.key("rsa") is not None
    assert len(provider.requests) == 2
    clock.now += 2
    provider.status = 500
    assert await cache.key("rsa") is not None  # the provider is down; old keys still work
    assert len(provider.requests) == 3
    clock.now += keys.KEYS_USABLE_FOR
    with pytest.raises(keys.ProviderUnavailableError):
        await cache.key("rsa")
    await client.aclose()


@pytest.mark.anyio
async def test_a_rotated_key_is_picked_up_and_the_old_one_dropped() -> None:
    provider = Provider()
    clock = Clock()
    client = fetch.new_client(httpx2.MockTransport(provider.handle))
    cache = keys.ProviderKeys(ISSUER, client, monotonic=clock)
    assert await cache.key("rsa") is not None
    provider.key_set = {"keys": [public_jwk(EC_KEY, "new")]}
    clock.now += keys.REFETCH_AT_MOST_EVERY
    assert await cache.key("new") is not None
    assert await cache.key("rsa") is None
    await client.aclose()


# Scopes


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        ({"scope": "mail:read mail:organize"}, {"mail:read", "mail:organize"}),
        ({"scope": "mail:read  openid"}, {"mail:read"}),
        ({"scp": ["mail:read"]}, {"mail:read"}),
        ({"scp": "mail:read"}, {"mail:read"}),
        ({"permissions": ["mail:organize", 7, None, ""]}, {"mail:organize"}),
        ({"scope": "mail:readonly xmail:read"}, set()),
        ({"scope": ["mail:read"], "scp": {"mail:read": True}}, {"mail:read"}),
        ({"scope": "mail:read\nmail:organize"}, set()),
        ({}, set()),
        # Auth0 RBAC: permissions hold all the user has; scope what was asked for.
        (
            {"scope": "openid mail:read", "permissions": ["mail:read", "mail:organize"]},
            {"mail:read"},
        ),
        # A scope that names no mail scope says nothing about mail.
        (
            {"scope": "openid offline_access", "permissions": ["mail:read", "mail:organize"]},
            {"mail:read", "mail:organize"},
        ),
        # Asked for more than the user holds: only what both agree on.
        ({"scope": "mail:read mail:organize", "permissions": ["mail:read"]}, {"mail:read"}),
        ({"scope": "mail:organize", "scp": ["mail:read"]}, set()),
        # Auth0 RBAC with no permissions granted: nothing, whatever was asked for.
        ({"scope": "mail:read mail:organize", "permissions": []}, set()),
        ({"scope": "mail:read", "permissions": ["calendar:read"]}, set()),
        ({"scope": "openid", "scp": []}, set()),
        # The same names in two claims count once toward the limit.
        (
            {
                "scope": " ".join(f"s{n}" for n in range(40)) + " mail:read",
                "permissions": [f"s{n}" for n in range(40)] + ["mail:read"],
            },
            {"mail:read"},
        ),
    ],
)
def test_scopes_are_exact_names_every_claim_agrees_on(
    body: dict[str, Any], expected: set[str]
) -> None:
    assert scopes_of(body) == frozenset(expected)


@pytest.mark.anyio
async def test_too_many_scopes_are_refused(setup: Setup) -> None:
    many = " ".join(f"s{n}" for n in range(65))
    assert await reason(setup, token(claims(scope=many))) == "invalid_claim"


@pytest.mark.anyio
async def test_nothing_from_the_token_is_logged(
    setup: Setup, caplog: pytest.LogCaptureFixture
) -> None:
    bad = token(claims(sub="auth0|secret-subject"))
    with caplog.at_level("DEBUG"):
        await setup.verifier.verify_token(bad)
    assert "subject_not_allowed" in caplog.text
    assert "secret-subject" not in caplog.text
    assert bad not in caplog.text
    assert bad.split(".")[1] not in caplog.text


@pytest.mark.anyio
async def test_a_flood_of_bad_tokens_writes_one_log_line(
    setup: Setup, caplog: pytest.LogCaptureFixture
) -> None:
    """Anyone on the internet can send these; they mustn't rotate server.log away."""
    with caplog.at_level("INFO"):
        for _ in range(500):
            await setup.verifier.verify_token("not a token")
    assert caplog.messages == ["Refused a remote request: malformed"]
    assert setup.rejected.count("malformed") == 500  # every one still counted


@pytest.mark.anyio
async def test_a_verifier_without_a_listener_still_refuses() -> None:
    verifier = RemoteTokenVerifier(remote=lambda: None)
    assert await verifier.verify_token(token()) is None
    await verifier.close()  # never opened a client
    await verifier.close()


@pytest.mark.anyio
async def test_a_slow_provider_is_cut_off(setup: Setup, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(fetch, "TOTAL_SECONDS", 0.3)
    setup.provider.slow = True
    with anyio.fail_after(5):
        assert await reason(setup, token()) == "provider_unreachable"


@pytest.mark.anyio
async def test_a_compressed_answer_is_refused(setup: Setup) -> None:
    import gzip  # noqa: PLC0415

    setup.provider.raw = gzip.compress(json.dumps({"issuer": ISSUER}).encode())
    setup.provider.headers = {"Content-Encoding": "gzip"}
    assert await reason(setup, token()) == "provider_unreachable"


@pytest.mark.anyio
async def test_the_provider_is_asked_for_uncompressed_json() -> None:
    seen: list[httpx2.Request] = []

    def answer(request: httpx2.Request) -> httpx2.Response:
        seen.append(request)
        return httpx2.Response(200, json={})

    client = fetch.new_client(httpx2.MockTransport(answer))
    await fetch.fetch_json(client, keys.discovery_url(ISSUER), 100)
    assert seen[0].headers["Accept-Encoding"] == "identity"
    await client.aclose()


@pytest.mark.anyio
async def test_a_known_key_is_not_held_up_by_a_refetch() -> None:
    provider = Provider()
    clock = Clock()
    client = fetch.new_client(httpx2.MockTransport(provider.handle))
    cache = keys.ProviderKeys(ISSUER, client, monotonic=clock)
    assert await cache.key("rsa") is not None
    clock.now += keys.REFETCH_AT_MOST_EVERY
    provider.slow = True
    async with anyio.create_task_group() as group:
        group.start_soon(cache.key, "unknown")  # starts a refetch that never finishes
        await anyio.sleep(0.1)
        with anyio.fail_after(1):
            assert await cache.key("rsa") is not None
        group.cancel_scope.cancel()
    await client.aclose()


@pytest.mark.anyio
async def test_a_fractional_expiry_is_accepted(setup: Setup) -> None:
    access = await setup.verifier.verify_token(token(claims(exp=time.time() + 600.5)))
    assert access is not None
    assert isinstance(access.expires_at, int)


@pytest.mark.anyio
async def test_an_unexpected_failure_is_refused_not_raised(
    setup: Setup, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    from bridge_mail_mcp.auth import verify  # noqa: PLC0415

    def broken(*_args: Any) -> Any:
        raise RuntimeError("secret detail")

    monkeypatch.setattr(verify, "_header", broken)
    assert await reason(setup, token()) == "internal_error"
    assert "RuntimeError" in caplog.text
    assert "secret detail" not in caplog.text


@pytest.mark.anyio
async def test_requests_waiting_on_a_fetch_share_it() -> None:
    provider = Provider()

    async def slowly(request: httpx2.Request) -> httpx2.Response:
        await anyio.sleep(0.05)
        return provider.handle(request)

    client = fetch.new_client(httpx2.MockTransport(slowly))
    cache = keys.ProviderKeys(ISSUER, client)
    found: list[Any] = []

    async def look() -> None:
        found.append(await cache.key("rsa"))

    async with anyio.create_task_group() as group:
        for _ in range(10):
            group.start_soon(look)
    assert all(key is not None for key in found)
    assert len(provider.requests) == 2  # one discovery, one key set
    await client.aclose()


@pytest.mark.anyio
async def test_a_set_with_no_usable_keys_keeps_the_old_ones() -> None:
    provider = Provider()
    clock = Clock()
    client = fetch.new_client(httpx2.MockTransport(provider.handle))
    cache = keys.ProviderKeys(ISSUER, client, monotonic=clock)
    assert await cache.key("rsa") is not None
    provider.key_set = {"keys": []}
    clock.now += keys.KEYS_FRESH_FOR
    assert await cache.key("rsa") is not None
    assert len(provider.requests) == 4
    await client.aclose()


def test_key_ages_count_time_asleep() -> None:
    """time.monotonic stops while a Mac sleeps; CLOCK_MONOTONIC doesn't."""
    assert keys.ProviderKeys(ISSUER, fetch.new_client()).monotonic is keys.awake_or_asleep
    assert keys.awake_or_asleep() == pytest.approx(time.clock_gettime(time.CLOCK_MONOTONIC), abs=1)


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("issued_ago", "lasts", "expected"),
    [
        (0, 24 * 3600, None),  # Auth0's default
        (0, 3600, None),  # the guide's setting
        (0, 24 * 3600 + 61, "too_long_lived"),
        (0, 30 * 24 * 3600, "too_long_lived"),
        # Issued long ago and still running: what matters is how long it was issued for.
        (20 * 3600, 25 * 3600, "too_long_lived"),
        (3000, 3600, None),
    ],
)
async def test_a_token_issued_for_over_a_day_is_refused(
    setup: Setup, issued_ago: int, lasts: int, expected: Reason | None
) -> None:
    """A stolen token can't be withdrawn on the Mac, so it must run out soon."""
    issued = int(time.time()) - issued_ago
    value = token(claims(iat=issued, exp=issued + lasts))
    if expected is None:
        assert await setup.verifier.verify_token(value) is not None
    else:
        assert await reason(setup, value) == expected


@pytest.mark.anyio
async def test_a_token_far_in_the_future_is_refused_however_it_claims_to_be_issued(
    setup: Setup,
) -> None:
    far = int(time.time()) + 31 * 24 * 3600
    assert await reason(setup, token(claims(iat=far - 3600, exp=far))) == "not_yet_valid"
    assert await reason(setup, token(claims(exp=10**40))) == "too_long_lived"


@pytest.mark.anyio
@pytest.mark.parametrize("claim", ["iat", "exp"])
@pytest.mark.parametrize("value", ["NaN", "Infinity", "-Infinity"])
async def test_times_that_arent_finite_numbers_are_refused(
    setup: Setup, claim: str, value: str
) -> None:
    """Python's JSON reader accepts these, and every comparison lets NaN through."""
    body = json.dumps(claims()).replace(f'"{claim}": {claims()[claim]}', f'"{claim}": {value}')
    assert value in body
    signed = jwt.api_jws.encode(body.encode(), RSA_KEY, "RS256", {"kid": "rsa"})
    assert await setup.verifier.verify_token(signed) is None
    assert setup.rejected[-1] != "internal_error"


@pytest.mark.anyio
@pytest.mark.parametrize("claim", ["iat", "exp"])
async def test_a_time_too_big_for_a_float_is_refused_plainly(setup: Setup, claim: str) -> None:
    signed = token(claims(**{claim: 10**400}))
    assert await setup.verifier.verify_token(signed) is None
    assert setup.rejected[-1] in {"invalid_claim", "not_yet_valid", "expired"}


@pytest.mark.anyio
async def test_a_token_without_an_issue_time_is_refused(setup: Setup) -> None:
    assert await reason(setup, token(claims(iat=None))) == "missing_claim"


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("given", "expected"),
    [
        ({"client_id": "app-1", "azp": "app-2"}, "app-1"),
        ({"client_id": 7, "azp": "app-2"}, "app-2"),
        ({"client_id": "bad\nid", "azp": None}, "unknown"),
        ({"client_id": "x" * 256, "azp": None}, "unknown"),
        ({"azp": None}, "unknown"),
    ],
)
async def test_the_client_id_is_short_printable_text(
    setup: Setup, given: dict[str, Any], expected: str
) -> None:
    access = await setup.verifier.verify_token(token(claims(**given)))
    assert access is not None
    assert access.client_id == expected


@pytest.mark.anyio
async def test_unreadable_settings_refuse(setup: Setup) -> None:
    def unreadable() -> Remote | None:
        raise OSError("disk")

    setup.verifier.remote = unreadable
    assert await reason(setup, token()) == "internal_error"


@pytest.mark.anyio
async def test_an_unexpected_fetch_failure_keeps_the_cache_working(
    setup: Setup, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def broken(*_args: Any) -> Any:
        raise RuntimeError("odd")

    monkeypatch.setattr(keys, "fetch_json", broken)
    assert await reason(setup, token()) == "provider_unreachable"


@pytest.mark.anyio
async def test_closing_forgets_the_keys(setup: Setup) -> None:
    assert await setup.verifier.verify_token(token()) is not None
    await setup.verifier.close()
    assert await setup.verifier.verify_token(token()) is not None  # a new client and fetch
    assert len(setup.provider.requests) == 4
    await setup.verifier.close()


@pytest.mark.anyio
async def test_a_failing_rejection_callback_still_gives_a_refusal() -> None:
    def fail(_request: httpx2.Request) -> httpx2.Response:
        raise httpx2.ConnectError("unreachable")

    def broken(_reason: Reason) -> None:
        raise RuntimeError

    verifier = RemoteTokenVerifier(
        remote=lambda: REMOTE, on_rejected=broken, transport=httpx2.MockTransport(fail)
    )
    assert await verifier.verify_token(token()) is None
    await verifier.close()
