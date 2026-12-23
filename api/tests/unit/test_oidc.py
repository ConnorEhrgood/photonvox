"""Token verification: CRITICAL. A token must be signed by the issuer's key, for us, unexpired, with a subject; and cannot choose its algorithm."""
import base64
import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

import app.oidc as oidc
from app.config import settings
from app.oidc import ResilientKeys, TokenError, TokenVerifier

KEY, OTHER = rsa.generate_private_key(public_exponent=65537, key_size=2048), rsa.generate_private_key(public_exponent=65537, key_size=2048)
V = TokenVerifier("https://idp", "gd", ["RS256"], lambda _t: KEY.public_key())


def tok(key=KEY, **over):
    claims = {"sub": "u1", "iss": "https://idp", "aud": "gd", "exp": datetime.now(timezone.utc) + timedelta(minutes=5)}
    claims.update(over)
    return jwt.encode({k: v for k, v in claims.items() if v is not None}, key, algorithm="RS256")


def test_a_valid_token_verifies():
    assert V.verify(tok())["sub"] == "u1"


@pytest.mark.parametrize("bad", [
    lambda: tok(key=OTHER), lambda: tok(iss="https://evil"), lambda: tok(aud="other"),
    lambda: tok(exp=datetime.now(timezone.utc) - timedelta(minutes=1)), lambda: tok(sub=None), lambda: "not-a-jwt",
])
def test_bad_tokens_are_rejected(bad):
    with pytest.raises(TokenError):
        V.verify(bad())


def test_an_id_token_is_not_accepted_as_an_access_token():
    """(December audit PID-14) Same keys, issuer and audience: only the claims an ID token alone carries tell it apart."""
    assert V.verify(tok(client_id="app", azp="app", sid="s1"))["sub"] == "u1"
    for claim in ("nonce", "at_hash", "c_hash"):
        for value in ("x", ""):
            with pytest.raises(TokenError, match="ID token"):
                V.verify(tok(**{claim: value}))


def test_alg_none_and_hs256_confusion_are_rejected():
    forged = jwt.encode({"sub": "u1", "iss": "https://idp", "aud": "gd", "exp": datetime.now(timezone.utc) + timedelta(minutes=5)}, key=None, algorithm="none")
    with pytest.raises(TokenError):
        V.verify(forged)
    pem = KEY.public_key().public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
    try:
        hs = jwt.encode({"sub": "u1", "iss": "https://idp", "aud": "gd", "exp": datetime.now(timezone.utc) + timedelta(minutes=5)}, pem, algorithm="HS256")
    except Exception:
        return    # the library refuses to build the forgery: fine
    with pytest.raises(TokenError):
        V.verify(hs)


def test_a_verifier_needs_an_issuer_and_an_audience():
    for issuer, audience in (("", "gd"), ("https://idp", "")):
        with pytest.raises(ValueError):
            TokenVerifier(issuer, audience, ["RS256"], lambda t: None)


def test_signing_keys_survive_an_idp_outage_but_never_trust_anything_new():
    now, up = [1000.0], [True]

    def fetch(token):
        if not up[0]:
            raise jwt.PyJWKClientConnectionError("IdP unreachable")
        return "KEY-" + jwt.get_unverified_header(token)["kid"]
    make = lambda kid: jwt.encode({"sub": "x"}, "secret", algorithm="HS256", headers={"kid": kid})
    keys = ResilientKeys(fetch, grace_s=100, clock=lambda: now[0])
    assert keys(make("a")) == "KEY-a"
    up[0] = False
    now[0] += 60
    assert keys(make("a")) == "KEY-a"                      # outage: the last good key keeps working
    with pytest.raises(jwt.PyJWTError):
        keys(make("never-seen"))                           # a key we never confirmed is not invented
    now[0] += 100
    with pytest.raises(jwt.PyJWTError):
        keys(make("a"))                                    # the grace ends
    up[0] = True
    now[0] += oidc.AWAY_S
    assert keys(make("a")) == "KEY-a"                      # and it recovers by itself


def kid_token(kid="k1"):
    return jwt.encode({"sub": "u1", "iss": "https://idp", "aud": "gd", "exp": 9_999_999_999}, KEY, algorithm="RS256", headers={"kid": kid})


def test_a_key_withdrawn_at_photonid_is_not_trusted_any_more(monkeypatch):
    """The key set answers and no longer lists the key: refused, though it was good a moment ago. With PhotonID away, or not itself, the last good key stands."""
    def key_set(*kids):
        return {"keys": [{**json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(KEY.public_key())), "kid": k, "use": "sig", "alg": "RS256"} for k in kids]}
    now, answer = [1000.0], [key_set("k1")]
    monkeypatch.setattr(oidc, "_verifier", None)
    monkeypatch.setattr(settings, "oidc_issuer", "https://idp")
    monkeypatch.setattr(settings, "oidc_audience", "gd")

    def fetch_data(client):
        if isinstance(answer[0], Exception):
            raise answer[0]
        if client.jwk_set_cache is not None:
            client.jwk_set_cache.put(answer[0])
        return answer[0]
    monkeypatch.setattr(jwt.PyJWKClient, "fetch_data", fetch_data)
    monkeypatch.setattr("jwt.jwk_set_cache.time.monotonic", lambda: now[0])
    v, t = oidc.default_verifier(), kid_token()
    monkeypatch.setattr(oidc, "_verifier", None)
    assert v.verify(t)["sub"] == "u1"
    monkeypatch.setattr(oidc, "AWAY_S", 0)
    # away; or not itself: a key set that is empty or has none for signing, an answer that is not JSON or no object, a connection cut off half-way. None of it
    # withdraws a key, or everybody would be refused
    for_nothing = {"keys": [{**k, "use": "enc"} for k in key_set("k1")["keys"]]}
    for not_itself in (jwt.PyJWKClientConnectionError("down"), {"keys": []}, for_nothing, json.JSONDecodeError("no", "<html>", 0), ConnectionResetError(),
                       jwt.PyJWKClientError("The JWKS endpoint did not return a JSON object")):
        answer[0] = not_itself
        now[0] += 3601
        assert v.verify(t)["sub"] == "u1"
    answer[0] = key_set("k2")
    with pytest.raises(TokenError):
        v.verify(t)
    answer[0] = jwt.PyJWKClientConnectionError("down")
    now[0] += 3601
    with pytest.raises(TokenError):                                        # withdrawn stays withdrawn, also when PhotonID goes away afterward
        v.verify(t)


def test_a_token_anybody_can_write_does_not_take_a_key_away_from_everybody():
    """The key's id is public. One that names it and is rubbish otherwise used to count as "withdrawn": with PhotonID away, everybody was refused from then on."""
    def part(raw):
        return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()
    known, down = SimpleNamespace(key="KEY"), [False]

    class Client(jwt.PyJWKClient):
        def get_signing_keys(self, refresh=False):
            if down[0]:
                raise jwt.PyJWKClientConnectionError("down")
            return [known]

        def match_kid(self, signing_keys, kid):
            return known if kid == "k1" else None
    client, now = Client("https://idp/keys"), [1000.0]
    good = jwt.encode({"sub": "u1"}, KEY, algorithm="RS256", headers={"kid": "k1"})
    rubbish = ".".join((part(b'{"alg": "RS256", "kid": "k1"}'), part(b"not json"), part(b"x")))
    for keys in (oidc.ResilientKeys(lambda t: oidc._signing_key(client, t), clock=lambda: now[0]),
                 oidc.ResilientKeys(lambda t: client.get_signing_key_from_jwt(t).key, clock=lambda: now[0])):
        down[0] = False
        assert keys(good) == "KEY"
        with pytest.raises(jwt.DecodeError):
            keys(rubbish)
        down[0] = True
        assert keys(good) == "KEY"
        now[0] += oidc.AWAY_S


def test_nobody_waits_for_an_identity_provider_that_says_nothing():
    """It takes the connection and never answers: one request finds out, everyone else goes on with the last good key, and it is left alone for a while."""
    now, asked, silent, waiting = [1000.0], [0], threading.Event(), threading.Event()

    def fetch(_t):
        asked[0] += 1
        if asked[0] > 1:
            waiting.set()
            assert silent.wait(10)
            raise jwt.PyJWKClientConnectionError("timed out")
        return "KEY"
    keys, t = ResilientKeys(fetch, clock=lambda: now[0]), kid_token()
    assert keys(t) == "KEY"
    with ThreadPoolExecutor(1) as pool:
        first = pool.submit(keys, t)
        assert waiting.wait(10)
        assert keys(t) == "KEY" and asked[0] == 2                          # (this would hang here until the first one is done, and then ask itself)
        silent.set()
        assert first.result() == "KEY"
    assert keys(t) == "KEY" and asked[0] == 2
    now[0] += oidc.AWAY_S
    assert keys(t) == "KEY" and asked[0] == 3


def test_without_a_known_key_an_identity_provider_that_is_away_is_asked_once_and_the_rest_are_refused_at_once():
    """Just after a restart, or with made-up tokens: each of them waited out the timeout in turn."""
    now, asked, up = [1000.0], [0], [False]

    def fetch(_t):
        asked[0] += 1
        if not up[0]:
            time.sleep(0.05)
            raise jwt.PyJWKClientConnectionError("timed out")
        return "KEY"
    keys, t = ResilientKeys(fetch, clock=lambda: now[0]), kid_token()

    def refused(_=None):
        with pytest.raises(jwt.PyJWKClientConnectionError):
            keys(t)
        return True
    with ThreadPoolExecutor(20) as pool:
        assert all(pool.map(refused, range(20))) and asked[0] == 1
    up[0] = True
    now[0] += oidc.AWAY_S - 1
    assert refused() and asked[0] == 1
    now[0] += 1                                                            # the refusals in between did not put this off
    assert keys(t) == "KEY" and asked[0] == 2


def test_resilient_keys_use_the_real_clock_by_default():
    keys = ResilientKeys(lambda t: "K")
    assert keys(jwt.encode({"sub": "x"}, "secret", algorithm="HS256", headers={"kid": "k"})) == "K"


def test_the_default_verifier_reads_the_settings_asks_the_idp_with_a_timeout_and_is_built_once(monkeypatch):
    monkeypatch.setattr(oidc, "_verifier", None)
    monkeypatch.setattr(settings, "oidc_issuer", "https://id.example/")
    monkeypatch.setattr(settings, "oidc_audience", "gd")
    monkeypatch.setattr(settings, "oidc_jwks_url", "")
    made = {}
    real = oidc.jwt.PyJWKClient
    monkeypatch.setattr(oidc.jwt, "PyJWKClient", lambda *a, **k: made.setdefault("client", real(*a, **k)))
    v = oidc.default_verifier()
    assert v is oidc.default_verifier()
    assert made["client"].uri == "https://id.example/oauth/v2/keys" and made["client"].timeout == 5
    assert (v.issuer, v.audience, v.algorithms) == ("https://id.example/", "gd", ["RS256"])


def test_an_explicit_jwks_url_and_algorithm_list_are_honoured(monkeypatch):
    monkeypatch.setattr(oidc, "_verifier", None)
    monkeypatch.setattr(settings, "oidc_issuer", "https://id.example")
    monkeypatch.setattr(settings, "oidc_audience", "gd")
    monkeypatch.setattr(settings, "oidc_jwks_url", "https://id.example/keys.json")
    monkeypatch.setattr(settings, "oidc_algorithms", "RS256, ES256")
    made = {}
    real = oidc.jwt.PyJWKClient
    monkeypatch.setattr(oidc.jwt, "PyJWKClient", lambda *a, **k: made.setdefault("client", real(*a, **k)))
    assert oidc.default_verifier().algorithms == ["RS256", "ES256"] and made["client"].uri == "https://id.example/keys.json"
    monkeypatch.setattr(oidc, "_verifier", None)
