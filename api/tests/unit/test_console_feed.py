"""The PhotonConsole feed's builder (app/monitor/feed.py; STEP5-PLAN §3.11, WP10), row by row and with no database: the contract's own four
samples (contract/console-feed/*.sample.json) are made from the stored readings they describe, exactly; every document it makes validates
against schema.json and keeps check.py's rules; nulls are never false or zero; and points.py maps it to today's PhotonConsole keys plus the
door stations' new ones. tests/api/test_console_feed_api.py does the same through the route, fed by the real monitor."""
from __future__ import annotations

import importlib.util
import json
import pathlib
import re
import uuid
from dataclasses import replace
from datetime import datetime, timedelta, timezone

import jsonschema
import pytest

from app.monitor import feed, pane, rules
from app.monitor.classify import Device
from app.monitor.rules import Endpoint, EndpointSpec, Problem

ROOT = pathlib.Path(__file__).resolve().parents[3] / "contract/console-feed"


def _load(name):
    spec = importlib.util.spec_from_file_location(f"console_feed_{name}_wp10", ROOT / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


points, check = _load("points"), _load("check")
SCHEMA = json.loads((ROOT / "schema.json").read_text())
VALIDATOR = jsonschema.Draft202012Validator(SCHEMA, format_checker=jsonschema.Draft202012Validator.FORMAT_CHECKER)
NOW = datetime(2026, 12, 11, 15, 0, tzinfo=timezone.utc)
NY, CHI = "America/New_York", "America/Chicago"


def t(value):
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def at(s):
    return NOW + timedelta(seconds=s)


def valid(doc):
    """What every document the feed makes must be: the schema's, check.py's rules, and readable by PhotonConsole's mapper."""
    errors = ["/" + "/".join(str(p) for p in e.absolute_path) + ": " + e.message for e in VALIDATOR.iter_errors(doc)]
    assert errors == [], errors
    assert check.invariants(doc) == []
    for ps in doc["phoneSystems"]:
        points.check_linked(doc, doc["organization"]["id"])
        config = {"trunk_keys": points.trunk_keys_for(doc, {})}
        for mode in ("legacy", "new"):
            points.readings_for(doc, {**config, "ext_mode": mode, "proposed_points": True, "phone_system_id": ps["id"]})
    return doc


def readings(doc, **config):
    config = {**config, "trunk_keys": points.trunk_keys_for(doc, config)}
    return {r["key"]: r["value"] for r in points.readings_for(doc, config)}


DESK = Device("desk", "internal", "reachable", True, 300, "Grandstream", "GXP2170", "1.0.11.23")
DOOR = Device("door", "internal", "reachable", True, 300, "Grandstream", "GDS3710", "1.0.11.13")
SOFT = Device("soft", "internal", "reachable", True, 300, "Zoiper")
APP = Device("app", "apps", "reachable", True, 300, device="d1")


def spec(ps, ext, site, kind="user", name=None, key=None, ident=None):
    key = key or f"k{ext}"
    return EndpointSpec(ident or rules.endpoint_id(ps, kind, key), ps, "t1", kind, key, ext, name or f"Person {ext}", site)


def ep(sp, state="working", since=None, devices=None, seen=True, monitored=True, **kw):
    devs = devices if devices is not None else ((DOOR if sp.kind == "door" else DESK,) if state in rules.WORKING else ())
    return replace(Endpoint.new(sp), state=state, state_since=t(since) if isinstance(since, str) else since, monitored=monitored,
                   first_seen_at=at(-86400 * 30) if seen else None, devices=devs, **kw)


def problem(kind, subject, since, site=None, words=None, audience=None, cleared=None, **kw):
    k = rules.KINDS[kind]
    return Problem(kind, subject, audience or k.audience, k.whose, k.severity, words if words is not None else f"{kind} words", t(since),
                   t(since), NOW, "t1", site, "i1", kw.pop("data", {}), cleared_at=cleared, id=f"p-{subject}", **kw)


def reg(fixed=1, soft=0, app=0, registered=True):
    return {"registered": registered, "fixed": fixed, "soft": soft, "app": app}


def figures(tz, day, month, cdr, peak, extensions, trunks):
    return {tz: {"dayStart": day, "monthStart": month, "cdrCount7d": cdr, "enabledExtensions": sum(1 for _e, on in extensions if on),
                 "totalExtensions": len(extensions), "concurrentCallsPeakMonth": peak,
                 "extensions": [{"extension": e, "enabled": on} for e, on in extensions], "trunks": trunks}}


def trunk(tid, gid, today, month, inbound, outbound, peak):
    return {"id": tid, "engineGatewayId": gid, "minutesToday": today, "minutesMonth": month, "minutesMonthInbound": inbound,
            "minutesMonthOutbound": outbound, "inboundAttribution": "dialed_number_carrier", "channelsPeakMonth": peak}


# ---- the contract's samples, made from the readings they describe ----

def small_office():
    ps, main, annex = "a1f0c3d2-7e5b-4c1a-9d8e-2b6f4a0c9e71", "11111111-1111-4111-8111-111111111111", "22222222-2222-4222-8222-222222222222"
    s100, s101, s102, s200 = spec(ps, "100", main), spec(ps, "101", main), spec(ps, "102", main, name="Pat Pastor"), spec(ps, "200", annex,
                                                                                                                        name="Cy Annex")
    eps = (ep(s100, since="2026-12-09T13:12:04Z"), ep(s101, since="2026-12-10T12:30:41Z", devices=(DESK, SOFT)),
           ep(s102, "offline", "2026-12-11T14:41:10Z", reason="unreachable"), ep(s200, "offline", "2026-12-10T21:15:33Z", reason="absent"))
    gid = "5b0c8f3e-2a71-5d94-8e6b-3f1a7c9d2e40"
    st = pane.Stored(endpoints=eps, live_at=t("2026-12-11T14:59:52Z"), live_ok=True, instance="ok",
                     sites={main: "some_offline", annex: "phone_or_site"},
                     problems=(problem("phone_offline", f"endpoint:{s200.id}", "2026-12-10T21:15:33Z", annex,
                                       "Cy Annex (200) has not been connected since Dec 10, 4:15 p.m.: the phone, or the site's internet or power."),
                               problem("phone_offline", f"endpoint:{s102.id}", "2026-12-11T14:41:10Z", main,
                                       "Pat Pastor (102) has not been connected since 9:41 a.m.: the phone, its network cable or its power.")))
    system = feed.System(
        id=ps, status="ready", specs=(s100, s101, s102, s200), site_order=(main, annex), stored=st, good_at=st.live_at,
        registrations={"100": reg(), "101": reg(1, 1), "102": reg(registered=False)}, active_calls=1, trunk_channels=None,
        usage=figures(NY, "2026-12-11T05:00:00Z", "2026-12-01T05:00:00Z", 8, 3,
                      [("100", True), ("101", True), ("102", True), ("199", False), ("200", True)],
                      [trunk("htc", gid, 16.8, 38.8, 7.0, 31.8, 2)]),
        usage_at=t("2026-12-11T14:57:30Z"), gateways={"htc": gid}, primary="htc")
    org = feed.Org("3c9e7a10-5b2d-4f8e-9a61-0d4b8c2e7f53", "Cedar Works", {main: "Main office", annex: "Annex"})
    return org, system, NY


def engine_unavailable():
    ps, clinic = "b2e1d4c3-8f6a-4d2b-ae9f-3c7a5b1d0f82", "44444444-4444-4444-8444-444444444444"
    specs = tuple(spec(ps, x, clinic) for x in ("100", "101", "102"))
    eps = tuple(ep(x, "unknown", "2026-12-11T14:42:07Z", reason="stale") for x in specs)
    gid = "6c1d9a4f-3b82-5ea5-9f7c-4a2b8d0e3f51"
    st = pane.Stored(endpoints=eps, live_at=t("2026-12-11T14:59:50Z"), live_ok=False, failing_since=t("2026-12-11T14:41:22Z"),
                     instance="ok", sites={clinic: "unknown"})
    system = feed.System(
        id=ps, status="ready", specs=specs, site_order=(clinic,), stored=st, good_at=t("2026-12-11T14:41:07Z"), registrations=None,
        active_calls=None, trunk_channels=None,
        usage=figures(NY, "2026-12-11T05:00:00Z", "2026-12-01T05:00:00Z", 3, 1, [("100", True), ("101", True), ("102", True)],
                      [trunk("htc", gid, 5.5, 9.2, 5.5, 3.7, 1)]),
        usage_at=t("2026-12-11T14:57:30Z"), gateways={"htc": gid}, primary="htc")
    return feed.Org("7d4e2b91-c3a6-4f05-8b17-e9a2d6c4f830", "Maple Clinic", {clinic: "Clinic"}), system, NY


def with_door():
    ps, church = "c3f2e5d4-9a7b-4e3c-bf0a-4d8b6c2e1a93", "55555555-5555-4555-8555-555555555555"
    front = spec(ps, "150", church, "door", "Front door", "front", str(uuid.UUID("5a9848d8a6ae54ffa728cfb8a2fc9040")))
    side = spec(ps, "151", church, "door", "Side gate", "side", str(uuid.UUID("71cddac119c55d008d1532219ac3b8c0")))
    s100, s101 = spec(ps, "100", church), spec(ps, "101", church)
    eps = (ep(s100, since="2026-12-08T16:02:11Z"), ep(s101, since="2026-12-11T12:58:40Z"),
           ep(front, since="2026-12-05T09:30:00Z", last_seen_at=t("2026-12-11T14:59:52Z")),
           ep(side, "offline", "2026-12-11T12:20:02Z", reason="absent", last_seen_at=t("2026-12-11T12:19:31Z")))
    gid = "7d2eab50-4c93-5fb6-a08d-5b3c9e1f4a62"
    st = pane.Stored(endpoints=eps, live_at=t("2026-12-11T14:59:52Z"), live_ok=True, instance="ok", sites={church: "some_offline"},
                     problems=(problem("phone_offline", f"endpoint:{side.id}", "2026-12-11T12:20:02Z", church,
                                       "Side gate (151) has not been connected since 7:20 a.m.: the door station, its network cable or its power."),))
    system = feed.System(
        id=ps, status="ready", specs=(s100, s101, front, side), site_order=(church,), stored=st, good_at=st.live_at,
        registrations={"100": reg(), "101": reg(), "120": reg(), "150": reg()}, active_calls=3, trunk_channels={"htc": 2},
        usage=figures(NY, "2026-12-11T05:00:00Z", "2026-12-01T05:00:00Z", 2, 2, [("100", True), ("101", True), ("150", True), ("151", True)],
                      [trunk("htc", gid, 0.0, 20.2, 8.6, 11.7, 1)]),
        usage_at=t("2026-12-11T14:57:30Z"), gateways={"htc": gid}, primary="htc")
    return feed.Org("9f8e7d6c-5b4a-4392-8170-6e5d4c3b2a19", "Harbor Church", {church: "Harbor Church"}), system, NY


def two_timezones():
    ps, ohio, plant = "d4a3f6e5-ab8c-4f4d-80b1-5e9c7d3f2ba4", "66666666-6666-4666-8666-666666666666", "77777777-7777-4777-8777-777777777777"
    sp = {x: spec(ps, x, ohio if x < "300" else plant) for x in ("100", "101", "102", "300", "301", "302")}
    eps = (ep(sp["100"], since="2026-12-07T13:00:00Z"),
           ep(sp["101"], "never_seen", None, devices=(SOFT,), seen=False, monitored=False),
           ep(sp["102"], "never_seen", "2026-12-11T13:45:10Z", devices=(), seen=False, monitored=False, app_devices=(APP,)),
           ep(sp["300"], "offline", "2026-12-11T14:02:00Z", reason="absent"), ep(sp["301"], "offline", "2026-12-11T14:02:31Z", reason="absent"),
           ep(sp["302"], "never_seen", None, seen=False, monitored=False))
    htc, backup = "8e3fbc61-5da4-5ac7-b19e-6c4dae2f5b73", "9f40cd72-6eb5-5bd8-82af-7d5ebf3a6c84"
    exts = [(x, True) for x in ("100", "101", "102", "300", "301", "302")]
    trunks = [trunk("backup", backup, 6.7, 6.7, 6.7, 0.0, 1), trunk("htc", htc, 0.0, 38.1, 13.6, 24.5, 1)]
    usage = {**figures(CHI, "2026-12-11T06:00:00Z", "2026-12-01T06:00:00Z", 8, 2, exts, trunks),
             **figures(NY, "2026-12-11T05:00:00Z", "2026-12-01T05:00:00Z", 8, 2, exts, trunks)}
    st = pane.Stored(endpoints=eps, live_at=t("2026-12-11T14:59:52Z"), live_ok=True, instance="ok", sites={ohio: "ok", plant: "outage"},
                     problems=(problem("site_offline", f"site:{plant}", "2026-12-11T14:02:00Z", plant,
                                       "Chicago plant lost its connection: both phones went offline at 8:02 a.m. Usually the site's internet or power."),))
    system = feed.System(
        id=ps, status="ready", specs=tuple(sp.values()), site_order=(ohio, plant), stored=st, good_at=st.live_at,
        registrations={"100": reg(), "101": reg(0, 1), "102": reg(0, 0, 1)}, active_calls=0, trunk_channels={"htc": 0, "backup": 0},
        usage=usage, usage_at=t("2026-12-11T14:57:30Z"), gateways={"htc": htc, "backup": backup}, primary="htc")
    return feed.Org("2b3c4d5e-6f70-4812-9a3b-4c5d6e7f8091", "Ridge & River Supply", {ohio: "Columbus office", plant: "Chicago plant"}), system, CHI


SAMPLES = {"small-office": small_office, "engine-unavailable": engine_unavailable, "with-door": with_door, "two-timezones": two_timezones}


@pytest.mark.parametrize("name", sorted(SAMPLES))
def test_each_contract_sample_is_made_from_the_readings_it_describes(name):
    org, system, tz = SAMPLES[name]()
    doc = valid(feed.document(org, system, tz, NOW))
    assert doc == json.loads((ROOT / f"{name}.sample.json").read_text())


def test_the_feed_says_what_the_contract_says():
    """Its constants are the contract's: the problem codes, the freshness windows, the timezone's and the trunk id's shapes."""
    item = SCHEMA["$defs"]["phoneSystem"]["properties"]
    assert list(feed.CODES) == item["problems"]["items"]["properties"]["code"]["enum"]
    assert set(rules.KINDS) - set(feed.CODES) == {k for k, v in rules.KINDS.items() if v.audience == "staff"} - {"fraud_breaker"}
    assert feed.FRESH_S == check.FRESH_S == points.FRESH_S and feed.CONTRACT == points.CONTRACT
    assert feed.TIMEZONE.pattern == item["windows"]["properties"]["timezone"]["pattern"]
    assert feed.TRUNK_ID.pattern == item["trunks"]["items"]["properties"]["id"]["pattern"]
    assert list(feed.SEVERITY) == item["problems"]["items"]["properties"]["severity"]["enum"] == list(check.SEVERITY)


def test_todays_photonconsole_keys_and_the_door_stations_new_ones():
    org, system, tz = with_door()
    v = readings(feed.document(org, system, tz, NOW))
    legacy = json.loads((ROOT / "with-door.points.json").read_text())["legacy"]
    assert v == {k: r["value"] for k, r in legacy.items()}
    assert v["phone_5a9848d8a6ae54ffa728cfb8a2fc9040_registered"] is True and v["phone_71cddac119c55d008d1532219ac3b8c0_registered"] is False


# ---- null is never false or zero ----

def _nothing_known(doc):
    ps = doc["phoneSystems"][0]
    assert set(ps["totals"].values()) == {None} and (ps["windows"]["dayStart"], ps["windows"]["monthStart"]) == (None, None)
    assert {(x["enabled"], x["registered"], x["registrations"]) for x in ps["extensions"]} <= {(None, None, None)}
    assert {x["verdict"] for x in ps["extensions"] if x["kind"] != "other"} <= {"unknown"}
    assert {(s["phonesOffline"], s["outage"]) for s in ps["sites"]} <= {(None, None)}
    assert {(p["registered"], p["online"], p["verdict"]) for p in ps["phones"]} <= {(None, None, "unknown")}
    assert all(x[k] is None for x in ps["trunks"] for k in ("minutesToday", "minutesMonth", "channelsInUse", "channelsPeakMonth"))
    assert readings(doc, ext_mode="new", proposed_points=True) == {}


def test_before_the_monitor_reads_a_phone_system_nothing_is_known():
    org, system, tz = with_door()
    blank = replace(system, stored=pane.Stored(), good_at=None, registrations=None, active_calls=None, trunk_channels=None, usage={},
                    usage_at=None)
    doc = valid(feed.document(org, blank, tz, NOW))
    assert doc["sources"] == {"engine": {"state": "unavailable", "collectedAt": None}, "usage": {"state": "unavailable", "collectedAt": None},
                              "gdms": {"state": "not_connected", "collectedAt": None}}
    _nothing_known(doc)
    ps = doc["phoneSystems"][0]
    assert [(x["extension"], x["kind"], x["monitored"], x["since"]) for x in ps["extensions"]] == [
        ("100", "user", False, None), ("101", "user", False, None), ("150", "door", False, None), ("151", "door", False, None)]
    assert ps["phones"] == [] and ps["trunks"][0]["name"] == "PhotonVox Trunking"    # the doors join phones[] once the monitor lists them


def test_an_organization_without_a_phone_system():
    doc = valid(feed.document(feed.Org("9f8e7d6c-5b4a-4392-8170-6e5d4c3b2a19", "Harbor\x00Church"), None, "UTC", NOW))
    assert doc["phoneSystems"] == [] and doc["organization"]["name"] == "Harbor Church" and doc["generatedAt"] == "2026-12-11T15:00:00Z"
    assert doc["sources"]["engine"] == doc["sources"]["usage"] == {"state": "unavailable", "collectedAt": None}


@pytest.mark.parametrize("age,state", [(60, "ok"), (61, "stale"), (3600, "stale")])
def test_the_engine_is_ok_only_within_its_window_of_generated_at(age, state):
    org, system, tz = with_door()
    st = replace(system.stored, live_at=at(-age))
    doc = valid(feed.document(org, replace(system, stored=st, good_at=st.live_at), tz, NOW))
    assert doc["sources"]["engine"] == {"state": state, "collectedAt": feed.iso(at(-age))}
    ps = doc["phoneSystems"][0]
    if state == "ok":
        assert ps["totals"]["registeredExtensions"] == 4 and ps["sites"][0]["phonesOffline"] == 1
    else:
        assert ps["totals"]["registeredExtensions"] is None and ps["sites"][0]["outage"] is None
        assert {x["since"] for x in ps["extensions"] if x["kind"] != "other"} == {feed.iso(at(-age))}, "unknown since the last read"
        assert "ext_100_registered" not in readings(doc) and "cdr_count_7d" in readings(doc)


def test_a_failed_live_read_makes_the_engine_unavailable_since_the_run_began():
    org, system, tz = with_door()
    st = replace(system.stored, live_at=at(-5), live_ok=False, failing_since=at(-35),
                 endpoints=tuple(replace(e, state="unknown", reason="stale", state_since=at(-20)) if e.extension == "101" else e
                                 for e in system.stored.endpoints))
    doc = valid(feed.document(org, replace(system, stored=st, good_at=at(-50), registrations=None, active_calls=None), tz, NOW))
    assert doc["sources"]["engine"] == {"state": "unavailable", "collectedAt": feed.iso(at(-50))}
    since = {x["extension"]: x["since"] for x in doc["phoneSystems"][0]["extensions"]}
    assert (since["100"], since["101"]) == (feed.iso(at(-35)), feed.iso(at(-20))), "the run's first failure; an unknown phone's own since"
    # a failed read with no run recorded (rules_state unreadable): unknown since that read
    st = replace(st, failing_since=None)
    doc = valid(feed.document(org, replace(system, stored=st, good_at=None, registrations=None), tz, NOW))
    assert doc["sources"]["engine"] == {"state": "unavailable", "collectedAt": None}
    assert {x["extension"]: x["since"] for x in doc["phoneSystems"][0]["extensions"]}["100"] == feed.iso(at(-5))


def test_a_good_read_without_its_registration_figures_is_not_ok():
    """A good `live` read whose figures were not stored (before 0016's column was filled): the registrations are not known."""
    org, system, tz = with_door()
    doc = valid(feed.document(org, replace(system, registrations=None), tz, NOW))
    assert doc["sources"]["engine"]["state"] == "unavailable" and doc["phoneSystems"][0]["totals"]["activeCalls"] is None


@pytest.mark.parametrize("age,error,state,collected", [(600, None, "ok", True), (601, None, "stale", True), (60, "OperationalError", "unavailable", True)])
def test_the_usage_figures_are_ok_only_within_their_window_and_after_a_good_read(age, error, state, collected):
    org, system, tz = with_door()
    shifted = {tz: {**system.usage[tz], "dayStart": "2026-12-11T05:00:00Z"}}
    doc = valid(feed.document(org, replace(system, usage=shifted, usage_at=at(-age), usage_error=error), tz, NOW))
    assert doc["sources"]["usage"] == {"state": state, "collectedAt": feed.iso(at(-age)) if collected else None}
    ps = doc["phoneSystems"][0]
    known = state == "ok"
    assert (ps["totals"]["cdrCount7d"] is not None) == known and (ps["windows"]["dayStart"] is not None) == known
    assert (ps["trunks"][0]["minutesMonth"] is not None) == known and ps["trunks"][0]["channelsInUse"] == 2
    assert {x["enabled"] for x in ps["extensions"] if x["kind"] != "other"} == ({True} if known else {None})
    assert [x["extension"] for x in ps["extensions"]] == ["100", "101", "120", "150", "151"], "v_extensions as last read, listed either way"


def test_a_timezone_the_figures_were_not_worked_out_for_is_unavailable():
    """At most five of an organization's timezones are worked out (collector.TIMEZONES_MAX): another one reads unavailable, and the
    extensions are still listed from the figures of any timezone."""
    org, system, _tz = two_timezones()
    doc = valid(feed.document(org, system, "America/Denver", NOW))
    assert doc["sources"]["usage"] == {"state": "unavailable", "collectedAt": None}
    ps = doc["phoneSystems"][0]
    assert ps["windows"] == {"timezone": "America/Denver", "dayStart": None, "monthStart": None}
    assert len(ps["extensions"]) == 6 and {x["enabled"] for x in ps["extensions"]} == {None}
    assert [t["name"] for t in ps["trunks"]] == ["PhotonVox Trunking (backup)", "PhotonVox Trunking"]
    assert valid(feed.document(org, system, NY, NOW))["phoneSystems"][0]["windows"]["dayStart"] == "2026-12-11T05:00:00Z"


def test_generated_at_is_never_before_the_data_it_holds():
    org, system, tz = with_door()
    later = replace(system.stored, live_at=at(2))
    doc = valid(feed.document(org, replace(system, stored=later, good_at=at(2)), tz, NOW))
    assert (doc["generatedAt"], doc["sources"]["engine"]["state"]) == (feed.iso(at(2)), "ok")


# ---- sites ----

def _sites(doc):
    return [(s["name"], s["phonesTotal"], s["phonesOffline"], s["outage"]) for s in doc["phoneSystems"][0]["sites"]]


def test_a_site_outage_is_told_only_beside_its_problem():
    org, system, tz = two_timezones()
    assert _sites(feed.document(org, system, tz, NOW)) == [("Columbus office", 1, 0, False), ("Chicago plant", 2, 2, True)]
    alone = replace(system, stored=replace(system.stored, problems=()))
    doc = valid(feed.document(org, alone, tz, NOW))
    assert _sites(doc)[1] == ("Chicago plant", 2, None, None), "a stored outage without its problem is not known"
    assert "site_77777777777747778777777777777777_outage" not in readings(doc, proposed_points=True)
    # A version published since the monitor's round moved or removed one of the outage's two phones: until the next round, the stored
    # outage no longer holds for the site's phones now (all of at least 2), so it is not known; never an outage at a one-phone site.
    ohio = system.site_order[0]
    moved = tuple(replace(x, site_id=ohio) if x.extension == "301" else x for x in system.specs)
    removed = tuple(x for x in system.specs if x.extension != "301")
    for specs, columbus in ((moved, ("Columbus office", 2, 1, False)), (removed, ("Columbus office", 1, 0, False))):
        doc = valid(feed.document(org, replace(system, specs=specs), tz, NOW))
        assert _sites(doc) == [columbus, ("Chicago plant", 1, None, None)]
        assert "site_77777777777747778777777777777777_outage" not in readings(doc, proposed_points=True)
    # One kept up only by an unrecognized second device counts as down, as the site rule counts it.
    kept = replace(system.stored.endpoints[4], state="working", devices=(replace(DESK, cls="unknown", ua="Odd/1"),), companions=("Odd/1",))
    assert rules.kept_by_unknown(kept)
    held = replace(system, stored=replace(system.stored, endpoints=system.stored.endpoints[:4] + (kept,) + system.stored.endpoints[5:]))
    assert _sites(valid(feed.document(org, held, tz, NOW)))[1] == ("Chicago plant", 2, 2, True)


def test_a_site_the_rules_hold_reads_null_while_the_engine_is_seen():
    """The 2026-12-11 replay: the engine reads, FreeSWITCH restarted, the rules hold the site unknown: nothing known of it."""
    org, system, tz = small_office()
    held = replace(system.stored, sites={**system.stored.sites, "11111111-1111-4111-8111-111111111111": "unknown"})
    doc = valid(feed.document(org, replace(system, stored=held), tz, NOW))
    assert doc["sources"]["engine"]["state"] == "ok"
    assert _sites(doc) == [("Main office", 3, None, None), ("Annex", 1, 1, False)]
    v = readings(doc, proposed_points=True)
    assert "site_11111111111141118111111111111111_outage" not in v and v["site_22222222222242228222222222222222_outage"] is False


def test_an_engine_restart_the_rules_hold_writes_no_false_in_either_mode():
    """FreeSWITCH restarted and every registration collapsed: the engine source is ok (it was read), the rules hold every endpoint and
    site unknown. The feed says registered false (today's rule, from what was read) with the verdict unknown; neither mode writes an
    ext_* or phone_* reading then, so PhotonConsole's own rules see no phone go down."""
    org, system, tz = small_office()
    eps = tuple(replace(e, state="unknown", reason="engine", devices=(), state_since=at(-30)) for e in system.stored.endpoints)
    st = replace(system.stored, endpoints=eps, sites={k: "unknown" for k in system.stored.sites}, problems=())
    doc = valid(feed.document(org, replace(system, stored=st, registrations={}), tz, NOW))
    ps = doc["phoneSystems"][0]
    assert doc["sources"]["engine"]["state"] == "ok"
    assert {(x["registered"], x["verdict"]) for x in ps["extensions"] if x["monitored"]} == {(False, "unknown")}
    assert {(s["phonesOffline"], s["outage"]) for s in ps["sites"]} == {(None, None)}
    for mode in ("legacy", "new"):
        v = readings(doc, ext_mode=mode, proposed_points=True)
        assert [k for k in v if k.startswith(("ext_", "site_"))] == [] and v["registered_extension_count"] == 0.0
    # and a door station's new point: no phone_<id>_registered false while its verdict is unknown
    org, system, tz = with_door()
    eps = tuple(replace(e, state="unknown", reason="engine", devices=(), state_since=at(-30)) for e in system.stored.endpoints)
    st = replace(system.stored, endpoints=eps, sites={k: "unknown" for k in system.stored.sites}, problems=())
    doc = valid(feed.document(org, replace(system, stored=st, registrations={}), tz, NOW))
    assert {(p["registered"], p["verdict"]) for p in doc["phoneSystems"][0]["phones"]} == {(False, "unknown")}
    for mode in ("legacy", "new"):
        assert [k for k in readings(doc, ext_mode=mode) if k.startswith(("ext_", "phone_"))] == []


def test_the_engine_reporting_itself_broken_reads_unknown_with_its_registrations_still_read():
    org, system, tz = small_office()
    broken = replace(system.stored, instance="engine_down", instance_since=at(-200))
    doc = valid(feed.document(org, replace(system, stored=broken), tz, NOW))
    ps = doc["phoneSystems"][0]
    assert doc["sources"]["engine"]["state"] == "ok" and ps["totals"]["registeredExtensions"] == 2
    assert {(x["verdict"], x["since"]) for x in ps["extensions"] if x["kind"] != "other"} == {("unknown", feed.iso(at(-200)))}
    assert {(s["phonesOffline"], s["outage"]) for s in ps["sites"]} == {(None, None)}


def test_a_problem_at_a_site_without_phones_lists_the_site_and_names_fall_back():
    org, system, tz = small_office()
    lot = "88888888-8888-4888-8888-888888888888"
    rejected = problem("emergency_address_invalid", "location:l1", "2026-12-11T10:00:00Z", lot,
                       "Photon could not validate Yard's 911 address: the carrier's note. Enter it again in PhotonVox (Sites).")
    doc = valid(feed.document(replace(org, name="x" * 250), replace(system, stored=replace(system.stored, problems=(rejected,))), tz, NOW))
    ps = doc["phoneSystems"][0]
    assert ps["sites"][-1] == {"id": lot, "name": "Site", "phonesTotal": 0, "phonesOffline": 0, "outage": False}
    assert len(ps["name"]) == 200 and ps["name"].endswith("…") and doc["organization"]["name"] == ps["name"]


# ---- problems ----

def test_problems_are_the_customers_worst_first_with_no_address_and_no_full_number():
    org, system, tz = small_office()
    main = "11111111-1111-4111-8111-111111111111"
    shown = (
        problem("phone_offline", "endpoint:x", "2026-12-11T14:00:00Z", main, "Desk at 10.10.0.21 and fe80::1:2 is offline."),
        problem("emergency_call", "call:c1", "2026-12-11T14:30:00Z", main, "911 was called from Pat Pastor (102) at Main office.",
                data={"dialed": "911"}),
        problem("emergency_call", "call:c2", "2026-12-11T14:10:00Z", main, "933 was called (933 is the 911 address check.)",
                data={"dialed": "933"}),
        problem("emergency_route_down", "emergency:i1:t1", "2026-12-11T14:20:00Z", None, rules.EMERGENCY_WORDS),
        problem("trunk_trouble", "trunk:t1", "2026-12-11T13:00:00Z", None, "Calls to +1 (724) 555-0199 are failing.",
                cleared=at(-60)),
        problem("engine_down", "engine:i1:t1", "2026-12-11T14:50:00Z", None, ""),
    )
    hidden = (problem("monitoring_blind", "instance:i1", "2026-12-11T14:00:00Z"),
              replace(problem("upstream_down", "gateway:i1:htc", "2026-12-11T14:00:00Z"), audience="customer"))
    doc = valid(feed.document(org, replace(system, stored=replace(system.stored, problems=shown + hidden)), tz, NOW))
    got = [(p["code"], p["severity"], p["message"]) for p in doc["phoneSystems"][0]["problems"]]
    assert got == [
        ("trunk_trouble", "error", "Calls to …0199 are failing."),                         # back to normal, waiting out its hold: still here
        ("emergency_route_down", "error", rules.EMERGENCY_WORDS),
        ("emergency_call", "error", "911 was called from Pat Pastor (102) at Main office."),
        ("engine_down", "error", "Engine down"),
        ("phone_offline", "warning", "Desk at … and … is offline."),
        ("emergency_call", "info", "933 was called (933 is the 911 address check.)"),     # the address check: shown, needing no one
    ]
    assert readings(doc, proposed_points=True)["alert_count"] == 6.0


# ---- extensions, phones and trunks ----

def test_the_extension_list_keeps_photonconsoles_and_the_documents():
    """Every extension of v_extensions, of the document and with a registration, once each, in number order; one the engine could not
    hold (empty, too long, a control character) is left out; the document's user before a door sharing its number."""
    org, system, tz = with_door()
    ps = system.id
    church = system.site_order[0]
    clash = spec(ps, "100", church, "door", "Clash", "clash")
    late = spec(ps, "9", church, name="Nine")                         # published since the monitor's last read: not listed by it yet
    gone = spec(ps, "102", church, name="Back again")                 # re-added under a key the monitor still holds as removed
    eps = system.stored.endpoints + (replace(Endpoint.new(gone), state="removed"),)
    regs = {**system.registrations, "": reg(), "x" * 65: reg(), "1\x002": reg(), "*97": reg(0, 1)}
    s = replace(system, specs=system.specs + (clash, late, gone), stored=replace(system.stored, endpoints=eps), registrations=regs)
    doc = valid(feed.document(org, s, tz, NOW))
    rows = {x["extension"]: x for x in doc["phoneSystems"][0]["extensions"]}
    assert list(rows) == ["9", "100", "101", "102", "120", "150", "151", "*97"]
    assert (rows["100"]["kind"], rows["9"]["verdict"], rows["9"]["monitored"], rows["102"]["verdict"]) == ("user", "unknown", False, "unknown")
    assert (rows["*97"]["kind"], rows["*97"]["registrations"]) == ("other", {"fixed": 0, "soft": 1, "app": 0})
    assert readings(doc)["ext_97_registered"] is True


def test_a_blind_instance_whose_live_still_reads_shows_its_phones_as_read():
    org, system, tz = with_door()
    doc = valid(feed.document(org, replace(system, stored=replace(system.stored, instance="blind")), tz, NOW))
    assert [x["verdict"] for x in doc["phoneSystems"][0]["extensions"]] == ["working", "working", None, "working", "offline"]


def test_trunks_need_a_key_and_a_gateway_id_and_their_channels_need_the_engine():
    org, system, tz = two_timezones()
    rows = system.usage[tz]["trunks"] + ["not a trunk", {"id": "bad key!", "engineGatewayId": str(uuid.uuid4())},
                                         {"id": "own", "engineGatewayId": "not-a-uuid"}]
    usage = {tz: {**system.usage[tz], "trunks": rows}}
    doc = valid(feed.document(org, replace(system, usage=usage), tz, NOW))
    assert [x["id"] for x in doc["phoneSystems"][0]["trunks"]] == ["backup", "htc"]
    # no usage: the instance's gateways now, figures null; one gateway alone is "PhotonVox Trunking" whatever the routing says
    one = replace(system, usage={}, usage_at=None, gateways={"backup": "9F40CD72-6EB5-5BD8-82AF-7D5EBF3A6C84"}, primary=None)
    [only] = valid(feed.document(org, one, tz, NOW))["phoneSystems"][0]["trunks"]
    assert (only["name"], only["engineGatewayId"], only["minutesMonth"], only["channelsInUse"]) == (
        "PhotonVox Trunking", "9f40cd72-6eb5-5bd8-82af-7d5ebf3a6c84", None, 0)
    blind = replace(one, stored=replace(one.stored, live_ok=False))
    assert valid(feed.document(org, blind, tz, NOW))["phoneSystems"][0]["trunks"][0]["channelsInUse"] is None


def test_names_are_one_printable_line():
    assert feed.text("  Front\tdoor\n ", 200, "Door") == "Front door" and feed.text("\x07", 200, "Door") == "Door"
    assert feed.text("y" * 300, 200, "x") == "y" * 199 + "…"
    assert feed.message("Call +17245550199 at 192.0.2.10", "phone_offline") == "Call …0199 at …"
    assert feed.message("", "emergency_address_invalid") == "Emergency address invalid"
    assert feed.name("Lobby\x00phone", "Door 150") == "Lobby phone" and feed.name("", "Door 150") == "Door 150"


def test_names_carry_no_address_and_no_full_number_as_messages():
    """A door's label, a site's name and the organization's may be an address or hold a number (the document's Label allows dots and
    digits): PhotonConsole sees them masked as a problem's message is, so the Settings page's "never sees a caller's full number or a
    phone's address" holds for every string."""
    org, system, tz = with_door()
    church = system.site_order[0]
    for door, shown in (("Intercom 192.168.1.50", "Intercom …"), ("Gate (call 570-555-0100)", "Gate (call …0100)"),
                        ("Desk fe80::1:2", "Desk …"), ("Front door 2", "Front door 2")):
        specs = tuple(replace(x, name=door) if x.extension == "150" else x for x in system.specs)
        o = replace(org, name="Harbor Church 724-555-0100", sites={church: "Plant 10.20.0.1"})
        doc = valid(feed.document(o, replace(system, specs=specs), tz, NOW))
        ps = doc["phoneSystems"][0]
        assert ps["phones"][0]["name"] == shown
        assert (doc["organization"]["name"], ps["name"], ps["sites"][0]["name"]) == ("Harbor Church …0100",) * 2 + ("Plant …",)
    assert re.fullmatch(SCHEMA["$defs"]["phoneSystem"]["properties"]["windows"]["properties"]["timezone"]["pattern"], "UTC")
