"""911 as the engine's own dial plans take it, read around every publish of a phone system PhotonVox built (December audit VOX-B-15): it only reports to
Photon staff until LIVE_911_CHECK=block. (Ones taken over and protected were always refused: test_takeover.py.) A FusionPBX-shaped database, rows read:
nothing is dialed."""
from __future__ import annotations

import io
import json
import uuid

import pytest
from sqlalchemy import select, text, update

from app import manage
from app.config import settings
from app.db import SystemSession
from app.engine import service
from app.models import PhoneSystem, PhoneSystemVersion
from tests.api.conftest import auth
from tests.api.test_alerts_sweep import Box, alerting, flush  # noqa: F401
from tests.api.test_monitor_collector import at, counted, engine_db, office, problems, rig  # noqa: F401
from tests.api.test_phone_system import FakeAgent, agent, built, connect, eng, ps_row, run  # noqa: F401

HAND = ('<extension name="Night 911" continue="false"><condition field="destination_number" expression="^911$">'
        '<action application="transfer" data="100 XML x"/></condition></extension>')
FOUND = "extension 100: Night 911 (order 50): transfer 100 XML x"


def publish(client, built, connect):
    assert client.post(f"{built}/phone-system/publish", headers=auth("tech")).status_code == 202
    run(connect)
    with SystemSession() as s:
        v = s.execute(select(PhoneSystemVersion).order_by(PhoneSystemVersion.number.desc())).scalars().first()
        return v.state, v.error, v.check


@pytest.fixture()
def by_hand(eng, world):
    """A dial plan added in FusionPBX's screens that takes 911 before the emergency route; `by_hand(False)` takes it away again."""
    def set_(there=True):
        with eng.begin() as c:
            if there:
                c.execute(text("insert into v_dialplans (dialplan_uuid, domain_uuid, dialplan_name, dialplan_context, dialplan_order, dialplan_enabled, dialplan_xml) "
                               "select gen_random_uuid(), domain_uuid, 'Night 911', domain_name, 50, true, :x from v_domains where domain_uuid = :d"),
                          {"x": HAND, "d": str(ps_row(world).domain_uuid)})
            else:
                c.execute(text("delete from v_dialplans where dialplan_name = 'Night 911'"))
    return set_


def operator(connect, *a):
    out = io.StringIO()
    return manage.main(list(a), io.StringIO(), out, connect), json.loads(out.getvalue())


def test_a_good_phone_system_says_nothing_in_either_mode(client, world, built, connect, monkeypatch):
    assert publish(client, built, connect)[:2] == ("ready", "")
    state, _error, check = publish(client, built, connect)
    assert state == "ready" and set(check) == {"results", "at"} and not any("live" in r["kind"] for r in check["results"])
    monkeypatch.setattr(settings, "live_911_check", "block")
    state, _error, check = publish(client, built, connect)
    assert state == "ready" and [r["number"] for r in check["results"] if r["kind"] == "emergency, live read"] == ["911", "933", "8911", "8933", "9911", "9933"]
    assert operator(connect, "check-911") == (0, {ps_row(world).domain_name: {"version": 3, "read": True, "differs": []}})


def test_by_default_a_difference_is_kept_for_staff_and_the_version_is_published(client, world, built, connect, by_hand):
    publish(client, built, connect)
    by_hand()
    state, error, check = publish(client, built, connect)
    assert (state, error) == ("ready", "") and check["live_911"] == [{"when": w, "number": "911", "got": FOUND} for w in ("before", "after")]
    page = client.get(f"{built}/phone-system/versions", headers=auth("tech")).text                          # staff's to know, not the customer's
    assert "Night 911" not in page and "live_911" not in page
    assert operator(connect, "check-911", world.a) == (1, {ps_row(world).domain_name: {"version": 2, "read": True, "differs": [{"when": "now", "number": "911", "got": FOUND}]}})
    by_hand(False)                                                                                          # put right on the engine, no publish
    assert operator(connect, "check-911", world.a)[0] == 0
    with SystemSession() as s:
        assert "live_911" not in s.execute(select(PhoneSystemVersion.check).where(PhoneSystemVersion.number == 2)).scalar_one()


def test_a_first_publish_is_read_once_the_domain_is_there(client, world, built, connect, by_hand, monkeypatch):
    calls, read = [], service.emergency_live
    monkeypatch.setattr(service, "emergency_live", lambda *a: calls.append(len(a)) or read(*a))
    assert publish(client, built, connect)[0] == "ready" and calls == [3]                                   # after the write only
    assert publish(client, built, connect)[0] == "ready" and calls == [3, 4, 3]                             # before it, on the rows it would leave, and after


def test_a_read_that_fails_only_reports_too(client, world, built, connect, monkeypatch, caplog):
    publish(client, built, connect)

    def broken(*_a):
        raise RuntimeError("engine at 10.0.0.9 said no")
    monkeypatch.setattr(service, "emergency_live", broken)
    state, _error, check = publish(client, built, connect)
    assert state == "ready" and check["live_911"] == [{"when": w, "number": "", "got": service.UNREAD} for w in ("before", "after")] and "it only reports" in caplog.text
    rc, res = operator(connect, "check-911")
    assert rc == 1 and res[ps_row(world).domain_name] == {"read": False, "why": "failed: RuntimeError", "differs": []}
    monkeypatch.setattr(settings, "live_911_check", "block")
    state, error, _check = publish(client, built, connect)
    assert state == "failed" and "10.0.0.9" not in error and "restored" not in error                        # nothing was written


def test_with_block_it_is_refused_before_anything_is_written_and_put_back_when_seen_only_after(client, world, built, connect, by_hand, monkeypatch, agent, eng):
    publish(client, built, connect)
    monkeypatch.setattr(settings, "live_911_check", "block")
    by_hand()
    before = list(agent.calls)
    state, error, _check = publish(client, built, connect)
    assert state == "failed" and "emergency, live read 911; refused before anything was written to the engine" in error and agent.calls == before
    by_hand(False)
    read = service.emergency_live

    def appears(*a):
        if len(a) == 3:                                                                                     # somebody adds it while the version is written
            by_hand()
        return read(*a)
    monkeypatch.setattr(service, "emergency_live", appears)
    state, error, _check = publish(client, built, connect)
    assert state == "failed" and "emergency, live read 911; version 1 restored" in error and ps_row(world).published_version == 1


def test_a_phone_system_nobody_can_dial_from_and_one_with_its_hand_built_911_are_not_read(client, world, built, connect, monkeypatch):
    publish(client, built, connect)
    real = service.compile_plan
    monkeypatch.setattr(service, "emergency_live", lambda *_a: pytest.fail("read"))
    name = ps_row(world).domain_name
    for change, why in (({"extensions": []}, "it has no extension: nobody could dial"), ({"adopted": True, "protected": False}, "taken over and not protected yet: its 911 is hand-built")):
        monkeypatch.setattr(service, "compile_plan", lambda *a, change=change: {**real(*a), **change})
        assert operator(connect, "check-911")[1][name] == {"version": 1, "read": False, "why": why, "differs": []}
    monkeypatch.setattr(service, "compile_plan", real)
    with SystemSession() as s:
        s.execute(update(PhoneSystem).values(published_version=None))
        s.commit()
    assert operator(connect, "check-911") == (0, {name: {"read": False, "why": "nothing is published", "differs": []}})


def test_staff_are_told_at_once_and_it_closes_when_it_is_right_again(alerting):  # noqa: F811
    o = alerting

    def found(*entries):
        with SystemSession() as s:
            s.execute(update(PhoneSystemVersion).where(PhoneSystemVersion.phone_system_id == o.a.id, PhoneSystemVersion.number == o.a.published_version)
                      .values(check={"results": [], **({"live_911": [dict(zip(("when", "number", "got"), e)) for e in entries]} if entries else {})}, published_at=at(-60)))
            s.commit()
    found(("before", "", service.UNREAD))                                    # a read that failed says nothing of 911
    o.run(0, 60)
    assert problems(kind="emergency_read_differs") == []
    found(("before", "911", FOUND), ("after", "911", FOUND), ("after", "9911", FOUND))
    o.run(75, 135)
    [p] = problems(kind="emergency_read_differs")
    v = o.a.published_version
    assert (p.subject, p.audience, p.data) == (f"live911:{o.a.id}", "staff", {"version": v, "numbers": "911, 9911"})
    assert p.words == (f"Cedar Works: on the engine, 911, 9911 would not go through PhotonVox's emergency route since version {v} (911: {FOUND}). The version was "
                       f"published all the same. Look at the engine's dial plans now. Then read again: manage check-911 {o.world.a}.")
    [(to, subject, _body)] = flush(o)
    assert (to, subject) == ("ops@photon.test", "PhotonVox (staff): Cedar Works: a way to dial 911 needs a look")
    found(("before", "933", FOUND))                                          # only the read before the write: 911 is right, the read is what to look at
    o.run(150, 200)
    [p] = problems(kind="emergency_read_differs")
    assert "Read again after it, 911 is right, so LIVE_911_CHECK=block would have refused a good version" in p.words
    found()
    o.run(215, 700)
    assert problems(kind="emergency_read_differs") == []
