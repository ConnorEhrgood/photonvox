"""The monitoring pane's extension and phone level through the API (docs/STEP5-PLAN.md §3.12, WP8), driven by the real monitor (the rig of
tests/api/test_monitor_collector.py: a scripted vox-agent and a fake clock) and read back by the routes (app/routes/extensions.py): the
Phones page's rows (GET /tenants/{id}/phones/ext), one extension's page (GET …/phones/ext/{extension}), Check now (POST …/check) and the
expectation (PUT …/expect). Two sources: the phone system through the monitor, Grandstream through Step 4's phone records. And who sees
what: another organization's people nothing, a person limited to some sites only theirs, a plain user nothing; staff rows never; nothing
but Check now reads the engine, and Check now changes nothing stored."""
from __future__ import annotations

import uuid

import pytest
from sqlalchemy import func, select, update

from app.db import SystemSession
from app.engine.agent import AgentTimeout
from app.models import AuditLog, EndpointSetting, EndpointStatus, GdmsConnection, MonitorProblem, Phone, PhoneSystem, StatusEvent
from app.monitor import pane, phone_level, rules
from app.routes import extensions as route
from tests.api.conftest import auth
from tests.api.test_monitor_collector import at, eid, everyone_a, live, problems, reg
from tests.api.test_monitor_collector import counted, engine_db, office, rig  # noqa: F401 - fixtures
from tests.api.test_monitor_pane_api import board, fresh, pane_rig  # noqa: F401 - a fixture

APP_UA = "PhotonVox-Gateway/0.4.0 device=0a1b2c3d-0000-4000-8000-000000000001"
DOMAIN = "cedar.vox.test"


@pytest.fixture(autouse=True)
def throttle():
    route.check_throttle.hits.clear()
    yield
    route.check_throttle.hits.clear()


def listing(o, who="a-admin", site=None, code=200):
    fresh()
    r = o.client.get(f"/tenants/{o.world.a}/phones/ext" + (f"?site={site}" if site else ""), headers=auth(who))
    assert r.status_code == code, r.text
    return r.json()


def page(o, number, who="a-admin", code=200):
    r = o.client.get(f"/tenants/{o.world.a}/phones/ext/{number}", headers=auth(who))
    assert r.status_code == code, r.text
    return r.json()


def check(o, number, who="a-admin", code=200):
    r = o.client.post(f"/tenants/{o.world.a}/phones/ext/{number}/check", headers=auth(who))
    assert r.status_code == code, r.text
    return r.json()


def expect(o, number, value, who="a-admin", code=200):
    r = o.client.put(f"/tenants/{o.world.a}/phones/ext/{number}/expect", json={"expect": value}, headers=auth(who))
    assert r.status_code == code, r.text
    return r.json()


def rows_of(body):
    return {r["extension"]: r for r in body["rows"]}


def gdms_connected():
    with SystemSession() as s:
        s.add(GdmsConnection(host="gdms.test", client_id="c", client_secret_sealed="x", username="u", password_hash_sealed="x"))
        s.commit()


def desk_phone(o, user, status="online", state="ready", checked=0, mac="000B82ED16CF", site=None):
    with SystemSession() as s:
        p = Phone(tenant_id=uuid.UUID(o.world.a), site_id=uuid.UUID(site or o.world.a1), phone_system_id=o.a.id, mac=mac, serial="20EYZK0JA0" + mac[-6:],
                  model="GRP2602G", user_key=user, extension=None, state=state, gdms={"status": status, "firmware": "1.0.5.15"},
                  gdms_checked_at=at(checked) if checked is not None else None)
        s.add(p)
        s.commit()
        return p.id


# ---- the Phones page ----

def test_before_the_monitor_reads_every_extension_says_its_status_isnt_available_yet(pane_rig):
    o = pane_rig
    body = listing(o)
    assert (body["published"], body["site"], body["timezone"]) == (True, None, "America/New_York")
    assert [s["slug"] for s in body["sites"]] == ["cw-annex", "cw-main"]
    assert sorted(r["extension"] for r in body["rows"]) == ["101", "102", "103", "150", "200"]
    assert {(r["verdict"]["code"], r["verdict"]["words"], r["listed"]) for r in body["rows"]} == {("unknown", pane.NONE_WORDS, False)}
    assert body["sources"] == {"engine": {"state": "none", "since": None, "as_of": None}, "gdms": {"state": "not_connected", "as_of": None}}
    assert {r["gdms"]["words"] for r in body["rows"]} == {"Not connected yet"}
    assert (body["summary"]["state"], body["summary"]["online"], body["summary"]["offline"]) == ("none", None, None)


def test_every_extension_with_its_two_sources_and_a_cable_pull_comes_first(pane_rig):
    o = pane_rig

    def script(s):
        o.i1.fake.lives[DOMAIN] = live(*everyone_a(**({"101": None} if s >= 60 else {})),
                                       *([reg("101", ping="unreachable")] if s == 60 else []))
    o.run(0, 45, script)
    body = listing(o)
    rows = rows_of(body)
    assert {(r["verdict"]["code"], r["verdict"]["tone"]) for r in body["rows"]} == {("working", "good")}
    assert [r["extension"] for r in body["rows"]] == ["101", "102", "103", "150", "200"]          # all alike: by extension
    assert rows["101"]["engine"] == {"registered": True, "words": "Registered", "devices": [{"class": "desk", "name": "Grandstream GXP2170"}]}
    door = rows["150"]
    assert (door["kind"], door["name"], door["site_name"], door["engine"]["devices"]) == (
        "door", "Side gate", "Annex", [{"class": "door", "name": "Grandstream GDS3710"}])
    assert (body["summary"]["online"], body["summary"]["total"], body["summary"]["offline"]) == (5, 5, 0)
    assert body["sources"]["engine"] == {"state": "ok", "since": None, "as_of": "2026-12-14T15:00:45Z"}

    o.run(60, 75, script)
    body = listing(o)
    first = body["rows"][0]
    assert (first["extension"], first["verdict"]["code"], first["verdict"]["tone"], first["verdict"]["since"]) == (
        "101", "offline", "error", "2026-12-14T15:01:00Z")
    assert first["verdict"]["words"] == rules.OFFLINE_WORDS and first["engine"]["registered"] is False
    assert (body["summary"]["online"], body["summary"]["offline"]) == (4, 1)
    # one site only, by its slug or id; a site that is not the person's is "not found"
    annex = listing(o, site="cw-annex")
    assert (annex["site"], [r["extension"] for r in annex["rows"]]) == (o.world.a2, ["150", "200"])
    assert listing(o, site=o.world.a2)["site"] == o.world.a2
    listing(o, site="nowhere", code=404)


def test_the_app_is_listed_beside_the_desk_phone_and_never_counts_as_one(pane_rig):
    o = pane_rig
    o.i1.fake.lives[DOMAIN] = live(*everyone_a(**{"103": None}), reg("102", APP_UA, profile="apps"), reg("103", APP_UA, profile="apps"),
                                   reg("200", "Zoiper rv5.6.1"))
    o.run(0, 30)
    rows = rows_of(listing(o))
    assert rows["102"]["engine"]["devices"] == [{"class": "desk", "name": "Grandstream GXP2170"}, {"class": "app", "name": "PhotonVox app"}]
    assert rows["102"]["verdict"]["code"] == "working"
    assert (rows["103"]["verdict"]["code"], rows["103"]["verdict"]["words"], rows["103"]["engine"]["registered"]) == (
        "app_only", "Only the PhotonVox app is connected.", False)
    assert [d["class"] for d in rows["200"]["engine"]["devices"]] == ["desk", "soft"]
    p = page(o, "102")
    assert [d["name"] for d in p["devices"]] == ["Grandstream GXP2170"]
    assert [(d["class"], d["name"], d["profile"], d["ping"]) for d in p["app_devices"]] == [("app", "PhotonVox app", "apps", phone_level.NOT_PINGED)]
    assert p["offline_calls"]["words"] == phone_level.CALLS_APP_VOICEMAIL          # the app rings while the desk phone is offline


def stamp(*ids, at_s):
    """Step 4's GDMS read of these phones, at this time."""
    with SystemSession() as s:
        s.execute(update(Phone).where(Phone.id.in_(ids)).values(gdms_checked_at=at(at_s)))
        s.commit()


def test_grandstream_is_the_second_source_once_photons_account_is_connected(pane_rig):
    o = pane_rig
    settle = phone_level.GDMS_SETTLE_S

    def script(s):
        o.i1.fake.lives[DOMAIN] = live(*everyone_a(**({"102": None} if s >= 60 else {})))
    o.run(0, 30, script)
    gdms_connected()
    pastor = desk_phone(o, "pastor", status="offline")                 # 101: GDMS's cloud can't reach it, read as the engine first saw it
    office_phone = desk_phone(o, "office", status="online", mac="000B82A1B2C3")
    desk_phone(o, "youth", state="enrolling", mac="000B82000003", checked=None)
    desk_phone(o, "annex", status="online", mac="000B82000004", checked=-phone_level.GDMS_STALE_S - 60, site=o.world.a2)
    body = listing(o)
    assert body["sources"]["gdms"] == {"state": "connected", "as_of": None}
    rows = rows_of(body)
    # read as the phone came up (a boot): it says nothing of now, so the engine's word alone, and the column says when GDMS read it
    assert (rows["101"]["verdict"]["code"], rows["101"]["verdict"]["tone"]) == ("working", "good")
    assert (rows["101"]["gdms"]["state"], rows["101"]["gdms"]["since"]) == ("earlier", "2026-12-14T15:00:00Z")
    assert (rows["103"]["gdms"]["state"], rows["103"]["verdict"]["code"]) == ("adding", "working")
    assert (rows["200"]["gdms"]["state"], rows["200"]["gdms"]["since"], rows["200"]["verdict"]["tone"]) == ("stale", "2026-12-14T14:44:00Z", "good")
    assert rows["150"]["gdms"]["state"] == "no_phone"                                  # a door station: never one of Step 4's phones

    # 102's cable is pulled at 15:01:00. GDMS read it online before, and again 15 s after, sooner than GDMS notices a phone gone: the
    # engine's word, as on the Dashboard, never a setup problem
    o.run(45, 75, script)
    for read in (30, 75):
        stamp(office_phone, at_s=read)
        v = rows_of(listing(o))["102"]["verdict"]
        assert (v["code"], v["whose"], v["action"], v["words"]) == ("offline", "phone", None, rules.OFFLINE_WORDS)
        assert [(x["extension"], x["verdict"]) for x in board(o)["phones"]["offline"]] == [("102", "offline")]
        assert page(o, "102")["verdict"]["code"] == "offline"

    # once the drop has settled, GDMS still says 102 is on: it can't sign in (a setup problem), not a pulled cable; and 101, which the
    # engine has had all along, is one GDMS's cloud can't reach
    o.run(90, 60 + settle + 15, script, step=30)
    stamp(office_phone, pastor, at_s=60 + settle)
    rows = rows_of(listing(o))
    v = rows["102"]["verdict"]
    assert (v["code"], v["whose"], v["action"], v["words"]) == ("config_problem", "config", "reprovision",
                                                                "The phone is on but can't sign in to the phone system.")
    assert (rows["101"]["verdict"]["code"], rows["101"]["verdict"]["tone"], rows["101"]["gdms"]["words"]) == ("working", "warning", "Offline")
    assert listing(o)["rows"][0]["extension"] == "102"                                  # the worst first
    p = page(o, "102")
    assert [(x["model"], x["mac"], x["words"], x["tone"]) for x in p["phones"]] == [("GRP2602G", "00:0B:82:A1:B2:C3", "Online", "good")]


def test_a_site_outage_is_the_sites_on_every_extension_whatever_gdms_read(pane_rig):
    """§3.1's 3 a.m. test with GDMS connected: the main office's internet fails at 15:01:00 and its three phones drop together. GDMS read
    them online before; later it still reads them online (the route to the phone system broken, not the internet). Never a setup problem
    per phone: the site's outage, as the Dashboard says it."""
    o = pane_rig

    def script(s):
        o.i1.fake.lives[DOMAIN] = live(*everyone_a(**({"101": None, "102": None, "103": None} if s >= 60 else {})))
    o.run(0, 45, script)
    gdms_connected()
    ids = [desk_phone(o, u, status="online", checked=30, mac=f"000B82{i:06d}") for i, u in enumerate(("pastor", "office", "youth"))]
    o.run(60, 120, script)
    main = {k: r for k, r in rows_of(listing(o, site="cw-main")).items()}
    assert {(k, r["verdict"]["code"], r["verdict"]["whose"]) for k, r in main.items()} == {
        ("101", "site_offline", "site"), ("102", "site_offline", "site"), ("103", "site_offline", "site")}
    card = board(o, site="cw-main")["phones"]
    assert {(x["extension"], x["verdict"]) for x in card["offline"]} == {(k, r["verdict"]["code"]) for k, r in main.items()}
    assert page(o, "101")["verdict"]["code"] == "site_offline"
    o.run(150, 60 + phone_level.GDMS_SETTLE_S + 30, script, step=30)
    stamp(*ids, at_s=60 + phone_level.GDMS_SETTLE_S + 30)
    assert {r["verdict"]["code"] for r in listing(o, site="cw-main")["rows"]} == {"site_offline"}


def test_a_phone_left_at_another_site_is_on_neither_page(pane_rig):
    """Step 4 adds a phone on a user at the user's own site. One whose site no longer matches (its user moved) is not the extension's, on
    the Phones page's row or on the extension's own page; Step 4's list keeps it at its site."""
    o = pane_rig
    o.run(0, 30)
    gdms_connected()
    moved = desk_phone(o, "pastor", status="online", site=o.world.a2)
    row = rows_of(listing(o))["101"]
    p = page(o, "101")
    assert (row["gdms"]["state"], p["gdms"]["state"], p["phones"]) == ("no_phone", "no_phone", [])
    assert row["verdict"] == p["verdict"]
    assert [x["id"] for x in o.client.get(f"/tenants/{o.world.a}/phones", headers=auth("a-admin")).json()] == [str(moved)]


# ---- one extension's page ----

def test_an_extensions_page_has_its_devices_history_problems_and_what_may_be_done(pane_rig):
    o = pane_rig

    def script(s):
        o.i1.fake.lives[DOMAIN] = live(*everyone_a(**({"101": None} if s >= 60 else {})),
                                       *([reg("101", ping="unreachable")] if s == 60 else []))
    o.run(0, 75, script)
    p = page(o, "101")
    assert (p["extension"], p["name"], p["kind"], p["site"]["slug"], p["listed"], p["state"], p["reason"]) == (
        "101", "Pat Pastor", "user", "cw-main", True, "offline", "absent")          # unreachable at 15:01:00, gone at 15:01:15
    assert (p["verdict"]["code"], p["state_since"], p["first_seen_at"], p["last_seen_at"]) == (
        "offline", "2026-12-14T15:01:00Z", "2026-12-14T15:00:00Z", "2026-12-14T15:01:00Z")
    assert [e["words"] for e in p["events"]] == ["Offline: not answering pings", "Working"]          # the newest first
    [t] = p["problems"]
    assert (t["kind"], t["meanwhile"], t["actions"]) == ("phone_offline", pane.PHONE_VOICEMAIL, ["acknowledge", "snooze"])
    acts = {a["key"]: a for a in p["actions"]}
    assert [k for k, a in acts.items() if a["available"]] == ["check", "expect", "acknowledge", "unreachable"]
    assert {(k, acts[k]["why"]) for k in ("reboot", "reprovision", "factory_reset", "move")} == {
        ("reboot", rules.NEEDS_GDMS), ("reprovision", rules.NEEDS_GDMS), ("factory_reset", rules.NEEDS_GDMS), ("move", rules.NEEDS_ENROLLMENT)}
    assert p["offline_calls"] == {"setting": "voicemail", "voicemail": True, "words": phone_level.CALLS_VOICEMAIL}
    assert (p["expect"]["value"], p["expect"]["monitored"], p["devices"], p["phones"]) == ("auto", True, [], [])
    assert p["sources"]["engine"]["state"] == "ok"
    # the door station: no voicemail, nowhere for calls to go, no phone to move
    door = page(o, "150")
    assert (door["kind"], door["offline_calls"], door["problems"]) == ("door", None, [])
    assert [(d["class"], d["name"], d["firmware"], d["ping"], d["expires_s"]) for d in door["devices"]] == [
        ("door", "Grandstream GDS3710", "1.0.11.13", "Answers pings", 300)]
    assert {a["key"] for a in door["actions"]} == {"check", "expect", "acknowledge", "reboot", "reprovision", "factory_reset"}


def test_an_extensions_page_keeps_to_the_persons_sites_and_shows_no_staff_row(pane_rig):
    o = pane_rig
    o.run(0, 30)
    page(o, "999", code=404)
    page(o, "10a", code=422)
    assert page(o, "101", who="a-admin-s1")["extension"] == "101"
    assert page(o, "200", who="a-admin-s1", code=404)["detail"]["code"] == "no_extension"
    assert page(o, "200", who="tech")["extension"] == "200"                    # the partner's technician
    page(o, "101", who="a-user", code=403)
    page(o, "101", who="b-owner", code=404)
    page(o, "101", who="stranger", code=404)
    listing(o, who="a-user", code=403)
    assert [r["extension"] for r in listing(o, who="a-admin-s1")["rows"]] == ["101", "102", "103"]
    # a staff row (the engine's own) about this extension's site is never shown
    with SystemSession() as s:
        s.add(MonitorProblem(kind="phone_offline", subject=f"endpoint:{eid(o.a, 'pastor')}", severity="error", whose="phone", audience="staff",
                             words="staff only", tenant_id=uuid.UUID(o.world.a), site_id=uuid.UUID(o.world.a1), instance_id=o.i1.id))
        s.commit()
    assert page(o, "101")["problems"] == []


def test_the_history_shows_the_last_fifty_changes(pane_rig):
    o = pane_rig
    o.run(0, 15)
    with SystemSession() as s:
        for i in range(60):
            s.add(StatusEvent(at=at(100 + i), tenant_id=uuid.UUID(o.world.a), site_id=uuid.UUID(o.world.a1), subject_type="endpoint",
                              subject_id=eid(o.a, "pastor"), from_state="working", to_state="unknown" if i % 2 else "working",
                              detail="stale" if i % 2 else None))
        s.commit()
    events = page(o, "101")["events"]
    assert len(events) == phone_level.EVENTS_MAX == 50
    assert (events[0]["at"], events[0]["words"], events[1]["words"]) == ("2026-12-14T15:02:39Z", "Being checked: no fresh read", "Working")


def test_a_phone_system_not_published_yet_has_no_extensions(pane_rig):
    o = pane_rig
    with SystemSession() as s:
        s.execute(update(PhoneSystem).where(PhoneSystem.id == o.a.id).values(published_version=None))
        s.commit()
    assert listing(o) == {"published": False, "site": None, "sites": [
        {"id": o.world.a2, "slug": "cw-annex", "name": "Annex"}, {"id": o.world.a1, "slug": "cw-main", "name": "Main office"}]}
    assert page(o, "101", code=404)["detail"]["code"] == "not_published"
    r = o.client.get(f"/tenants/{o.world.b}/phones/ext", headers=auth("b-owner"))
    assert r.status_code == 404 and r.json()["detail"]["code"] == "no_phone_system"


# ---- Check now ----

def test_check_now_says_what_the_engine_says_and_changes_nothing_stored(pane_rig, counted):
    o = pane_rig
    o.run(0, 30)
    with SystemSession() as s:
        before = (s.execute(select(func.count()).select_from(StatusEvent)).scalar(), s.get(EndpointStatus, uuid.UUID(eid(o.a, "pastor"))).updated_at)
    o.i1.fake.lives[DOMAIN] = live(*everyone_a(**{"101": reg("101", ping="unreachable")}), reg("101", APP_UA, profile="apps"))
    asked, opened = len(o.i1.fake.asked), dict(counted.peak)
    out = check(o, "101")
    assert (out["ok"], out["state"], out["registered"], out["error"], out["at"]) == (True, "unreachable", False, None, "2026-12-14T15:00:30Z")
    assert out["words"] == phone_level.CHECK_WORDS["unreachable"] + phone_level.CHECK_APP_TOO
    assert [(d["class"], d["ping"]) for d in out["devices"]] == [("desk", "Not answering pings"), ("app", phone_level.NOT_PINGED)]
    assert o.i1.fake.asked[asked:] == [f"live {DOMAIN}"] and counted.peak == opened          # its agent once, its database never
    with SystemSession() as s:
        assert (s.execute(select(func.count()).select_from(StatusEvent)).scalar(),
                s.get(EndpointStatus, uuid.UUID(eid(o.a, "pastor"))).updated_at) == before
    assert page(o, "101")["verdict"]["code"] == "working"                                 # the pane follows at the monitor's next read
    # a door station, as the monitor classes it
    assert check(o, "150")["devices"][0]["class"] == "door"


def test_check_now_is_throttled_per_organization_and_says_why(pane_rig):
    o = pane_rig
    o.run(0, 15)
    for _ in range(phone_level.CHECKS_PER_MINUTE):
        check(o, "101")
    refused = check(o, "102", code=429)["detail"]
    assert (refused["code"], refused["detail"]) == ("too_many_checks", route.TOO_MANY)
    check(o, "999", code=404)                                                            # "not found" before the throttle
    check(o, "200", who="a-admin-s1", code=404)
    check(o, "101", who="a-user", code=403)
    check(o, "101", who="b-owner", code=404)


def test_a_check_that_fails_says_so_in_a_sentence(pane_rig):
    o = pane_rig
    o.run(0, 15)
    o.i1.fake.lives[DOMAIN] = AgentTimeout("the agent did not answer")
    out = check(o, "101")
    assert (out["ok"], out["error"], out["words"], out["devices"]) == (False, "AgentTimeout", phone_level.CHECK_FAILED, [])
    o.i1.fake.lives[DOMAIN] = ["not an answer"]
    assert check(o, "101")["error"] == "AgentError 200"


# ---- the expectation ----

def test_an_extension_marked_expected_is_monitored_before_a_phone_connects_and_one_not_monitored_raises_nothing(pane_rig, world):
    o = pane_rig
    o.i1.fake.lives[DOMAIN] = live(*everyone_a(**{"103": None}))
    expect(o, "103", "yes", code=409)                                                    # the monitor has not listed it yet
    o.run(0, 30)
    assert rows_of(listing(o))["103"]["verdict"]["code"] == "no_phone"
    out = expect(o, "103", "yes")
    assert out["expect"]["value"] == "yes" and out["expect"]["monitored"] and out["expect"]["set_by"] == "A Admin"
    with SystemSession() as s:
        row = s.execute(select(EndpointSetting).where(EndpointSetting.endpoint_id == uuid.UUID(eid(o.a, "youth")))).scalar_one()
        assert (row.expect, row.set_by, row.phone_system_id) == ("yes", world.pid("a-admin"), o.a.id)
        log = s.execute(select(AuditLog).where(AuditLog.action == "endpoint.expect_set")).scalar_one()
        assert (log.actor_person_id, log.target_id, log.detail) == (world.pid("a-admin"), eid(o.a, "youth"),
                                                                     {"extension": "103", "kind": "user", "before": "auto", "after": "yes"})
    o.run(45, 60)
    r = rows_of(listing(o))["103"]
    assert (r["verdict"]["code"], r["verdict"]["words"], r["monitored"], r["expect"]) == ("offline", pane.NEVER_WORDS, True, "yes")
    p = page(o, "103")
    assert (p["expect"]["value"], p["expect"]["set_by"], p["problems"][0]["kind"]) == ("yes", "A Admin", "phone_offline")
    # back to automatic (the row is changed, not added), then not monitored: its problem closes as not monitored
    assert expect(o, "103", "auto")["expect"]["words"] == phone_level.AUTO_OFF
    expect(o, "103", "no")
    o.run(75, 90)
    assert problems(subject=f"endpoint:{eid(o.a, 'youth')}") == []
    r = rows_of(listing(o))["103"]
    assert (r["monitored"], r["verdict"]["code"], r["verdict"]["tone"], r["verdict"]["words"]) == (
        False, "no_phone", "neutral", phone_level.NO_PHONE_WORDS)                       # never "Expected, ..." once it is not
    with SystemSession() as s:
        assert s.execute(select(func.count()).select_from(EndpointSetting)).scalar() == 1


def test_only_someone_who_may_build_at_the_extensions_site_sets_its_expectation(pane_rig):
    o = pane_rig
    o.run(0, 15)
    expect(o, "200", "no", who="a-admin-s1", code=404)
    assert expect(o, "101", "no", who="a-admin-s1")["expect"]["value"] == "no"
    expect(o, "101", "no", who="a-user", code=403)
    expect(o, "101", "no", who="b-owner", code=404)
    expect(o, "101", "sometimes", code=422)
    expect(o, "999", "no", code=404)


def test_the_extension_list_is_its_own_route_beside_step_4s_phones(pane_rig):
    """Step 4's GET /tenants/{id}/phones/{phone_id} would take /phones/ext if it were mounted first (app/main.py mounts this router before)."""
    o = pane_rig
    assert "rows" in listing(o)
    r = o.client.get(f"/tenants/{o.world.a}/phones/{uuid.uuid4()}", headers=auth("a-admin"))
    assert r.status_code == 404 and r.json()["detail"]["code"] == "no_phone"
    assert o.client.get(f"/tenants/{o.world.a}/phones", headers=auth("a-admin")).json() == []


def test_nothing_but_check_now_reads_the_engine(pane_rig, counted):
    o = pane_rig
    o.run(0, 15)
    asked, opened = len(o.i1.fake.asked), dict(counted.peak)
    listing(o)
    page(o, "101")
    assert len(o.i1.fake.asked) == asked and counted.peak == opened
