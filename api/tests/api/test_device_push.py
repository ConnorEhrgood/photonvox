"""Waking a device by push (A3, D14; docs/A3-ANDROID.md, contract/calling/v1 README "Push registration"): an Android device enrolls or pairs with
an FCM token, sets a new one itself with `POST /devices/v1/self/push` (a proof signed by its own key, fresh, and later than any accepted before),
and the gateway's registry carries the token for the active device, inside the seal. The token is kept sealed, never in an answer, a log line, an
audit row or the database in the clear, and no row-level-security policy lets the app role change it."""
from __future__ import annotations

import json
import logging
import time
import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import ProgrammingError

from app import crypto, devices
from app.db import SystemSession
from app.models import AppDevice
from app.routes import devices as routes
from app.throttle import Throttle
from tests.api.conftest import as_person, auth
from tests.api.test_devices import (Dev, audit_rows, code_of, enroll, link, make_code, pair, ready)   # noqa: F401 - fixtures
from tests.api.test_devices import GATEWAY, GATEWAY_SECRET   # noqa: F401
from tests.api.test_phone_system import agent, built, connect, eng, run   # noqa: F401 - fixtures

TOKEN = "TESTONLY-fcm-token:APA91bTESTONLYnotARealRegistrationToken0001"
NEXT = "TESTONLY-fcm-token:APA91bTESTONLYnotARealRegistrationToken0002"
PUSH = {"kind": "fcm", "token": TOKEN}


def android(dev, **over):
    return {"platform": "android", "model": "Pixel 8", "app_version": "0.1.0", "push": dict(PUSH), **over}


def row(device_id) -> AppDevice:
    with SystemSession() as s:
        return s.get(AppDevice, uuid.UUID(device_id))


def self_push(client, dev, device_id, token=NEXT, t=None, key=None, signed_token=None, signed_for=None, kind="fcm", **over):
    """What the app sends when FCM gives it a new token."""
    t = int(time.time()) if t is None else t
    string = devices.push_string(signed_for or device_id, kind, devices.token_sha256(signed_token or token), t)
    body = {"device_id": device_id, "push": {"kind": kind, "token": token}, "proof": {"t": t, "sig": dev.sign(string, key)}, **over}
    return client.post("/devices/v1/self/push", json=body)


def enrolled(client, world, sub="a-user", **over):
    link(client, world, "u-ada-front", sub)
    dev = Dev()
    r = enroll(client, world, sub, dev, **android(dev, **over))
    assert r.status_code == 201, r.text
    return dev, r.json()["device_id"]


def pushed(gw, domain):
    return {d["id"]: d for d in (gw.snapshot(domain) or {"devices": []})["devices"] if d["state"] == "active"}


def everything(client, caplog) -> str:
    """Every place a token must never be: the audit rows and every log line."""
    return json.dumps([(r.action, r.detail) for r in audit_rows()], default=str) + caplog.text


# ---- enrolling and pairing with a token ----

def test_an_android_device_enrolls_with_a_token_that_is_kept_sealed_and_reaches_the_gateway_inside_the_seal(client, world, ready, caplog):
    caplog.set_level(logging.DEBUG)
    dev, device_id = enrolled(client, world)
    d = row(device_id)
    assert (d.wake, d.platform) == ("fcm", "android") and d.push_updated_at is not None and d.push_proof_t == 0
    assert TOKEN not in d.push_token_sealed and crypto.unseal(d.push_token_sealed) == TOKEN
    entry = pushed(ready.gw, ready.domain)[device_id]
    assert (entry["wake"], entry["push"]) == ("fcm", PUSH) and ready.gw.refused == []
    assert TOKEN.encode() not in ready.gw.held[ready.domain]["body"]                    # on the wire only the seal
    assert [x.detail for x in audit_rows("device.enrolled")][-1]["wake"] == "fcm"
    assert TOKEN not in everything(client, caplog)


def test_no_answer_ever_carries_the_token_or_the_sealed_value(client, world, ready, caplog):
    caplog.set_level(logging.DEBUG)
    dev, device_id = enrolled(client, world)
    sealed = row(device_id).push_token_sealed
    seen = [client.get("/me/devices", headers=auth("a-user")), client.get(f"/tenants/{world.a}/devices", headers=auth("a-admin"))]
    seen.append(client.delete(f"/tenants/{world.a}/devices/{device_id}", headers=auth("a-admin")))
    for r in seen:
        assert r.status_code == 200 and TOKEN not in r.text and sealed not in r.text, r.text
    listed = seen[0].json()["devices"][0]
    assert (listed["wake"], listed["push_updated_at"] is not None) == ("fcm", True)


def test_a_device_without_a_token_waits_for_nothing_and_the_gateway_is_told_none(client, world, ready):
    link(client, world, "u-ada-front", "a-user")
    dev = Dev()
    device_id = enroll(client, world, "a-user", dev, platform="android").json()["device_id"]
    d = row(device_id)
    assert (d.wake, d.push_token_sealed, d.push_updated_at) == ("none", "", None)
    entry = pushed(ready.gw, ready.domain)[device_id]
    assert entry["wake"] == "none" and "push" not in entry


@pytest.mark.parametrize("platform", ["browser", "desktop", "ios"])
def test_only_an_android_device_may_register_an_fcm_token(client, world, ready, platform):
    link(client, world, "u-ada-front", "a-user")
    dev = Dev()
    r = enroll(client, world, "a-user", dev, platform=platform, push=dict(PUSH))
    assert r.status_code == 422


@pytest.mark.parametrize("push", [{"kind": "apns", "token": TOKEN}, {"kind": "fcm", "token": "short"}, {"kind": "fcm", "token": TOKEN + " x"},
                                  {"kind": "fcm", "token": "a" * 1001}, {"kind": "fcm"}, {"token": TOKEN}])
def test_a_push_registration_outside_the_forms_is_refused_without_echoing_it(client, world, ready, push):
    link(client, world, "u-ada-front", "a-user")
    dev = Dev()
    r = enroll(client, world, "a-user", dev, platform="android", push=push)
    assert r.status_code == 422
    assert "input" not in r.text and TOKEN not in r.text                                # (app/main.py: FastAPI's 422 would name the input it was sent)
    assert all("input" not in e for e in r.json()["detail"])
    assert audit_rows("device.") == []


def test_a_device_pairs_with_a_token_and_the_pairing_is_audited_without_it(client, world, ready, caplog):
    caplog.set_level(logging.DEBUG)
    code = make_code(client, world, "u-ben-office")["code"]
    dev = Dev()
    r = pair(client, dev, code, **android(dev))
    assert r.status_code == 201, r.text
    device_id = r.json()["device_id"]
    assert crypto.unseal(row(device_id).push_token_sealed) == TOKEN and TOKEN not in r.text
    assert pushed(ready.gw, ready.domain)[device_id]["push"] == PUSH
    assert audit_rows("device.paired")[-1].detail["wake"] == "fcm"
    assert TOKEN not in everything(client, caplog)


def test_pairing_with_a_bad_push_is_a_422_that_spends_no_code(client, world, ready):
    code = make_code(client, world, "u-ben-office")["code"]
    dev = Dev()
    refused = pair(client, dev, code, platform="browser", push=dict(PUSH))
    assert refused.status_code == 422
    assert TOKEN not in refused.text and code not in refused.text and "input" not in refused.text      # neither the token nor the code comes back
    assert pair(client, dev, code).status_code == 201                                   # the code was not spent


# ---- the device's own token ----

def test_a_device_sets_a_new_token_with_its_own_key_and_the_gateway_gets_it_at_once(client, world, ready, caplog):
    caplog.set_level(logging.DEBUG)
    dev, device_id = enrolled(client, world)
    before = len(ready.gw.puts())
    t = int(time.time())
    r = self_push(client, dev, device_id, t=t)
    assert r.status_code == 200 and r.json() == {}
    d = row(device_id)
    assert crypto.unseal(d.push_token_sealed) == NEXT and d.push_proof_t == t and d.wake == "fcm"
    assert len(ready.gw.puts()) == before + 1 and pushed(ready.gw, ready.domain)[device_id]["push"] == {"kind": "fcm", "token": NEXT}
    row_ = audit_rows("device.push_updated")[-1]
    assert (row_.actor_source, row_.target_id, row_.detail) == ("device", device_id, {"user_key": "u-ada-front", "kind": "fcm"})
    assert TOKEN not in everything(client, caplog) and NEXT not in everything(client, caplog)


def test_the_same_token_again_changes_nothing_and_does_not_bother_the_gateway(client, world, ready):
    dev, device_id = enrolled(client, world)
    before = len(ready.gw.puts())
    t = int(time.time())
    assert self_push(client, dev, device_id, token=TOKEN, t=t).status_code == 200
    assert row(device_id).push_proof_t == t and len(ready.gw.puts()) == before
    assert audit_rows("device.push_updated") == []


def test_a_sealed_token_that_no_longer_opens_is_replaced_by_the_next_one_the_device_sends(client, world, ready):
    dev, device_id = enrolled(client, world)
    with SystemSession() as s:
        s.execute(text("update app_device set push_token_sealed = 'not-a-sealed-value' where id = :i"), {"i": device_id})
        s.commit()
    assert self_push(client, dev, device_id, token=TOKEN).status_code == 200            # the same token as before is still a change: nothing opens
    assert crypto.unseal(row(device_id).push_token_sealed) == TOKEN and pushed(ready.gw, ready.domain)[device_id]["push"] == PUSH


def test_a_device_made_without_a_token_may_register_its_first_later(client, world, ready):
    link(client, world, "u-ada-front", "a-user")
    dev = Dev()
    device_id = enroll(client, world, "a-user", dev, platform="android").json()["device_id"]
    assert self_push(client, dev, device_id, token=TOKEN).status_code == 200
    assert row(device_id).wake == "fcm" and pushed(ready.gw, ready.domain)[device_id]["push"] == PUSH


def test_a_request_is_never_taken_twice_nor_an_older_one_after_a_newer(client, world, ready):
    dev, device_id = enrolled(client, world)
    now = int(time.time())
    assert self_push(client, dev, device_id, token=NEXT, t=now).status_code == 200
    for t in (now, now - 5):                                                           # the same proof again, and an older one for another token
        r = self_push(client, dev, device_id, token=TOKEN, t=t)
        assert r.status_code == 422 and code_of(r) == "stale_proof"
    assert crypto.unseal(row(device_id).push_token_sealed) == NEXT                      # a captured request never puts the old token back
    assert self_push(client, dev, device_id, token=TOKEN, t=now + 1).status_code == 200
    assert crypto.unseal(row(device_id).push_token_sealed) == TOKEN


def test_a_time_more_than_five_minutes_off_is_stale_either_way(client, world, ready):
    dev, device_id = enrolled(client, world)
    for t in (int(time.time()) - 330, int(time.time()) + 330):         # (301 would be fresh again if the first request took a second: the times are made before it)
        r = self_push(client, dev, device_id, t=t)
        assert r.status_code == 422 and code_of(r) == "stale_proof"
    assert crypto.unseal(row(device_id).push_token_sealed) == TOKEN


def test_everything_that_is_not_the_devices_own_signature_is_the_same_404(client, world, ready, caplog):
    caplog.set_level(logging.DEBUG)
    dev, device_id = enrolled(client, world)
    other = Dev()
    bodies = {
        "another key": self_push(client, dev, device_id, key=other.key),
        "another token signed": self_push(client, dev, device_id, signed_token=TOKEN),
        "another device signed": self_push(client, dev, device_id, signed_for=str(uuid.uuid4())),
        "another kind signed": self_push(client, dev, device_id, kind="fcm", signed_for=device_id.upper()),
        "no such device": self_push(client, dev, str(uuid.uuid4())),
        "a signature that is not one": self_push(client, dev, device_id, proof={"t": int(time.time()), "sig": "AAAA"}),
    }
    for name, r in bodies.items():
        assert (r.status_code, r.json()) == (404, {"detail": "Not found"}), name
    assert crypto.unseal(row(device_id).push_token_sealed) == TOKEN
    assert NEXT not in everything(client, caplog)


def test_a_signed_out_device_is_a_404_like_one_that_never_was(client, world, ready):
    dev, device_id = enrolled(client, world)
    assert client.delete(f"/me/devices/{device_id}", headers=auth("a-user")).status_code == 200
    assert self_push(client, dev, device_id).status_code == 404
    d = row(device_id)
    assert d.revoked_at is not None and d.push_token_sealed == "" and d.wake == "none"      # signing out drops the sealed token


def test_a_device_an_admin_signs_out_drops_its_token_and_the_answer_says_so(client, world, ready):
    dev, device_id = enrolled(client, world)
    r = client.delete(f"/tenants/{world.a}/devices/{device_id}", headers=auth("a-admin"))
    d = row(device_id)
    assert r.status_code == 200 and r.json()["state"] == "signed_out" and r.json()["wake"] == "none"
    assert d.revoked_at is not None and d.push_token_sealed == "" and d.wake == "none"


def test_a_device_signed_out_by_the_sweep_or_a_hook_drops_its_token_too(client, world, ready):
    from app.gateway import sync
    dev, device_id = enrolled(client, world)
    assert row(device_id).push_token_sealed != ""
    with SystemSession() as s:
        sync.revoke(s, [s.get(AppDevice, uuid.UUID(device_id))], "signed_out", "A User", "direct")
        s.commit()
    d = row(device_id)
    assert d.revoked_at is not None and d.push_token_sealed == "" and d.wake == "none"


def test_a_device_that_cannot_be_woken_by_fcm_cannot_register_one(client, world, ready):
    link(client, world, "u-ada-front", "a-user")
    dev = Dev()
    device_id = enroll(client, world, "a-user", dev).json()["device_id"]                # a browser
    r = self_push(client, dev, device_id)
    assert r.status_code == 422 and code_of(r) == "push_platform"
    assert row(device_id).wake == "none"


@pytest.mark.parametrize("push", [{"kind": "apns", "token": TOKEN}, {"kind": "fcm", "token": "short"}, {"kind": "fcm", "token": TOKEN + "\n"}])
def test_a_token_outside_the_forms_is_refused_by_the_shape_alone(client, world, ready, push):
    dev, device_id = enrolled(client, world)
    r = client.post("/devices/v1/self/push", json={"device_id": device_id, "push": push, "proof": {"t": int(time.time()), "sig": "A" * 86}})
    assert r.status_code == 422
    assert "input" not in r.text and TOKEN not in r.text and "A" * 86 not in r.text


def test_the_throttles_per_address_host_wide_and_per_device(client, world, ready, monkeypatch):
    dev, device_id = enrolled(client, world)
    monkeypatch.setitem(routes.THROTTLES, "push_device", Throttle(2, 3600))
    now = int(time.time())
    assert [self_push(client, dev, device_id, token=NEXT if i % 2 else TOKEN, t=now + 10 + i).status_code for i in range(3)] == [200, 200, 429]
    monkeypatch.setitem(routes.THROTTLES, "push_device", Throttle(1000, 3600))
    monkeypatch.setitem(routes.THROTTLES, "push_ip", Throttle(1000, 60))
    monkeypatch.setitem(routes.THROTTLES, "push_all", Throttle(2, 60))
    assert [self_push(client, dev, str(uuid.uuid4())).status_code for _ in range(3)] == [404, 404, 429]
    monkeypatch.setitem(routes.THROTTLES, "push_all", Throttle(1000, 60))
    monkeypatch.setitem(routes.THROTTLES, "push_ip", Throttle(2, 60))
    assert [self_push(client, dev, str(uuid.uuid4())).status_code for _ in range(3)] == [404, 404, 429]


def test_a_stranger_cannot_use_up_a_devices_own_allowance(client, world, ready, monkeypatch):
    """The per-device count is made only for a request whose signature held."""
    dev, device_id = enrolled(client, world)
    monkeypatch.setitem(routes.THROTTLES, "push_device", Throttle(1, 3600))
    for _ in range(5):
        assert self_push(client, dev, device_id, key=Dev().key).status_code == 404
    assert self_push(client, dev, device_id, t=int(time.time()) + 5).status_code == 200


# ---- what the registry makes of a token it cannot use ----

def test_a_sealed_token_that_no_longer_opens_is_sent_as_waking_nothing_and_never_named(client, world, ready, caplog):
    caplog.set_level(logging.DEBUG)
    dev, device_id = enrolled(client, world)
    with SystemSession() as s:
        s.execute(text("update app_device set push_token_sealed = 'not-a-sealed-value' where id = :i"), {"i": device_id})
        s.commit()
    assert enroll(client, world, "a-user", Dev()).status_code == 201                  # a push of the line's registry, as any change makes
    entry = pushed(ready.gw, ready.domain)[device_id]
    assert entry["wake"] == "none" and "push" not in entry and ready.gw.refused == []
    assert "not-a-sealed-value" not in caplog.text and TOKEN not in caplog.text


def test_a_signed_out_devices_token_is_not_sent_and_a_new_one_is_not_taken(client, world, ready):
    dev, device_id = enrolled(client, world)
    assert client.delete(f"/me/devices/{device_id}", headers=auth("a-user")).status_code == 200
    snap = ready.gw.snapshot(ready.domain)
    assert [d["id"] for d in snap["devices"] if d["state"] == "signed_out"] == [device_id] and TOKEN not in json.dumps(snap)


def test_a_replaced_token_with_the_same_registry_is_a_different_content_hash(client, world, ready):
    dev, device_id = enrolled(client, world)
    from app.models import GatewayPush
    with SystemSession() as s:
        first = s.get(GatewayPush, row(device_id).phone_system_id).pushed_hash
    assert self_push(client, dev, device_id).status_code == 200
    with SystemSession() as s:
        assert s.get(GatewayPush, row(device_id).phone_system_id).pushed_hash != first


# ---- the database ----

def test_at_the_database_the_app_role_never_changes_how_a_device_is_woken(client, world, ready):
    dev, device_id = enrolled(client, world)
    for sub in ("a-user", "a-admin"):
        for sql in ("update app_device set wake = 'none'", "update app_device set push_token_sealed = 'x'", "update app_device set push_proof_t = 0",
                    "update app_device set push_updated_at = now()"):
            with as_person(world.pid(sub)) as s:
                with pytest.raises(ProgrammingError):                                   # not in the column grant
                    s.execute(text(sql))
    with SystemSession() as s:
        with pytest.raises(Exception):                                                  # the constraint: none or fcm
            s.execute(text("update app_device set wake = 'apns' where id = :i"), {"i": device_id})
        s.rollback()


# ---- signing itself out (December audit APP-4) ----

def self_sign_out(client, dev, device_id, t=None, key=None, signed_for=None):
    t = int(time.time()) if t is None else t
    return client.post("/devices/v1/self/sign-out", json={"device_id": device_id, "proof": {"t": t, "sig": dev.sign(devices.sign_out_string(signed_for or device_id, t), key)}})


def test_a_device_signs_itself_out_with_its_key_and_nothing_else_changes(client, world, ready, caplog):
    dev, device_id = enrolled(client, world)
    other_dev, other = Dev(), None
    other = enroll(client, world, "a-user", other_dev, **android(other_dev)).json()["device_id"]        # the same person's second phone
    assert set(pushed(ready.gw, ready.domain)) == {device_id, other}
    r = self_sign_out(client, dev, device_id)
    assert (r.status_code, r.json()) == (200, {})
    d = row(device_id)
    assert (d.revoked_reason, d.revoked_by_label, d.wake, d.push_token_sealed) == ("signed_out", "the device", "none", "") and d.revoked_at is not None
    assert set(pushed(ready.gw, ready.domain)) == {other}                                                 # the gateway refuses it at once
    o = row(other)
    assert o.revoked_at is None and o.wake == "fcm" and crypto.unseal(o.push_token_sealed) == TOKEN
    [entry] = [a for a in audit_rows("device.signed_out")]
    assert (entry.actor_source, entry.actor_label, entry.target_id, entry.detail) == ("device", "device", device_id, {"user_key": "u-ada-front"})
    # safe to repeat: nothing more happens, and it reads like a device that never was
    assert self_sign_out(client, dev, device_id).status_code == 404 and len(audit_rows("device.signed_out")) == 1 and row(device_id).revoked_at == d.revoked_at
    assert [x["id"] for x in client.get("/me/devices", headers=auth("a-user")).json()["devices"] if x["state"] == "active"] == [other]
    # the push address of a signed-out phone can not be set again
    assert self_push(client, dev, device_id).status_code == 404


def test_only_the_devices_own_fresh_signature_signs_it_out(client, world, ready):
    dev, device_id = enrolled(client, world)
    thief = Dev()
    unknown = str(uuid.uuid4())
    for r in (self_sign_out(client, thief, device_id),                                                   # another key
              self_sign_out(client, dev, device_id, signed_for=unknown),                                    # its key, over another device's string
              self_sign_out(client, dev, unknown),
              client.post("/devices/v1/self/sign-out", json={"device_id": device_id, "proof": {"t": int(time.time()), "sig": "A" * 86}})):
        assert r.status_code == 404 and r.json() == {"detail": "Not found"}
    stale = self_sign_out(client, dev, device_id, t=int(time.time()) - 301)
    assert stale.status_code == 422 and stale.json()["detail"]["code"] == "stale_proof"
    # a push proof is not a sign-out proof: the label is part of what is signed
    t = int(time.time())
    crossed = client.post("/devices/v1/self/sign-out", json={"device_id": device_id, "proof": {
        "t": t, "sig": dev.sign(devices.push_string(device_id, "fcm", devices.token_sha256(TOKEN), t))}})
    assert crossed.status_code == 404
    assert client.post("/devices/v1/self/sign-out", json={"device_id": "x"}).status_code == 422
    assert row(device_id).revoked_at is None and device_id in pushed(ready.gw, ready.domain)


def test_a_device_signs_itself_out_while_its_organization_is_suspended_and_is_throttled_like_the_push_route(client, fake, world, ready, monkeypatch):
    dev, device_id = enrolled(client, world)
    with SystemSession() as s:
        s.execute(text("update tenant set status = 'suspended' where id = :t"), {"t": world.a})
        s.commit()
    monkeypatch.setitem(routes.THROTTLES, "push_ip", Throttle(1, 60))
    assert self_sign_out(client, dev, device_id).status_code == 200
    assert self_sign_out(client, dev, device_id).status_code == 429
