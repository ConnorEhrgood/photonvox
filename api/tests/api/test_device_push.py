"""Waking a device by push (A3, D14; docs/A3-ANDROID.md, contract/calling/v1 README "Push registration"): an Android device enrolls or pairs with
an FCM token, sets a new one itself with `POST /devices/v1/self/push` (a proof signed by its own key, fresh, and later than any accepted before),
and the gateway's registry carries the token for the active device, inside the seal. The token is kept sealed, never in an answer, a log line, an
audit row or the database in the clear, and no row-level-security policy lets the app role change it."""
from __future__ import annotations

import json
import logging
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import ProgrammingError

from app import crypto, devices
from app.db import SystemSession
from app.models import AppDevice, AppDeviceEvent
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


# ---- one phone, one push address ----

def test_a_push_address_is_the_last_devices_that_registered_it_in_every_organization(client, world, ready, caplog):
    """December audit APP-4: someone else signed in on the same phone, and it went on ringing for the person before."""
    caplog.set_level(logging.DEBUG)
    first_dev, first = enrolled(client, world)
    dev = Dev()
    second = enroll(client, world, "a-user", dev, **android(dev)).json()["device_id"]                     # the same phone, paired again
    assert pushed(ready.gw, ready.domain)[first]["wake"] == "none" and "push" not in pushed(ready.gw, ready.domain)[first]
    assert pushed(ready.gw, ready.domain)[second]["push"] == PUSH
    d = row(first)
    assert (d.wake, d.push_token_sealed, d.push_token_sha256, d.revoked_at) == ("none", "", "", None)      # it stays signed in; it only wakes nothing
    assert row(second).push_token_sha256 == devices.token_sha256(TOKEN)
    assert [(a.target_id, a.detail) for a in audit_rows("device.push_moved")] == [(first, {"user_key": "u-ada-front"})]
    # a rotated token that lands on another device moves too, and a token set before there was a hash is found once
    assert self_push(client, first_dev, first, token=NEXT).status_code == 200 and row(second).wake == "fcm"
    with SystemSession() as s:
        s.execute(text("update app_device set push_token_sha256 = ''"))
        s.commit()
    assert self_push(client, dev, second, token=NEXT, t=int(time.time()) + 1).status_code == 200
    assert row(first).wake == "none" and pushed(ready.gw, ready.domain)[second]["push"]["token"] == NEXT
    # the same token again is nobody else's business: nothing moves, and its hash is there again
    with SystemSession() as s:
        s.execute(text("update app_device set push_token_sha256 = ''"))
        s.commit()
    assert self_push(client, dev, second, token=NEXT, t=int(time.time()) + 2).status_code == 200
    assert row(second).push_token_sha256 == devices.token_sha256(NEXT) and len(audit_rows("device.push_moved")) == 2
    assert TOKEN not in everything(client, caplog) and NEXT not in everything(client, caplog)


def test_two_devices_that_register_one_address_at_once_neither_wait_for_each_other_nor_clear_each_other(client, world, ready):
    """Reviewed 2026-12-23: each held its own row while it waited for the other's (a deadlock Postgres ends with an error)."""
    _d1, first = enrolled(client, world)
    dev = Dev()
    second = enroll(client, world, "a-user", dev, **android(dev)).json()["device_id"]
    with SystemSession() as s:                       # both registrations are committed: both hold the address
        for i in (first, second):
            d = s.get(AppDevice, uuid.UUID(i))
            d.wake, d.push_token_sealed, d.push_token_sha256 = "fcm", crypto.seal(TOKEN), devices.token_sha256(TOKEN)
        s.commit()
    got = []

    def other():
        with SystemSession() as s2:
            s2.execute(text("set local lock_timeout = '20s'"))
            got.append(routes._sole_push(s2, uuid.UUID(first), TOKEN))
            s2.commit()
    with SystemSession() as s1:
        assert routes._sole_push(s1, uuid.UUID(second), TOKEN) == [ready.ps_id]
        t = threading.Thread(target=other)
        t.start()
        t.join(0.5)
        assert t.is_alive() and got == []            # it waits its turn
        s1.commit()
    t.join(20)
    assert got == [[]] and (row(first).wake, row(second).wake) == ("none", "fcm")


def test_a_paired_phone_takes_the_address_from_the_device_that_had_it(client, world, ready):
    _dev, first = enrolled(client, world)
    code = make_code(client, world)["code"]
    dev = Dev()
    r = pair(client, dev, code, **android(dev), emergency_notice="draft-2026-12-22")
    assert r.status_code == 201, r.text
    assert row(first).wake == "none" and row(r.json()["device_id"]).wake == "fcm"
    [e] = events(r.json()["device_id"])
    assert (e.type, e.data, e.person_id, e.event_id) == ("emergency_notice", {"version": "draft-2026-12-22"}, None, "enrolled")


# ---- what a phone tells about itself (December audit APP-2, APP-5, APP-7) ----

def events(device_id=None):
    with SystemSession() as s:
        q = select(AppDeviceEvent).order_by(AppDeviceEvent.at, AppDeviceEvent.event_id)
        return s.execute(q.where(AppDeviceEvent.device_id == uuid.UUID(device_id)) if device_id else q).scalars().all()


def self_report(client, dev, device_id, *happened, text_=None, t=None, key=None, signed=None, **top):
    t = int(time.time()) if t is None else t
    said = text_ if text_ is not None else json.dumps({"v": 1, "platform": "android", "app_version": "0.2.0+abc1234", "events": list(happened), **top})
    return client.post("/devices/v1/self/report", json={"device_id": device_id, "report": said, "proof": {
        "t": t, "sig": dev.sign(devices.report_string(device_id, said if signed is None else signed, t), key)}})


def happened(id_, type_, ago=60, **kw):
    return {"id": id_, "at": (datetime.now(timezone.utc) - timedelta(seconds=ago)).isoformat(timespec="milliseconds").replace("+00:00", "Z"), "type": type_, **kw}


DIAL = {"number": "emergency", "route": "handoff", "reason": "cellular", "outcome": "dialer_opened"}


def test_a_phone_reports_the_notice_and_911_dials_once_each_and_hears_its_address_and_whether_it_can_be_woken(client, world, ready):
    dev, device_id = enrolled(client, world)
    notice, dial = happened("e1", "emergency_notice", version="draft-2026-12-22"), happened("e2", "emergency_dial", 30, **DIAL)
    r = self_report(client, dev, device_id, notice, dial, happened("e3", "a_newer_kind"))
    assert (r.status_code, r.json()) == (200, {"emergency_address": "100 Main St, Pittsburgh, PA 15222", "wake": "fcm"})
    got = events(device_id)
    assert [(e.event_id, e.type, e.data) for e in got] == [("e1", "emergency_notice", {"version": "draft-2026-12-22"}), ("e2", "emergency_dial", DIAL)]
    assert {(str(e.tenant_id), str(e.person_id), e.user_key, e.platform, e.app_version) for e in got} == {
        (world.a, str(world.pid("a-user")), "u-ada-front", "android", "0.2.0+abc1234")}                      # whose it was, once the device is gone
    d = row(device_id)
    assert d.app_version == "0.2.0+abc1234" and d.last_seen_at is not None and d.ring_checked_at is None
    # the answer was lost: sent again with one more; what is there stays as it was
    again = self_report(client, dev, device_id, {**notice, "version": "other"}, dial, happened("e4", "emergency_dial", 5, **{**DIAL, "outcome": "dialer_failed"}))
    assert again.status_code == 200 and [(e.event_id, e.data.get("version")) for e in events(device_id)] == [("e1", "draft-2026-12-22"), ("e2", None), ("e4", None)]


def test_a_ring_check_is_kept_on_the_device_the_newest_one_and_shown_to_its_person_and_their_admins(client, world, ready):
    dev, device_id = enrolled(client, world)
    assert client.get("/me/devices", headers=auth("a-user")).json()["devices"][0]["ring"] is None
    self_report(client, dev, device_id, happened("r1", "ring_check", 100, problems=["notifications", "push"]))
    self_report(client, dev, device_id, happened("r0", "ring_check", 5000, problems=[]))                   # kept while offline, sent late: older
    for seen in (client.get("/me/devices", headers=auth("a-user")), client.get(f"/tenants/{world.a}/devices", headers=auth("a-admin"))):
        [d] = seen.json()["devices"]
        assert d["ring"]["problems"] == ["notifications", "push"] and d["ring"]["checked_at"] and d["unwakeable_at"] is None
    self_report(client, dev, device_id, happened("r2", "ring_check", 1, problems=[]))
    assert row(device_id).ring_problems == [] and events(device_id) == []                                    # no row a day for each phone


def test_the_address_is_the_published_sites_validated_one_or_none(client, world, ready):
    dev, device_id = enrolled(client, world)
    with SystemSession() as s:
        s.execute(text("update app_device set wake = 'none'"))
        s.execute(text("update emergency_location set status = 'rejected'"))
        s.commit()
    assert self_report(client, dev, device_id).json() == {"emergency_address": None, "wake": "none"}
    with SystemSession() as s:
        s.execute(text("update app_device set user_key = 'u-gone', wake = 'fcm', unwakeable_at = now()"))
        s.commit()
    assert self_report(client, dev, device_id).json() == {"emergency_address": None, "wake": "none"}


def test_a_report_is_only_the_devices_own_fresh_and_no_larger_or_more_often_than_a_phone_needs(client, world, ready, monkeypatch, caplog):
    caplog.set_level(logging.DEBUG)
    dev, device_id = enrolled(client, world)
    e = happened("e1", "emergency_notice", version="1")
    for r in (self_report(client, Dev(), device_id, e), self_report(client, dev, str(uuid.uuid4()), e), self_report(client, dev, device_id, e, signed="{}")):
        assert r.status_code == 404 and r.json() == {"detail": "Not found"}
    stale = self_report(client, dev, device_id, e, t=int(time.time()) - 301)
    assert stale.status_code == 422 and stale.json()["detail"]["code"] == "stale_proof"
    for bad in ("[]", "not json", '{"events": 5}'):
        r = self_report(client, dev, device_id, text_=bad)
        assert r.status_code == 400 and r.json()["detail"]["code"] == "bad_report" and r.json()["detail"]["detail"][0] == "T"
    assert self_report(client, dev, device_id, text_="x" * (devices.REPORT_MAX + 1)).status_code == 413
    odd = client.post("/devices/v1/self/report", content=json.dumps({"device_id": device_id, "report": "\ud800", "proof": {"t": 1, "sig": "x"}}),
                      headers={"content-type": "application/json"})
    assert odd.status_code in (400, 404, 422) and "ud800" not in odd.text                                    # half a character is nobody's report
    assert self_report(client, dev, device_id, text_=json.dumps({"events": [{**e, "version": "a\x00b"}]})).status_code == 200
    assert events() == []
    monkeypatch.setitem(routes.THROTTLES, "report_device", Throttle(1, 3600))
    monkeypatch.setitem(routes.THROTTLES, "push_ip", Throttle(100, 60))
    assert self_report(client, Dev(), device_id, e).status_code == 404                                       # a stranger uses up nothing
    assert self_report(client, dev, device_id, e).status_code == 200 and self_report(client, dev, device_id, e).status_code == 429
    assert self_sign_out(client, dev, device_id).status_code == 200 and self_report(client, dev, device_id, e).status_code == 404


def test_a_phone_gone_wrong_does_not_fill_the_table(client, world, ready, monkeypatch, caplog):
    monkeypatch.setattr(routes, "EVENTS_A_DAY", 5)
    dev, device_id = enrolled(client, world)
    for n in range(3):
        assert self_report(client, dev, device_id, *({"id": f"e{n}-{i}", "at": "2026-12-20T10:00:00Z", "type": "emergency_dial", "number": "emergency"}
                                                for i in range(3))).status_code == 200          # taken, so the phone does not send it again
    assert len(events(device_id)) == 5 and "more than 5 events in a day" in caplog.text
    with SystemSession() as s:
        s.execute(text("update app_device_event set received_at = received_at - interval '25 hours'"))
        s.commit()
    assert self_report(client, dev, device_id, {"id": "next-day", "type": "emergency_notice", "version": "1"}).status_code == 200
    assert "next-day" in {e.event_id for e in events(device_id)}


def test_the_notice_confirmed_with_an_enrollment_is_kept_and_an_older_page_sends_none(client, world, ready):
    link(client, world, "u-ada-front", "a-user")
    a, b, c = Dev(), Dev(), Dev()
    device_id = enroll(client, world, "a-user", a, emergency_notice="draft-2026-12-22").json()["device_id"]
    assert enroll(client, world, "a-user", b).status_code == 201 and enroll(client, world, "a-user", c, emergency_notice="no such version!").status_code == 422
    [e] = events()
    assert (str(e.device_id), e.event_id, e.type, e.data, str(e.person_id)) == (device_id, "enrolled", "emergency_notice", {"version": "draft-2026-12-22"},
                                                                                str(world.pid("a-user")))
