"""The app's devices follow what is published (docs/A1-PLAN.md §8.5; app/engine/service.py calls app/gateway/hooks.after_publish): a user
gone from the newly published version loses their link, devices and waiting codes (the publish as actor), every remaining device's site
follows its user, and the phone system is due for its gateway. An undo never brings a signed-out device back. A publish that failed and
put the engine back makes the phone system due (SIP passwords may have changed); a failure of these hooks never undoes a publish the engine
holds; an engine without a gateway gets nothing."""
from __future__ import annotations

import uuid

from sqlalchemy import select

from app.db import SystemSession
from app.gateway import hooks, sync
from app.models import AppDevice, GatewayPush, PairingCode, PhoneSystem, PhoneSystemVersion, PhoneUserLink
from tests.api.conftest import auth
from tests.api.test_devices import Dev, audit_rows, enroll, link, make_code, pair, ready   # noqa: F401 - ready is a fixture
from tests.api.test_phone_system import agent, built, connect, eng, run   # noqa: F401 - fixtures


def device(device_id) -> AppDevice:
    with SystemSession() as s:
        return s.get(AppDevice, uuid.UUID(device_id))


def push(gateways):
    with SystemSession() as s:
        return sync.push_due(s, gateways)


def publish(client, base, connect, change=None):
    if change is not None:
        d = client.get(f"{base}/phone-system", headers=auth("tech")).json()["draft"]
        change(d)
        assert client.put(f"{base}/phone-system/draft", headers=auth("tech"), json={"document": d}).status_code == 200
    assert client.post(f"{base}/phone-system/publish", headers=auth("tech")).status_code == 202
    run(connect)


def due(ps_id) -> bool:
    with SystemSession() as s:
        r = s.get(GatewayPush, ps_id)
        return r is not None and r.revision > r.pushed_revision


def without_ada(d):
    d["users"].pop("u-ada-front")
    d["groups"]["everyone"]["members"] = ["u-ben-office"]


def test_a_user_gone_from_the_published_version_loses_their_link_devices_and_codes(client, world, ready, gateways, connect):
    link(client, world, "u-ada-front", "a-user")
    adas = enroll(client, world, "a-user", Dev()).json()["device_id"]
    code = make_code(client, world, "u-ada-front")
    link(client, world, "u-ben-office", "a-admin")
    bens = enroll(client, world, "a-admin", Dev(), user_key="u-ben-office").json()["device_id"]
    cys = pair(client, Dev(), make_code(client, world, "u-cy")["code"]).json()["device_id"]     # paired: Cy's line has no link
    publish(client, ready.base, connect, without_ada)                                            # (the draft never had Cy)
    assert (device(adas).revoked_reason, device(adas).revoked_by_label, device(bens).revoked_at) == ("user_removed", "publish", None)
    assert device(cys).revoked_reason == "user_removed"
    with SystemSession() as s:
        assert {x.user_key for x in s.execute(select(PhoneUserLink)).scalars()} == {"u-ben-office"}
        assert s.get(PairingCode, uuid.UUID(code["id"])).canceled_at is not None
    by_publish = [r for r in audit_rows() if r.actor_label == "publish"]
    assert sorted((r.action, r.detail["user_key"], r.detail["reason"]) for r in by_publish) == [
        ("device.revoked", "u-ada-front", "user_removed"), ("device.revoked", "u-cy", "user_removed"),
        ("pairing_code.canceled", "u-ada-front", "user_removed"), ("phone_user.unlinked", "u-ada-front", "user_removed")]
    assert due(ready.ps_id)
    push(gateways)
    assert ready.gw.active(ready.domain) == {bens: "u-ben-office"} and {adas, cys} <= set(ready.gw.tombstones(ready.domain))
    assert set(ready.gw.lines(ready.domain)) == {"u-ben-office"} and ready.gw.refused == []


def test_an_undo_never_brings_a_signed_out_device_back(client, world, ready, gateways, connect):
    publish(client, ready.base, connect)                                                   # the draft as it is: the version to go back to
    with SystemSession() as s:
        with_ada = s.get(PhoneSystem, ready.ps_id).published_version
    link(client, world, "u-ada-front", "a-user")
    adas = enroll(client, world, "a-user", Dev()).json()["device_id"]
    publish(client, ready.base, connect, without_ada)
    assert client.post(f"{ready.base}/phone-system/versions/{with_ada}/restore", headers=auth("tech")).status_code == 202
    run(connect)
    with SystemSession() as s:
        ps = s.get(PhoneSystem, ready.ps_id)
        v = s.execute(select(PhoneSystemVersion).where(PhoneSystemVersion.phone_system_id == ps.id,
                                                       PhoneSystemVersion.number == ps.published_version)).scalar_one()
        assert v.state == "ready" and "u-ada-front" in v.document["users"]               # Ada is published again...
        assert s.get(PhoneUserLink, (ps.id, "u-ada-front")) is None                     # ...with no link
    assert device(adas).revoked_reason == "user_removed"                                 # and her device stays signed out
    push(gateways)
    assert ready.gw.active(ready.domain) == {} and adas in ready.gw.tombstones(ready.domain)


def test_a_device_follows_its_user_to_another_site(client, world, ready):
    link(client, world, "u-ada-front", "a-user")
    adas = enroll(client, world, "a-user", Dev()).json()["device_id"]
    assert str(device(adas).site_id) == world.a1
    with SystemSession() as s:
        ps = s.get(PhoneSystem, ready.ps_id)
        users = dict(sync.published_users(s, ps))
        users["u-ada-front"] = users["u-ada-front"].model_copy(update={"site": world.a2})
        hooks.after_publish(s, ps, users)
        s.commit()
    assert str(device(adas).site_id) == world.a2 and device(adas).revoked_at is None
    with SystemSession() as s:                                                             # the same again changes nothing
        hooks.after_publish(s, s.get(PhoneSystem, ready.ps_id), users)
        s.commit()
    assert str(device(adas).site_id) == world.a2


def test_a_failed_publish_that_put_the_engine_back_makes_the_phone_system_due(client, world, ready, gateways, connect, agent):
    publish(client, ready.base, connect)                                                   # a version the failed one can be put back to
    push(gateways)
    assert not due(ready.ps_id)
    agent.answers["19005550100"] = "national htc"                                      # the post-publish check fails: the engine is put back
    publish(client, ready.base, connect)
    with SystemSession() as s:
        v = s.execute(select(PhoneSystemVersion).where(PhoneSystemVersion.phone_system_id == ready.ps_id)
                      .order_by(PhoneSystemVersion.number.desc())).scalars().first()
        assert v.state == "failed" and v.error.endswith(f"version {v.number - 1} restored")
    assert due(ready.ps_id)


def test_a_failure_of_the_app_hooks_never_undoes_a_publish(client, world, ready, connect, monkeypatch, caplog):
    def broken(*_a, **_k):
        raise RuntimeError("the hook failed")
    monkeypatch.setattr(hooks, "after_publish", broken)
    publish(client, ready.base, connect)
    with SystemSession() as s:
        ps = s.get(PhoneSystem, ready.ps_id)
        v = s.execute(select(PhoneSystemVersion).where(PhoneSystemVersion.phone_system_id == ps.id,
                                                       PhoneSystemVersion.number == ps.published_version)).scalar_one()
        assert v.state == "ready" and ps.status == "ready" and v.note.endswith("app devices not updated (Photon has been told)")
    assert "were not brought up to date" in caplog.text


def test_a_publish_on_an_engine_without_a_gateway_marks_nothing(client, world, built, connect):
    publish(client, built, connect)
    with SystemSession() as s:
        assert s.execute(select(GatewayPush)).first() is None
