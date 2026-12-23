"""Verification of access tokens issued by the shared identity provider (Zitadel).

The key resolver is injectable so tests can sign tokens with a local key; production resolves keys from
the IdP's JWKS endpoint. Algorithms are pinned to the configured list: a token cannot choose its own
(in particular never `none`).
"""
from __future__ import annotations

import threading
from typing import Any, Callable, Dict, List

import jwt

from app.config import settings


class TokenError(Exception):
    pass


# Claims only an ID token carries (OpenID Connect Core 3.1.3.6 and 3.3.2.11); an access token has none of them.
ID_TOKEN_ONLY = ("nonce", "at_hash", "c_hash")


class TokenVerifier:
    def __init__(self, issuer: str, audience: str, algorithms: List[str], key_resolver: Callable[[str], Any]) -> None:
        if not issuer or not audience:
            raise ValueError("issuer and audience are required")
        self.issuer = issuer
        self.audience = audience
        self.algorithms = algorithms
        self.key_resolver = key_resolver

    def verify(self, token: str) -> Dict[str, Any]:
        try:
            key = self.key_resolver(token)
            claims = jwt.decode(
                token,
                key,
                algorithms=self.algorithms,
                audience=self.audience,
                issuer=self.issuer,
                options={"require": ["exp", "iss", "aud", "sub"]},
            )
        except jwt.PyJWTError as e:
            raise TokenError(str(e)) from e
        if any(c in claims for c in ID_TOKEN_ONLY):
            # PhotonID signs ID tokens with the same keys and issuer, and with the audience scope they name the same audiences. An ID token says who
            # signed in to an app; it is not a grant to call an API, and the web apps keep it (for the sign-out hint), so it must not open anything here.
            raise TokenError("an ID token is not an access token")
        return claims


class ResilientKeys:
    """Signing keys from the IdP's JWKS endpoint, remembered for up to `grace_s` seconds past the point the IdP cannot be reached any more.

    PyJWKClient refreshes its cache hourly. If the IdP is down at that moment, every request would fail token verification and every signed-in
    person would be bounced to a login page that is also down. Keys rotate rarely and a token's own signature still has to verify, so
    continuing with the last good key for a signed token is safe; an unknown `kid` still fails (nothing new is trusted without the IdP). A key set that does
    answer, without this key, means that the key was withdrawn: it is refused, within the hour (December 2026 audit, PID-13), and stays refused when the IdP
    goes away afterward.

    Nobody waits for an IdP that takes the connection and says nothing: one request at a time asks it, and none for AWAY_S after it failed; everyone else
    goes on with the last good key. With a key we don't know (just after a restart, or a made-up token) there is nothing to go on with: such a request waits
    for the one that is asking, and is refused at once while the IdP is known to be away, so that they can't use up the API's threads. (PyJWT asks under a
    lock: 40 signed-in people would wait 5 s each, one after the other, and with them every other request.)
    PhotonBoard and PhotonID's directory have the same class (api/app/oidc.py there): keep them alike.
    """

    def __init__(self, fetch: Callable[[str], Any], grace_s: int = 86_400, clock: Callable[[], float] = None) -> None:
        import time
        self._fetch, self._grace, self._clock = fetch, grace_s, clock or time.time
        self._last: Dict[str, tuple] = {}   # kid -> (key, when it was last confirmed by the IdP)
        self._asking, self._away_until = threading.Lock(), 0.0

    def __call__(self, token: str) -> Any:
        kid = jwt.get_unverified_header(token).get("kid", "")
        known = self._last.get(kid)
        if known is not None and self._clock() - known[1] > self._grace:
            known = None
        alone = self._asking.acquire(blocking=known is None)
        away = self._clock() < self._away_until
        try:
            if known is not None and (away or not alone):
                return known[0]
            if away:
                raise jwt.PyJWKClientConnectionError("the identity provider could not be reached a moment ago")
            key = self._fetch(token)
        except jwt.PyJWKClientConnectionError:         # only while the IdP cannot be reached
            if not away:                               # (a request that didn't ask doesn't put off the next one that does)
                self._away_until = self._clock() + AWAY_S
            if known is not None:
                return known[0]
            raise
        except jwt.PyJWKClientError:
            self._last.pop(kid, None)                  # withdrawn
            raise                                      # (anything else is wrong with this token alone, which anybody can write: it says nothing about the key)
        finally:
            if alone:                                  # pragma: no branch - one that is not alone returned the last good key above
                self._asking.release()
        self._last[kid] = (key, self._clock())
        return key


def _signing_key(client: jwt.PyJWKClient, token: str) -> Any:
    """The key that signed this token. A key set without a single signing key, or an answer that is none (a maintenance page, a connection cut off half-way),
    withdraws nothing: PhotonID is not itself, and that counts as not reached. Otherwise one such answer would refuse everybody."""
    has_keys = False
    try:
        client.get_signing_keys()                      # (from its cache, for an hour)
        has_keys = True
        return client.get_signing_key_from_jwt(token).key
    except (jwt.PyJWKClientError, jwt.PyJWKSetError, ValueError, OSError) as e:
        if has_keys and isinstance(e, jwt.PyJWKClientError):
            raise                                      # (not among them)
        raise jwt.PyJWKClientConnectionError(f"no usable key set from the identity provider ({type(e).__name__})") from e


JWKS_TIMEOUT_S = 5
AWAY_S = 10
_verifier: "TokenVerifier | None" = None


def default_verifier() -> TokenVerifier:
    global _verifier
    if _verifier is None:
        jwks_url = settings.oidc_jwks_url or f"{settings.oidc_issuer.rstrip('/')}/oauth/v2/keys"
        # timeout: the library's default is 30 s, and a PhotonID that accepts the connection and then says nothing would hold a request thread
        # for each sign-in that long. Five seconds, then the last good keys are used (ResilientKeys).
        # cache_keys=False: PyJWT's cache per key never expires, so a key withdrawn at PhotonID would be trusted until a restart. The key SET is still cached for
        # `lifespan`, and an unknown key fetches it again, so steady-state requests stay local.
        client = jwt.PyJWKClient(jwks_url, cache_keys=False, lifespan=3600, timeout=JWKS_TIMEOUT_S)
        _verifier = TokenVerifier(
            settings.oidc_issuer,
            settings.oidc_audience,
            [a.strip() for a in settings.oidc_algorithms.split(",") if a.strip()],
            ResilientKeys(lambda token: _signing_key(client, token)),
        )
    return _verifier
