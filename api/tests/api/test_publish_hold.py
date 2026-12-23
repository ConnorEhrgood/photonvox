"""Staff's hold (PUBLISH_HOLD, docs/DEPLOY.md "Holding an organization's changes") on a phone system PhotonVox built: what keeps a customer safe still
works. That nothing else reaches a held engine, whoever asks, is proved on Hickory's shape: test_takeover.py
`test_nothing_reaches_a_held_churchs_engine_until_staff_let_it_through`."""
from __future__ import annotations

import io
import json
import uuid

import pytest
from sqlalchemy import event, select, text, update

from app import manage, worker
from app.config import settings
from app.db import SystemSession, system_engine
from app.engine import service
from app.models import AuditLog, EngineSecret, Enrollment, Phone, PhoneSystem, PhoneSystemVersion, utcnow
from app.phones import enroll
from tests.api.conftest import auth
from tests.api.test_phones import (MAC, MAC2, SN2, add, agent, built, connect, connected, eng, extension_password_reader, factory, gdms, phone_row,  # noqa: F401
                                   ps_row, published, run)


@pytest.fixture()
def hold(world, monkeypatch):
    monkeypatch.setattr(settings, "publish_hold", f" {str(world.a).upper()}, {uuid.uuid4()}")
    return lambda on: monkeypatch.setattr(settings, "publish_hold", str(world.a) if on else "")


def held_rows():
    with SystemSession() as s:
        return s.execute(select(AuditLog).where(AuditLog.action == "phone_system.publish_held").order_by(AuditLog.id)).scalars().all()


def operator(connect, *a):
    out = io.StringIO()
    rc = manage.main(list(a), io.StringIO(), out, connect)
    return rc, json.loads(out.getvalue())


def test_a_put_back_that_is_due_is_still_made(client, world, published, connect, agent, hold):
    """Only a publish that was let through leaves one, and then the engine holds what nobody knows: the hold must not keep it there."""
    hold(False)
    client.post(f"{published}/phone-system/publish", headers=auth("tech"))
    agent.answers["19005550100"] = None
    agent.fail_cache_after = agent.calls.count("cache") + 1            # the publish's clear goes, the put-back's fails
    assert run(connect) == 1 and ps_row(world).put_back is not None
    hold(True)
    agent.answers.clear()
    agent.fail_cache_after = None
    with SystemSession() as s:
        ps = s.execute(select(PhoneSystem)).scalar_one()
        ps.put_back = {**ps.put_back, "next_at": ps.put_back["since"]}
        s.commit()
        assert service.retry_put_backs(s, connect) == 1
    assert ps_row(world).put_back is None


def test_a_put_back_is_settled_by_a_later_version_whoever_published_it(client, world, published, connect, agent, hold):
    """The way back on the approved evening is one command of the release before, which does not know `put_back` and leaves it set. The worker must not
    write the phone system again after it."""
    hold(False)
    number = client.post(f"{published}/phone-system/publish", headers=auth("tech")).json()["number"]
    assert run(connect) == 1
    due = {"version": number - 1, "since": utcnow().isoformat(), "tries": 0, "next_at": utcnow().isoformat()}
    with SystemSession() as s:
        s.execute(update(PhoneSystem).values(put_back=due))
        s.commit()
        clears = agent.calls.count("cache")
        assert service.retry_put_backs(s, connect) == 0 and agent.calls.count("cache") == clears
    assert ps_row(world).put_back is None


def test_the_worker_leaves_a_version_alone_that_a_command_let_through_is_publishing(client, world, published, connect, hold):
    """The command of the approved evening queues its version like everybody, for a moment: a held worker that saw it then must not close it."""
    hold(False)
    number = client.post(f"{published}/phone-system/publish", headers=auth("tech")).json()["number"]
    with SystemSession() as s:
        v = s.execute(select(PhoneSystemVersion).where(PhoneSystemVersion.number == number)).scalar_one()
        with SystemSession() as command:                                                   # it goes on between the worker's look and its word
            command.execute(update(PhoneSystemVersion).where(PhoneSystemVersion.id == v.id).values(state="publishing"))
            command.commit()
        assert v.state == "queued"
        hold(True)
        assert service.publish_version(s, v.id, connect) == "publishing" and held_rows() == []
    with SystemSession() as s:                                                             # the other way round: closed a moment before the command took it
        s.execute(update(PhoneSystemVersion).where(PhoneSystemVersion.number == number).values(state="queued"))
        s.commit()
        v = s.execute(select(PhoneSystemVersion).where(PhoneSystemVersion.number == number)).scalar_one()
        assert service.publish_version(s, v.id, connect) == "failed" and v.error.startswith("not published: Photon is preparing") and len(held_rows()) == 1
        hold(False)
        assert service.publish_version(s, v.id, connect) == "ready" and v.error == ""


def test_phones_can_be_added_and_removed_but_nobody_joins_or_leaves_the_phone_system(client, world, connected, gdms, factory, connect, eng, hold):
    base, before = f"/tenants/{world.a}", ps_row(world).draft
    hold(False)
    r = add(client, base, site=world.a1, kind="new", name="Cy New")                   # a user added with a phone, before the hold
    assert r.status_code == 202 and run(connect) == 1
    with SystemSession() as s:
        s.execute(update(Enrollment).values(next_try_at=ps_row(world).created_at))
        s.commit()
        assert enroll.run_due(s, factory, connect) == 1
    pid, draft = r.json()["id"], ps_row(world).draft
    assert phone_row(pid).state == "ready" and draft != before
    hold(True)

    r = add(client, base, site=world.a1, mac=MAC2, sn=SN2, kind="new", name="Di Newer")
    assert r.status_code == 409 and r.json()["detail"]["code"] == "held" and "Nothing was saved" in r.json()["detail"]["detail"]
    assert ps_row(world).draft == draft and len(held_rows()) == 1
    # With its user: refused before anything is asked of GDMS or the engine, and the card says why before the button.
    card = client.get(f"{base}/phones/{pid}", headers=auth("tech")).json()
    assert card["user_removable"]["ok"] is False and "Remove the phone alone now" in card["user_removable"]["reason"]
    r = client.delete(f"{base}/phones/{pid}", params={"with_user": "true"}, headers=auth("tech"))
    assert r.status_code == 409 and "after the maintenance" in r.json()["detail"]["detail"] and phone_row(pid).state == "ready"
    # One the release before had accepted already: the worker stops it before the line is cleared or a reset is asked for.
    with SystemSession() as s:
        p = s.get(Phone, uuid.UUID(pid))
        p.state = "removing"
        e = Enrollment(tenant_id=p.tenant_id, phone_id=p.id, kind="remove", with_user=True, requested_by_label="the old API")
        s.add(e)
        s.commit()
        assert enroll.run_one(s, e.id, factory, connect) == "failed" and (e.steps or []) == [] and "Remove the phone alone now" in e.error
    assert phone_row(pid).state == "ready"
    # A lost phone: gone at once, the password it holds with it.
    with SystemSession() as s:
        old = s.get(EngineSecret, (ps_row(world).id, f"extension:{phone_row(pid).extension}")).sealed
    assert client.delete(f"{base}/phones/{pid}", headers=auth("tech")).status_code == 202
    assert phone_row(pid).state == "removed"
    with SystemSession() as s:
        assert s.get(EngineSecret, (ps_row(world).id, f"extension:{phone_row(pid).extension}")).sealed != old
        assert s.execute(select(PhoneSystemVersion.number).order_by(PhoneSystemVersion.number.desc())).scalars().first() == ps_row(world).published_version
    # And a phone for somebody who is on the phones.
    r = add(client, base, site=world.a1, mac=MAC2, sn=SN2, kind="user", user="u-ada-front")
    assert r.status_code == 202 and phone_row(r.json()["id"]).state == "ready"


def test_the_operator_sees_who_is_held_before_the_new_version_has_migrated(client, world, published, connect, monkeypatch):
    seen = []
    listen = lambda _c, _cur, statement, *_a: seen.append(statement)          # noqa: E731
    event.listen(system_engine, "before_cursor_execute", listen)
    try:
        monkeypatch.setattr(settings, "publish_hold", str(world.a))
        assert operator(connect, "publish-hold") == (0, {"held": [{"organization": world.a, "name": "Cedar Works", "domain": ps_row(world).domain_name,
                                                                   "running_version": 1}], "no_phone_system": [], "problem": None})
        stranger = str(uuid.uuid4())
        monkeypatch.setattr(settings, "publish_hold", f"{world.a}, {stranger}")
        rc, out = operator(connect, "publish-hold")
        assert rc == 1 and out["no_phone_system"] == [stranger] and len(out["held"]) == 1
        monkeypatch.setattr(settings, "publish_hold", "hickory")
        rc, out = operator(connect, "publish-hold")
        assert rc == 1 and "'hickory' is not one" in out["problem"] and out["held"] == []
        monkeypatch.setattr(settings, "publish_hold", "")
        assert operator(connect, "publish-hold") == (0, {"held": [], "no_phone_system": [], "problem": None})
    finally:
        event.remove(system_engine, "before_cursor_execute", listen)
    asked = [q for q in seen if "phone_system.tenant_id IN" in q]             # (scripts/deploy.sh asks while the schema is still the old one's)
    assert asked and not any("put_back" in q for q in asked)


def test_a_conversion_is_held_and_its_undo_is_not(client, world, connected, factory, connect, gdms, monkeypatch):
    from app.phones import convert
    monkeypatch.setattr(settings, "publish_hold", str(world.a))
    did = []
    for name in ("apply", "undo"):
        monkeypatch.setattr(convert, name, lambda *a, _n=name, **k: did.append(_n) or {"state": "restored", "phone_registered": True})
    call = lambda mode: manage.main(["gdms", "manage-phones", world.a, "--extension", "100", mode], io.StringIO(), io.StringIO(), connect,       # noqa: E731
                                    gdms_client=factory)
    with pytest.raises(SystemExit, match="PUBLISH_HOLD"):
        call("--apply")
    assert call("--undo") == 0 and did == ["undo"]


def test_a_hold_is_one_organizations_and_the_others_on_the_same_engine_never_touch_it(client, world, published, connect, eng, monkeypatch):
    """The engine is shared: another customer publishes, goes back and publishes again while this one is held. Not a row of the held one changes."""
    mine = str(ps_row(world).domain_uuid)

    def rows():
        with eng.connect() as c:
            tables = c.execute(text("select table_name from information_schema.columns where table_schema = current_schema() and column_name = 'domain_uuid' order by 1")).scalars().all()
            out = {t: sorted(json.dumps(dict(r), sort_keys=True, default=str) for r in c.execute(text(f"select * from {t} where domain_uuid = :d"), {"d": mine}).mappings()) for t in tables}
            shared = {t: sorted(json.dumps(dict(r), sort_keys=True, default=str) for r in c.execute(text(f"select * from {t} where domain_uuid is null")).mappings()) for t in tables}
            return out, shared
    before = rows()
    assert before[0]["v_dialplans"] and before[0]["v_extensions"]
    monkeypatch.setattr(settings, "publish_hold", world.a)
    b = f"/tenants/{world.b}"
    assert client.put("/platform/numbers/+17245550199", headers=auth("staff"), json={"tenant_id": world.b}).status_code == 200
    assert client.post(f"{b}/phone-system", headers=auth("b-owner")).status_code == 201
    loc = client.post(f"{b}/sites/{world.b1}/emergency-locations", headers=auth("b-owner"), json={"key": "main", "street": "1 Birch St", "city": "Pittsburgh", "state": "PA", "zip": "15222"}).json()
    client.post(f"/platform/emergency-locations/{loc['id']}/validate", headers=auth("staff"), json={"ok": True})
    r = client.post(f"{b}/phone-system/draft/template", headers=auth("b-owner"), json={"template": "ring-everyone", "site_id": world.b1, "location": "main", "main_number": "(724) 555-0199",
                    "users": "Name,Ext,Email\nBo Birch,100,\n"})
    assert r.status_code == 200 and r.json()["problems"] == [], r.text
    for path in ("publish", "publish", "versions/1/restore"):
        assert client.post(f"{b}/phone-system/{path}", headers=auth("b-owner")).status_code == 202
        worker.engine_jobs({}, 0.0, connect)
    with SystemSession() as s:
        other = s.execute(select(PhoneSystem).where(PhoneSystem.tenant_id == uuid.UUID(world.b))).scalar_one()
        assert (other.status, other.published_version) == ("ready", 3) and str(other.domain_uuid) != mine
    assert client.post(f"{published}/phone-system/publish", headers=auth("tech")).status_code == 409
    assert rows() == before
