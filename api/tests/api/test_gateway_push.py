"""Keeping each engine's vox-gateway current (docs/A1-PLAN.md D3-D5, §8.4, §8.6; app/gateway/sync.py, client.py, app/manage.py), against
the fake gateway (tests/api/fake_gateway.py), which checks every request as the contract says the gateway does and refuses any snapshot
vox-api should never make: an enrollment, a pairing or a sign-out reaches the gateway within the request; only lines with a device carry a
credential, sealed on the wire; a failed push stays due and the worker sends it; revisions only go up; a bump during a push is not lost,
and a publish or a turn-off committed while a push waited for its row is in that push; a gateway that does not answer is tried once a pass;
the sweep reads status and last-seen times, signs out idle browsers, and pushes what a missed bump or a lost disk left behind; the operator
commands set the gateway (proved first), turn it off (refused while a user rings only the app, unless reset, and while any version is
queued or publishing there; a version that rings anyone elsewhere fails if the gateway went away while it published), push, sweep, show
status and make a pairing code for the harness. No SIP password ever reaches a log line or an operator's output."""
from __future__ import annotations

import copy
import io
import json
import logging
import re
import uuid
from datetime import timedelta

import httpx
import pytest
from sqlalchemy import select, text

from app import crypto, manage, sync as directory_sync, worker
from app.config import settings
from app.db import SystemSession
from app.engine import service
from app.gateway import registry, sync
from app.models import AppDevice, EngineSecret, GatewayPush, PairingCode, PbxInstance, PhoneSystem, PhoneSystemVersion, utcnow
from tests.api.conftest import auth, pull
from tests.api.test_devices import (CY_PASSWORD, GATEWAY, GATEWAY_SECRET, Dev, audit_rows, edit_published, enroll, link, make_code, pair,   # noqa: F401
                                    ready)
from tests.api.test_phone_system import agent, built, connect, eng, run   # noqa: F401 - fixtures
from tests.api.test_registry_publish import publish

DAY = timedelta(days=1)


def row(ps_id) -> GatewayPush:
    with SystemSession() as s:
        return s.get(GatewayPush, ps_id)


def password(ps_id, ext) -> str:
    with SystemSession() as s:
        return crypto.unseal(s.get(EngineSecret, (ps_id, f"extension:{ext}")).sealed)


def device(device_id) -> AppDevice:
    with SystemSession() as s:
        return s.get(AppDevice, uuid.UUID(device_id))


def push_due(gateways, now=None) -> int:
    with SystemSession() as s:
        return sync.push_due(s, gateways, now)


def sweep(gateways, now=None):
    with SystemSession() as s:
        return sync.sweep(s, gateways, now)


def instance(ready) -> PbxInstance:
    with SystemSession() as s:
        return s.get(PbxInstance, ready.instance_id)


def set_instance(ready, **values) -> None:
    with SystemSession() as s:
        i = s.get(PbxInstance, ready.instance_id)
        for k, v in values.items():
            setattr(i, k, v)
        s.commit()


def ada(client, world, sub="a-user"):
    """a-user linked to Ada Front's line (100) with one browser enrolled: its device id."""
    link(client, world, "u-ada-front", sub)
    r = enroll(client, world, sub, Dev())
    assert r.status_code == 201, r.text
    return r.json()["device_id"]


def manage_run(gateways, connect, *args, stdin="", out=None):
    o = out or io.StringIO()
    rc = manage.main(list(args), io.StringIO(stdin), o, connect, make=gateways)
    return rc, json.loads(o.getvalue())


# ---- the immediate push ----

def test_an_enrollment_reaches_the_gateway_within_the_request_with_its_lines_credential(client, world, ready):
    device_id = ada(client, world)
    gw = ready.gw
    snap = gw.snapshot(ready.domain)
    assert gw.refused == [] and gw.puts() == [f"/v1/registry/{ready.domain}"] * len(gw.puts()) and gw.puts()
    assert gw.active(ready.domain) == {device_id: "u-ada-front"} and gw.tombstones(ready.domain) == {}
    assert (snap["instance_id"], snap["phone_system_id"], snap["tenant_id"], snap["status"]) == (
        str(ready.instance_id), str(ready.ps_id), world.a, "active")
    assert gw.lines(ready.domain) == {"u-ada-front": {"user": "u-ada-front", "extension": "100", "name": "Ada Front", "ring": "everywhere",
                                                      "credential": password(ready.ps_id, "100")}}
    r = row(ready.ps_id)
    assert r.revision == r.pushed_revision == snap["revision"] and r.error == "" and len(r.pushed_hash) == 64 and r.pushed_at is not None


def test_only_lines_with_a_device_carry_a_credential_and_the_wire_carries_only_the_seal(client, world, ready):
    ada(client, world)
    assert set(ready.gw.lines(ready.domain)) == {"u-ada-front"}                     # Ben and Cy have no device: no line (D5)
    body = ready.gw.held[ready.domain]["body"]
    for clear in (password(ready.ps_id, "100"), password(ready.ps_id, "101"), CY_PASSWORD, b"Ada Front", b"u-ada-front"):
        assert (clear if isinstance(clear, bytes) else clear.encode()) not in body
    assert set(json.loads(body)) == {"instance_id", "revision", "sealed"}


def test_a_sign_out_and_an_admin_revocation_reach_the_gateway_within_the_request(client, world, ready):
    first, second = ada(client, world), enroll(client, world, "a-user", Dev()).json()["device_id"]
    assert set(ready.gw.active(ready.domain)) == {first, second}
    assert client.delete(f"/me/devices/{first}", headers=auth("a-user")).status_code == 200
    assert ready.gw.active(ready.domain) == {second: "u-ada-front"}
    until = registry.iso_ms(device(first).revoked_at + timedelta(days=30))
    assert ready.gw.tombstones(ready.domain) == {first: until}
    assert client.delete(f"/tenants/{world.a}/devices/{second}", headers=auth("a-admin")).status_code == 200
    assert ready.gw.active(ready.domain) == {} and ready.gw.lines(ready.domain) == {} and set(ready.gw.tombstones(ready.domain)) == {first, second}
    assert ready.gw.refused == []


def test_a_pairing_an_unlink_and_a_moved_link_reach_the_gateway(client, world, ready):
    dev = Dev()
    code = make_code(client, world, "u-ben-office")["code"]
    paired = pair(client, dev, code).json()["device_id"]
    assert ready.gw.active(ready.domain) == {paired: "u-ben-office"}
    link(client, world, "u-ben-office", "a-admin")
    mine = enroll(client, world, "a-admin", Dev(), user_key="u-ben-office").json()["device_id"]
    assert set(ready.gw.active(ready.domain)) == {paired, mine}
    link(client, world, "u-ben-office", "a-owner")                                   # moved: every device of the line signed out
    assert ready.gw.active(ready.domain) == {} and set(ready.gw.tombstones(ready.domain)) == {paired, mine}
    link(client, world, "u-ada-front", "a-user")
    ada_dev = enroll(client, world, "a-user", Dev()).json()["device_id"]
    assert client.delete(f"/tenants/{world.a}/phone-system/users/u-ada-front/link", headers=auth("a-admin")).status_code == 200
    assert ready.gw.active(ready.domain) == {} and ada_dev in ready.gw.tombstones(ready.domain)


def test_a_suspended_organizations_snapshot_says_so_and_its_devices_keep_calling(client, world, fake, ready, gateways):
    device_id = ada(client, world)
    fake.add_org("Cedar Works", id=world.a, partner_id=world.partner, status="suspended")
    assert pull(fake).ok
    assert row(ready.ps_id).revision > row(ready.ps_id).pushed_revision                # the status change made it due
    push_due(gateways)
    snap = ready.gw.snapshot(ready.domain)
    assert snap["status"] == "suspended" and ready.gw.active(ready.domain) == {device_id: "u-ada-front"}
    pushed = row(ready.ps_id).pushed_revision
    assert pull(fake).ok and row(ready.ps_id).revision == pushed                        # the same status again: nothing due
    fake.add_org("Cedar Works", id=world.a, partner_id=world.partner, status="active")
    assert pull(fake).ok
    push_due(gateways)
    assert ready.gw.snapshot(ready.domain)["status"] == "active"


# ---- failures, revisions, races ----

def test_a_failed_push_stays_due_with_a_plain_sentence_and_the_worker_sends_it(client, world, ready, gateways, caplog):
    ready.gw.down = True
    device_id = ada(client, world)                                                     # the enrollment itself succeeds
    r = row(ready.ps_id)
    assert r.revision > r.pushed_revision and r.error == "the gateway could not be reached" and r.error_at is not None
    ready.gw.down = False
    ready.gw.fail_next = [500]
    assert push_due(gateways) == 1
    assert row(ready.ps_id).error == "the gateway refused it (HTTP 500): the fake gateway was told to fail"
    worker.access_jobs({}, 0.0, make=gateways)
    r = row(ready.ps_id)
    assert r.revision == r.pushed_revision and r.error == "" and ready.gw.active(ready.domain) == {device_id: "u-ada-front"}
    assert push_due(gateways) == 0                                                     # nothing due: nothing sent
    assert password(ready.ps_id, "100") not in caplog.text


def test_revisions_only_go_up_and_never_behind_the_clock(client, world, ready, gateways):
    ada(client, world)
    revisions = []
    for _ in range(3):
        with SystemSession() as s:
            sync.bump(s, ready.ps_id)
            s.commit()
        before = registry.unix_ms(utcnow())
        push_due(gateways)
        revisions.append(row(ready.ps_id).pushed_revision)
        assert revisions[-1] >= before
    assert revisions == sorted(set(revisions))
    with SystemSession() as s:                                                         # a clock behind (a restored database, a new host)
        s.get(GatewayPush, ready.ps_id).revision += 10 ** 9
        s.commit()
    push_due(gateways)
    assert row(ready.ps_id).pushed_revision == revisions[-1] + 10 ** 9 + 1


def test_a_gateway_holding_a_newer_revision_lifts_ours_and_the_next_push_goes_above_it(client, world, ready, gateways):
    ada(client, world)
    ahead = row(ready.ps_id).pushed_revision + 10 ** 9
    ready.gw.held[ready.domain]["revision"] = ahead
    with SystemSession() as s:
        sync.bump(s, ready.ps_id)
        s.commit()
    assert push_due(gateways) == 1
    r = row(ready.ps_id)
    assert r.revision == ahead and r.pushed_revision < ahead and r.error == f"the gateway holds a newer revision ({ahead})"
    assert push_due(gateways) == 1
    assert row(ready.ps_id).pushed_revision == ahead + 1 == ready.gw.held[ready.domain]["revision"]


def test_a_change_made_while_a_push_is_in_flight_is_pushed_after_it(client, world, ready, gateways):
    """The push read the database before the change and sends what it read; the change's bump leaves the phone system due, so the next
    push carries it (the row lock orders them: A1-PLAN §8.4)."""
    device_id = ada(client, world)
    fake = ready.gw
    real = fake.handle

    def during(request):
        if request.method == "PUT" and not getattr(during, "done", False):
            during.done = True
            with SystemSession() as s:                                                 # a sign-out commits between the seal and the PUT
                d = s.get(AppDevice, uuid.UUID(device_id))
                sync.revoke(s, [d], "signed_out", "A User", "direct")
                sync.bump(s, d.phone_system_id)
                s.commit()
        return real(request)
    fake.handle = during
    with SystemSession() as s:
        sync.bump(s, ready.ps_id)
        s.commit()
    push_due(gateways)
    assert fake.active(ready.domain) == {device_id: "u-ada-front"}                  # the push in flight carried what it read
    r = row(ready.ps_id)
    assert r.revision > r.pushed_revision                                              # and the change left it due
    push_due(gateways)
    assert fake.active(ready.domain) == {} and device_id in fake.tombstones(ready.domain)


def test_a_publish_committed_while_a_push_waits_for_the_row_is_in_that_push(client, world, ready, gateways, monkeypatch):
    """The push loaded the phone system, then waited for its row while a publish held it (after_publish's bump takes it). Once it holds the
    row it reads the phone system again, so it carries the version just published: it marks the phone system pushed, so carrying the one
    before would leave the new version's names, extensions and rings off the gateway until the sweep (review finding, 2026-12-12)."""
    ada(client, world)
    real = sync._row

    def publish_meanwhile(s, ps):
        if not getattr(publish_meanwhile, "done", False):
            publish_meanwhile.done = True
            with SystemSession() as other:                                             # as service._publish commits a version: ready, bumped
                p = other.get(PhoneSystem, ready.ps_id)
                old = other.execute(select(PhoneSystemVersion).where(PhoneSystemVersion.phone_system_id == p.id,
                                                                     PhoneSystemVersion.number == p.published_version)).scalar_one()
                doc = copy.deepcopy(old.document)
                doc["users"]["u-ada-front"]["name"] = "Ada Renamed"
                other.add(PhoneSystemVersion(tenant_id=p.tenant_id, phone_system_id=p.id, number=old.number + 1, document=doc, state="ready",
                                             published_at=utcnow()))
                old.state, p.published_version = "superseded", old.number + 1
                sync.bump(other, p.id)
                other.commit()
        return real(s, ps)
    monkeypatch.setattr(sync, "_row", publish_meanwhile)
    with SystemSession() as s:
        sync.bump(s, ready.ps_id)
        s.commit()
    assert push_due(gateways) == 1
    assert ready.gw.lines(ready.domain)["u-ada-front"]["name"] == "Ada Renamed"
    r = row(ready.ps_id)
    assert r.revision == r.pushed_revision == ready.gw.snapshot(ready.domain)["revision"]


def test_a_turn_off_committed_while_a_push_waits_for_the_row_stops_that_push(client, world, ready, gateways, monkeypatch):
    """`set-gateway … off` clears the gateway, then DELETEs: a push that loaded the instance before it and took the row after it must not
    PUT with the settings it loaded (the domain would be back on the gateway after its DELETE)."""
    ada(client, world)
    sent = len(ready.gw.puts())
    real = sync._row

    def off_meanwhile(s, ps):
        set_instance(ready, gateway={}, gateway_secret_sealed="")
        return real(s, ps)
    monkeypatch.setattr(sync, "_row", off_meanwhile)
    with SystemSession() as s:
        sync.bump(s, ready.ps_id)
        s.commit()
        assert sync.push(s, ready.ps_id, gateways).error == "it has no gateway registry"
    assert len(ready.gw.puts()) == sent and row(ready.ps_id).error == ""


def test_a_wrong_secret_or_unusable_settings_are_recorded_not_raised(client, world, ready, gateways):
    ada(client, world)
    set_instance(ready, gateway_secret_sealed=crypto.seal("another gateway secret, long enough to be one"))
    with SystemSession() as s:
        sync.bump(s, ready.ps_id)
        s.commit()
    push_due(gateways)
    assert row(ready.ps_id).error == "the gateway refused it (HTTP 401): the request is not signed, or not signed now"
    set_instance(ready, gateway_secret_sealed="not sealed at all")
    push_due(gateways)
    assert row(ready.ps_id).error == "the gateway's settings could not be used (contact Photon)"
    set_instance(ready, gateway={**GATEWAY, "admin_url": "http://203.0.113.9:8782"}, gateway_secret_sealed=crypto.seal(GATEWAY_SECRET))
    push_due(gateways)
    assert row(ready.ps_id).error == "the gateway's settings could not be used (contact Photon)"


def test_only_a_phone_system_on_an_engine_with_a_gateway_and_not_taken_over_is_ever_due(client, world, ready, gateways):
    with SystemSession() as s:                                                         # (flushed, so a push's fresh reads see them; rolled back)
        assert sync.bump(s, uuid.uuid4()) is False                                      # no such phone system
        s.get(PhoneSystem, ready.ps_id).adoption = {"objects": {}}
        s.flush()
        assert sync.bump(s, ready.ps_id) is False
        assert sync.push(s, ready.ps_id, gateways).error == "it has no gateway registry"
        s.get(PhoneSystem, ready.ps_id).adoption = None
        s.get(PbxInstance, ready.instance_id).gateway = {}
        s.flush()
        assert sync.bump(s, ready.ps_id) is False
        assert sync.push(s, ready.ps_id, gateways).error == "it has no gateway registry"
        s.rollback()
    with SystemSession() as s:
        s.get(PhoneSystem, ready.ps_id).domain_name = "Not.A.Contract.Domain"
        s.commit()
        assert sync.push(s, ready.ps_id, gateways).error == "its domain is not in the gateway contract's form"
    assert row(ready.ps_id).error == "its domain is not in the gateway contract's form" and ready.gw.puts() == []


def test_a_gateway_that_does_not_answer_is_tried_once_a_pass_and_holds_up_no_other(client, world, ready, gateways, caplog):
    """A hung gateway costs each attempt its full timeout: the worker tries it once a pass, leaves its instance's other phone systems due,
    and still pushes another instance's (review finding, 2026-12-12)."""
    assert client.post(f"/tenants/{world.b}/phone-system", headers=auth("tech")).status_code == 201
    with SystemSession() as s:
        birch = s.execute(select(PhoneSystem).where(PhoneSystem.tenant_id == uuid.UUID(world.b))).scalar_one()
        other = PbxInstance(name="colo-b", hostname="vox-b", gateway={**GATEWAY, "admin_url": "http://10.10.0.62:8782"},
                            gateway_secret_sealed=crypto.seal(GATEWAY_SECRET))
        s.add(other)
        s.flush()
        away = PhoneSystem(tenant_id=uuid.uuid4(), instance_id=other.id, domain_name="elsewhere.vox.test", domain_uuid=uuid.uuid4())
        s.add(away)
        s.flush()
        for ps_id in (ready.ps_id, birch.id, away.id):
            assert sync.bump(s, ps_id)
        s.commit()
        here, away_id, other_id = (ready.ps_id, birch.id), away.id, other.id
    elsewhere = gateways.add("http://10.10.0.62:8782", str(other_id), GATEWAY_SECRET)
    real, asked = ready.gw.handle, []

    def hung(request):
        asked.append(request.url.path)
        raise httpx.ReadTimeout("no answer", request=request)
    ready.gw.handle = hung
    assert push_due(gateways) == 2                                                     # one on the hung gateway, then the other instance's
    assert len(asked) == 1 and elsewhere.snapshot("elsewhere.vox.test") is not None and row(away_id).pushed_revision == row(away_id).revision
    assert all(row(p).revision > row(p).pushed_revision for p in here)                 # both stay due
    assert sorted(row(p).error for p in here) == ["", "the gateway did not answer in time"]
    assert "did not answer: 1 more phone system(s) left due for the next pass" in caplog.text
    ready.gw.handle = real
    assert push_due(gateways) == 2
    assert all(row(p).revision == row(p).pushed_revision and row(p).error == "" for p in here)


# ---- the sweep ----

def test_the_sweep_keeps_the_status_and_the_last_seen_times(client, world, ready, gateways):
    device_id = ada(client, world)
    seen_at = utcnow() - timedelta(minutes=2)
    ready.gw.seen = {device_id: registry.iso_ms(seen_at), str(uuid.uuid4()): registry.iso_ms(seen_at), "not-a-device": "not a time"}
    out = sweep(gateways)
    assert out == [{"instance": "colo-a", "seen_updated": 1, "unknown_devices": 2, "idle_signed_out": 0, "unknown_domains": 0, "due": 0, "pushed": 0}]
    st = instance(ready).gateway_status
    assert st["status"]["instance_id"] == str(ready.instance_id) and st["read_at"] and "error" not in st
    assert abs((device(device_id).last_seen_at - seen_at).total_seconds()) < 0.01
    ready.gw.seen = {device_id: registry.iso_ms(seen_at + timedelta(minutes=4))}           # moved less than 5 minutes: not written
    sweep(gateways)
    assert abs((device(device_id).last_seen_at - seen_at).total_seconds()) < 0.01
    ready.gw.seen = {device_id: registry.iso_ms(utcnow() + DAY)}                           # a gateway clock ahead: never past now
    sweep(gateways)
    assert device(device_id).last_seen_at <= utcnow()


def test_the_sweep_signs_out_browsers_unseen_for_30_days_and_pushes_their_tombstones(client, world, ready, gateways):
    old = ada(client, world)
    link(client, world, "u-ben-office", "a-admin")
    fresh = enroll(client, world, "a-admin", Dev(), user_key="u-ben-office").json()["device_id"]
    desk = enroll(client, world, "a-admin", Dev(), user_key="u-ben-office", platform="desktop").json()["device_id"]
    later = utcnow() + timedelta(days=31)
    ready.gw.seen = {fresh: registry.iso_ms(later - timedelta(days=29))}
    out = sweep(gateways, later)
    assert out[0]["idle_signed_out"] == 1 and out[0]["pushed"] == 1
    assert device(old).revoked_reason == "idle" and device(old).revoked_by_label == "system"
    assert device(fresh).revoked_at is None and device(desk).revoked_at is None             # seen lately; not a browser
    assert set(ready.gw.active(ready.domain)) == {fresh, desk} and old in ready.gw.tombstones(ready.domain)
    row_ = [r for r in audit_rows("device.revoked") if r.target_id == old][0]
    assert (row_.actor_person_id, row_.actor_label, row_.actor_source, row_.detail["reason"]) == (None, "system", "system", "idle")


def phone(client, world, token, sub="a-user", user_key="u-ada-front"):
    link(client, world, user_key, sub)
    r = enroll(client, world, sub, Dev(), user_key=user_key, platform="android", push={"kind": "fcm", "token": "TESTONLY-fcm-token-0000000000" + token})
    assert r.status_code == 201, r.text
    return r.json()["device_id"]


def test_the_sweep_marks_phones_the_gateway_cannot_wake_and_signs_out_those_that_are_gone(client, world, ready, gateways):
    """December audit VOX-B-14 (nobody learned that a phone's push address had died) and APP-4's 30-day rule."""
    dead, live = phone(client, world, "a"), phone(client, world, "b", "a-admin", "u-ben-office")
    assert "unwakeable" not in sweep(gateways)[0] and device(dead).unwakeable_at is None                    # an older gateway cannot say
    ready.gw.unwakeable = [dead, str(uuid.uuid4())]
    assert sweep(gateways)[0]["unwakeable"] == 0 and device(dead).unwakeable_at is None                     # registered a moment ago: the next sweep's
    now = utcnow() + timedelta(minutes=10)
    assert sweep(gateways, now)[0]["unwakeable"] == 1
    assert device(dead).unwakeable_at == now and device(live).unwakeable_at is None and device(dead).revoked_at is None
    sweep(gateways, now + timedelta(minutes=5))
    assert device(dead).unwakeable_at == now                                                                # since when it is
    ready.gw.unwakeable = []
    sweep(gateways, now + timedelta(minutes=10))
    assert device(dead).unwakeable_at is None                                                               # a new address, or the gateway knows better
    # A month without a connection, a report or a new address, a week of it said on the page: gone. One that was seen, or that the push service
    # still knows, stays; and so does one whose dead address a call has only just shown (opening its app mends it).
    later = utcnow() + timedelta(days=31)
    ready.gw.unwakeable, ready.gw.seen = [dead], {dead: registry.iso_ms(later - timedelta(days=29))}
    assert sweep(gateways, later)[0]["gone_signed_out"] == 0
    assert sweep(gateways, later + timedelta(days=2))[0]["gone_signed_out"] == 0 and device(dead).unwakeable_at == later      # a month unseen, told two days ago
    out = sweep(gateways, later + timedelta(days=7))[0]
    assert (out["gone_signed_out"], out["unwakeable"], out["pushed"]) == (1, 0, 1)
    assert device(dead).revoked_reason == "idle" and device(dead).push_token_sha256 == "" and device(live).revoked_at is None
    assert dead in ready.gw.tombstones(ready.domain)


def test_a_gateway_without_its_push_credential_says_nothing_about_which_phones_are_gone(client, world, ready, gateways):
    """Without its push credential every phone reads as one it cannot wake: none of them is signed out for it. Reviewed 2026-12-23: a phone that had
    registered in the last five minutes was enough to have the others taken for gone."""
    a, b = phone(client, world, "a"), phone(client, world, "b", "a-admin", "u-ben-office")
    ready.gw.push_enabled, ready.gw.unwakeable = False, [a, b]
    now = utcnow() + timedelta(days=40)
    assert sweep(gateways, now)[0]["unwakeable"] == 2
    with SystemSession() as s:
        s.get(AppDevice, uuid.UUID(b)).push_updated_at = now + timedelta(days=8)
        s.get(AppDevice, uuid.UUID(b)).unwakeable_at = None                                                  # paired again a moment ago
        s.commit()
    assert sweep(gateways, now + timedelta(days=8))[0]["gone_signed_out"] == 0 and device(a).revoked_at is None
    ready.gw.push_enabled = None                                                                            # a gateway that does not say
    assert sweep(gateways, now + timedelta(days=8))[0]["gone_signed_out"] == 0
    ready.gw.push_enabled = True
    assert sweep(gateways, now + timedelta(days=8))[0]["gone_signed_out"] == 1 and device(b).revoked_at is None


def test_an_answer_about_phones_that_is_not_understood_marks_nothing(client, world, ready, gateways, monkeypatch):
    d = phone(client, world, "a")
    ready.gw.unwakeable = [d]
    ready.gw.unwakeable = {"not": "a list"}
    out = sweep(gateways, utcnow() + timedelta(minutes=10))[0]
    assert out["unwakeable_error"] == "the gateway's answer was not understood" and device(d).unwakeable_at is None and "pushed" in out


def test_the_sweep_pushes_what_a_missed_bump_or_a_lost_disk_left_behind(client, world, ready, gateways):
    device_id = ada(client, world)
    assert sweep(gateways)[0]["due"] == 0                                                    # all current: nothing sent
    puts = len(ready.gw.puts())
    with SystemSession() as s:                                                              # a change that bumped nothing
        s.execute(text("update app_device set revoked_at = now(), revoked_reason = 'revoked' where id = :d"), {"d": device_id})
        s.commit()
    out = sweep(gateways)
    assert (out[0]["due"], out[0]["pushed"]) == (1, 1) and device_id in ready.gw.tombstones(ready.domain)
    ready.gw.held.clear()                                                                     # the gateway lost its disk
    assert sweep(gateways)[0]["pushed"] == 1 and ready.gw.snapshot(ready.domain) is not None
    ready.gw.held[ready.domain]["revision"] += 10 ** 9                                       # it holds a revision we never sent
    sweep(gateways)
    assert row(ready.ps_id).pushed_revision > 10 ** 9 and len(ready.gw.puts()) == puts + 3
    # A tombstone past its 30 days changes what would be sent: pushed without it.
    out = sweep(gateways, utcnow() + timedelta(days=31))
    assert out[0]["pushed"] == 1 and ready.gw.tombstones(ready.domain) == {}


def test_a_sweep_trusts_nothing_from_a_gateway_that_answers_for_another_instance_or_not_at_all(client, world, ready, gateways, caplog):
    device_id = ada(client, world)
    sweep(gateways)                                                                             # a good status first
    ready.gw.seen = {device_id: registry.iso_ms(utcnow())}
    ready.gw.answer_for = str(uuid.uuid4())
    assert sweep(gateways) == [{"instance": "colo-a", "error": "the gateway answers for another instance"}]
    assert device(device_id).last_seen_at is None and instance(ready).gateway_status["error"] == "the gateway answers for another instance"
    assert instance(ready).gateway_status["status"]["instance_id"] == str(ready.instance_id)       # the last good status is kept
    ready.gw.down = True
    assert sweep(gateways) == [{"instance": "colo-a", "error": "the gateway could not be reached"}]
    ready.gw.down, ready.gw.answer_for = False, None
    real = ready.gw._route                                                                      # status answers; seen and revisions fail

    def flaky(method, path, body):
        if path in ("/v1/devices/seen", "/v1/registry"):
            return ready.gw._json(503, {"error": "busy"})
        return real(method, path, body)
    ready.gw._route = flaky
    out = sweep(gateways)[0]
    assert out["seen_error"] == out["revisions_error"] == "the gateway refused it (HTTP 503): busy" and "unknown_domains" not in out


def test_the_sweep_says_when_a_gateway_holds_domains_vox_api_does_not_place_there(client, world, ready, gateways, caplog):
    ada(client, world)
    ready.gw.held["stray.vox.test"] = {"revision": 5, "snapshot": {"devices": []}, "body": b""}
    with caplog.at_level(logging.WARNING, "photonvox.gateway"):
        assert sweep(gateways)[0]["unknown_domains"] == 1
    assert "holds 1 domain(s) vox-api does not place there" in caplog.text


def test_the_worker_pushes_every_tick_sweeps_every_five_minutes_and_pushes_again_after_a_publish(client, world, ready, gateways, monkeypatch):
    calls = []
    monkeypatch.setattr(sync, "push_due", lambda db, make, *a, **k: calls.append("push") or 0)
    monkeypatch.setattr(sync, "sweep", lambda db, make, *a, **k: calls.append("sweep") or [])
    monkeypatch.setattr(worker.service, "publish_queued", lambda db, connect: calls.append("publish") or 1)
    monkeypatch.setattr(worker, "get_directory", lambda: None)
    worker.engine_jobs({}, 1000.0, make=gateways)
    assert calls == ["publish", "push"]
    state = {}
    for now, did in ((1000.0, ["push", "sweep"]), (1100.0, ["push"]), (1300.0, ["push", "sweep"])):
        calls.clear()
        worker.access_jobs(state, now, make=gateways)
        assert calls == did


def test_what_the_directory_took_away_reaches_the_gateways_in_the_same_pass(gateways, monkeypatch):
    calls = []
    monkeypatch.setattr(sync, "push_due", lambda db, make, *a, **k: calls.append("push") or 0)
    monkeypatch.setattr(sync, "sweep", lambda db, make, *a, **k: [])
    monkeypatch.setattr(worker, "get_directory", lambda: "directory")
    monkeypatch.setattr(worker.sync, "publish_roles", lambda db, directory: False)
    for applied in (0, 2):
        monkeypatch.setattr(worker.sync, "pull", lambda db, directory, now: calls.append("pull") or directory_sync.PullResult(ok=True, applied=applied))
        calls.clear()
        worker.access_jobs({}, 1000.0, make=gateways)
        assert calls == ["push", "pull"] + ["push"] * bool(applied)


# ---- operator commands ----

def test_set_gateway_proves_the_secret_seals_it_and_makes_every_phone_system_due(client, world, ready, gateways, connect, caplog):
    set_instance(ready, gateway={}, gateway_secret_sealed="", gateway_status={})
    secret = "a fresh TEST-ONLY gateway secret of more than 32 characters"
    fake = gateways.add("http://10.10.0.61:8782", str(ready.instance_id), secret)
    rc, out = manage_run(gateways, connect, "set-gateway", "colo-a", "http://10.10.0.61:8782/", "wss://10.10.0.61:8443/v1/device",
                         stdin=secret + "\n")
    assert rc == 0 and out == {"instance": "colo-a", "admin_url": "http://10.10.0.61:8782", "device_url": "wss://10.10.0.61:8443/v1/device",
                               "gateway_version": "a1b2c3d", "phone_systems_due": 1}
    i = instance(ready)
    assert i.gateway == {"kind": "http", "admin_url": "http://10.10.0.61:8782", "device_url": "wss://10.10.0.61:8443/v1/device"}
    assert secret not in i.gateway_secret_sealed and crypto.unseal(i.gateway_secret_sealed) == secret
    assert i.gateway_status["status"]["instance_id"] == str(ready.instance_id)
    a = audit_rows("instance.gateway_set")[-1]
    assert (a.actor_label, a.actor_source, a.detail["admin_url"], a.detail["device_url"]) == (
        manage.OPERATOR, "platform", "http://10.10.0.61:8782", "wss://10.10.0.61:8443/v1/device")
    assert secret not in json.dumps(a.detail) and secret not in caplog.text
    assert push_due(gateways) == 1 and fake.snapshot(ready.domain)["lines"] == []           # an empty registry: no device yet


@pytest.mark.parametrize("args,stdin,why", [
    (("http://10.10.0.61:8782", "wss://10.10.0.61:8443/v1/device"), "short", "32 or more"),
    (("http://10.10.0.61:8782", "wss://10.10.0.61:8443/v1/device"), "a tab\tin a secret that is long enough to pass", "no control"),
    (("http://203.0.113.9:8782", "wss://10.10.0.61:8443/v1/device"), "s" * 40, "never public"),
    (("http://10.10.0.61:8782", "https://10.10.0.61:8443/v1/device"), "s" * 40, "wss://"),
    (("http://10.10.0.61:8782", "wss://10.10.0.61:8443/device"), "s" * 40, "wss://"),
    (("http://10.10.0.61:8782", "wss://10.10.0.61:99999/v1/device"), "s" * 40, "not a URL"),
    (("http://10.10.0.62:8782", "wss://10.10.0.61:8443/v1/device"), "s" * 40, "did not prove the secret (the gateway could not be reached)"),
    (("http://10.10.0.61:8782", "wss://10.10.0.61:8443/v1/device"), "w" * 40, "did not prove the secret (the gateway refused it (HTTP 401)"),
    (("http://10.10.0.63:8782", "wss://10.10.0.61:8443/v1/device"), "s" * 40, "serves another instance"),
])
def test_set_gateway_keeps_nothing_it_could_not_prove(client, world, ready, gateways, connect, args, stdin, why):
    set_instance(ready, gateway={}, gateway_secret_sealed="")
    gateways.add("http://10.10.0.61:8782", str(ready.instance_id), "s" * 40)
    gateways.add("http://10.10.0.63:8782", str(uuid.uuid4()), "s" * 40)
    with pytest.raises(SystemExit, match=re.escape(why)):
        manage_run(gateways, connect, "set-gateway", "colo-a", *args, stdin=stdin)
    assert instance(ready).gateway == {} and audit_rows("instance.gateway_set") == []
    with pytest.raises(SystemExit, match="no instance named"):
        manage_run(gateways, connect, "set-gateway", "nowhere", "http://10.10.0.61:8782", "wss://x.test/v1/device", stdin="s" * 40)


def test_in_production_a_private_device_url_is_refused(client, world, ready, gateways, connect, monkeypatch):
    monkeypatch.setattr(settings, "environment", "production")
    for url in ("wss://10.10.0.60:8443/v1/device", "wss://localhost:8443/v1/device", "wss://gw.localhost/v1/device"):
        assert "public name or address" in manage.device_url_problem(url, True)
    assert manage.device_url_problem("wss://a1.gw.photoninfra.xyz:8443/v1/device", True) is None
    assert manage.device_url_problem("wss://1.1.1.1/v1/device", True) is None
    assert "public name or address" in manage.device_url_problem("wss://198.51.100.7/v1/device", True)          # documentation only
    with pytest.raises(SystemExit, match="public name or address"):
        manage_run(gateways, connect, "set-gateway", "colo-a", "http://10.10.0.61:8782", "wss://10.10.0.61:8443/v1/device", stdin="s" * 40)


def test_an_ipv6_device_url_is_refused_everywhere(client, world, ready, gateways, connect):
    """The browser softphone reaches only gateways its CSP lists, and a CSP source cannot hold an IPv6 address (web/src/config.ts and
    web/Dockerfile refuse one): a device URL the web could never use is not kept, public or private, in production or not."""
    set_instance(ready, gateway={}, gateway_secret_sealed="")
    for url in ("wss://[2606:4700:4700::1111]:8443/v1/device", "wss://[fd00::1]/v1/device", "wss://[::ffff:1.1.1.1]/v1/device"):
        for production in (True, False):
            assert "name or an IPv4 address" in manage.device_url_problem(url, production), url
    gateways.add("http://10.10.0.61:8782", str(ready.instance_id), "s" * 40)
    with pytest.raises(SystemExit, match="name or an IPv4 address"):
        manage_run(gateways, connect, "set-gateway", "colo-a", "http://10.10.0.61:8782", "wss://[2606:4700:4700::1111]:8443/v1/device", stdin="s" * 40)
    assert instance(ready).gateway == {} and audit_rows("instance.gateway_set") == []


def test_gateway_off_signs_every_device_out_forgets_the_gateway_and_empties_it(client, world, ready, gateways, connect):
    first = ada(client, world)
    code = make_code(client, world, "u-ben-office")["code"]
    paired = pair(client, Dev(), code).json()["device_id"]
    ready.gw.held["stray.vox.test"] = {"revision": 7, "snapshot": {"devices": []}, "body": b""}
    ready.gw.held[ready.domain]["revision"] += 10 ** 9                                # above ours: the DELETE is sent again, above it
    rc, out = manage_run(gateways, connect, "set-gateway", "colo-a", "off")
    assert rc == 0 and out == {"instance": "colo-a", "devices_signed_out": 2, "ring_reset": [], "deleted": [ready.domain, "stray.vox.test"],
                               "not_reached": []}
    assert {device(first).revoked_reason, device(paired).revoked_reason} == {"revoked"}
    i = instance(ready)
    assert (i.gateway, i.gateway_secret_sealed, i.gateway_status) == ({}, "", {})
    assert ready.gw.snapshot(ready.domain) is None and ready.gw.held[ready.domain]["revision"] == row(ready.ps_id).revision
    r = row(ready.ps_id)
    assert r.pushed_revision == r.revision and r.pushed_hash == ""                     # nothing due; the gateway holds nothing of it
    a = audit_rows("instance.gateway_off")[-1]
    assert a.detail == {"admin_url": GATEWAY["admin_url"], "device_url": GATEWAY["device_url"], "devices_signed_out": 2, "ring_reset": []}
    assert code_refused(client, world)
    with pytest.raises(SystemExit, match="no gateway"):
        manage_run(gateways, connect, "set-gateway", "colo-a", "off")


def code_refused(client, world) -> bool:
    r = client.post(f"/tenants/{world.a}/phone-system/users/u-ben-office/pairing-codes", headers=auth("a-admin"))
    return r.status_code == 409 and r.json()["detail"]["code"] == "no_gateway"


def test_gateway_off_on_an_unreachable_gateway_still_turns_it_off_and_says_what_it_holds(client, world, ready, gateways, connect):
    device_id = ada(client, world)
    ready.gw.down = True
    rc, out = manage_run(gateways, connect, "set-gateway", "colo-a", "off")
    assert rc == 1 and out["not_reached"] == [ready.domain] and out["deleted"] == [] and "systemctl disable --now vox-gateway" in out["next"]
    assert device(device_id).revoked_reason == "revoked" and instance(ready).gateway == {}
    assert row(ready.ps_id).error == "the gateway could not be reached"


def test_gateway_off_with_unusable_settings_or_a_stray_domain_it_cannot_delete(client, world, ready, gateways, connect):
    ada(client, world)
    set_instance(ready, gateway_secret_sealed="sealed under a key no longer held")
    rc, out = manage_run(gateways, connect, "set-gateway", "colo-a", "off")
    assert rc == 1 and out["not_reached"] == [ready.domain] and instance(ready).gateway == {}
    set_instance(ready, gateway=dict(GATEWAY), gateway_secret_sealed=crypto.seal(GATEWAY_SECRET))
    ready.gw.held["stray.vox.test"] = {"revision": 7, "snapshot": {"devices": []}, "body": b""}
    real = ready.gw._route

    def stray_stays(method, path, body):
        if method == "DELETE" and path.endswith("/stray.vox.test"):
            return ready.gw._json(500, {"error": "no"})
        return real(method, path, body)
    ready.gw._route = stray_stays
    rc, out = manage_run(gateways, connect, "set-gateway", "colo-a", "off")
    assert rc == 1 and out["deleted"] == [ready.domain] and out["not_reached"] == ["stray.vox.test"]
    set_instance(ready, gateway=dict(GATEWAY), gateway_secret_sealed=crypto.seal(GATEWAY_SECRET))
    ready.gw._route = lambda method, path, body: ready.gw._json(503, {"error": "busy"}) if path == "/v1/registry" else real(method, path, body)
    rc, out = manage_run(gateways, connect, "set-gateway", "colo-a", "off")                 # its list unreadable: ours are still deleted
    assert rc == 0 and out["deleted"] == [ready.domain]


def _app_only(world, ready, ring="app"):
    """Ada rings only the app (or only the desk) in the published version, which then publishes again as it is (Cy, whom `ready` added at a
    site the document does not have, taken out)."""
    def change(d):
        d["users"]["u-ada-front"]["ring"] = ring
        d["users"].pop("u-cy", None)
    edit_published(world, change)


def test_gateway_off_is_refused_while_a_published_user_rings_only_the_app_or_only_the_desk(client, world, ready, gateways, connect):
    device_id = ada(client, world)
    for ring in ("app", "desk"):
        _app_only(world, ready, ring)
        with pytest.raises(SystemExit, match=f"refused: .*{ready.domain}.*u-ada-front {ring}.*reset-ring"):
            manage_run(gateways, connect, "set-gateway", "colo-a", "off")
    assert instance(ready).gateway == GATEWAY and device(device_id).revoked_at is None and audit_rows("instance.gateway_off") == []


def test_gateway_off_reset_ring_publishes_everyone_ringing_everywhere_first(client, world, ready, gateways, connect, eng):
    ada(client, world)
    _app_only(world, ready)
    with SystemSession() as s:
        ps = s.get(PhoneSystem, ready.ps_id)
        draft = copy.deepcopy(ps.draft)
        draft["users"]["u-ada-front"]["ring"] = "app"
        draft["users"]["u-ben-office"]["ring"] = "desk"
        ps.draft = draft
        published = ps.published_version
        s.commit()
    rc, out = manage_run(gateways, connect, "set-gateway", "colo-a", "off", "reset-ring")
    assert rc == 0 and out["ring_reset"] == [{"organization": world.a, "domain": ready.domain, "version": published + 1, "users": ["u-ada-front"]}]
    with SystemSession() as s:
        ps = s.get(PhoneSystem, ready.ps_id)
        v = s.execute(select(PhoneSystemVersion).where(PhoneSystemVersion.phone_system_id == ps.id,
                                                       PhoneSystemVersion.number == ps.published_version)).scalar_one()
        assert ps.published_version == published + 1 and v.state == "ready" and v.created_by_label == manage.OPERATOR
        assert {u.get("ring", "everywhere") for u in list(v.document["users"].values()) + list(ps.draft["users"].values())} == {"everywhere"}
    assert instance(ready).gateway == {} and out["deleted"] == [ready.domain]
    with eng.connect() as c:
        assert c.execute(text("select count(*) from v_extensions where dial_string is not null")).scalar() == 0


def test_gateway_off_reset_ring_stops_at_a_phone_system_that_does_not_publish(client, world, ready, gateways, connect, agent):
    ada(client, world)
    _app_only(world, ready)
    agent.answers["19005550100"] = "national htc"                                      # the post-publish check fails
    with pytest.raises(SystemExit, match="did not publish .*the gateway is still on"):
        manage_run(gateways, connect, "set-gateway", "colo-a", "off", "reset-ring")
    assert instance(ready).gateway == GATEWAY


@pytest.mark.parametrize("meanwhile,why", [
    ("queued", r"^refused: version \d+ of .* is still queued; .*The gateway is still on\. Done before it: \[\{"),
    ("rings", r"^refused: published users ring somewhere other than everywhere again \(.*u-ada-front desk\); run this again\. .*Done before it"),
    ("off", r"^this instance has no gateway \(it was turned off meanwhile\)$"),
])
def test_gateway_off_checks_again_under_the_instances_lock_after_the_reset(client, world, ready, gateways, connect, eng, monkeypatch,
                                                                            meanwhile, why):
    """The reset publishes take time: what changed meanwhile is caught by the final transaction, which holds the instance's row."""
    device_id = ada(client, world)
    _app_only(world, ready)
    real = manage._ring_reset

    def reset_then(s, systems, connect_):
        done = real(s, systems, connect_)
        if meanwhile == "queued":
            with SystemSession() as other:
                ps = other.get(PhoneSystem, ready.ps_id)
                service.queue(other, ps, ps.draft, None, "someone else", "meanwhile")
                other.commit()
        elif meanwhile == "rings":
            _app_only(world, ready, "desk")                                            # the version the reset published, changed
        else:
            set_instance(ready, gateway={}, gateway_secret_sealed="")
        return done
    monkeypatch.setattr(manage, "_ring_reset", reset_then)
    with pytest.raises(SystemExit, match=why):
        manage_run(gateways, connect, "set-gateway", "colo-a", "off", "reset-ring")
    assert device(device_id).revoked_at is None and audit_rows("instance.gateway_off") == []
    assert instance(ready).gateway == ({} if meanwhile == "off" else GATEWAY)


def ben_rings_the_app(d):
    d["users"]["u-ben-office"]["ring"] = "app"


def test_gateway_off_is_refused_while_any_version_is_queued_or_being_published(client, world, ready, gateways, connect, agent, eng):
    """A version compiled while the gateway is on can finish after `off`: one that rings Ben only on the app would then be published on an
    instance with no gateway (P4's open point, review finding 2026-12-12). So `off`, with reset-ring too, waits for every phone system there."""
    device_id = ada(client, world)
    publish(client, ready.base, connect)                                               # a version to put back to (the draft has no Cy)
    d = client.get(f"{ready.base}/phone-system", headers=auth("tech")).json()["draft"]
    ben_rings_the_app(d)
    assert client.put(f"{ready.base}/phone-system/draft", headers=auth("tech"), json={"document": d}).status_code == 200
    assert client.post(f"{ready.base}/phone-system/publish", headers=auth("tech")).status_code == 202
    for extra in ([], ["reset-ring"]):
        with pytest.raises(SystemExit, match=rf"^refused: version \d+ of {re.escape(ready.domain)} is still queued; .*The gateway is still on$"):
            manage_run(gateways, connect, "set-gateway", "colo-a", "off", *extra)
    real, refusals = agent.check, []

    def off_during_the_checks(*a, **k):
        if not refusals:
            with pytest.raises(SystemExit) as e:
                manage_run(gateways, connect, "set-gateway", "colo-a", "off")
            refusals.append(str(e.value))
        return real(*a, **k)
    agent.check = off_during_the_checks
    run(connect)
    assert re.match(r"^refused: version \d+ of .* is still publishing", refusals[0])
    with SystemSession() as s:
        ps = s.get(PhoneSystem, ready.ps_id)
        v = s.execute(select(PhoneSystemVersion).where(PhoneSystemVersion.phone_system_id == ps.id,
                                                       PhoneSystemVersion.number == ps.published_version)).scalar_one()
        assert v.state == "ready" and v.document["users"]["u-ben-office"]["ring"] == "app"
    assert instance(ready).gateway == GATEWAY and device(device_id).revoked_at is None and audit_rows("instance.gateway_off") == []
    with pytest.raises(SystemExit, match="refused: published users ring"):              # and now it is published, off says so
        manage_run(gateways, connect, "set-gateway", "colo-a", "off")


def test_a_version_ringing_elsewhere_fails_if_the_gateway_went_off_while_it_published(client, world, ready, gateways, connect, agent, eng):
    """The publish side of the same race: however the gateway went away after the version was compiled, the version does not complete on an
    instance that no longer serves the app; it fails and the previous version is put back."""
    publish(client, ready.base, connect)
    with SystemSession() as s:
        before = s.get(PhoneSystem, ready.ps_id).published_version
    real = agent.check

    def gone_during_the_checks(*a, **k):
        set_instance(ready, gateway={}, gateway_secret_sealed="")
        return real(*a, **k)
    agent.check = gone_during_the_checks
    publish(client, ready.base, connect, ben_rings_the_app)
    with SystemSession() as s:
        ps = s.get(PhoneSystem, ready.ps_id)
        v = s.execute(select(PhoneSystemVersion).where(PhoneSystemVersion.phone_system_id == ps.id)
                      .order_by(PhoneSystemVersion.number.desc())).scalars().first()
        assert ps.published_version == before and v.state == "failed"
        assert v.error == ("not publishable: the app's gateway was turned off while this version was being published, so where calls ring "
                           f"can't be changed on this phone system now; version {before} restored")
    with eng.connect() as c:
        assert c.execute(text("select count(*) from v_extensions where dial_string is not null")).scalar() == 0
    agent.check = real                                                                 # Ben set back to everywhere: it publishes
    publish(client, ready.base, connect, lambda d: d["users"]["u-ben-office"].pop("ring"))
    with SystemSession() as s:
        assert s.get(PhoneSystem, ready.ps_id).published_version > before


def test_gateway_push_status_and_sweep_for_the_operator(client, world, ready, gateways, connect, caplog):
    ada(client, world)
    rc, out = manage_run(gateways, connect, "gateway-push", world.a)
    assert rc == 0 and out["pushed"] is True and out["domain"] == ready.domain and out["revision"] == ready.gw.held[ready.domain]["revision"]
    ready.gw.down = True
    rc, out = manage_run(gateways, connect, "gateway-push", world.a)
    assert rc == 1 and out["error"] == "the gateway could not be reached"
    rc, out = manage_run(gateways, connect, "gateway-status", "colo-a")
    assert rc == 1 and out["status"] is None and out["error"] == "the gateway could not be reached"
    ready.gw.down = False
    rc, out = manage_run(gateways, connect, "gateway-status", "colo-a")
    assert rc == 0 and out["instance_matches"] is True and out["status"]["version"] == "a1b2c3d"
    assert [(p["domain"], p["due"], p["error"]) for p in out["phone_systems"]] == [(ready.domain, True, "the gateway could not be reached")]
    rc, out = manage_run(gateways, connect, "gateway-sweep")
    assert rc == 0 and out[0]["pushed"] == 1
    everything = json.dumps(out) + caplog.text
    for secret in (password(ready.ps_id, "100"), GATEWAY_SECRET):
        assert secret not in everything
    set_instance(ready, gateway={})
    for args in (("gateway-push", world.a), ("gateway-status", "colo-a")):
        with pytest.raises(SystemExit, match="no gateway"):
            manage_run(gateways, connect, *args)


class Terminal(io.StringIO):
    def isatty(self):
        return True


def test_pairing_code_writes_a_code_for_a_pipe_that_pairs_once(client, world, ready, gateways, connect, fake, monkeypatch):
    with pytest.raises(SystemExit, match="never shown on a terminal"):
        manage_run(gateways, connect, "pairing-code", world.a, "u-ben-office", out=Terminal())
    rc, out = manage_run(gateways, connect, "pairing-code", world.a, "u-ben-office")
    assert rc == 0 and out["user"] == "u-ben-office" and out["payload"].endswith(f"/pair#{out['code'].replace('-', '')}")
    made = audit_rows("pairing_code.made")[-1]
    assert (made.actor_label, made.actor_source, made.detail["hint"]) == (manage.OPERATOR, "platform", out["code"][:2])
    assert out["code"] not in json.dumps(made.detail)
    paired = pair(client, Dev(), out["code"])
    assert paired.status_code == 201 and ready.gw.active(ready.domain) == {paired.json()["device_id"]: "u-ben-office"}
    rc, again = manage_run(gateways, connect, "pairing-code", world.a, "u-ben-office")
    manage_run(gateways, connect, "pairing-code", world.a, "u-ben-office")                # a new code cancels the earlier one
    assert pair(client, Dev(), again["code"]).status_code == 404
    with pytest.raises(SystemExit, match="not on the published phone system"):
        manage_run(gateways, connect, "pairing-code", world.a, "u-nobody")
    assert "app_link" not in again                                                       # no API_URL, no request to take the origin from
    from urllib.parse import parse_qs, urlsplit
    monkeypatch.setattr(settings, "api_url", "https://api.vox.example/")
    rc, linked = manage_run(gateways, connect, "pairing-code", world.a, "u-ben-office")
    q = parse_qs(urlsplit(linked["app_link"]).query, strict_parsing=True)               # staff-made codes carry the app link too
    assert rc == 0 and q == {"c": [linked["code"].replace("-", "")], "a": ["https://api.vox.example"], "g": [GATEWAY["device_url"]]}
    set_instance(ready, gateway={})
    with pytest.raises(SystemExit, match="no_gateway"):
        manage_run(gateways, connect, "pairing-code", world.a, "u-ben-office")
    set_instance(ready, gateway=dict(GATEWAY))
    with SystemSession() as s:
        for n in range(50):                                                                 # the organization's 50 waiting codes
            s.add(PairingCode(tenant_id=uuid.UUID(world.a), phone_system_id=ready.ps_id, user_key=f"u-x{n}", code_mac=f"{n:064x}", hint="K7",
                              expires_at=utcnow() + timedelta(minutes=10)))
        s.commit()
    with pytest.raises(SystemExit, match="50 pairing codes waiting"):
        manage_run(gateways, connect, "pairing-code", world.a, "u-ada-front")
    fake.add_org("Cedar Works", id=world.a, partner_id=world.partner, status="suspended")
    from tests.api.conftest import pull
    assert pull(fake).ok
    with pytest.raises(SystemExit, match="not active"):
        manage_run(gateways, connect, "pairing-code", world.a, "u-ben-office")


def test_demo_remove_deletes_the_demos_domain_from_its_gateway(client, world, gateways, eng, agent):
    from app import demo
    from tests.api.test_demo_seed import GATEWAY as DEMO_GW, URL
    connect_ = lambda instance: (eng, agent)            # noqa: E731
    manage_run(gateways, connect_, "add-instance", "demo-sim", "vox-staging", f"sipp-upstream={DEMO_GW}", "simulated", stdin=URL)
    manage_run(gateways, connect_, "demo", "seed", "demo-sim")
    with SystemSession() as s:
        i = s.execute(select(PbxInstance).where(PbxInstance.name == "demo-sim")).scalar_one()
        i.gateway, i.gateway_secret_sealed = dict(GATEWAY), crypto.seal(GATEWAY_SECRET)
        instance_id = i.id
        s.commit()
    fake = gateways.add(GATEWAY["admin_url"], str(instance_id), GATEWAY_SECRET)
    assert manage_run(gateways, connect_, "gateway-push", demo.ORG)[1]["pushed"] is True
    rc, out = manage_run(gateways, connect_, "demo", "remove")
    assert rc == 0 and out["gateway"] == "deleted" and fake.snapshot(demo.DOMAIN) is None and fake.held[demo.DOMAIN]["revision"] > 0
    manage_run(gateways, connect_, "demo", "seed", "demo-sim")
    fake.down = True
    assert manage_run(gateways, connect_, "demo", "remove")[1]["gateway"] == "the gateway could not be reached"


def test_the_background_push_and_the_routes_bump_never_fail_a_request(client, world, ready, gateways, monkeypatch, caplog):
    def broken(*_a, **_k):
        raise RuntimeError("the database went away")
    monkeypatch.setattr(sync, "push", broken)
    monkeypatch.setattr(sync, "bump", broken)
    link(client, world, "u-ada-front", "a-user")
    assert enroll(client, world, "a-user", Dev()).status_code == 201
    assert "could not mark phone system" in caplog.text and "immediate push of phone system" in caplog.text
    from app.routes.devices import get_gateways
    from app.gateway.client import HttpGateway
    assert get_gateways() is HttpGateway                                                    # outside tests, the real client


def test_an_unpublished_phone_system_on_a_gateway_engine_gets_an_empty_registry(client, world, ready, gateways):
    assert client.post(f"/tenants/{world.b}/phone-system", headers=auth("tech")).status_code == 201
    with SystemSession() as s:
        other = s.execute(select(PhoneSystem).where(PhoneSystem.tenant_id == uuid.UUID(world.b))).scalar_one()
        assert other.instance_id == ready.instance_id and other.published_version is None
    sweep(gateways)
    assert ready.gw.snapshot(other.domain_name)["lines"] == [] and ready.gw.snapshot(other.domain_name)["devices"] == []
    with SystemSession() as s:                                                             # due, then its engine lost the gateway: skipped
        sync.bump(s, other.id)
        s.get(PbxInstance, ready.instance_id).gateway = {}
        s.commit()
    assert push_due(gateways) == 0


def test_one_phone_system_that_cannot_be_built_never_holds_the_others_up(client, world, ready, gateways, monkeypatch, caplog):
    assert client.post(f"/tenants/{world.b}/phone-system", headers=auth("tech")).status_code == 201
    with SystemSession() as s:
        other = s.execute(select(PhoneSystem).where(PhoneSystem.tenant_id == uuid.UUID(world.b))).scalar_one()
        sync.bump(s, ready.ps_id)
        sync.bump(s, other.id)
        s.commit()
    real = sync.snapshot

    def broken(s, ps, *a):
        if ps.id == ready.ps_id:
            raise ValueError("a stored document that no longer loads")
        return real(s, ps, *a)
    monkeypatch.setattr(sync, "snapshot", broken)
    assert push_due(gateways) == 2
    assert ready.gw.snapshot(other.domain_name) is not None and ready.domain not in ready.gw.held
    assert row(ready.ps_id).revision > row(ready.ps_id).pushed_revision and "failed before it reached the gateway" in caplog.text
    assert sweep(gateways) == [{"instance": "colo-a", "error": "the sweep failed (the worker's log says why)"}]


def test_no_sip_password_reaches_a_log_line_through_pushes_and_sweeps(client, world, ready, gateways, caplog):
    caplog.set_level(logging.DEBUG)
    device_id = ada(client, world)
    ready.gw.fail_next = [400]
    with SystemSession() as s:
        sync.bump(s, ready.ps_id)
        s.commit()
    push_due(gateways)
    sweep(gateways)
    assert client.delete(f"/me/devices/{device_id}", headers=auth("a-user")).status_code == 200
    for secret in (password(ready.ps_id, "100"), password(ready.ps_id, "101"), CY_PASSWORD, GATEWAY_SECRET):
        assert secret not in caplog.text
    assert all(password(ready.ps_id, "100") not in json.dumps(r.detail) for r in audit_rows())


@pytest.mark.parametrize("down", [False, True])
def test_unpublish_takes_the_domain_off_the_gateway_and_ends_the_app_lines_with_it(client, world, ready, gateways, connect, down):
    """`manage unpublish` (s4's rollback of a first publish) handles the app's side as `demo remove` does: the domain leaves the gateway
    first, then every link, device and waiting pairing code of the phone system ends, so a later publish brings none of them back."""
    from app.models import PhoneUserLink
    device_id = ada(client, world)
    make_code(client, world)
    assert ready.gw.snapshot(ready.domain)["devices"] != []
    ready.gw.down = down
    rc, out = manage_run(gateways, connect, "unpublish", world.a, ready.domain)
    assert rc == 0 and out["engine_rows_removed"] > 0
    if down:
        assert out["gateway"] == "the gateway could not be reached"
    else:
        assert out["gateway"] == "deleted" and ready.gw.snapshot(ready.domain) is None
    d = device(device_id)
    assert d.revoked_at is not None and d.revoked_reason == "user_removed" and d.revoked_by_label == "unpublish"
    with SystemSession() as s:
        assert s.execute(select(PhoneUserLink).where(PhoneUserLink.phone_system_id == ready.ps_id)).first() is None
        codes = s.execute(select(PairingCode).where(PairingCode.phone_system_id == ready.ps_id)).scalars().all()
        assert codes and all(c.canceled_at is not None for c in codes)
    assert row(ready.ps_id).revision > row(ready.ps_id).pushed_revision                   # due: the worker sends what is left (nothing)
    ready.gw.down = False
    push_due(gateways)
    snap = ready.gw.snapshot(ready.domain)                                                 # no line, and the device told it is signed out
    assert snap["lines"] == [] and [(x["id"], x["state"]) for x in snap["devices"]] == [(device_id, "signed_out")]
    assert {a.action for a in audit_rows()} >= {"device.revoked", "phone_user.unlinked", "pairing_code.canceled", "phone_system.unpublished"}
