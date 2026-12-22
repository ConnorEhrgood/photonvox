"""The monitoring pane's customer level through the API (docs/STEP5-PLAN.md §3.12, WP6), driven by the real monitor (the rig of
tests/api/test_monitor_collector.py: a scripted vox-agent and a fake clock) and read back by the routes: the Dashboard's Phones card, its open
problems and sources (GET /tenants/{id}/dashboard), the nav badge's problems (GET /tenants/{id}/problems), and the suite's home line
(GET /v1/summary, validated against photonid's contract). And who sees what: another organization's people nothing, a person limited to some
sites only theirs, a plain user nothing of the pane (the phone system's own state only, on the summary), staff rows never; an answer built
from the snapshot never reads the engine."""
from __future__ import annotations

import uuid
from contextlib import contextmanager, nullcontext

import jsonschema
import pytest
from sqlalchemy import update

from app.db import SystemSession
from app.engine.agent import AgentTimeout
from app.models import GdmsConnection, MonitorProblem
from app.monitor import pane, reads, rules
from app.routes import dashboard as route
from app.routes import platform, summary
from tests.api.conftest import auth, pull
from tests.api.test_monitor_collector import (counted, engine_db, everyone_a, live, office, problems, reg, rig, status,  # noqa: F401 - fixtures
                                              eid, at)
from tests.api.test_phone_system import built  # noqa: F401 - a fixture
from tests.api.test_summary import SCHEMA


class NoEngine:
    """The engine's database for "Right now": it cannot be reached (the page shows the rest); the agent is the monitor's fake."""

    @contextmanager
    def connect(self):
        raise ConnectionError("not in these tests")
        yield  # pragma: no cover

    def dispose(self):
        pass


@pytest.fixture()
def pane_rig(office, client, monkeypatch):
    """Cedar Works on the monitored engine, the routes reading the monitor's clock, and "Right now" from the same fake agent."""
    monkeypatch.setattr(reads, "clock", office.clock)
    client.app.dependency_overrides[platform.get_page_connect] = lambda: (lambda instance: nullcontext((NoEngine(), office.i1.fake)))
    office.client = client
    return office


def fresh():
    route._cache.clear()
    route._raw.clear()
    summary._cache.clear()


def board(o, who="a-admin", site=None):
    fresh()
    r = o.client.get(f"/tenants/{o.world.a}/dashboard" + (f"?site={site}" if site else ""), headers=auth(who))
    assert r.status_code == 200, r.text
    return r.json()


def line(o, who="a-admin", org=True):
    fresh()
    r = o.client.get("/v1/summary" + (f"?organization={o.world.a}" if org else ""), headers=auth(who))
    assert r.status_code == 200, r.text
    body = r.json()
    jsonschema.validate(body, SCHEMA)
    return body


def badge(o, who="a-admin"):
    r = o.client.get(f"/tenants/{o.world.a}/problems", headers=auth(who))
    assert r.status_code == 200, r.text
    return r.json()


def test_before_the_monitor_reads_the_phones_card_says_so(pane_rig):
    o = pane_rig
    p = board(o)
    assert p["published"] is True
    assert (p["phones"]["state"], p["phones"]["words"], p["phones"]["online"], p["phones"]["stale"]) == ("none", pane.NONE_WORDS, None, True)
    assert p["problems"] == [] and p["sources"] == {"engine": {"state": "none", "since": None, "as_of": None},
                                                     "gdms": {"state": "not_connected", "as_of": None}}
    body = line(o)
    assert (body["state"], body["summary"], body["sites"]) == ("ok", "Phone system up to date (version 1) · phones not monitored yet", [])
    assert badge(o) == {"problems": [], "open": 0}


def test_every_phone_working_then_a_cable_pull(pane_rig):
    o = pane_rig
    def script(s):
        o.i1.fake.lives["cedar.vox.test"] = live(*everyone_a(**({"101": None} if s >= 60 else {})),
                                                  *([reg("101", ping="unreachable")] if s == 60 else []))
    o.run(0, 45, script)
    p = board(o)
    ph = p["phones"]
    assert (ph["state"], ph["online"], ph["total"], ph["offline"], ph["no_phone"], ph["devices"]) == ("ok", 5, 5, [], 0, 5)
    assert [(s["name"], s["state"], s["online"], s["total"]) for s in ph["sites"]] == [("Annex", "ok", 2, 2), ("Main office", "ok", 3, 3)]
    assert p["problems"] == [] and p["sources"]["engine"] == {"state": "ok", "since": None, "as_of": "2026-12-14T15:00:45Z"}
    body = line(o)
    assert (body["state"], body["summary"]) == ("ok", "5 of 5 phones online")
    assert sorted((s["site_id"], s["state"], s["summary"]) for s in body["sites"]) == sorted([
        (o.world.a1, "ok", "3 of 3 phones online"), (o.world.a2, "ok", "2 of 2 phones online")])

    o.run(60, 75, script)
    p = board(o)
    ph = p["phones"]
    assert (ph["online"], ph["total"]) == (4, 5)
    [row] = ph["offline"]
    assert (row["extension"], row["name"], row["since"], row["verdict"], row["folded"]) == ("101", "Pat Pastor", "2026-12-14T15:01:00Z",
                                                                                             "offline", False)
    assert row["words"] == rules.OFFLINE_WORDS
    [t] = p["problems"]
    assert (t["kind"], t["whose"], t["since"], t["site_name"], t["words"]) == ("phone_offline", "phone", "2026-12-14T15:01:00Z", "Main office",
                                                                             "Pat Pastor (101) is offline: the phone, its cable or its power.")
    assert t["meanwhile"] == pane.PHONE_VOICEMAIL and t["acknowledged"] is None
    assert badge(o)["open"] == 1
    body = line(o)
    assert (body["state"], body["summary"]) == ("attention", "4 of 5 phones online")
    assert (o.world.a1, "attention", "2 of 3 phones online") in [(s["site_id"], s["state"], s["summary"]) for s in body["sites"]]


def test_a_site_outage_is_one_sentence_and_the_line_is_down(pane_rig):
    o = pane_rig
    def script(s):
        o.i1.fake.lives["cedar.vox.test"] = live(*(everyone_a(**{"101": None, "102": None, "103": None}) if s >= 60 else everyone_a()))
    o.run(0, 120, script)
    p = board(o)
    main = next(s for s in p["phones"]["sites"] if s["id"] == o.world.a1)
    assert (main["outage"], main["since"], main["online"], main["offline"]) == (True, "2026-12-14T15:01:00Z", 0, 3)
    assert main["words"] == "Main office lost its connection: all 3 phones went offline together. Usually the site's internet or power."
    assert {r["folded"] for r in p["phones"]["offline"]} == {True}            # told by the site's sentence, not one by one
    assert [(t["kind"], t["meanwhile"]) for t in p["problems"]] == [("site_offline", pane.SITE_VOICEMAIL)]
    body = line(o)
    assert (body["state"], body["summary"]) == ("down", "2 of 5 phones online · Main office lost its connection")
    assert (o.world.a1, "down", "Lost its connection · 0 of 3 phones online") in [(s["site_id"], s["state"], s["summary"]) for s in body["sites"]]
    # the site alone
    site = board(o, site="cw-main")
    assert [s["id"] for s in site["phones"]["sites"]] == [o.world.a1] and (site["phones"]["online"], site["phones"]["total"]) == (0, 3)
    annex = board(o, site="cw-annex")
    assert annex["problems"] == [] and (annex["phones"]["online"], annex["phones"]["total"]) == (2, 2)


def test_the_engine_reporting_itself_broken_reads_as_photons_problem(pane_rig):
    o = pane_rig
    def script(s):
        o.i1.fake.answer = status("DOWN" if s >= 60 else "RUNNING")
        o.i1.fake.lives["cedar.vox.test"] = live(*([] if s >= 60 else everyone_a()))
    o.run(0, 105, script)
    p = board(o)
    assert (p["phones"]["state"], p["phones"]["words"], p["phones"]["since"]) == ("engine_down", rules.CUSTOMER_ENGINE_WORDS, "2026-12-14T15:01:00Z")
    assert p["phones"]["offline"] == [] and p["phones"]["online"] is None
    assert p["problems"] == []                          # staff's at once; the organization's once the trouble has lasted ENGINE_GRACE_S
    body = line(o)
    assert (body["state"], body["summary"], body["sites"]) == ("down", rules.CUSTOMER_ENGINE_WORDS, [])
    o.run(120, 360, script)
    [t] = board(o)["problems"]
    assert (t["kind"], t["whose"], t["site"], t["words"]) == ("engine_down", "photon", None, rules.CUSTOMER_ENGINE_WORDS)


def test_a_freeswitch_restart_reads_reconnecting_and_alarms_no_one(pane_rig):
    """§3.1's restart row (the 2026-12-11 replay, small): FreeSWITCH restarts (its uptime goes down) and the main office's phones take a
    while to register again. Inside ENGINE_GRACE_S they read "being checked" with "The phone engine restarted; phones are reconnecting.",
    never offline: no problem, no red "0 of N", and the suite's line is `unknown`, never `ok`, while they are."""
    o = pane_rig
    def script(s):
        o.i1.fake.answer = status(uptime=864000 + s if s < 60 else s - 55)
        o.i1.fake.lives["cedar.vox.test"] = live(*(everyone_a(**{"101": None, "102": None, "103": None}) if 60 <= s < 105 else everyone_a()))
    o.run(0, 90, script)
    p = board(o)
    ph = p["phones"]
    assert (ph["state"], ph["online"], ph["total"], ph["unknown"], ph["offline"]) == ("ok", 2, 5, 3, [])
    assert ph["checking"] == {"reason": "restarted", "words": rules.RESTART_WORDS, "since": "2026-12-14T15:00:55Z"}
    assert p["problems"] == [] and badge(o)["open"] == 0
    body = line(o)
    assert (body["state"], body["summary"]) == ("unknown", "2 of 5 phones online · 3 being checked · the phone engine restarted")
    assert (o.world.a1, "unknown", "Checking the phones") in [(s["site_id"], s["state"], s["summary"]) for s in body["sites"]]
    site = o.client.get(f"/tenants/{o.world.a}/dashboard/phones?site=cw-main", headers=auth("a-admin")).json()
    assert site["phones"]["checking"]["words"] == rules.RESTART_WORDS
    # every phone back inside the grace: the rules still hold the sites, but the line and the card say what the phones read
    o.run(105, 135, script)
    ph = board(o)["phones"]
    assert (ph["online"], ph["unknown"], ph["checking"]) == (5, 0, None)
    body = line(o)
    assert (body["state"], body["summary"]) == ("ok", "5 of 5 phones online")
    assert {s["state"] for s in body["sites"]} == {"ok"}
    assert [p.kind for p in problems(open_only=False) if p.audience == "customer"] == []


def test_a_desk_phone_offline_whose_user_has_the_app_rings_the_app_meanwhile(pane_rig):
    """The offline row says the PhotonVox app is still connected; what callers get meanwhile agrees (A1's `ring` is everywhere)."""
    o = pane_rig
    app = reg("101", ua="PhotonVox-Gateway/0.2.0 device=6a9e2f14-3b7c-4d18-a5e0-0000000000b0", profile="apps")
    def script(s):
        o.i1.fake.lives["cedar.vox.test"] = live(*everyone_a(**({"101": None} if s >= 60 else {})), app)
    o.run(0, 90, script)
    p = board(o)
    [row] = p["phones"]["offline"]
    assert row["words"] == rules.OFFLINE_WORDS + " The PhotonVox app is still connected."
    [t] = p["problems"]
    assert (t["kind"], t["meanwhile"]) == ("phone_offline", pane.PHONE_APP_VOICEMAIL)


def test_the_site_homes_card_is_the_snapshot_alone(pane_rig):
    """GET /tenants/{id}/dashboard/phones: the Phones card, the problems and the sources for a site home's status card, never the engine
    (§3.12: an answer built from snapshots never reads it), kept to the person's sites."""
    o = pane_rig
    def script(s):
        o.i1.fake.lives["cedar.vox.test"] = live(*everyone_a(**({"200": None} if s >= 60 else {})))
    o.run(0, 90, script)
    def refuse(_instance):
        raise AssertionError("the engine was read")
    o.client.app.dependency_overrides[platform.get_page_connect] = lambda: refuse
    r = o.client.get(f"/tenants/{o.world.a}/dashboard/phones?site=cw-annex", headers=auth("a-admin"))
    assert r.status_code == 200, r.text
    body = r.json()
    assert (body["published"], body["site"], body["timezone"]) == (True, o.world.a2, "America/New_York")
    assert [s["id"] for s in body["phones"]["sites"]] == [o.world.a2] and (body["phones"]["online"], body["phones"]["total"]) == (1, 2)
    assert [t["site"] for t in body["problems"]] == [o.world.a2] and body["sources"]["engine"]["state"] == "ok"
    whole = o.client.get(f"/tenants/{o.world.a}/dashboard/phones", headers=auth("a-owner")).json()
    assert (whole["site"], whole["phones"]["total"]) == (None, 5)
    assert o.client.get(f"/tenants/{o.world.a}/dashboard/phones?site=cw-annex", headers=auth("a-admin-s1")).status_code == 404
    assert o.client.get(f"/tenants/{o.world.a}/dashboard/phones", headers=auth("a-user")).status_code == 403
    assert o.client.get(f"/tenants/{o.world.a}/dashboard/phones", headers=auth("b-owner")).status_code == 404


def test_the_site_homes_card_before_the_phone_system_runs(client, world, built):
    assert client.get(f"/tenants/{world.a}/dashboard/phones", headers=auth("a-admin")).json() == {"published": False, "site": None}
    assert client.get(f"/tenants/{world.b}/dashboard/phones", headers=auth("b-owner")).json()["detail"]["code"] == "no_phone_system"


def test_gdms_connected_is_never_said_not_connected(pane_rig):
    """Step 4 keeps Photon's GDMS account (gdms_connection). The monitor does not read GDMS yet, so the card says it is connected, never
    "not connected yet"."""
    o = pane_rig
    o.run(0, 30)
    assert board(o)["sources"]["gdms"] == {"state": "not_connected", "as_of": None}
    with SystemSession() as s:
        s.add(GdmsConnection(host="gdms.test", client_id="c", client_secret_sealed="x", username="u", password_hash_sealed="x"))
        s.commit()
    assert board(o)["sources"]["gdms"] == {"state": "connected", "as_of": None}


def test_a_silent_agent_is_we_cant_see_and_no_customer_problem(pane_rig):
    o = pane_rig
    def script(s):
        if s >= 60:
            o.i1.fake.answer = AgentTimeout("no answer")
            o.i1.fake.lives["cedar.vox.test"] = AgentTimeout("no answer")
    o.run(0, 300, script)
    p = board(o)
    assert (p["phones"]["state"], p["phones"]["words"], p["phones"]["since"]) == ("blind", pane.BLIND_WORDS, "2026-12-14T15:01:00Z")
    assert p["problems"] == [] and badge(o) == {"problems": [], "open": 0}   # monitoring_blind is staff's alone
    body = line(o)
    assert (body["state"], body["summary"]) == ("unknown", "Phone system up to date (version 1) · we can't see the phones right now")


def test_a_snapshot_the_monitor_stopped_writing_is_stale(pane_rig):
    o = pane_rig
    o.run(0, 45)
    o.clock.t = at(45 + pane.SNAPSHOT_STALE_S + 1)           # the monitor stopped
    p = board(o)
    assert (p["phones"]["state"], p["phones"]["stale"], p["phones"]["since"]) == ("stale", True, "2026-12-14T15:00:45Z")
    assert p["phones"]["online"] is None and p["phones"]["total"] == 5
    assert line(o)["summary"] == "Phone system up to date (version 1) · phone status isn't available right now"


def test_extensions_without_a_phone_and_the_app(pane_rig):
    """Hickory's "7 of 10" becomes "N of N online · extensions without a phone": an extension no phone has used is never offline; the app
    never makes a phone online and is counted on its own."""
    o = pane_rig
    app = reg("103", ua="PhotonVox-Gateway/0.2.0 device=6a9e2f14-3b7c-4d18-a5e0-0000000000b0", profile="apps")
    o.i1.fake.lives["cedar.vox.test"] = live(*everyone_a(**{"103": None, "200": None}), app)
    o.run(0, 30)
    ph = board(o)["phones"]
    assert (ph["online"], ph["total"], ph["no_phone"], ph["app_only"], ph["apps"], ph["offline"]) == (3, 3, 2, 1, 1, [])
    assert line(o)["summary"] == "3 of 3 phones online"


def test_who_sees_what(pane_rig):
    o = pane_rig
    def script(s):
        o.i1.fake.lives["cedar.vox.test"] = live(*everyone_a(**({"101": None, "200": None} if s >= 60 else {})))
    o.run(0, 120, script)
    # another organization's people, strangers: nothing
    for who in ("b-owner", "stranger"):
        assert o.client.get(f"/tenants/{o.world.a}/problems", headers=auth(who)).status_code == 404, who
        assert o.client.get(f"/v1/summary?organization={o.world.a}", headers=auth(who)).status_code == 403, who
    # a plain user: not the pane (the API refuses it; the web shows NotForYou), and on the summary the phone system's own state only
    assert o.client.get(f"/tenants/{o.world.a}/problems", headers=auth("a-user")).status_code == 403
    assert o.client.get(f"/tenants/{o.world.a}/dashboard", headers=auth("a-user")).status_code == 403
    body = line(o, "a-user")
    assert (body["state"], body["summary"], body["sites"]) == ("ok", "Phone system up to date (version 1)", [])
    assert line(o, "a-user", org=False)["summary"] == "1 phone system up to date across 1 organization"
    # a person limited to the main office: its phones and problems only, on every route
    s1 = board(o, "a-admin-s1")
    assert [s["id"] for s in s1["phones"]["sites"]] == [o.world.a1] and (s1["phones"]["online"], s1["phones"]["total"]) == (2, 3)
    assert [t["site"] for t in s1["problems"]] == [o.world.a1]
    assert [t["site"] for t in badge(o, "a-admin-s1")["problems"]] == [o.world.a1]
    mine = line(o, "a-admin-s1")
    assert mine["summary"] == "2 of 3 phones online" and [s["site_id"] for s in mine["sites"]] == [o.world.a1]
    assert line(o, "a-admin-s1", org=False)["summary"] == "1 of 1 phone systems need attention · 2 of 3 phones online across 1 organization"
    assert o.client.get(f"/tenants/{o.world.a}/dashboard?site=cw-annex", headers=auth("a-admin-s1")).status_code == 404
    # the whole organization
    everyone = board(o, "a-owner")
    assert sorted(t["site"] for t in everyone["problems"]) == sorted([o.world.a1, o.world.a2]) and badge(o, "a-owner")["open"] == 2
    assert line(o, "tech", org=False)["summary"] == "1 of 1 phone systems need attention · 3 of 5 phones online across 2 organizations"



def test_the_line_across_organizations_follows_a_grant_revoked_narrowed_or_lowered_at_once(pane_rig, fake):
    """/v1/summary's line across organizations is cached 30 s per person, but never past a change in what they may see (STEP5-PLAN WP11,
    the cache keyed as WP9 keyed /monitor/customers'): a grant revoked, narrowed to some sites or lowered to a plain user's is the next
    answer's. Before, it was keyed on the person alone, so for up to 30 s a revoked technician still heard of the organization and a
    narrowed admin of sites no longer theirs. A person whose reach did not change is still answered from the cache."""
    o = pane_rig
    w = o.world

    def across(who):
        r = o.client.get("/v1/summary", headers=auth(who))
        assert r.status_code == 200, r.text
        body = r.json()
        jsonschema.validate(body, SCHEMA)
        return body["summary"]
    o.run(0, 45)
    fresh()
    assert across("tech") == "5 of 5 phones online across 2 organizations"     # Cedar Works (monitored) and Birch Co (no phone system)
    assert across("a-admin") == "5 of 5 phones online across 1 organization"
    assert across("a-admin-s1") == "3 of 3 phones online across 1 organization"
    assert across("a-owner") == "5 of 5 phones online across 1 organization"
    fake.revoke(w.people["tech"], w.a)
    fake.grant(w.people["a-admin"], w.a, "admin", [w.a1])
    fake.grant(w.people["a-admin-s1"], w.a, "user", [w.a1])
    assert pull(fake).ok
    # within CACHE_S of the answers above
    assert across("tech") == "No phone systems yet across 1 organization"
    assert across("a-admin") == "3 of 3 phones online across 1 organization"
    assert across("a-admin-s1") == "1 phone system up to date across 1 organization"

    def pulled(s):                                                            # a cable pull at 101, as in the test above
        o.i1.fake.lives["cedar.vox.test"] = live(*everyone_a(**{"101": None}), *([reg("101", ping="unreachable")] if s == 60 else []))
    o.run(60, 75, pulled)
    assert across("a-owner") == "5 of 5 phones online across 1 organization", "the owner's reach did not change: still the cached answer"
    fresh()
    assert across("a-owner") == "1 of 1 phone systems need attention · 4 of 5 phones online across 1 organization"


def test_staff_rows_never_reach_the_customer(pane_rig):
    o = pane_rig
    o.run(0, 30)
    with SystemSession() as s:
        s.add(MonitorProblem(kind="engine_down", subject=f"instance:{o.i1.id}", severity="error", whose="photon", audience="staff",
                             words="The engine reports itself broken: profile internal not running.", instance_id=o.i1.id,
                             since=at(0), opened_at=at(0), last_seen_at=at(30)))
        s.add(MonitorProblem(kind="monitoring_blind", subject=f"system:{o.a.id}", severity="error", whose="photon", audience="staff",
                             tenant_id=uuid.UUID(o.world.a), words="PhotonVox can't read this phone system.", instance_id=o.i1.id,
                             since=at(0), opened_at=at(0), last_seen_at=at(30)))
        s.commit()
    for who in ("a-owner", "tech", "a-admin"):
        assert board(o, who)["problems"] == [] and badge(o, who) == {"problems": [], "open": 0}, who
        assert board(o, who)["phones"]["state"] == "ok"
    assert line(o)["state"] == "ok"


def test_an_acknowledgement_shows_who_made_it(pane_rig):
    o = pane_rig
    def script(s):
        o.i1.fake.lives["cedar.vox.test"] = live(*everyone_a(**({"101": None} if s >= 60 else {})))
    o.run(0, 90, script)
    with SystemSession() as s:
        s.execute(update(MonitorProblem).where(MonitorProblem.subject == f"endpoint:{eid(o.a, 'pastor')}").values(
            acknowledged_at=at(90), acknowledged_by=o.world.pid("a-admin"), note="Pat is on vacation"))
        s.commit()
    [t] = board(o)["problems"]
    assert t["acknowledged"] == {"at": "2026-12-14T15:01:30Z", "by": "A Admin", "note": "Pat is on vacation"}


def test_the_dashboards_shared_answer_carries_each_persons_own_actions(pane_rig, fake):
    """The ten-second cache is shared by everyone who sees the same sites; what each may do about a problem is not (WP7): a whole-organization
    admin may acknowledge the engine's problem, an admin limited to both sites may not, whichever of them asked first."""
    from tests.api.conftest import pull
    o = pane_rig
    w = o.world
    fake.grant(fake.add_person("a-admin-both", name="Both Sites"), w.a, "admin", [w.a1, w.a2])
    assert pull(fake).ok
    o.run(0, 45)
    with SystemSession() as s:
        s.add(MonitorProblem(id=uuid.uuid4(), kind="engine_down", subject=f"engine:{o.i1.id}:{w.a}", audience="customer", whose="photon",
                             severity="error", words="Photon's phone engine isn't working right. Photon is on it.", tenant_id=uuid.UUID(w.a),
                             instance_id=o.i1.id, since=o.clock.t))
        s.commit()
    for first, second in (("a-admin", "a-admin-both"), ("a-admin-both", "a-admin")):
        fresh()
        answers = {who: o.client.get(f"/tenants/{w.a}/dashboard", headers=auth(who)).json()["problems"] for who in (first, second)}
        assert [t["actions"] for t in answers["a-admin"]] == [["acknowledge"]], first
        assert [t["actions"] for t in answers["a-admin-both"]] == [[]], first
        assert badge(o, "a-admin-both")["problems"][0]["actions"] == []


def test_the_snapshot_routes_never_read_the_engine(pane_rig):
    """§3.12: an answer built from snapshots never reads the engine (the Dashboard's "Right now" is the one request-time read)."""
    o = pane_rig
    o.run(0, 30)
    def refuse(_instance):
        raise AssertionError("the engine was read")
    o.client.app.dependency_overrides[platform.get_page_connect] = lambda: refuse
    fresh()
    assert badge(o)["open"] == 0
    assert line(o)["summary"] == "5 of 5 phones online" and line(o, org=False)["state"] == "ok"
    assert o.client.get(f"/tenants/{o.world.a}/dashboard/phones", headers=auth("a-admin")).json()["phones"]["online"] == 5


def test_the_badge_reads_the_problems_alone(pane_rig, monkeypatch):
    """The nav badge is asked on every page: the open problems only, never the phones' rows nor the engine's state."""
    o = pane_rig
    def script(s):
        o.i1.fake.lives["cedar.vox.test"] = live(*everyone_a(**({"101": None} if s >= 60 else {})))
    o.run(0, 90, script)
    def whole(*_a, **_k):
        raise AssertionError("the badge read the whole snapshot")
    monkeypatch.setattr(reads, "stored", whole)
    body = badge(o)
    assert body["open"] == 1 and [t["kind"] for t in body["problems"]] == ["phone_offline"]


def test_an_organization_without_a_phone_system_has_no_problems(client, world):
    assert client.get(f"/tenants/{world.b}/problems", headers=auth("b-owner")).json() == {"problems": [], "open": 0}
