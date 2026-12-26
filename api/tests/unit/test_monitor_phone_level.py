"""The extension and phone level of the monitoring pane (app/monitor/phone_level.py; STEP5-PLAN §3.12, WP8) row by row: the two sources
(the phone system through the monitor, Grandstream through Step 4's phones) and the verdict they give together, every device on an
extension with its class (the PhotonVox app beside the desk phone, a device no table knows), the rows worst first, an extension's page
(its expectation, where its calls go while it is offline, its history, its problems, what may be done: GDMS's actions disabled with their
reason) and Check now. Plain rows: the endpoints and problems are the rules' own dataclasses, as app/monitor/reads.py builds them."""
from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest

from app.monitor import pane, phone_level as pl, rules
from app.monitor.classify import Device, MonitorSettings
from app.monitor.pane import Stored
from app.monitor.phone_level import DeskPhone, Expectation, Level
from app.monitor.rules import Endpoint, EndpointSpec, Problem
from app.phones import enroll

T0 = datetime(2026, 12, 14, 15, 0, tzinfo=timezone.utc)
A, B = "site-a", "site-b"
SITES = {A: "Main office", B: "Annex"}
PINGING = frozenset({"internal"})


def at(s):
    return T0 + timedelta(seconds=s)


DESK = Device("desk", "internal", "reachable", True, 300, "Grandstream", "GXP2170", "1.0.11.23", "Grandstream GXP2170 1.0.11.23")
APP = Device("app", "apps", "reachable", True, 300, "PhotonVox", "app", "0.4.0", "PhotonVox-Gateway/0.4.0 device=d1", device="d1")
SOFT = Device("soft", "internal", "reachable", True, 300, "Zoiper", "Zoiper", "5.6.1", "Zoiper rv5.6.1")
DOOR = Device("door", "internal", "reachable", True, 300, "Grandstream", "GDS3710", "1.0.11.13", "Grandstream GDS3710 1.0.11.13")
ODD = Device("unknown", "internal", "reachable", True, 300, ua="PhotonVox-demo-sim")


def spec(ext, site=A, kind="user", key=None):
    return EndpointSpec(f"e{ext}", "ps1", "t1", kind, key or f"k{ext}", ext, f"Person {ext}", site)


def ep(ext, site=A, state="working", since=-600, kind="user", seen=True, monitored=True, **kw):
    return replace(Endpoint.new(spec(ext, site, kind)), state=state, state_since=at(since) if since is not None else None, monitored=monitored,
                   first_seen_at=at(-86400) if seen else None, last_seen_at=at(-5) if seen else None,
                   devices=kw.pop("devices", (DESK,) if state in rules.WORKING else ()), **kw)


def problem(kind, subject, since=-120, site=A, **kw):
    k = rules.KINDS[kind]
    return Problem(kind, subject, k.audience, k.whose, k.severity, f"{kind} words", at(since), at(since), at(0), "t1", site, "i1",
                   kw.pop("data", {}), id=f"p-{subject}", **kw)


def level(*eps, gdms=False, pinging=PINGING, **kw):
    base = dict(endpoints=tuple(eps), live_at=at(-5), live_ok=True, instance="ok", instance_since=at(-86400))
    base.update(kw)
    return Level.of(Stored(**base), T0, gdms, pinging)


def phone(user="k101", state="ready", status="online", checked=-60, **kw):
    return DeskPhone(kw.pop("id", "p1"), user, kw.pop("site", A), "00:0B:82:ED:16:CF", "GRP2602G", state, status, kw.pop("firmware", "1.0.5.15"),
                     at(checked) if checked is not None else None, **kw)


# ---- the devices on an extension ----

def test_every_device_is_named_by_its_class_the_app_beside_the_desk_phone():
    assert [pl.device_name(d) for d in (DESK, APP, SOFT, DOOR, ODD)] == [
        "Grandstream GXP2170", "PhotonVox app", "Zoiper", "Grandstream GDS3710", "PhotonVox-demo-sim"]
    assert pl.device_name(Device("soft", vendor="Acrobits")) == "Acrobits"
    assert pl.device_name(Device("soft")) == "Softphone"
    assert pl.device_name(Device("desk", vendor="Poly")) == "Poly"
    assert pl.device_name(Device("door")) == "Door station"          # a door station whose User-Agent no table reads, with none kept
    assert pl.device_name(Device("unknown")) == "Unrecognized device"
    assert pl.device_name(Device("gizmo")) == "Unrecognized device"    # a class this level does not know yet
    assert set(pl.CLASS_NAMES) == set(rules.KNOWN_FIXED | {"app", "soft", "unknown"})


def test_pings_are_said_only_where_the_engine_pings():
    assert pl.ping_words(DESK, PINGING) == "Answers pings"
    assert pl.ping_words(replace(DESK, ping="unreachable"), PINGING) == "Not answering pings"
    assert pl.ping_words(replace(DESK, ping="other"), PINGING) == "Not pinged"
    assert pl.ping_words(DESK, frozenset()) == pl.NOT_PINGED                       # decision 4: registered only
    assert pl.ping_words(APP, PINGING) == pl.NOT_PINGED                            # the app's own profile
    # vox-agent 0.1.0: its true/false alone
    assert pl.ping_words(replace(DESK, ping=None), PINGING) == "Answers pings"
    assert pl.ping_words(replace(DESK, ping=None, reachable=False), PINGING) == "Not answering pings"
    assert pl.ping_words(replace(DESK, ping=None, reachable=None), PINGING) is None


def test_a_device_on_the_page_never_carries_an_address_and_only_an_unknown_one_its_user_agent():
    assert pl.device_json(DESK, PINGING) == {"class": "desk", "name": "Grandstream GXP2170", "vendor": "Grandstream", "model": "GXP2170",
                                             "firmware": "1.0.11.23", "profile": "internal", "ping": "Answers pings", "expires_s": 300}
    assert pl.device_json(ODD, PINGING)["ua"] == "PhotonVox-demo-sim"
    assert pl.device_json(Device("desk"), PINGING)["profile"] is None
    assert "ua" not in pl.device_json(APP, PINGING)


# ---- Grandstream (Step 4's phones) ----

def test_grandstream_reads_not_connected_yet_until_photons_account_is():
    g, col = pl.grandstream([phone()], False, T0)
    assert g is None and col == {"state": "not_connected", "tone": "neutral", "words": "Not connected yet", "since": None, "phones": 1}
    assert pl.grandstream([], True, T0) == (None, {"state": "no_phone", "tone": "neutral", "words": "No phone added", "since": None, "phones": 0})


@pytest.mark.parametrize("states, want", [
    (("failed", "enrolling"), "failed"), (("enrolling", "removing"), "adding"), (("removing",), "removing"),
])
def test_a_phone_on_its_way_says_where_it_is(states, want):
    g, col = pl.grandstream([phone(state=s, id=f"p{i}") for i, s in enumerate(states)], True, T0)
    assert (g, col["state"], col["phones"]) == (None, want, len(states))


def test_gdms_reaches_the_verdict_only_from_a_ready_phone_read_recently_the_best_of_them():
    assert pl.grandstream([phone(status="offline"), phone(status="online", id="p2")], True, T0)[0] == "online"
    assert pl.grandstream([phone(status="offline"), phone(status="abnormal", id="p2")], True, T0)[0] == "abnormal"
    assert pl.grandstream([phone(status="offline")], True, T0) == ("offline", {"state": "offline", "tone": "error", "words": "Offline",
                                                                             "since": None, "phones": 1})
    assert pl.grandstream([phone(status="offline", state="failed", id="p0"), phone(status="online")], True, T0)[0] == "online"
    assert pl.grandstream([phone(status="missing")], True, T0) == (None, {"state": "missing", "tone": "warning", "words": "Not found in GDMS",
                                                                        "since": None, "phones": 1})
    assert pl.grandstream([phone(status="unknown")], True, T0)[1]["state"] == "unknown"             # read, and GDMS said nothing
    assert pl.grandstream([phone(checked=None)], True, T0)[1]["state"] == "unknown"                 # not read yet
    # read too long ago: the engine alone decides, and the column says since when
    g, col = pl.grandstream([phone(checked=-pl.GDMS_STALE_S - 1), phone(checked=-2000, id="p2")], True, T0)
    assert (g, col["state"], col["since"]) == (None, "stale", "2026-12-14T14:44:59Z")
    assert pl.grandstream([phone(checked=-pl.GDMS_STALE_S)], True, T0)[0] == "online"                # the boundary is still fresh
    assert pl.GDMS_STALE_S == 3 * enroll.SETTLED_S


def test_a_phone_added_through_gdms_is_its_users_never_a_door_stations():
    p = phone()
    assert pl.phones_for(spec("101"), [p, phone(user="k102", id="p2"), phone(user=None, id="p3")]) == [p]
    assert pl.phones_for(spec("150", kind="door", key="k101"), [p]) == []
    # one left at another site (its user moved there in the document) is not the extension's, on the Phones page or on its own page
    moved = phone(site=B, id="p4")
    assert pl.phones_for(spec("101"), [moved]) == [] and pl.phones_for(spec("101", B), [moved]) == [moved]
    assert pl.desk_phone_json(p, True, T0) == {"id": "p1", "mac": "00:0B:82:ED:16:CF", "model": "GRP2602G", "state": "ready", "status": "online",
                                               "firmware": "1.0.5.15", "checked_at": "2026-12-14T14:59:00Z", "adopted": False, "error": None,
                                               "words": "Online", "tone": "good"}
    failed = pl.desk_phone_json(phone(state="failed", firmware="", error="GDMS refused it."), True, T0)
    assert (failed["words"], failed["tone"], failed["firmware"], failed["error"]) == ("Not added", "error", None, "GDMS refused it.")


# ---- the verdict, two sources ----

def test_the_verdict_is_the_rules_with_gdms_when_there_and_the_engine_alone_otherwise():
    lv = level(ep("101"), ep("102", state="offline", reason="unreachable", since=-300), ep("103", state="never_seen", seen=False))
    v = pl.verdict(lv, lv.endpoints["e101"], None)
    assert (v.code, v.tone, v.words) == ("working", "good", "Working.")
    # Grandstream's cloud can't reach a phone the engine has: calls work, the engine wins
    v = pl.verdict(lv, lv.endpoints["e101"], "offline")
    assert (v.code, v.tone, v.whose) == ("working", "warning", "phone")
    # the phone is on (GDMS) but not on the phone system: a setup problem, re-provisioning would fix it
    v = pl.verdict(lv, lv.endpoints["e102"], "online")
    assert (v.code, v.whose, v.action) == ("config_problem", "config", "reprovision")
    assert pl.verdict(lv, lv.endpoints["e103"], "abnormal").code == "config_problem"
    v = pl.verdict(lv, lv.endpoints["e102"], None)
    assert (v.code, v.words, v.since) == ("offline", rules.OFFLINE_WORDS, at(-300))
    assert pl.verdict(lv, lv.endpoints["e103"], None).code == "no_phone"


def test_an_expected_extension_no_phone_has_used_says_so_and_one_gdms_knows_is_offline_says_that():
    lv = level(ep("103", state="offline", reason="absent", seen=False, since=-60))
    assert pl.verdict(lv, lv.endpoints["e103"], None).words == pane.NEVER_WORDS
    never = level(ep("104", state="never_seen", seen=False, since=None))
    v = pl.verdict(never, never.endpoints["e104"], "offline")
    assert (v.code, v.words) == ("offline", rules.OFFLINE_WORDS)            # a phone GDMS knows, which has never signed in and is off


def test_a_gdms_reading_from_before_the_engine_saw_the_change_says_nothing_of_now():
    """A cable pull: GDMS read the phone online 4 minutes ago (Step 4 reads a settled phone every 5), the engine has had it offline for a
    minute. Nothing says the phone is on now: the engine's verdict alone, and the column says when GDMS last read it."""
    e = ep("101", state="offline", reason="absent", since=-60)
    lv = level(e, ep("102"), gdms=True)                 # 102 still working: the phone, not the site
    before = phone(status="online", checked=-240)
    r = pl.row(lv, spec("101"), [before])
    assert (r["verdict"]["code"], r["verdict"]["whose"], r["verdict"]["action"], r["verdict"]["words"]) == ("offline", "phone", None, rules.OFFLINE_WORDS)
    assert r["gdms"] == {"state": "earlier", "tone": "neutral", "words": "Not checked since the change", "since": "2026-12-14T14:56:00Z", "phones": 1}
    # read after the drop, but sooner than GDMS notices a phone gone: still the engine's
    assert pl.row(lv, spec("101"), [phone(status="online", checked=-10)])["verdict"]["code"] == "offline"
    # read once the change has settled and GDMS still says it is on: it can't sign in (a setup problem)
    later = level(replace(e, state_since=at(-pl.GDMS_SETTLE_S - 60)), ep("102"), gdms=True)
    v = pl.row(later, spec("101"), [phone(status="online", checked=-60)])["verdict"]
    assert (v["code"], v["whose"], v["action"]) == ("config_problem", "config", "reprovision")
    assert pl.row(later, spec("101"), [phone(status="online", checked=-60)])["gdms"]["state"] == "online"
    assert pl.settled_after(e) == at(-60 + pl.GDMS_SETTLE_S) and pl.settled_after(None) is None
    assert pl.settled_after(ep("104", state="never_seen", seen=False, since=None)) is None     # no change known: any recent read counts
    # the extension's page says the same of each phone
    page = pl.detail(lv, spec("101"), [before], Expectation(), set(), False)
    assert [(p["words"], p["checked_at"]) for p in page["phones"]] == [("Not checked since the change", "2026-12-14T14:56:00Z")]
    assert page["gdms"]["state"] == "earlier" and page["verdict"]["code"] == "offline"
    # one phone read since the change decides; "not found" from a recent read stays said
    assert pl.grandstream([before, phone(status="offline", checked=-5, id="p2")], True, T0, at(-60))[0] == "offline"
    assert pl.grandstream([phone(status="missing", checked=-240)], True, T0, at(-60))[1]["state"] == "missing"
    assert pl.grandstream([phone(status="unknown", checked=-5)], True, T0, at(-60))[1]["state"] == "unknown"


def test_a_phone_that_just_booted_is_working_whatever_gdms_read_before_it_did():
    e = ep("101", since=-60)                       # registered a minute ago, after being plugged in
    lv = level(e, gdms=True)
    r = pl.row(lv, spec("101"), [phone(status="offline", checked=-240)])          # GDMS read it offline before it booted
    assert (r["verdict"]["code"], r["verdict"]["tone"], r["verdict"]["words"], r["gdms"]["state"]) == ("working", "good", "Working.", "earlier")
    settled = level(replace(e, state_since=at(-pl.GDMS_SETTLE_S - 60)), gdms=True)
    assert pl.row(settled, spec("101"), [phone(status="offline", checked=-60)])["verdict"]["tone"] == "warning"


def test_a_site_outage_stays_the_sites_whatever_gdms_says():
    """§3.1's 3 a.m. test: one outage, never a setup problem per phone, on this page as on the Dashboard."""
    e1, e2 = (ep(x, state="offline", reason="absent", since=-60) for x in ("101", "102"))
    lv = level(e1, e2, gdms=True, sites={A: "outage"}, problems=(problem("site_offline", f"site:{A}", since=-60),))
    reads = [phone("k101", status="online", checked=-200), phone("k102", status="online", checked=-280, id="p2")]
    out = pl.rows(lv, [spec("101"), spec("102")], reads, {}, SITES)
    assert [(r["extension"], r["verdict"]["code"], r["verdict"]["whose"]) for r in out] == [("101", "site_offline", "site"), ("102", "site_offline", "site")]
    card = pane.phones(lv.st, list(SITES.items()), T0)
    assert [(o["extension"], o["verdict"]) for o in card["offline"]] == [(r["extension"], r["verdict"]["code"]) for r in out]
    # GDMS still reads them online long after the outage began (the route to the phone system broken, not the internet): still the site's
    late = level(*(replace(e, state_since=at(-pl.GDMS_SETTLE_S - 60)) for e in (e1, e2)), gdms=True, sites={A: "outage"})
    fresh = [phone("k101", status="abnormal", checked=-30), phone("k102", status="online", checked=-30, id="p2")]
    assert {r["verdict"]["code"] for r in pl.rows(late, [spec("101"), spec("102")], fresh, {}, SITES)} == {"site_offline"}
    # GDMS's offline agrees with the outage; a working phone kept up beside it is still told what GDMS says
    assert pl.verdict(late, late.endpoints["e101"], "offline").code == "site_offline"


def test_an_expected_extension_gdms_reads_online_is_a_setup_problem_in_its_own_words():
    e = ep("103", state="offline", reason="absent", since=-120, seen=False)
    lv = level(e, gdms=True)
    v = pl.row(lv, spec("103"), [phone("k103", status="online", checked=-10)])["verdict"]
    assert (v["code"], v["action"], v["words"]) == ("config_problem", "reprovision", "The phone is on but can't sign in to the phone system.")
    assert pl.row(lv, spec("103"), [])["verdict"]["words"] == pane.NEVER_WORDS          # offline: the Dashboard's words
    assert pl.settled_after(e) is None              # no phone has ever come or gone on it: GDMS's recent word counts at once


def test_an_extension_not_monitored_is_never_red_and_sorts_after_the_working_ones():
    """It never raises a problem: the page's line counts it as not monitored, so the rows put it below the working ones, in gray."""
    eps = (ep("103", state="offline", reason="absent", since=-3600, monitored=False), ep("104"),
           ep("105", state="offline", reason="absent", since=-60), ep("106", monitored=False), ep("107", state="never_seen", seen=False, since=None))
    lv = level(*eps)
    out = pl.rows(lv, [spec(e.extension) for e in eps], [], {"e103": "no", "e106": "no"}, SITES)
    assert [(r["extension"], r["verdict"]["code"], r["verdict"]["tone"]) for r in out] == [
        ("105", "offline", "error"), ("104", "working", "good"), ("106", "working", "good"), ("103", "offline", "neutral"),
        ("107", "no_phone", "neutral")]
    s = pl.summary(pane.phones(lv.st, list(SITES.items()), T0))
    assert s["offline"] == sum(1 for r in out if r["verdict"]["tone"] == "error") == 1 and s["not_monitored"] == 2
    assert pl.unmonitored(lv.endpoints["e103"]) and not pl.unmonitored(lv.endpoints["e107"]) and not pl.unmonitored(None)
    # its own page says the same
    assert pl.detail(lv, spec("103"), [], Expectation("no"), set(), False)["verdict"]["tone"] == "neutral"
    # expected once and never used, then set back to "not monitored": no phone yet, as one never expected reads (never "Expected, ...")
    back = level(ep("108", state="offline", reason="absent", since=-600, seen=False, monitored=False), ep("109", state="never_seen", seen=False))
    out = pl.rows(back, [spec("108"), spec("109")], [], {"e108": "no"}, SITES)
    assert [(r["extension"], r["verdict"]["code"], r["verdict"]["tone"], r["verdict"]["words"]) for r in out] == [
        ("108", "no_phone", "neutral", pl.NO_PHONE_WORDS), ("109", "no_phone", "neutral", pl.NO_PHONE_WORDS)]


def test_while_the_snapshot_cant_be_shown_every_extension_says_the_one_sentence():
    e = ep("101")
    none = level(e, live_at=None)
    assert pl.verdict(none, none.endpoints["e101"], "online") == rules.Verdict("unknown", "neutral", None, pane.NONE_WORDS)
    stale = level(e, live_at=at(-pane.SNAPSHOT_STALE_S - 1))
    assert pl.verdict(stale, e, None) == rules.Verdict("unknown", "neutral", None, pane.STALE_WORDS, since=at(-91))
    blind = level(e, live_ok=False, instance="blind", instance_since=at(-200))
    assert pl.verdict(blind, e, None) == rules.Verdict("unknown", "neutral", "photon", pane.BLIND_WORDS, since=at(-200))
    down = level(e, instance="engine_down", instance_since=at(-40))
    v = pl.verdict(down, e, "online")
    assert (v.code, v.tone, v.whose, v.words, v.since) == ("unknown", "warning", "photon", rules.CUSTOMER_ENGINE_WORDS, at(-40))
    # the monitor has not listed the extension yet (published since its last read)
    assert pl.verdict(level(), None, None).words == pane.NONE_WORDS
    # a blind instance whose phone system `live` still reads: its phones as read
    half = level(e, instance="blind")
    assert half.instance == "blind" and pl.verdict(half, e, None).code == "working"


def test_a_site_outage_is_the_sites_and_a_phone_held_is_being_checked():
    eps = [ep(x, state="offline", reason="absent", since=-120) for x in ("101", "102")]
    lv = level(*eps, sites={A: "outage"})
    assert lv.site(A) == "outage" and pl.verdict(lv, eps[0], None).code == "site_offline"
    assert level(*eps).site(A) == "outage"                                            # not judged yet: from its phones
    held = level(ep("101", state="unknown", reason="held"))
    assert pl.verdict(held, held.endpoints["e101"], None).words == rules.HELD_WORDS


def test_the_phone_systems_column_lists_every_device_the_app_beside_the_desk_phone():
    lv = level(ep("101", app_devices=(APP,)), ep("102", state="offline", reason="unreachable", devices=(DESK,)),
               ep("103", state="offline", reason="absent", app_devices=(APP,)), ep("104", state="never_seen", seen=False, devices=(SOFT,)),
               ep("105", state="unknown", reason="stale"))
    col = {k: pl.engine_column(lv, e) for k, e in lv.endpoints.items()}
    assert col["e101"] == {"registered": True, "words": "Registered",
                           "devices": [{"class": "desk", "name": "Grandstream GXP2170"}, {"class": "app", "name": "PhotonVox app"}]}
    assert (col["e102"]["registered"], col["e102"]["words"]) == (False, "Not answering pings")
    assert (col["e103"]["words"], col["e103"]["devices"]) == ("No phone registered", [{"class": "app", "name": "PhotonVox app"}])
    assert (col["e104"]["registered"], col["e104"]["words"]) == (False, "No phone registered")
    assert (col["e105"]["registered"], col["e105"]["words"]) == (None, "Being checked")
    assert pl.engine_column(level(ep("101"), live_at=None), ep("101")) == {"registered": None, "words": None, "devices": []}
    assert pl.engine_column(lv, None) == {"registered": None, "words": None, "devices": []}


# ---- the Phones page ----

def test_rows_are_the_worst_first_with_both_sources_and_keep_to_the_sites_given():
    eps = [ep("101", since=-3600), ep("102", state="offline", reason="unreachable", since=-300), ep("103", state="never_seen", seen=False, since=None),
           ep("104", state="never_seen", seen=False, since=None, app_devices=(APP,)), ep("105", state="working_unverified"),
           ep("106", state="unknown", reason="stale"), ep("99"), ep("200", B), ep("150", B, kind="door", devices=(DOOR,))]
    lv = level(*eps, gdms=True, sites={A: "some_offline", B: "ok"})
    specs = [spec(e.extension, e.site_id, e.kind) for e in eps] + [spec("107")]          # 107: published since the monitor's last read
    phones = [phone(user="k101", status="offline")]
    out = pl.rows(lv, specs, phones, {"e103": "no"}, {A: "Main office"})
    assert [(r["extension"], r["verdict"]["code"], r["verdict"]["tone"]) for r in out] == [
        ("102", "offline", "error"), ("106", "unknown", "neutral"), ("107", "unknown", "neutral"), ("101", "working", "warning"),
        ("105", "working", "info"), ("99", "working", "good"), ("104", "app_only", "info"), ("103", "no_phone", "neutral")]
    first = out[3]
    assert first == {"id": "e101", "extension": "101", "name": "Person 101", "kind": "user", "site": A, "site_name": "Main office",
                     "state": "working", "monitored": True, "expect": "auto", "listed": True,
                     "verdict": {"code": "working", "tone": "warning", "whose": "phone",
                                 "words": "Working. Grandstream's cloud can't reach it, so remote changes won't arrive.",
                                 "since": "2026-12-14T14:00:00Z", "action": None},
                     "engine": {"registered": True, "words": "Registered", "devices": [{"class": "desk", "name": "Grandstream GXP2170"}]},
                     "gdms": {"state": "offline", "tone": "error", "words": "Offline", "since": None, "phones": 1}}
    assert next(r for r in out if r["extension"] == "103")["expect"] == "no"
    unlisted = next(r for r in out if r["extension"] == "107")
    assert (unlisted["listed"], unlisted["state"], unlisted["monitored"], unlisted["gdms"]["state"]) == (False, None, False, "no_phone")
    assert pl.row(lv, spec("108"), [], "yes")["monitored"] is True
    both = pl.rows(lv, specs, [], {}, SITES)
    assert [r["extension"] for r in both if r["site"] == B] == ["150", "200"]
    assert next(r for r in both if r["extension"] == "150")["kind"] == "door"


def test_the_pages_line_is_the_dashboards_card():
    card = pane.phones(level(ep("101"), ep("102", state="offline", reason="absent")).st, list(SITES.items()), T0)
    line = pl.summary(card)
    assert set(line) == set(pl.SUMMARY_KEYS) | {"offline"}
    assert (line["online"], line["total"], line["offline"]) == (1, 2, 1)
    assert pl.summary(pane.phones(level(ep("101"), live_at=None).st, list(SITES.items()), T0))["offline"] is None


# ---- one extension's page ----

def test_the_expectation_in_words():
    seen, never = ep("101"), ep("103", state="never_seen", seen=False, monitored=False)
    assert pl.expectation_json(Expectation(), seen) == {"value": "auto", "set_by": None, "set_at": None, "monitored": True, "words": pl.AUTO_ON,
                                                        "choices": ["auto", "yes", "no"]}
    assert pl.expectation_json(Expectation(), never)["words"] == pl.AUTO_OFF
    assert pl.expectation_json(Expectation(), None)["monitored"] is False
    x = pl.expectation_json(Expectation("yes", "Ada Owner", at(-60)), never)
    assert (x["monitored"], x["set_by"], x["set_at"], x["words"]) == (True, "Ada Owner", "2026-12-14T14:59:00Z", pl.EXPECT_WORDS["yes"])
    assert pl.expectation_json(Expectation("no"), seen)["monitored"] is False


@pytest.mark.parametrize("unreachable, voicemail, ring, app, want", [
    ("voicemail", True, "everywhere", False, pl.CALLS_VOICEMAIL),
    ("voicemail", False, "everywhere", False, pl.CALLS_UNANSWERED),
    ("none", True, "everywhere", False, pl.CALLS_UNANSWERED),
    ("voicemail", True, "everywhere", True, pl.CALLS_APP_VOICEMAIL),
    ("none", False, "app", True, pl.CALLS_APP),
    ("voicemail", True, "desk", True, pl.CALLS_VOICEMAIL),          # the app does not ring for this user
])
def test_where_calls_go_while_the_phone_is_offline_is_what_the_dashboard_says_meanwhile(unreachable, voicemail, ring, app, want):
    e = ep("101", app_devices=(APP,) if app else ())
    got = pl.offline_calls("user", unreachable, voicemail, ring, e)
    assert got == {"setting": unreachable, "voicemail": voicemail, "words": want}
    # level with pane.meanwhile for the same phone's problem
    p = problem("phone_offline", "endpoint:e101", data={"extension": "101"})
    said = pane.meanwhile([p], {A: unreachable}, {"101": voicemail}, {"101": A} if app and ring != "desk" else {})
    assert said[p.subject].replace("Meanwhile, calls to this phone", "") == want.replace("While this phone is offline, calls to it", "")


def test_where_a_call_rule_sends_calls_to_an_offline_phone_is_its_rules_words_unless_the_app_rings_first():
    desk, app = ep("101"), ep("101", app_devices=(APP,))
    assert pl.offline_calls("user", "voicemail", True, "everywhere", desk, "go to the General mailbox")["words"] == \
        "While this phone is offline, calls to it go to the General mailbox."
    assert pl.offline_calls("user", "none", True, "everywhere", None, "end")["words"] == pl.CALLS_UNANSWERED
    assert pl.offline_calls("user", "voicemail", True, "everywhere", app, "go to the General mailbox")["words"] == pl.CALLS_APP_VOICEMAIL
    assert pl.offline_calls("user", "voicemail", True, "desk", app, "ring Pat")["words"] == "While this phone is offline, calls to it ring Pat."
    assert pl.offline_calls("door", "voicemail", False, "desk", None, "ring Pat") is None


def test_a_door_station_takes_no_calls_and_an_extension_not_listed_yet_uses_its_site():
    assert pl.offline_calls("door", "voicemail", False, "desk", None) is None
    assert pl.offline_calls("user", "voicemail", True, "everywhere", None)["words"] == pl.CALLS_VOICEMAIL


def test_the_page_shows_its_own_problems_and_its_sites_outage():
    st = level(problems=(problem("phone_offline", "endpoint:e101"), problem("phone_offline", "endpoint:e102"),
                         problem("site_offline", f"site:{A}"), problem("site_offline", f"site:{B}", site=B),
                         problem("engine_down", "engine:i1:t1", site=None))).st
    assert [p.subject for p in pl.mine(st, spec("101"))] == ["endpoint:e101", f"site:{A}"]


def test_what_the_person_may_do_follows_their_capabilities_at_the_site():
    caps = pl.capabilities_at(lambda c: c in ("vox.phone_system.view", "vox.phone_system.build"))
    assert caps == frozenset({"vox.phone_system.view", "vox.phone_system.build"})
    assert pl.capabilities_at(lambda c: False) == frozenset()


def test_an_extensions_page_lists_its_devices_its_phones_and_what_may_be_done():
    e = ep("101", since=-3600, devices=(DESK, SOFT), app_devices=(APP,))
    lv = level(e, gdms=True)
    caps = {c for _k, _l, c in rules.ACTIONS}
    out = pl.detail(lv, spec("101"), [phone()], Expectation(), caps, False)
    assert [d["name"] for d in out["devices"]] == ["Grandstream GXP2170", "Zoiper"] and [d["class"] for d in out["app_devices"]] == ["app"]
    assert (out["reason"], out["state_since"], out["first_seen_at"], out["last_seen_at"], out["as_of"]) == (
        None, "2026-12-14T14:00:00Z", "2026-12-13T15:00:00Z", "2026-12-14T14:59:55Z", "2026-12-14T14:59:55Z")
    assert [p["words"] for p in out["phones"]] == ["Online"] and out["gdms"]["state"] == "online" and out["verdict"]["code"] == "working"
    acts = {a["key"]: a for a in out["actions"]}
    assert [k for k, a in acts.items() if a["available"]] == ["check", "expect", "unreachable"]
    assert acts["acknowledge"]["why"] == rules.NO_PROBLEM
    assert {acts[k]["why"] for k in ("reboot", "reprovision", "factory_reset")} == {rules.NEEDS_GDMS}
    assert acts["move"]["why"] == rules.NEEDS_ENROLLMENT
    # with a problem open: it may be acknowledged; a viewer may only check
    assert next(a for a in pl.detail(lv, spec("101"), [], Expectation(), caps, True)["actions"] if a["key"] == "acknowledge")["available"]
    assert [a["key"] for a in pl.detail(lv, spec("101"), [], Expectation(), {"vox.phone_system.view"}, False)["actions"]] == ["check"]
    # a door station: nowhere for calls to go, no phone to move
    door = level(ep("150", B, kind="door", devices=(DOOR,)))
    keys = [a["key"] for a in pl.detail(door, spec("150", B, "door"), [], Expectation(), caps, False)["actions"]]
    assert "unreachable" not in keys and "move" not in keys and "check" in keys


def test_an_extensions_page_says_nothing_of_devices_while_the_snapshot_cant_be_shown_or_before_it_is_listed():
    out = pl.detail(level(ep("101"), live_at=None), spec("101"), [], Expectation(), set(), False)
    assert (out["devices"], out["app_devices"], out["verdict"]["words"], out["engine"]["registered"]) == ([], [], pane.NONE_WORDS, None)
    out = pl.detail(level(), spec("101"), [], Expectation("yes"), {"vox.phone_system.view"}, False)
    assert (out["listed"], out["state"], out["state_since"], out["reason"], out["first_seen_at"], out["last_seen_at"]) == (
        False, None, None, None, None, None)
    assert out["expect"]["monitored"] is True and [a["key"] for a in out["actions"]] == ["check"]


@pytest.mark.parametrize("to, detail, words", [
    ("working", None, "Working"), ("working_unverified", None, "Registered (not pinged)"),
    ("offline", "unreachable", "Offline: not answering pings"), ("offline", "absent", "Offline: not registered"),
    ("offline", None, "Offline"), ("unknown", "engine", "Being checked: the phone engine is reconnecting phones"),
    ("unknown", "held", "Being checked: is it the site or the phone system?"), ("unknown", "stale", "Being checked: no fresh read"),
    ("unknown", "blind", "Not visible: PhotonVox can't see the phone system"), ("unknown", "other", "Being checked"),
    ("never_seen", None, "No phone connected"), ("never_seen", "extension changed", "Extension changed: waiting for a phone"),
    ("removed", None, "Removed from the phone system"), ("something_new", None, "something_new"),
])
def test_each_state_change_in_words(to, detail, words):
    assert pl.event_json(at(-30), "working", to, detail) == {"at": "2026-12-14T14:59:30Z", "from": "working", "to": to, "words": words}


def test_every_state_and_reason_the_rules_write_has_its_words():
    assert set(pl.STATE_WORDS) | {"offline", "unknown"} == set(rules.ENDPOINT_STATES)
    assert set(pl.REASON_WORDS) == set(rules.REASONS)
    assert set(pl.ENGINE_WORDS) | {"offline", "removed"} == set(rules.ENDPOINT_STATES)
    assert set(pl.OFFLINE_ENGINE_WORDS) == set(rules.OFFLINE_REASONS)
    assert set(pl.VERDICT_ORDER) == set(rules.VERDICTS) and set(pl.TONE_ORDER) == set(rules.TONES)
    assert set(pl.GDMS_COLUMN) == {"not_connected", "no_phone", "adding", "removing", "failed", "missing", "unknown", "earlier", "stale", *pl.SEEN}
    assert pl.GDMS_SETTLE_S == 2 * enroll.SETTLED_S < pl.GDMS_STALE_S
    assert pl.VERDICT_ORDER["working"] < pl.NOT_MONITORED_ORDER < min(pl.VERDICT_ORDER[k] for k in ("app_only", "no_phone"))


# ---- Check now ----

SETTINGS = MonitorSettings(pinging_profiles=frozenset({"internal"}))


def reg(ext, ua="Grandstream GXP2170 1.0.11.23", ping="reachable", profile="internal", **kw):
    return {"extension": ext, "agent": ua, "expires_s": 300, "reachable": ping == "reachable", "ping": ping, "profile": profile, **kw}


@pytest.mark.parametrize("regs, state, registered, words", [
    ([reg("101")], "up", True, pl.CHECK_WORDS["up"]),
    ([reg("101", profile="external")], "up_unverified", True, pl.CHECK_WORDS["up_unverified"]),
    ([reg("101", ping="unreachable")], "unreachable", False, pl.CHECK_WORDS["unreachable"]),
    ([reg("101"), reg("101", "PhotonVox-Gateway/0.4.0 device=0a1b2c3d4e", profile="apps")], "up", True,
     pl.CHECK_WORDS["up"] + pl.CHECK_APP_TOO),
    ([reg("101", "PhotonVox-Gateway/0.4.0 device=0a1b2c3d4e", profile="apps")], "absent", False, pl.CHECK_APP_ONLY),
    ([reg("101", "Zoiper rv5.6.1")], "absent", False, pl.CHECK_SOFT_ONLY),
    ([reg("102"), "not a registration"], "absent", False, pl.CHECK_WORDS["absent"]),
])
def test_check_now_says_what_the_engine_says_of_the_extension_now(regs, state, registered, words):
    out = pl.check({"registrations": regs, "channels": []}, spec("101"), set(), SETTINGS, T0)
    assert (out["ok"], out["state"], out["registered"], out["words"], out["error"], out["at"]) == (
        True, state, registered, words, None, "2026-12-14T15:00:00Z")
    assert len(out["devices"]) == sum(1 for r in regs if isinstance(r, dict) and r["extension"] == "101")


def test_check_now_classes_a_door_station_and_never_returns_an_address():
    out = pl.check({"registrations": [reg("150", "Grandstream GDS3710 1.0.11.13 192.168.1.50")]}, spec("150", B, "door"), {"150"}, SETTINGS, T0)
    [d] = out["devices"]
    assert (d["class"], d["name"], out["state"]) == ("door", "Grandstream GDS3710", "up")
    assert "192.168" not in repr(out)
    # an agent older than 0.2.0 sends no three-way ping: its true/false decides
    old = pl.check({"registrations": [reg("101", ping=None, reachable=True)]}, spec("101"), set(), SETTINGS, T0)
    assert old["state"] == "up" and pl.check({}, spec("101"), set(), SETTINGS, T0)["state"] == "absent"


def test_a_check_that_failed_says_so_with_the_failures_kind_only():
    assert pl.check_failed("AgentTimeout", T0) == {"at": "2026-12-14T15:00:00Z", "ok": False, "registered": None, "state": None,
                                                   "words": pl.CHECK_FAILED, "error": "AgentTimeout", "devices": []}


# ---- Yealink phones (docs/YEALINK.md): PhotonVox's own files instead of GDMS ----

def yealink(state="ready", seen=-3600, **kw):
    return DeskPhone(kw.pop("id", "y1"), "k101", A, "00:15:65:AB:CD:EF", "T46S", state, "unknown", "66.86.0.15", None, vendor="yealink",
                     seen_at=at(seen) if seen is not None else None, **kw)


@pytest.mark.parametrize("phones, state, tone, since", [
    ((yealink(),), "set_up", "good", -3600), ((yealink(seen=None),), "waiting", "info", None), ((yealink(seen=-4 * 86400),), "quiet", "warning", -4 * 86400),
    ((yealink("enrolling", None),), "adding", "info", None), ((yealink("removing"),), "removing", "info", -3600), ((yealink("failed", None),), "failed", "error", None),
    ((yealink(), yealink(seen=-4 * 86400, id="y2")), "quiet", "warning", -3600),
])
def test_an_extension_with_only_yealinks_says_whether_they_fetched_their_settings(phones, state, tone, since):
    row = pl.row(level(ep("101")), spec("101"), phones)
    assert (row["gdms"]["state"], row["gdms"]["tone"], row["gdms"]["phones"], row["gdms"]["vendor"]) == (state, tone, len(phones), "yealink")
    assert row["gdms"]["since"] == (pl._iso(at(since)) if since is not None else None)
    assert row["verdict"]["code"] == "working"                      # the engine's word alone decides, with GDMS connected or not
    assert pl.row(level(ep("101"), gdms=True), spec("101"), phones)["verdict"] == row["verdict"]


def test_beside_a_grandstream_the_column_stays_gdmss():
    lv = level(ep("101"), gdms=True)
    alone, both = pl.row(lv, spec("101"), (phone(),)), pl.row(lv, spec("101"), (phone(), yealink()))
    assert both["gdms"] == alone["gdms"] and "vendor" not in alone["gdms"]


def test_the_extensions_page_names_a_yealink_and_when_it_was_here():
    mine, theirs = pl.desk_phone_json(yealink(), False, T0), pl.desk_phone_json(phone(), True, T0)
    assert (mine["vendor"], mine["words"], mine["checked_at"], mine["firmware"]) == ("yealink", "Set up", pl._iso(at(-3600)), "66.86.0.15")
    assert "vendor" not in theirs and theirs["words"] == "Online"
