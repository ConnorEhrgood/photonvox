"""FastAPI's 422 names the input it was sent. On the routes that carry a secret that would echo it back: the device routes' answers never name an
input, and every other part of the answer is kept (app/main.py `validation_failed`)."""
from __future__ import annotations

import base64
import os
from typing import Optional

os.environ.setdefault("OIDC_ISSUER", "https://idp.test")
os.environ.setdefault("OIDC_AUDIENCE", "photonvox")
os.environ.setdefault("DIRECTORY_URL", "https://directory.test")
os.environ.setdefault("DIRECTORY_NOTICE_SECRET", "notice-secret-for-tests-0123456789-abcdef")
os.environ.setdefault("SECRETS_KEY", "dGVzdC1zZWNyZXRzLWtleS1mb3ItcGhvdG9udm94LTA=")

import pytest  # noqa: E402
from cryptography.hazmat.primitives import serialization  # noqa: E402
from cryptography.hazmat.primitives.asymmetric import ec  # noqa: E402
from fastapi import APIRouter  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from pydantic import BaseModel, Field  # noqa: E402

from app import main  # noqa: E402
from app.routes import devices as device_routes  # noqa: E402

TOKEN = "dGhpcy1pcy1hLXRva2VuLTAwMDAwMQ:APA91bFakeTokenAAAAAAAAAAAAAAAAAAAA"
CODE = "SECRETCODEXYZ-1234"
SIG = "c2lnbmF0dXJlLWJ5dGVzLXRoYXQtYXJlLW5vdC1hLXNpZ25hdHVyZQ"
SPKI = base64.urlsafe_b64encode(ec.generate_private_key(ec.SECP256R1()).public_key().public_bytes(
    serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)).rstrip(b"=").decode()    # a real key of its own
PROOF = {"t": 1, "sig": SIG}
DEVICE_ID = "22222222-2222-4222-8222-222222222222"
DEVICE = {"public_key": SPKI, "key_alg": "ES256", "platform": "android", "model": "Pixel", "app_version": "0.1.0", "label": "", "proof": PROOF}


@pytest.fixture()
def client():
    return TestClient(main.app, raise_server_exceptions=False)


@pytest.fixture(autouse=True)
def _no_throttle():
    for t in device_routes.THROTTLES.values():
        t.hits.clear()
    yield
    for t in device_routes.THROTTLES.values():
        t.hits.clear()


def assert_no_secret(r, *secrets):
    assert r.status_code == 422, r.text
    for secret in secrets:
        assert secret not in r.text, "the 422 echoes a secret"
    for e in r.json()["detail"]:
        assert "input" not in e
        assert {"type", "loc", "msg"} <= set(e)               # everything else is kept


@pytest.mark.parametrize("push", [{"kind": "apns", "token": TOKEN}, {"kind": "fcm", "token": TOKEN + " x"}, {"kind": "fcm", "token": "short"},
                                  {"kind": "fcm", "token": TOKEN + "!" * 3}, {"token": TOKEN}])
def test_a_rejected_push_token_is_not_echoed_on_any_device_route(client, push):
    assert_no_secret(client.post("/devices/v1/pair", json={**DEVICE, "code": CODE, "push": push}), TOKEN, CODE)
    assert_no_secret(client.post("/devices/v1/self/push", json={"device_id": DEVICE_ID, "push": push, "proof": PROOF}), TOKEN, SIG)


def test_a_whole_body_error_does_not_echo_the_body(client):
    # a model validator's error is about the whole body: its input would be the body, token and code with it
    r = client.post("/devices/v1/pair", json={**DEVICE, "platform": "browser", "code": CODE, "push": {"kind": "fcm", "token": TOKEN}})
    assert_no_secret(r, TOKEN, CODE, SIG)
    assert r.json()["detail"][0]["loc"] == ["body"]
    assert "cannot wake" in r.json()["detail"][0]["msg"]


def test_the_pairing_code_and_the_device_proof_are_not_echoed_when_they_are_malformed(client):
    assert_no_secret(client.post("/devices/v1/pair", json={**DEVICE, "code": "x" * 41}), "x" * 41)
    assert_no_secret(client.post("/devices/v1/pair", json={**DEVICE, "code": CODE, "proof": {"t": "no", "sig": SIG}}), CODE, SIG)
    assert_no_secret(client.post("/devices/v1/pair", json={**DEVICE, "code": CODE, "proof": {"t": 1, "sig": SIG * 10}}), CODE, SIG)
    assert_no_secret(client.post("/devices/v1/self/push", json={"device_id": "not-a-uuid", "push": {"kind": "fcm", "token": TOKEN}, "proof": PROOF}), TOKEN, SIG)
    assert_no_secret(client.post("/devices/v1/pair", content=f'{{"code": "{CODE}", "push": ', headers={"content-type": "application/json"}), CODE)


def test_the_answer_keeps_everything_else_fastapi_says(client):
    r = client.post("/devices/v1/self/push", json={"device_id": DEVICE_ID, "push": {"kind": "fcm", "token": "short"}, "proof": PROOF})
    (e,) = r.json()["detail"]
    assert e["loc"] == ["body", "push", "token"] and e["type"] == "string_pattern_mismatch" and "pattern" in e["msg"]
    assert set(e) == {"type", "loc", "msg", "ctx"}          # all of what FastAPI says, but the input


class Body(BaseModel):
    name: str = Field(max_length=3)
    password: str = Field(max_length=3)
    nested: Optional[dict] = None


_other = APIRouter()


@_other.post("/_probe/other")
def _probe(body: Body):                                      # pragma: no cover - never reached
    return {}


@pytest.fixture()
def probe():
    before = list(main.app.router.routes)
    main.app.include_router(_other)
    yield TestClient(main.app, raise_server_exceptions=False)
    main.app.router.routes[:] = before


def test_other_routes_keep_the_input_unless_it_holds_a_secret(probe):
    c = probe
    r = c.post("/_probe/other", json={"name": "toolong", "password": "hunter2hunter2", "nested": {"a": 1}})
    errors = {e["loc"][-1]: e for e in r.json()["detail"]}
    assert errors["name"]["input"] == "toolong"                # an ordinary field is echoed as before
    assert "input" not in errors["password"] and "hunter2" not in r.text
    r = c.post("/_probe/other", json=[1, 2])                  # an error about the whole body, which is not an object: its input is dropped
    assert all("input" not in e for e in r.json()["detail"])
    r = c.post("/_probe/other", json={"name": "ok", "password": "hunter2hunter2", "nested": [1]})
    assert "hunter2" not in r.text


def test_half_a_character_in_a_malformed_request_is_a_422_and_not_a_500(probe):
    """JSON can carry one ("\\ud800" alone), and it can't be written back as UTF-8."""
    r = probe.post("/_probe/other", content=b'{"name": "ok", "password": "ok", "nested": "\\ud800"}', headers={"Content-Type": "application/json"})
    assert r.status_code == 422 and r.headers["content-type"] == "application/json" and r.json()["detail"][0]["loc"] == ["body", "nested"] and "\\ud800" in r.text
