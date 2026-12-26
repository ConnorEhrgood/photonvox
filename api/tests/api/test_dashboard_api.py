"""GET /tenants/{id}/dashboard (app/routes/dashboard.py): who may see it, a site-limited person sees only their sites, the engine's call records,
voicemail and live view come through, a part the engine cannot give is named and the rest still shows, and the answer is cached briefly."""
from __future__ import annotations

import threading
import time
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone

import pytest
from fastapi import HTTPException
from sqlalchemy import select, text

from app import dashboard
from app.db import SystemSession
from app.engine import service
from app.models import Site
from app.routes import dashboard as route
from app.routes import platform
from tests.api.conftest import auth
from tests.api.test_phone_system import FakeAgent, built, eng, ps_row   # noqa: F401 - fixtures


def reading(connect):
    """These tests' engine as a page reads one (service.connect_monitor's shape)."""
    @contextmanager
    def read(instance):
        yield connect(instance)
    return read


class LiveAgent(FakeAgent):
    available = True

    def __init__(self, eng):
        super().__init__(eng)
        self.view = {"registrations": [], "channels": [], "gateways": []}
        self.asked = 0

    def live(self, domain_name):
        self.asked += 1
        if self.view is None:
            raise RuntimeError("404 no such operation")
        return self.view


@pytest.fixture()
def board(client, world, built, eng):
    """Cedar Works published (the small-office template on the main site); the engine has call records and voicemail messages."""
    with eng.begin() as c:
        c.execute(text("create table if not exists v_xml_cdr (xml_cdr_uuid uuid primary key, domain_uuid uuid, direction text, leg text, "
                       "caller_id_number text, caller_destination text, destination_number text, start_epoch numeric, answer_epoch numeric, "
                       "end_epoch numeric, billsec numeric, status text, missed_call boolean, voicemail_message boolean, extension_uuid uuid, "
                       "hangup_cause text)"))
        c.execute(text("create table if not exists v_voicemail_messages (voicemail_message_uuid uuid primary key, domain_uuid uuid, "
                       "voicemail_uuid uuid, created_epoch numeric, message_status text)"))
    agent = LiveAgent(eng)
    conn = lambda i: (eng, agent)       # noqa: E731
    client.app.dependency_overrides[platform.get_page_connect] = lambda: reading(conn)
    assert client.post(f"{built}/phone-system/publish", headers=auth("tech")).status_code == 202
    with SystemSession() as s:
        from app.engine import service
        service.publish_queued(s, conn)
    ps = ps_row(world)
    assert ps.published_version == 1, ps.status
    route._cache.clear()
    route._raw.clear()
    route._flights.clear()
    route._engines.clear()
    return {"agent": agent, "ps": ps, "base": built, "eng": eng}


def _today_in_the_sites_zone() -> int:
    """The epoch second the site's local day began (its zone here is the default, America/New_York)."""
    from zoneinfo import ZoneInfo
    return int(datetime.now(ZoneInfo("America/New_York")).replace(hour=0, minute=0, second=0, microsecond=0).timestamp())


def _record(eng, ps, **kw):
    # A record is "today" when it started after the site's local midnight. Run in the first minutes after local midnight, "ten minutes ago" is yesterday,
    # so a record is never placed before the day began (it may then lie a little after the real now: the page counts the day, not the minute).
    now = max(int(time.time()), _today_in_the_sites_zone() + 700)
    row = {"id": kw.pop("id"), "d": str(ps.domain_uuid), "dir": "inbound", "leg": "a", "cid": "4125550188", "cdest": "7245550100",
           "dest": "100", "s": now - 600, "a": now - 590, "e": now - 470, "b": 120, "st": "answered", "mc": False, "vm": False, "ext": None,
           "hc": "NORMAL_CLEARING"}
    row.update(kw)
    with eng.begin() as c:
        c.execute(text("insert into v_xml_cdr values (:id, :d, :dir, :leg, :cid, :cdest, :dest, :s, :a, :e, :b, :st, :mc, :vm, :ext, :hc)"), row)


def test_who_may_see_it(client, world, board):
    for who in ("a-owner", "a-admin", "tech", "a-admin-s1"):
        assert client.get(f"{board['base']}/dashboard", headers=auth(who)).status_code == 200, who
    for who in ("a-user", "b-owner", "stranger"):
        assert client.get(f"{board['base']}/dashboard", headers=auth(who)).status_code in (403, 404), who


def test_the_engines_records_and_live_view_reach_the_page(client, world, board):
    ps, eng = board["ps"], board["eng"]
    _record(eng, ps, id="0b5e8c1a-0000-4000-8000-0000000000c1")
    _record(eng, ps, id="0b5e8c1a-0000-4000-8000-0000000000c2", st="missed", b=0, a=None, mc=True)
    _record(eng, ps, id="0b5e8c1a-0000-4000-8000-0000000000c3", leg="b")                  # a B leg is not a second call
    with eng.begin() as c:
        ext100 = c.execute(text("select extension_uuid from v_extensions where extension = '100' and domain_uuid = :d"),
                           {"d": str(ps.domain_uuid)}).scalar()
        box = c.execute(text("select voicemail_uuid from v_voicemails where voicemail_id = '100' and domain_uuid = :d"), {"d": str(ps.domain_uuid)}).scalar()
        c.execute(text("insert into v_voicemail_messages values (gen_random_uuid(), :d, :v, :t, '')"), {"d": str(ps.domain_uuid), "v": box, "t": int(time.time())})
    assert ext100 is not None and box is not None
    board["agent"].view = {"registrations": [{"extension": "100", "agent": "Grandstream"}], "gateways": [],
                           "channels": [{"uuid": "x", "call": "x", "direction": "inbound", "gateway": False, "cid_num": "100", "dest": "101",
                                         "callstate": "ACTIVE", "presence": "100", "created": int(time.time()) - 30}]}
    r = client.get(f"{board['base']}/dashboard", headers=auth("a-admin"))
    assert r.status_code == 200, r.text
    p = r.json()
    assert p["published"] is True and p["phone_system"] == {"status": "ready", "version": 1} and p["unavailable"] == []
    assert (p["today"]["calls"], p["today"]["missed"], p["today"]["in_progress"]) == (3, 1, 1)     # two records and the call in progress
    assert p["now"]["count"] == 1 and p["now"]["calls"][0]["kind"] == "internal"
    # the Phones card is the monitor's (app/monitor/pane.py): not read from this live view, and no monitor has read this phone system yet
    assert p["phones"]["state"] == "none" and p["phones"]["online"] is None and p["phones"]["total"] == 0 and p["problems"] == []
    assert p["sources"]["gdms"] == {"state": "not_connected", "as_of": None}
    assert p["voicemail"]["new"] == 1 and p["voicemail"]["boxes"][0]["box"] == "100"
    assert [n["number"] for n in p["numbers"]] == ["+17245550100"] and p["numbers"][0]["calls_today"] == 2
    assert p["sites"][0]["slug"] == "cw-main" and p["timezone"]


def test_a_site_by_slug_and_a_site_limited_person(client, world, board):
    with SystemSession() as s:
        a2 = s.execute(select(Site.slug).where(Site.id == world.a2)).scalar_one()
    assert client.get(f"{board['base']}/dashboard?site=cw-main", headers=auth("a-admin")).json()["site"] == world.a1
    assert client.get(f"{board['base']}/dashboard?site={a2}", headers=auth("a-admin-s1")).status_code == 404     # not one of their sites
    assert client.get(f"{board['base']}/dashboard?site=nope", headers=auth("a-admin")).status_code == 404
    mine = client.get(f"{board['base']}/dashboard", headers=auth("a-admin-s1")).json()
    assert [s["id"] for s in mine["sites"]] == [world.a1]


def test_without_the_live_view_or_voicemail_the_rest_still_shows(client, world, board):
    board["agent"].view = None
    with board["eng"].begin() as c:
        c.execute(text("drop table v_voicemail_messages"))
    p = client.get(f"{board['base']}/dashboard", headers=auth("a-admin")).json()
    assert p["unavailable"] == ["live", "voicemail"] and p["now"] is None and p["today"]["calls"] == 0
    assert p["phones"]["state"] == "none"                     # the monitor's, whatever the request-time read
    assert p["trunk"]["state"] == "unknown"


def test_the_engine_is_read_once_per_organization_for_ten_seconds_whatever_the_site(client, world, board):
    """Audit VOX-A-4: the engine's answer is cached per organization, not per site choice, and concurrent requests share one read."""
    client.get(f"{board['base']}/dashboard", headers=auth("a-admin"))
    client.get(f"{board['base']}/dashboard", headers=auth("a-owner"))
    assert board["agent"].asked == 1
    assert client.get(f"{board['base']}/dashboard?site=cw-main", headers=auth("a-admin")).json()["site"] == world.a1
    client.get(f"{board['base']}/dashboard", headers=auth("a-admin-s1"))
    assert board["agent"].asked == 1
    route._cache.clear()
    route._raw.clear()
    threads = [threading.Thread(target=lambda: client.get(f"{board['base']}/dashboard?site=cw-main", headers=auth("a-admin"))) for _ in range(5)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert board["agent"].asked == 2


class HungAgent(LiveAgent):
    """An engine whose agent takes the request and does not answer until told to."""

    def __init__(self, eng):
        super().__init__(eng)
        self.reading, self.answer = threading.Event(), threading.Event()

    def live(self, domain_name):
        self.asked += 1
        self.reading.set()
        assert self.answer.wait(30)
        return self.view


@pytest.fixture()
def hung(client, board):
    agent = HungAgent(board["eng"])
    client.app.dependency_overrides[platform.get_page_connect] = lambda: reading(lambda i: (board["eng"], agent))
    yield agent
    agent.answer.set()


def ask(client, board, out, who="a-admin"):
    t = threading.Thread(target=lambda: out.append(client.get(f"{board['base']}/dashboard", headers=auth(who))))
    t.start()
    return t


def test_an_engine_that_hangs_answers_from_the_last_read_and_never_holds_the_others(client, world, board, hung, monkeypatch):
    """December audit VOX-A-2: everyone who asked while the engine hung waited for it in line, each with a database connection."""
    monkeypatch.setattr(route, "WAIT_S", 0.2)
    out = []
    first = ask(client, board, out)
    assert hung.reading.wait(10)
    began = time.monotonic()
    r = client.get(f"{board['base']}/dashboard", headers=auth("a-owner"))                    # nothing read yet: told to come back, soon
    assert r.status_code == 503 and r.json()["detail"]["code"] == "engine_busy" and r.headers["retry-after"] == "10" and time.monotonic() - began < 5
    hung.answer.set()
    first.join(10)
    assert out[0].status_code == 200 and client.get(f"{board['base']}/dashboard", headers=auth("a-owner")).status_code == 200
    # Read again ten seconds later, hanging again: the last answer, at once, with the time it was read.
    route._cache.clear()
    at, now, raw = route._raw[world.a]
    route._raw[world.a] = (at - route.CACHE_S, now - timedelta(seconds=10), raw)
    hung.answer.clear()
    hung.reading.clear()
    second = ask(client, board, out)
    assert hung.reading.wait(10)
    monkeypatch.setattr(route, "WAIT_S", 30.0)
    began = time.monotonic()
    r = client.get(f"{board['base']}/dashboard?site=cw-main", headers=auth("a-owner"))
    was = r.json()["as_of"]
    assert r.status_code == 200 and was < out[0].json()["as_of"] and time.monotonic() - began < 10
    hung.answer.set()
    second.join(10)
    assert out[1].status_code == 200 and out[1].json()["as_of"] > was and hung.asked == 2


def test_no_database_connection_is_held_while_the_engine_is_read_or_waited_for(client, world, board, hung, monkeypatch):
    from app.db import engine
    monkeypatch.setattr(route, "WAIT_S", 1.5)
    out = []
    threads = [ask(client, board, out) for _ in range(6)]
    assert hung.reading.wait(10)
    seen = []
    until = time.monotonic() + 1.0
    while time.monotonic() < until and (not seen or seen[-1]):
        seen.append(engine.pool.checkedout())
        time.sleep(0.02)
    assert seen[-1] == 0, seen
    hung.answer.set()
    for t in threads:
        t.join(20)
    assert {r.status_code for r in out} <= {200, 503} and any(r.status_code == 200 for r in out) and hung.asked == 1


def test_one_engine_is_read_for_a_few_organizations_at_a_time(monkeypatch):
    monkeypatch.setattr(route, "WAIT_S", 0.05)
    route._raw.clear()
    go, started = threading.Event(), threading.Semaphore(0)

    def slow(_at):
        started.release()
        assert go.wait(10)
        return "read"
    threads = [threading.Thread(target=route._gathered, args=(f"org{n}", "engine-1", slow)) for n in range(route.READS_PER_ENGINE)]
    for t in threads:
        t.start()
    for _ in threads:
        assert started.acquire(timeout=10)
    with pytest.raises(HTTPException) as e:
        route._gathered("one more", "engine-1", slow)
    assert e.value.status_code == 503
    assert route._gathered("one more", "engine-2", lambda _at: "other")[1] == "other"          # another engine's organizations are not held
    go.set()
    for t in threads:
        t.join(10)
    assert route._gathered("org0", "engine-1", slow)[1] == "read" and route._engines["engine-1"].acquire(timeout=0)
    route._raw.clear()


def test_the_page_reads_an_engine_with_the_monitors_short_limits():
    assert platform.get_page_connect() is service.connect_monitor


def test_the_call_history_is_read_up_to_a_limit_the_newest_first(client, world, board, monkeypatch):
    now = int(time.time())
    for n, ago in enumerate((3000, 2000, 1000)):
        _record(board["eng"], board["ps"], id=f"0b5e8c1a-0000-4000-8000-0000000000e{n}", s=now - ago)
    monkeypatch.setattr(dashboard, "HISTORY_ROWS_MAX", 2)
    raw = dashboard.gather(board["eng"], board["agent"], board["ps"].domain_name, str(board["ps"].domain_uuid), datetime.now(timezone.utc))
    assert [r["id"][-2:] for r in raw.calls] == ["e2", "e1"]


def test_nothing_published_yet(client, world, built):
    r = client.get(f"/tenants/{world.a}/dashboard", headers=auth("a-admin"))
    assert r.status_code == 200 and r.json()["published"] is False
    assert client.get(f"/tenants/{world.b}/dashboard", headers=auth("b-owner")).json()["detail"]["code"] == "no_phone_system"


def test_a_911_call_says_which_way_it_went_only_for_a_phone_with_a_second_way_out(client, world, board, monkeypatch):
    """docs/911-SECOND-WAY-OUT.md: the call record's last bridge names the carrier tried last."""
    import copy
    import uuid

    from app.models import PbxInstance, PhoneSystemVersion
    ps, eng = board["ps"], board["eng"]
    telnyx = "30b9acea-fc2f-5621-bef1-a22cd9b70c0a"
    with eng.begin() as c:
        ext = c.execute(text("select extension_uuid from v_extensions where extension = '100' and domain_uuid = :d"), {"d": str(ps.domain_uuid)}).scalar()
        c.execute(text("alter table v_xml_cdr add column if not exists last_app text, add column if not exists last_arg text"))
    calls = [("d1", 120, "NORMAL_CLEARING"), ("d2", 0, "NORMAL_TEMPORARY_FAILURE"), ("d3", 0, "ORIGINATOR_CANCEL")]
    with eng.begin() as c:
        for n, (cid, b, cause) in enumerate(calls):
            now = max(int(time.time()), _today_in_the_sites_zone() + 700)
            c.execute(text("insert into v_xml_cdr (xml_cdr_uuid, domain_uuid, direction, leg, caller_id_number, destination_number, start_epoch, end_epoch, billsec, status, extension_uuid, "
                           "hangup_cause, last_app, last_arg) values (:i, :d, 'outbound', 'a', '100', '911', :s, :e, :b, 'answered', :x, :h, 'bridge', :a)"),
                      {"i": str(uuid.uuid4()), "d": str(ps.domain_uuid), "s": now - 600 + n, "e": now - 400, "b": b, "x": ext, "h": cause, "a": f"sofia/gateway/{telnyx}/911"})

    def shown():
        route._cache.clear()
        route._raw.clear()
        return sorted((e["at"], e["answered"], e.get("way", "not said"), e.get("hung_up")) for e in client.get(f"{board['base']}/dashboard", headers=auth("a-admin")).json()["emergency"])
    assert [x[1:] for x in shown()] == [(True, "not said", None), (False, "not said", None), (False, "not said", None)]
    with SystemSession() as s:
        s.get(PbxInstance, ps.instance_id).own_gateways = {"telnyx": telnyx}
        v = s.execute(select(PhoneSystemVersion).where(PhoneSystemVersion.phone_system_id == ps.id)).scalar_one()
        d = copy.deepcopy(v.document)
        d["sites"][world.a1]["emergency_backup"] = {"carrier": "telnyx", "number": "+17245550190"}
        d["numbers"]["+17245550190"] = d["numbers"]["+17245550100"]
        v.document = d
        s.commit()
    assert [x[2] for x in shown()] == ["not said"] * 3                             # (published after these calls began: they had one way)
    from datetime import timedelta

    from app.models import PhoneSystemVersion as V, utcnow
    with SystemSession() as s:
        s.execute(select(V).where(V.phone_system_id == ps.id)).scalar_one().published_at = utcnow() - timedelta(days=3)
        s.commit()
    assert [x[1:] for x in shown()] == [(True, "second", False), (False, "second", False), (False, "second", True)]
    with SystemSession() as s:                                                    # the order turned around a moment ago: today's earlier calls are what they were
        turned = copy.deepcopy(d)
        turned["sites"][world.a1]["emergency_backup"]["leads"] = True
        s.add(V(tenant_id=ps.tenant_id, phone_system_id=ps.id, number=ps.published_version + 1, state="ready", published_at=utcnow() + timedelta(hours=1), document=turned))
        s.get(type(ps), ps.id).published_version = ps.published_version + 1
        s.commit()
    assert [x[2] for x in shown()] == ["second"] * 3
