"""The monitoring pane's all-customers and Platform levels through the API (docs/STEP5-PLAN.md §3.12, WP9), driven by the real monitor (the
rig of tests/api/test_monitor_collector.py: a scripted vox-agent and a fake clock) and read back by the routes: GET /monitor/customers (an
integrator's Customers list, and `?all=true`, every organization on Platform for Photon staff), GET /platform/instances (each engine's
health, carrier gateways with the number stock, staff's open problems on it) and GET /platform/monitor (the monitor's own health, the alert
emails that failed in the last day, the stock, the fraud breaker not built).

WP9's done-when: an integrator sees only the organizations they can reach; a line for a person limited to some sites covers only those
sites; demo organizations are labeled and left out of the totals; staff-only fields are absent for everyone else. And: Photon staff's view of
organizations they hold no grant in is audited, row-level security holds even if the reach were wrong, and nothing here reads the engine."""
from __future__ import annotations

import time
import uuid
from datetime import timedelta

import pytest
from sqlalchemy import event, select

from app import db as app_db
from app.db import SystemSession
from app.engine import service
from app.engine.agent import AgentTimeout
from app.models import AlertMail, AuditLog, HeldNumber, MonitorState
from app.monitor import reads, watchdog
from app.routes import monitor as route
from app.routes import platform
from tests.api.conftest import as_person, auth, pull
from tests.api.test_monitor_collector import HTC, at, doc, doc_b, everyone_a, everyone_b, live, reg, status
from tests.api.test_monitor_collector import counted, engine_db, office, rig  # noqa: F401 - fixtures

STAFF_ONLY = {"instance", "carrier"}


@pytest.fixture()
def org_rig(office, client, fake, monkeypatch):
    """Cedar Works and Birch Co on engine-1 (one partner's customers: `tech` is admin of both), the partner's demo organization on a
    simulated engine, and Elm Street, another partner's customer (with a phone system of its own), nobody of the first partner's in it."""
    o = office
    w = o.world
    monkeypatch.setattr(reads, "clock", o.clock)
    o.client = client
    o.b = o.publish(w.b, o.i1, doc_b(w), "birch.vox.test")
    o.i1.fake.lives["birch.vox.test"] = live(*everyone_b())
    o.demo = fake.add_org("Demo Church", partner_id=w.partner)
    o.demo_site = fake.add_site(o.demo, "demo-main", "Sanctuary")
    fake.orgs[o.demo] = {**fake.orgs[o.demo], "demo": True}
    fake.ref.put("organization", o.demo, fake.orgs[o.demo])
    fake.grant(w.people["tech"], o.demo, "admin", source="partner")
    o.elm = fake.add_org("Elm Street", partner_id=str(uuid.uuid4()))
    o.elm_site = fake.add_site(o.elm, "elm-main", "Clinic")
    w.people["elm-owner"] = fake.add_person("elm-owner", name="Elm Owner")
    fake.grant(w.people["elm-owner"], o.elm, "owner")
    assert pull(fake).ok
    o.sim = o.instance("demo-sim", reader=1, simulated=True)
    o.publish(o.demo, o.sim, doc([o.demo_site], [("pastor", "101", "Dee Demo", o.demo_site)]), "demo.vox.test")
    o.sim.fake.lives["demo.vox.test"] = live(reg("101"))
    o.publish(o.elm, o.i1, doc([o.elm_site], [("front", "401", "Fran Front", o.elm_site)]), "elm.vox.test")
    o.i1.fake.lives["elm.vox.test"] = live(reg("401"))
    route._cache.clear()
    return o


def lines(o, who, all_=False, code=200):
    route._cache.clear()
    r = o.client.get("/monitor/customers" + ("?all=true" if all_ else ""), headers=auth(who))
    assert r.status_code == code, r.text
    return r.json()


def by_id(body):
    return {c["id"]: c for c in body["customers"]}


# ---- who sees which organizations ----

def test_an_integrator_sees_only_the_organizations_they_can_reach(org_rig):
    o = org_rig
    w = o.world
    o.run(0, 45)
    tech = lines(o, "tech")
    assert set(by_id(tech)) == {w.a, w.b, o.demo}                       # never Elm Street, another partner's customer
    assert {c["access"]["source"] for c in tech["customers"]} == {"partner"}
    assert set(by_id(lines(o, "b-owner"))) == {w.b}
    assert set(by_id(lines(o, "a-owner"))) == {w.a}
    assert set(by_id(lines(o, "elm-owner"))) == {o.elm}
    for nobody in ("stranger", "a-user", "a-user-s2", "staff"):         # no grant, a plain user, or staff without asking for every one
        assert lines(o, nobody)["customers"] == [], nobody


def test_an_ended_grant_or_a_removed_organization_is_not_listed(org_rig, fake):
    o = org_rig
    w = o.world
    o.run(0, 15)
    fake.grant(w.people["tech"], w.b, "admin", source="partner", expires_at="2026-01-01T00:00:00Z")
    fake.unentitle(o.demo)
    assert pull(fake).ok
    assert set(by_id(lines(o, "tech"))) == {w.a}


def test_an_ended_or_narrowed_grant_takes_effect_at_once_even_within_the_cache(org_rig, fake):
    """The answer is cached 30 s per person, but never past a change in what they may see: a grant revoked, or narrowed to some sites, is
    the next answer's, as the organization's own routes refuse them at once."""
    o = org_rig
    w = o.world
    o.run(0, 45)
    route._cache.clear()

    def ask(who):
        return by_id(o.client.get("/monitor/customers", headers=auth(who)).json())
    assert set(ask("tech")) == {w.a, w.b, o.demo}
    assert [s["name"] for s in ask("a-admin")[w.a]["sites"]] == ["Annex", "Main office"]
    fake.revoke(w.people["tech"], w.b)
    fake.grant(w.people["a-admin"], w.a, "admin", [w.a1])
    assert pull(fake).ok
    assert set(ask("tech")) == {w.a, o.demo}                            # within CACHE_S of the answer that listed Birch Co
    narrowed = ask("a-admin")[w.a]
    assert [s["name"] for s in narrowed["sites"]] == ["Main office"]
    assert (narrowed["phones"]["total"], narrowed["access"]["scope"]) == (3, {"sites": [w.a1]})


def test_a_line_for_a_person_limited_to_some_sites_covers_only_those_sites(org_rig):
    o = org_rig
    w = o.world

    def script(s):
        o.i1.fake.lives["cedar.vox.test"] = live(*everyone_a(**({"200": None} if s >= 60 else {})),
                                                  *([reg("200", ping="unreachable")] if s == 60 else []))
    o.run(0, 90, script)
    whole = by_id(lines(o, "a-admin"))[w.a]
    assert (whole["state"], whole["summary"], whole["phones"]["total"], whole["phones"]["offline"]) == ("attention", "4 of 5 phones online", 5, 1)
    assert [(p["kind"], p["site_name"]) for p in whole["problems"]] == [("phone_offline", "Annex")]
    assert (whole["last_change"]["at"], whole["last_change"]["words"]) == ("2026-12-14T15:01:00Z", "Annex: Some phones offline")
    main = by_id(lines(o, "a-admin-s1"))[w.a]                           # the main office only: the annex's phone is not theirs
    assert (main["state"], main["summary"], main["phones"]["total"], main["phones"]["offline"]) == ("ok", "3 of 3 phones online", 3, 0)
    assert (main["problems"], main["open"]) == ([], 0)
    assert [s["id"] for s in main["sites"]] == [w.a1]
    assert main["access"] == {"role": "admin", "source": "direct", "scope": {"sites": [w.a1]}}
    assert main["last_change"] == {"at": "2026-12-14T15:00:00Z", "words": "Main office: All phones online"}


def test_demo_organizations_are_labeled_and_left_out_of_the_totals(org_rig):
    o = org_rig
    o.run(0, 45)
    body = lines(o, "tech")
    assert [c["name"] for c in body["customers"]] == ["Birch Co", "Cedar Works", "Demo Church"]     # all ok: by name, the demo last
    demo = by_id(body)[o.demo]
    assert (demo["demo"], demo["phones"]["online"], demo["phones"]["total"]) == (True, 1, 1)
    t = body["totals"]
    assert (t["organizations"], t["phone_systems"], t["demo"], t["online"], t["total"]) == (2, 2, 1, 7, 7)
    assert t["summary"] == "7 of 7 phones online across 2 organizations"


def test_problems_come_first_and_outside_calls_down_reaches_the_line(org_rig):
    o = org_rig
    w = o.world

    def script(s):
        failed = [{"gateway": HTC, "profile": "external", "state": "FAILED", "status": "DOWN"}] if s >= 60 else None
        o.i1.fake.lives["birch.vox.test"] = live(*([] if s >= 60 else everyone_b()), gateways=failed)
        o.i1.fake.lives["cedar.vox.test"] = live(*everyone_a(), gateways=failed)
        o.i1.fake.lives["elm.vox.test"] = live(reg("401"), gateways=failed)
    o.run(0, 120, script)
    body = lines(o, "tech")
    assert [c["id"] for c in body["customers"]] == [w.b, w.a, o.demo]          # the most open problems first, the demo last
    a, b = by_id(body)[w.a], by_id(body)[w.b]
    assert (a["state"], a["calling"]) == ("down", "down")
    assert "outside calls are not getting through" in a["summary"]
    assert (b["state"], b["phones"]["offline"]) == ("down", 2)
    assert body["totals"]["down"] == 2


# ---- staff ----

def test_staff_only_fields_are_absent_for_everyone_else_and_staff_views_are_audited(org_rig):
    o = org_rig
    w = o.world
    o.run(0, 45)
    for who in ("tech", "a-admin", "a-admin-s1", "b-owner"):
        for c in lines(o, who)["customers"]:
            assert not STAFF_ONLY & set(c), (who, c)
    assert lines(o, "tech", all_=True, code=403)["detail"]["code"] == "staff_only"
    with SystemSession() as s:
        before = s.execute(select(AuditLog).where(AuditLog.action == "staff.viewed_monitor")).scalars().all()
    assert before == []
    body = lines(o, "staff", all_=True)
    rows = by_id(body)
    assert set(rows) == {w.a, w.b, o.demo, o.elm}                        # every organization, with no grant in any
    a = rows[w.a]
    assert a["instance"] == {"id": str(o.i1.id), "name": "engine-1", "state": "ok", "lag_s": 0}
    assert a["carrier"]["state"] == "up" and a["access"] is None
    assert rows[o.demo]["instance"]["name"] == "demo-sim"
    assert (body["totals"]["organizations"], body["totals"]["demo"]) == (3, 1)
    with SystemSession() as s:
        seen = s.execute(select(AuditLog).where(AuditLog.action == "staff.viewed_monitor")).scalars().all()
    assert sorted(str(a.tenant_id) for a in seen) == sorted([w.a, w.b, o.demo, o.elm])
    assert {(a.actor_source, a.target_type) for a in seen} == {("platform", "organization")}
    # every request is recorded, the cached answer's too
    o.client.get("/monitor/customers?all=true", headers=auth("staff"))
    with SystemSession() as s:
        assert len(s.execute(select(AuditLog).where(AuditLog.action == "staff.viewed_monitor")).scalars().all()) == 8


def test_staff_holding_a_lesser_grant_are_audited_too(org_rig, fake):
    """Staff asking for every organization see each one whole. Where their own grant would show them less (a plain user's, with no view of
    the phone system; one limited to some sites) that is a staff view, recorded as one; a grant that shows them the whole line is not."""
    o = org_rig
    w = o.world
    staff = w.people["staff"]
    fake.grant(staff, w.a, "user")
    fake.grant(staff, w.b, "admin", [w.b1])
    fake.grant(staff, o.elm, "admin")
    assert pull(fake).ok
    o.run(0, 45)
    assert set(by_id(lines(o, "staff"))) == {w.b, o.elm}                 # their own grants: no Cedar Works line
    rows = by_id(lines(o, "staff", all_=True))
    assert (rows[w.a]["phones"]["total"], rows[w.a]["instance"]["name"], rows[w.a]["access"]["role"]) == (5, "engine-1", "user")
    with SystemSession() as s:
        seen = s.execute(select(AuditLog).where(AuditLog.action == "staff.viewed_monitor")).scalars().all()
    assert sorted(str(a.tenant_id) for a in seen) == sorted([w.a, w.b, o.demo])     # never Elm Street: their grant shows it whole


def test_staffs_engine_says_how_long_ago_the_monitor_read_it(org_rig):
    """The Engine column is the state the monitor last judged; once the monitor stops, that state stays, so the line says how long ago it
    was read (the web says "not read for N minutes" past the watchdog's 5, as the Instances tab does)."""
    o = org_rig
    w = o.world
    o.clock.t = at(0)
    before = by_id(lines(o, "staff", all_=True))[w.a]["instance"]
    assert (before["name"], before["state"], before["lag_s"]) == ("engine-1", "unknown", None)        # not read yet
    o.run(0, 45)
    o.clock.t = at(45) + timedelta(hours=2)                             # the monitor stopped after its pass at 45 s
    a = by_id(lines(o, "staff", all_=True))[w.a]
    assert (a["view"], a["state"], a["instance"]["state"], a["instance"]["lag_s"]) == ("stale", "unknown", "ok", 7200)
    assert o.client.get("/platform/monitor", headers=auth("staff")).json()["monitor"]["state"] == "stopped"


def test_staff_problems_never_reach_a_line_not_even_staffs(org_rig):
    """A silent agent: PhotonVox can't see the engine. Staff get monitoring_blind (on Platform's Instances tab); the lines say only that the
    phones can't be seen, and no customer problem opens."""
    o = org_rig
    w = o.world

    def script(s):
        o.i1.fake.answer = AgentTimeout("silent") if s >= 60 else o.i1.fake.answer
        for d in ("cedar.vox.test", "birch.vox.test", "elm.vox.test"):
            if s >= 60:
                o.i1.fake.lives[d] = AgentTimeout("silent")
    o.run(0, 300, script)
    for who, all_ in (("tech", False), ("staff", True)):
        rows = by_id(lines(o, who, all_))
        assert all(c["problems"] == [] for c in rows.values()), who
        assert (rows[w.a]["view"], rows[w.a]["state"], rows[w.a]["calling"]) == ("blind", "unknown", "unknown")
    inst = next(i for i in o.client.get("/platform/instances", headers=auth("staff")).json() if i["name"] == "engine-1")
    assert [p["kind"] for p in inst["problems"]] == ["monitoring_blind"]
    assert inst["health"]["state"] == "blind"


def test_staff_asking_with_a_grant_everywhere_or_with_no_organization_at_all(client, fake):
    pia = fake.add_person("pia", name="Pia", partners=[{"partner_id": str(uuid.uuid4()), "slug": "photon", "role": "staff"}])
    assert pull(fake).ok
    body = client.get("/monitor/customers?all=true", headers=auth("pia")).json()
    assert (body["customers"], body["totals"]) == ([], {"organizations": 0, "phone_systems": 0, "down": 0, "attention": 0, "problems": 0,
                                                        "online": None, "total": None, "demo": 0, "state": "unknown",
                                                        "summary": "No organizations in PhotonVox"})
    org = fake.add_org("Oak Hall")
    fake.grant(pia, org, "admin", source="partner")
    assert pull(fake).ok
    route._cache.clear()
    [row] = client.get("/monitor/customers?all=true", headers=auth("pia")).json()["customers"]
    assert (row["name"], row["summary"], row["instance"], row["carrier"], row["access"]["role"]) == ("Oak Hall", "No phone system yet", None,
                                                                                                   None, "admin")
    with SystemSession() as s:          # a grant there: an ordinary view, not recorded as a staff one
        assert s.execute(select(AuditLog).where(AuditLog.action == "staff.viewed_monitor")).scalars().all() == []


# ---- how the lines are read ----

def test_row_level_security_holds_even_if_the_reach_were_wrong(org_rig):
    """The reach is worked out from the person's grants; the rows are read as the person, so a reach that named another organization (or
    another site) by mistake would still read nothing of it."""
    o = org_rig
    w = o.world
    o.run(0, 45)
    with as_person(w.pid("a-admin")) as db:
        [b] = route._orgs(db, {uuid.UUID(w.b): route.ALL}, {}, False)
    assert (b.phone_system, b.stored.endpoints, b.stored.live_at, b.change) == (None, (), None, None)
    with as_person(w.pid("a-admin-s1")) as db:
        [a] = route._orgs(db, {uuid.UUID(w.a): route.ALL}, {}, False)
    assert {e.site_id for e in a.stored.endpoints} == {w.a1}             # the annex's phones are not theirs to read
    assert (a.change.subject_type, a.change.subject_id) == ("site", w.a1)            # never the annex's change


def test_every_organizations_last_change_is_one_read(org_rig):
    """Each line's last change comes from one statement for every organization (a LATERAL index read each), not one per organization."""
    o = org_rig
    o.run(0, 45)
    read = []

    def note(_conn, _cursor, statement, *_a):
        if "status_event" in statement:
            read.append(statement)
    event.listen(app_db.engine, "before_cursor_execute", note)
    try:
        body = lines(o, "staff", all_=True)
    finally:
        event.remove(app_db.engine, "before_cursor_execute", note)
    assert len(body["customers"]) == 4 and len(read) == 1
    assert all(c["last_change"]["words"].endswith("All phones online") for c in body["customers"])


def test_cached_per_person_and_never_reading_the_engine(org_rig, monkeypatch):
    o = org_rig
    w = o.world
    o.run(0, 45)

    def refuse(*_a, **_k):
        raise AssertionError("the engine was read")
    o.run(60, 60, lambda s: o.i1.fake.lives.__setitem__("cedar.vox.test", live(*everyone_a(**{"101": None}), reg("101", ping="unreachable"))))
    asked = list(o.i1.fake.asked)
    monkeypatch.setattr(service, "connect", refuse)
    monkeypatch.setattr(service, "connect_monitor", refuse)
    first = lines(o, "tech")
    assert by_id(first)[w.a]["state"] == "attention"
    o.clock.t = at(61)
    again = o.client.get("/monitor/customers", headers=auth("tech")).json()
    assert again == first                                              # within CACHE_S: the same answer, for this person
    assert by_id(lines(o, "a-admin-s1"))[w.a]["state"] == "attention"
    assert o.i1.fake.asked == asked                                    # nor its agent
    route._cache[("someone-long-gone", False)] = (time.monotonic() - 3 * route.CACHE_S, {})
    assert o.client.get("/monitor/customers", headers=auth("a-admin")).status_code == 200    # a new answer drops those no longer fresh
    assert ("someone-long-gone", False) not in route._cache and any(k[:2] == (str(w.pid("a-admin")), False) for k in route._cache)


# ---- Platform: the engines, the monitor, the failed alert emails ----

def test_platform_instances_carry_the_engines_health_gateways_stock_and_staffs_problems(org_rig):
    o = org_rig
    with SystemSession() as s:
        s.add_all([HeldNumber(number="+17245550901", carrier="htc"), HeldNumber(number="+17245550902", carrier="htc"),
                   HeldNumber(number="+17245550903", carrier="other"), HeldNumber(number="+17245550904", tenant_id=uuid.UUID(o.world.a))])
        s.commit()

    o.run(0, 45, lambda s: setattr(o.i1.fake, "answer", status(uptime=864000 + s)))
    o.clock.t = at(55)
    rows = {i["name"]: i for i in o.client.get("/platform/instances", headers=auth("staff")).json()}
    e1 = rows["engine-1"]
    h = e1["health"]
    assert (h["state"], h["agent_ok"], h["agent_version"], h["operations"], h["uptime_s"], h["registrations"], h["calls"]) == (
        "ok", True, "0.3.0", ["live", "status"], 864030, 40, 0)              # status is read every 30 s
    assert (h["collected_at"], h["lag_s"], h["error"]) == ("2026-12-14T15:00:45Z", 10, None)
    assert h["profiles"] == [{"name": "internal", "state": "RUNNING"}, {"name": "external", "state": "RUNNING"}]
    assert e1["monitor"] == {"pinging_profiles": ["internal"], "trunk_profiles": {}, "app_profiles": ["apps"], "required_profiles": ["internal"],
                             "live_every_s": 15, "own_login": False}
    [gw] = e1["gateways"]
    assert (gw["key"], gw["gateway"], gw["state"], gw["down"], gw["stock"]) == ("htc", HTC, "NOREG", False, 2)
    assert e1["phone_systems"] == {"total": 3, "published": 3} and e1["problems"] == []
    assert rows["demo-sim"]["simulated"] is True and rows["demo-sim"]["phone_systems"]["total"] == 1
    # an engine never read yet, with PhotonVox's own upstream (its gateway id is PhotonVox's) and another gateway the engine reported
    assert o.client.get("/platform/instances", headers=auth("a-owner")).status_code == 403


def test_an_engine_not_read_yet_and_gateways_that_are_not_photonvoxs(org_rig):
    o = org_rig
    from app.models import InstanceHealth, PbxInstance
    from app.engine import upstreams
    with SystemSession() as s:
        i = PbxInstance(name="colo-b", hostname="vox-b", upstreams=[{"key": "htc", "proxy": "198.51.100.5", "addresses": ["198.51.100.0/28"]}],
                        routing={"national": ["htc"]}, emergency_upstream="htc")
        s.add(i)
        s.flush()
        s.add(InstanceHealth(instance_id=i.id, collected_at=at(0), state="unknown",
                             gateways=[{"profile": "external", "gateway": "other-gw", "state": "REGED", "status": "UP", "down": False, "since": None},
                                       "not a gateway"]))
        s.commit()
        iid = i.id
    o.clock.t = at(30)
    rows = {i["name"]: i for i in o.client.get("/platform/instances", headers=auth("staff")).json()}
    b = rows["colo-b"]
    assert [(g["key"], g["gateway"], g["state"], g["stock"]) for g in b["gateways"]] == [
        ("htc", upstreams.gateway_uuid(str(iid), "htc"), None, 0), (None, "other-gw", "REGED", None)]
    assert (b["health"]["state"], b["health"]["lag_s"], b["phone_systems"], b["problems"]) == ("unknown", 30, {"total": 0, "published": 0}, [])
    assert rows["engine-1"]["health"] is None                           # the monitor has not read it yet


def test_the_monitors_own_health_and_the_alert_emails_that_failed_in_the_last_day(org_rig, monkeypatch):
    o = org_rig
    w = o.world
    o.clock.t = at(0)
    body = o.client.get("/platform/monitor", headers=auth("staff")).json()
    assert body["monitor"] == {"state": "never", "last_cycle_at": None, "last_usage_at": None, "host": "", "lag_s": None,
                               "stale_after_s": 300}
    assert body["fraud_breaker"] == {"state": "not_built", "words": platform.FRAUD_BREAKER}
    o.run(0, 15)
    o.clock.t = at(75)
    m = o.client.get("/platform/monitor", headers=auth("staff")).json()["monitor"]
    assert (m["state"], m["last_cycle_at"], m["lag_s"]) == ("running", "2026-12-14T15:00:15Z", 60)
    o.clock.t = at(15) + watchdog.STALE_AFTER
    assert o.client.get("/platform/monitor", headers=auth("staff")).json()["monitor"]["state"] == "stopped"
    with SystemSession() as s:
        assert s.get(MonitorState, 1) is not None
        s.add_all([
            AlertMail(tenant_id=uuid.UUID(w.a), audience="partner", event="start", to_person_id=w.pid("tech"), to_address="tech@example.com",
                      subject="PhotonVox: Cedar Works: a site's phones are offline", status="failed", reason="Failed 5 times: ConnectError", tries=5,
                      created_at=o.clock.t - timedelta(hours=2)),
            AlertMail(tenant_id=None, audience="staff", event="start", to_address="ops@photon.test", subject="PhotonVox (staff): engine-1",
                      status="failed", reason="Failed 5 times: HTTPStatusError", tries=5, exempt=True, created_at=o.clock.t - timedelta(hours=1)),
            AlertMail(tenant_id=uuid.UUID(w.b), audience="partner", event="start", to_address="b@example.com", subject="old", status="failed",
                      reason="Failed 5 times", tries=5, created_at=o.clock.t - timedelta(days=2)),
            AlertMail(tenant_id=uuid.UUID(w.b), audience="partner", event="start", to_address="b@example.com", subject="sent", status="sent",
                      tries=1, created_at=o.clock.t - timedelta(hours=1)),
        ])
        s.add_all([HeldNumber(number="+17245550901", carrier="htc"), HeldNumber(number="+17245550903", carrier="other")])
        s.commit()
    body = o.client.get("/platform/monitor", headers=auth("staff")).json()
    assert [(f["organization"], f["to"], f["audience"], f["reason"], f["tries"], f["exempt"]) for f in body["failed_mails"]] == [
        (None, "ops@photon.test", "staff", "Failed 5 times: HTTPStatusError", 5, True),
        ("Cedar Works", "tech@example.com", "partner", "Failed 5 times: ConnectError", 5, False)]
    assert body["stock"] == {"total": 2, "by_carrier": {"htc": 1, "other": 1}}
    assert body["alerts"] == {"mode": "off", "ops_email": False}
    for who in ("a-owner", "tech"):
        assert o.client.get("/platform/monitor", headers=auth(who)).status_code == 403
