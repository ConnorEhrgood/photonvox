"""The customer level of the monitoring pane (app/monitor/pane.py; STEP5-PLAN §3.12, WP6) row by row: whether a stored snapshot can be
shown, the Phones card (online, offline since, a site outage in one sentence, extensions without a phone, the app), the open problems worst
first with what callers get meanwhile, and /v1/summary's line for one organization, its sites and across organizations. Plain rows: the
endpoints and problems are the rules' own dataclasses, as app/monitor/reads.py builds them from the stored rows."""
from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest

from app.monitor import pane, rules
from app.monitor.classify import Device
from app.monitor.pane import Line, Stored, across, meanwhile, org_line, phones, troubles, view
from app.monitor.rules import Endpoint, EndpointSpec, Problem

T0 = datetime(2026, 12, 14, 15, 0, tzinfo=timezone.utc)
A, B, C = "site-a", "site-b", "site-c"
SITES = [(A, "Main office"), (B, "Annex"), (C, "Warehouse")]


def at(s):
    return T0 + timedelta(seconds=s)


DESK = Device("desk", "internal", "reachable", True, 300, "Grandstream", "GXP2170", "1.0.11.23")
APP = Device("app", "apps", "reachable", True, 300, device="d1")
SOFT = Device("soft", "internal", "reachable", True, 300, "Zoiper")


def ep(ext, site=A, state="working", since=-600, kind="user", seen=True, monitored=True, **kw):
    spec = EndpointSpec(f"e{ext}", "ps1", "t1", kind, f"k{ext}", ext, f"Person {ext}", site)
    return replace(Endpoint.new(spec), state=state, state_since=at(since) if since is not None else None, monitored=monitored,
                   first_seen_at=at(-86400) if seen else None, devices=kw.pop("devices", (DESK,) if state in rules.WORKING else ()), **kw)


def problem(kind, subject, since=-120, site=None, audience=None, cleared=None, **kw):
    k = rules.KINDS[kind]
    return Problem(kind, subject, audience or k.audience, k.whose, k.severity, kw.pop("words", f"{kind} words"), at(since), at(since + 5),
                   at(0), "t1", site, "i1", kw.pop("data", {}), cleared_at=at(cleared) if cleared is not None else None,
                   id=f"p-{kind}-{subject}", **kw)


def stored(*eps, problems=(), **kw):
    base = dict(endpoints=tuple(eps), live_at=at(-5), live_ok=True, instance="ok", instance_since=at(-86400), problems=tuple(problems))
    base.update(kw)
    return Stored(**base)


OFFICE = [ep("101"), ep("102"), ep("103"), ep("200", B), ep("150", B, kind="door")]


# ---- can the snapshot be shown ----

def test_the_snapshot_is_shown_only_while_it_is_fresh_and_the_engine_reads_well():
    assert view(stored(live_at=None), T0) == pane.View("none", None, pane.NONE_WORDS)
    assert view(stored(live_at=at(-pane.SNAPSHOT_STALE_S - 1)), T0) == pane.View("stale", at(-91), pane.STALE_WORDS)
    assert view(stored(live_at=at(-pane.SNAPSHOT_STALE_S)), T0).state == "ok"            # the boundary is still fresh
    assert pane.SNAPSHOT_STALE_S == rules.STALE_AFTER_S + rules.LIVE_EVERY_MAX_S == 90
    # the engine reports itself broken: at once from the instance's state, or the organization's own problem (open, not back to normal)
    assert view(stored(instance="engine_down", instance_since=at(-40)), T0) == pane.View("engine_down", at(-40), rules.CUSTOMER_ENGINE_WORDS)
    assert view(stored(instance="engine_down", instance_since=None), T0).since is None
    down = problem("engine_down", "engine:i1:t1", since=-400)
    assert view(stored(problems=[down]), T0) == pane.View("engine_down", at(-400), rules.CUSTOMER_ENGINE_WORDS)
    assert view(stored(problems=[down], instance="engine_down", instance_since=at(-30)), T0).since == at(-400)
    assert view(stored(problems=[replace(down, cleared_at=at(-10))]), T0).state == "ok"
    # PhotonVox can't read the phone system: its agent is silent, or its own `live` has failed for STALE_AFTER_S
    assert view(stored(live_ok=False, instance="blind", instance_since=at(-200)), T0) == pane.View("blind", at(-200), pane.BLIND_WORDS)
    assert view(stored(live_ok=False, instance="unknown", instance_since=None), T0) == pane.View("blind", None, pane.BLIND_WORDS)
    assert view(stored(live_ok=False, failing_since=at(-60)), T0) == pane.View("blind", at(-60), pane.BLIND_WORDS)
    assert view(stored(live_ok=False, failing_since=at(-59)), T0).state == "ok"           # one failed read is not blindness
    assert view(stored(live_ok=False), T0).state == "ok"
    assert view(stored(instance="blind"), T0).state == "ok"                              # `status` silent but `live` reads: phones as read


# ---- the Phones card ----

def test_every_phone_working():
    card = phones(stored(*OFFICE), SITES, T0)
    assert (card["state"], card["words"], card["stale"], card["as_of"]) == ("ok", None, False, "2026-12-14T14:59:55Z")
    assert (card["online"], card["total"], card["offline"], card["unknown"], card["devices"]) == (5, 5, [], 0, 5)
    assert [(s["id"], s["state"], s["summary"], s["short"], s["outage"]) for s in card["sites"]] == [
        (A, "ok", "ok", "3 of 3 phones online", False), (B, "ok", "ok", "2 of 2 phones online", False)]   # the warehouse has no phones


def test_one_phone_offline_says_since_when_and_whose():
    card = phones(stored(ep("101", state="offline", since=-300, reason="unreachable"), *OFFICE[1:],
                         sites={A: "some_offline", B: "ok"}), SITES, T0)
    assert (card["online"], card["total"]) == (4, 5)
    (row,) = [r for r in card["offline"]]
    assert row == {"id": "e101", "extension": "101", "name": "Person 101", "kind": "user", "site": A, "since": "2026-12-14T14:55:00Z",
                   "verdict": "offline", "tone": "error", "whose": "phone", "words": rules.OFFLINE_WORDS, "folded": False}
    main = card["sites"][0]
    assert (main["state"], main["online"], main["offline"], main["summary"], main["short"]) == ("some_offline", 2, 1, "attention", "2 of 3 phones online")


def test_offline_phones_are_listed_oldest_first_and_an_expected_one_never_seen_says_so():
    card = phones(stored(ep("103", state="offline", since=-60), ep("102", state="offline", since=-900), ep("101", state="offline", since=-900),
                         ep("104", state="offline", since=-30, seen=False), sites={A: "some_offline"}), SITES[:1], T0)
    assert [r["extension"] for r in card["offline"]] == ["101", "102", "103", "104"]
    assert card["offline"][-1]["words"] == pane.NEVER_WORDS


def test_a_site_outage_is_one_sentence_and_a_phone_offline_before_it_keeps_its_own_line():
    words = "Main office lost its connection: all 3 phones went offline together. Usually the site's internet or power."
    eps = [ep("101", state="offline", since=-200), ep("102", state="offline", since=-190), ep("103", state="offline", since=-86000)]
    probs = [problem("site_offline", f"site:{A}", since=-200, site=A, words=words),
             problem("phone_offline", "endpoint:e103", since=-86000, site=A)]
    card = phones(stored(*eps, ep("200", B), problems=probs, sites={A: "outage", B: "ok"}), SITES, T0)
    rows = {r["extension"]: r for r in card["offline"]}
    assert (rows["101"]["folded"], rows["102"]["folded"], rows["103"]["folded"]) == (True, True, False)
    assert rows["101"]["verdict"] == "site_offline" and rows["101"]["words"] == "The site's internet or power is down."
    main = card["sites"][0]
    assert (main["outage"], main["since"], main["words"], main["summary"], main["short"]) == (
        True, "2026-12-14T14:56:40Z", words, "down", "Lost its connection · 0 of 3 phones online")
    # held unknown by the rules (the site reads unknown) while its problem stays open: still the outage
    held = phones(stored(*eps, problems=probs, sites={A: "unknown"}), SITES[:1], T0)["sites"][0]
    assert (held["outage"], held["summary"], held["words"]) == (True, "down", words)
    # the rules say outage before the problem is read back: one sentence still, in the card's own words
    early = phones(stored(*eps, sites={A: "outage"}), SITES[:1], T0)["sites"][0]
    assert (early["outage"], early["since"], early["words"]) == (True, None, "Lost its connection · 0 of 3 phones online")


def test_a_site_the_rules_have_not_judged_reads_from_its_phones_and_unknown_says_checking():
    card = phones(stored(ep("101", state="offline", since=-30), ep("102"), sites={}), SITES[:1], T0)
    assert card["sites"][0]["state"] == "some_offline"                                    # rules.site_verdict of its phones alone
    one = phones(stored(ep("101", state="unknown", reason="held"), ep("102", state="offline"), sites={A: "unknown"}), SITES[:1], T0)
    assert (one["unknown"], one["sites"][0]["summary"], one["sites"][0]["short"]) == (1, "unknown", "Checking the phones")
    assert one["offline"][0]["words"] == rules.HELD_WORDS                                # not judged yet: never "the phone, its cable"
    alone = phones(stored(ep("101", state="offline", since=-30), sites={A: "phone_or_site"}), SITES[:1], T0)
    assert alone["sites"][0]["summary"] == "attention" and "the site's internet or power" in alone["offline"][0]["words"]


def test_extensions_without_a_phone_the_app_and_extensions_not_monitored():
    eps = [ep("101"), ep("102", state="never_seen", since=None, seen=False, monitored=False),
           ep("103", state="never_seen", since=None, seen=False, monitored=False, app_devices=(APP,)),
           ep("104", state="working", monitored=False), ep("105", app_devices=(APP, APP)), ep("106", state="removed", monitored=False)]
    card = phones(stored(*eps), SITES[:1], T0)
    assert (card["online"], card["total"], card["no_phone"], card["app_only"], card["not_monitored"], card["apps"]) == (2, 2, 2, 1, 1, 3)
    # a softphone or the app never makes a phone online: an extension only they use is never_seen (classify), so not counted
    soft = ep("107", state="never_seen", since=None, seen=False, monitored=False, devices=(SOFT,))
    assert phones(stored(soft), SITES[:1], T0)["total"] == 0


def test_a_blind_instance_whose_phone_system_still_reads_shows_its_phones():
    card = phones(stored(ep("101", state="offline", since=-100), ep("102", state="unknown", reason="blind"), instance="blind",
                         sites={A: "unknown"}), SITES[:1], T0)
    assert card["state"] == "ok" and card["offline"][0]["words"] == rules.HELD_WORDS
    assert phones(stored(ep("102", state="unknown", reason="blind"), ep("103", state="offline"), instance="blind", sites={A: "some_offline"}),
                  SITES[:1], T0)["offline"][0]["words"] == rules.OFFLINE_WORDS


def test_phones_the_rules_hold_unknown_are_being_checked_with_the_rules_words_never_offline():
    """§3.1's restart row: within ENGINE_GRACE_S of FreeSWITCH restarting, phones the rules hold unknown read "The phone engine restarted;
    phones are reconnecting.", never offline, and no customer is alarmed; the engine's other holds, PhotonVox's inference and a missing read
    in the rules' own words for them."""
    back = [ep("101"), ep("102")]
    held = [ep(x, state="unknown", reason="engine", since=-40) for x in ("103", "104", "105", "106", "107")]
    restart = stored(*back, *held, sites={A: "unknown"}, restarted_at=at(-45))
    card = phones(restart, SITES[:1], T0)
    assert (card["state"], card["online"], card["total"], card["unknown"], card["offline"]) == ("ok", 2, 7, 5, [])
    assert card["checking"] == {"reason": "restarted", "words": rules.RESTART_WORDS, "since": "2026-12-14T14:59:15Z"}
    assert card["sites"][0]["summary"] == "unknown" and card["sites"][0]["short"] == "Checking the phones"
    # not within the grace of a restart: the engine's own word for held phones; PhotonVox's inference; a missing read; can't see
    old = phones(replace(restart, restarted_at=at(-rules.ENGINE_GRACE_S)), SITES[:1], T0)["checking"]
    assert old == {"reason": "engine", "words": rules.UNKNOWN_WORDS["engine"], "since": "2026-12-14T14:59:20Z"}
    inferred = stored(*back, ep("103", state="unknown", reason="held", since=-30), ep("104", state="unknown", reason="stale", since=-90))
    assert phones(inferred, SITES[:1], T0)["checking"] == {"reason": "held", "words": rules.HELD_WORDS, "since": "2026-12-14T14:59:30Z"}
    stale = phones(stored(*back, ep("104", state="unknown", reason="stale", since=-90)), SITES[:1], T0)["checking"]
    assert stale["reason"] == "stale" and stale["words"] == "Live status isn't available right now."
    assert phones(stored(*back, ep("104", state="unknown", reason="stale"), restarted_at=at(-60)), SITES[:1], T0)["checking"]["reason"] == "restarted"
    blind = phones(stored(*back, ep("104", state="unknown", reason="blind"), instance="blind", restarted_at=at(-60)), SITES[:1], T0)
    assert blind["checking"]["reason"] == "blind" and blind["checking"]["words"] == "We can't see the phone system right now."
    assert phones(stored(*back), SITES[:1], T0)["checking"] is None
    assert phones(stored(*back, *held, live_at=None), SITES[:1], T0)["checking"] is None          # not shown: the card's one sentence


def test_a_site_the_rules_still_hold_whose_phones_all_read_again_says_what_they_read():
    """After a restart the rules hold every site for ENGINE_GRACE_S; once its phones read again the site says so, not "checking"."""
    card = phones(stored(ep("101"), ep("102"), ep("200", B), ep("201", B, state="offline", since=-86400),
                         sites={A: "unknown", B: "unknown"}, restarted_at=at(-120)), SITES[:2], T0)
    assert card["checking"] is None
    assert [(s["state"], s["summary"], s["short"]) for s in card["sites"]] == [
        ("unknown", "ok", "2 of 2 phones online"), ("unknown", "attention", "1 of 2 phones online")]


def test_phones_registered_where_the_engine_does_not_ping_say_a_pulled_cable_shows_late():
    """Decision 4: where the profile does not ping, "online" is "registered", and the pane says so once."""
    tail = rules.phone_verdict(ep("101", state="working_unverified"), None, "ok", "ok").words
    assert tail == "Registered. " + pane.UNVERIFIED_WORDS                                     # the rules' own words, kept level
    every = phones(stored(ep("101", state="working_unverified"), ep("102", state="working_unverified")), SITES[:1], T0)
    assert (every["online"], every["unverified"], every["unverified_words"]) == (2, 2, pane.UNVERIFIED_WORDS)
    some = phones(stored(ep("101", state="working_unverified"), ep("102")), SITES[:1], T0)
    assert (some["unverified"], some["unverified_words"]) == (1, pane.SOME_UNVERIFIED_WORDS)
    assert phones(stored(ep("101")), SITES[:1], T0)["unverified_words"] is None
    assert phones(stored(ep("101", state="working_unverified"), live_at=None), SITES[:1], T0)["unverified"] is None


@pytest.mark.parametrize("variant", ["profile_gone", "agent_silent"])
def test_the_2026_12_11_outage_replayed_never_alarms_the_customer(variant, monkeypatch):
    """The 2026-12-11 demo outage through the real rules (tests/unit/test_monitor_timelines.py's replay), each cycle stored and read back
    as app/monitor/reads.py builds it: while phones are held unknown the card says why in the rules' words and the line is never `ok`, never
    reads "0 of N online"; after FreeSWITCH restarts, §3.1's restart sentence; no phone but the unplugged conference room is ever offline."""
    from types import SimpleNamespace as Row

    from app import demo
    from app.monitor import reads, store
    from tests.unit.test_monitor_timelines import replay_run
    monkeypatch.setattr(store, "_uuid", lambda v: v)                   # the replay's ids are not UUIDs
    _run, seen = replay_run(variant)
    sites = [(k, v[1]) for k, v in demo.SITES.items()]
    said = set()
    for now, c in seen:
        snap = c.snapshot
        system = Row(live_at=now, live_ok=not isinstance(snap.live_failing.get("ps-demo"), tuple),
                     rules_state=store.system_state(snap, "ps-demo"))
        st = reads.build(system, [Row(**store.endpoint_columns(e)) for e in snap.endpoints.values()],
                         [Row(id=None, **store.problem_columns(p)) for p in snap.problems], Row(**store.health_columns(snap, now)))
        card, line = phones(st, sites, now), org_line(BASE, True, True, st, sites, now)
        if card["state"] != "ok":
            continue
        assert [r["extension"] for r in card["offline"]] in ([], ["110"]), now
        if card["unknown"]:
            assert card["checking"]["words"] and line.state != "ok" and not line.summary.startswith("0 of"), (now, line)
            said.add(card["checking"]["words"])
    assert rules.RESTART_WORDS in said


@pytest.mark.parametrize("kw, state", [
    ({"live_at": None}, "none"), ({"live_at": at(-300)}, "stale"), ({"instance": "engine_down"}, "engine_down"),
    ({"instance": "blind", "live_ok": False}, "blind")])
def test_a_snapshot_that_cannot_be_shown_gives_no_counts_and_no_offline_phones(kw, state):
    card = phones(stored(ep("101", state="offline"), ep("102"), **kw), SITES[:1], T0)
    assert card["state"] == state and card["words"]
    assert (card["online"], card["offline"], card["unknown"], card["devices"]) == (None, [], None, None)       # never 0: not known
    assert card["total"] == 2 and card["stale"] == (state in ("none", "stale"))
    assert [(s["state"], s["summary"], s["short"], s["outage"], s["since"]) for s in card["sites"]] == [
        ("unknown", "unknown", card["words"], False, None)]


def test_only_the_sites_given():
    card = phones(stored(*OFFICE), [(B, "Annex")], T0)
    assert (card["online"], card["total"], [s["id"] for s in card["sites"]]) == (2, 2, [B])


# ---- the problems ----

def test_the_problems_most_urgent_first_customer_rows_only_at_the_sites_given():
    probs = [problem("phone_offline", "endpoint:e101", since=-50, site=A), problem("phone_offline", "endpoint:e102", since=-500, site=A),
             problem("site_offline", f"site:{B}", since=-100, site=B), problem("trunk_trouble", "trunk:t1", since=-30),
             problem("emergency_call", "call:c1", since=-10, site=A), problem("emergency_address_invalid", "location:l1", site=A),
             problem("phone_offline", "endpoint:e300", site=C),
             problem("engine_down", "instance:i1", audience="staff"),                       # staff's: never here
             problem("phone_offline", "endpoint:e103", since=-900, site=A, cleared=-20)]
    rows = troubles(stored(problems=probs), SITES[:2], {"p9": "Ada Owner"}, {f"site:{B}": pane.SITE_VOICEMAIL})
    assert [r["id"] for r in rows] == [
        "p-emergency_call-call:c1", "p-trunk_trouble-trunk:t1", f"p-site_offline-site:{B}", "p-emergency_address_invalid-location:l1",
        "p-phone_offline-endpoint:e102", "p-phone_offline-endpoint:e101", "p-phone_offline-endpoint:e103"]
    site_row = rows[2]
    assert (site_row["site"], site_row["site_name"], site_row["meanwhile"], site_row["whose"], site_row["severity"]) == (
        B, "Annex", pane.SITE_VOICEMAIL, "site", "error")
    assert rows[1]["site"] is None and rows[1]["site_name"] is None and rows[-1]["cleared_at"] == "2026-12-14T14:59:40Z"
    assert all(r["acknowledged"] is None for r in rows)


def test_an_acknowledgement_says_who_and_the_note():
    p = problem("site_offline", f"site:{A}", site=A, acknowledged_at=at(-60), acknowledged_by="p9", note="ISP ticket 123")
    (row,) = troubles(stored(problems=[p]), SITES, {"p9": "Ada Owner"})
    assert row["acknowledged"] == {"at": "2026-12-14T14:59:00Z", "by": "Ada Owner", "note": "ISP ticket 123"}
    (row,) = troubles(stored(problems=[p]), SITES)
    assert row["acknowledged"]["by"] is None and row["meanwhile"] is None


def test_what_callers_get_meanwhile_follows_the_sites_setting_and_the_users_voicemail():
    probs = [problem("site_offline", f"site:{A}", site=A), problem("site_offline", f"site:{B}", site=B),
             problem("phone_offline", "endpoint:e101", site=A, data={"extension": "101"}),
             problem("phone_offline", "endpoint:e102", site=A, data={"extension": "102"}),
             problem("phone_offline", "endpoint:e200", site=B, data={"extension": "200"}),
             problem("phone_offline", "endpoint:e150", site=A, data={"extension": "150"}),        # a door station: no voicemail, no line
             problem("phone_offline", "endpoint:e900", site=C, data={"extension": "900"}),        # a site the document no longer has
             problem("trunk_trouble", "trunk:t1")]
    got = meanwhile(probs, {A: "voicemail", B: "none"}, {"101": True, "102": False, "200": True, "900": True})
    assert got == {f"site:{A}": pane.SITE_VOICEMAIL, f"site:{B}": pane.SITE_UNANSWERED, "endpoint:e101": pane.PHONE_VOICEMAIL,
                   "endpoint:e102": pane.PHONE_UNANSWERED, "endpoint:e200": pane.PHONE_UNANSWERED}
    # the PhotonVox app still connected (and the user's calls ring it): the extension is reachable, so calls ring the app, then the
    # user's own voicemail; never "go to voicemail" beside the offline row's "The PhotonVox app is still connected."
    app = meanwhile(probs, {A: "voicemail", B: "none"}, {"101": True, "102": False, "200": True}, {"101": A, "102": A, "200": B})
    assert app == {f"site:{A}": pane.SITE_APP_VOICEMAIL, f"site:{B}": pane.SITE_APP_UNANSWERED, "endpoint:e101": pane.PHONE_APP_VOICEMAIL,
                   "endpoint:e102": pane.PHONE_APP, "endpoint:e200": pane.PHONE_APP_VOICEMAIL}


# ---- /v1/summary ----

BASE = ("ok", "Phone system up to date (version 3)")


def line(st, base=BASE, sites=SITES, viewer=True, published=True):
    return org_line(base, published, viewer, st, sites, T0)


def test_the_line_counts_the_phones_once_the_monitor_reads_them():
    ln = line(stored(*OFFICE, sites={A: "ok", B: "ok"}))
    assert (ln.state, ln.summary, ln.online, ln.total) == ("ok", "5 of 5 phones online", 5, 5)
    assert ln.sites == ((A, "ok", "3 of 3 phones online"), (B, "ok", "2 of 2 phones online"))
    assert line(stored()).summary == "No phones connected yet" and line(stored()).state == "ok"


def test_a_site_outage_is_down_and_names_the_site():
    eps = [ep("101", state="offline", since=-200), ep("102", state="offline", since=-190), ep("103", state="offline", since=-180)]
    ln = line(stored(*eps, *OFFICE[3:], problems=[problem("site_offline", f"site:{A}", site=A)], sites={A: "outage", B: "ok"}))
    assert (ln.state, ln.summary) == ("down", "2 of 5 phones online · Main office lost its connection")
    assert ln.sites == ((A, "down", "Lost its connection · 0 of 3 phones online"), (B, "ok", "2 of 2 phones online"))


def test_some_phones_offline_and_other_problems_need_attention_and_the_carrier_or_engine_is_down():
    one = line(stored(ep("101", state="offline"), *OFFICE[1:], sites={A: "some_offline", B: "ok"}))
    assert (one.state, one.summary, one.sites[0][1]) == ("attention", "4 of 5 phones online", "attention")
    trunk = line(stored(*OFFICE, problems=[problem("trunk_trouble", "trunk:t1")]))
    assert (trunk.state, trunk.summary) == ("down", "5 of 5 phones online · outside calls are not getting through")
    route = line(stored(*OFFICE, problems=[problem("emergency_route_down", "emergency:i1:t1")]))
    assert (route.state, route.summary) == ("down", "5 of 5 phones online · 911 calls will not go through right now")
    call = line(stored(*OFFICE, problems=[problem("emergency_call", "call:c1", site=A), problem("emergency_address_invalid", "location:l", site=A)]))
    assert (call.state, call.summary) == ("attention", "5 of 5 phones online · 911 was called · a 911 address needs fixing")
    back = line(stored(*OFFICE, problems=[problem("trunk_trouble", "trunk:t1", cleared=-5)]))
    assert back.state == "ok"                                                           # back to normal: no longer counted
    staff = line(stored(*OFFICE, problems=[problem("engine_down", "instance:i1", audience="staff")]))
    assert staff.state == "ok"                                                          # never a customer's line
    elsewhere = line(stored(*OFFICE, problems=[problem("site_offline", f"site:{C}", site=C)]), sites=SITES[:2])
    assert elsewhere.state == "ok"                                                      # not one of the person's sites


def test_a_933_call_is_the_911_address_check_never_911_was_called():
    """collector.emergency_want opens an emergency_call for 933 too (Connor's check after every production change): the line names it
    as the address check and it needs no one's attention; a 911 call beside it is still told."""
    check = problem("emergency_call", "call:c933", site=A, data={"dialed": "933", "extension": "101"},
                    words="933 was called from Person 101 at Main office. (933 is the 911 address check.)")
    ln = line(stored(*OFFICE, problems=[check]))
    assert (ln.state, ln.summary) == ("ok", "5 of 5 phones online · 933 was called (the 911 address check)")
    both = line(stored(*OFFICE, problems=[check, problem("emergency_call", "call:c911", site=A, data={"dialed": "911"})]))
    assert (both.state, both.summary) == ("attention", "5 of 5 phones online · 911 was called · 933 was called (the 911 address check)")
    assert [r["id"] for r in troubles(stored(problems=[check]), SITES)] == ["p-emergency_call-call:c933"]    # still shown on the pane


def test_phones_being_checked_are_never_ok_on_the_line():
    """The contract's `ok` is "all well": while the rules hold phones unknown (a restart's grace, here) the line is `unknown`, counts what
    it knows, and says why; a phone offline or a problem still needs attention first."""
    back, held = [ep("101"), ep("102")], [ep(x, state="unknown", reason="engine") for x in ("103", "104", "105", "106", "107")]
    ln = line(stored(*back, *held, sites={A: "unknown"}, restarted_at=at(-45)), sites=SITES[:1])
    assert (ln.state, ln.summary, ln.online, ln.total) == ("unknown", "2 of 7 phones online · 5 being checked · the phone engine restarted", 2, 7)
    assert ln.sites == ((A, "unknown", "Checking the phones"),)
    every = line(stored(*held, sites={A: "unknown"}), sites=SITES[:1])
    assert (every.state, every.summary) == ("unknown", "Checking all 5 phones · the phone engine is reconnecting phones")
    one = line(stored(held[0], sites={A: "unknown"}), sites=SITES[:1])
    assert one.summary == "Checking the phone · the phone engine is reconnecting phones"
    none_up = line(stored(ep("101", state="offline"), *held, problems=[problem("phone_offline", "endpoint:e101", site=A)], sites={A: "unknown"}),
                   sites=SITES[:1])
    assert (none_up.state, none_up.summary) == ("attention", "Checking 5 of 6 phones · the phone engine is reconnecting phones")
    quiet = line(stored(*back, ep("103", state="unknown", reason="stale"), sites={A: "unknown"}), sites=SITES[:1])
    assert (quiet.state, quiet.summary) == ("unknown", "2 of 3 phones online · 1 being checked")


def test_the_phone_systems_own_trouble_is_kept_in_the_line():
    ln = line(stored(*OFFICE), base=("attention", "Changes made outside PhotonVox were found"))
    assert (ln.state, ln.summary) == ("attention", "5 of 5 phones online · Changes made outside PhotonVox were found")


def test_every_phone_unknown_reads_unknown():
    ln = line(stored(ep("101", state="unknown", reason="stale"), ep("102", state="unknown", reason="stale"), sites={A: "unknown"}))
    assert (ln.state, ln.sites[0][1:]) == ("unknown", ("unknown", "Checking the phones"))


def test_before_the_monitor_reads_while_it_is_stale_blind_or_the_engine_is_down():
    assert line(stored(live_at=None)) == Line("ok", "Phone system up to date (version 3) · phones not monitored yet")
    assert line(stored(live_at=at(-600))) == Line("unknown", "Phone system up to date (version 3) · phone status isn't available right now")
    assert line(stored(live_at=at(-600)), base=("attention", "The last change could not be published")).state == "attention"
    assert line(stored(live_ok=False, instance="blind")) == Line("unknown", "Phone system up to date (version 3) · we can't see the phones right now")
    assert line(stored(instance="engine_down")) == Line("down", rules.CUSTOMER_ENGINE_WORDS)


def test_someone_who_may_not_view_the_phone_system_gets_its_state_alone():
    assert line(stored(*OFFICE), viewer=False) == Line("ok", "Phone system up to date (version 3)", viewer=False)
    assert line(stored(), base=("unknown", "Being set up"), published=False) == Line("unknown", "Being set up")


def test_a_long_line_is_cut_to_the_contract():
    names = [(f"s{i}", f"A site with a rather long name number {i}") for i in range(4)]
    eps = [ep(f"1{i}0", f"s{i}", state="offline", since=-100 - i) for i in range(4)]
    ln = org_line(BASE, True, True, stored(*eps, problems=[problem("site_offline", f"site:s{i}", site=f"s{i}") for i in range(4)],
                                          sites={f"s{i}": "outage" for i in range(4)}), names, T0)
    assert len(ln.summary) == pane.SUMMARY_MAX and ln.summary.endswith("…") and ln.state == "down"
    assert pane.cut("short") == "short"


def test_across_organizations():
    assert across([], 0, 0) == ("unknown", "No organizations in PhotonVox")
    assert across([], 0, 1) == ("unknown", "No phone systems yet across 1 organization")
    assert across([], 0, 2) == ("unknown", "No phone systems yet across 2 organizations")
    ok, bad = Line("ok", "x", online=5, total=5), Line("down", "y", online=1, total=4)
    assert across([ok, bad], 2, 3) == ("down", "1 of 2 phone systems need attention · 6 of 9 phones online across 3 organizations")
    assert across([ok], 1, 1) == ("ok", "5 of 5 phones online across 1 organization")
    # an organization not monitored yet beside one that is: the phones of the one counted
    assert across([ok, Line("attention", "z")], 2, 2) == ("attention", "1 of 2 phone systems need attention · 5 of 5 phones online across 2 organizations")
    # none monitored yet: the phone systems' own states, as before the monitor
    assert across([Line("ok", "a"), Line("unknown", "b")], 2, 2) == ("ok", "2 phone systems up to date across 2 organizations · phones not monitored yet")
    assert across([Line("attention", "a")], 1, 2) == ("attention", "1 of 1 phone systems need attention across 2 organizations · phones not monitored yet")
    assert across([Line("ok", "a", viewer=False)], 1, 1) == ("ok", "1 phone system up to date across 1 organization")
    assert across([Line("unknown", "a"), Line("unknown", "b")], 2, 2)[0] == "unknown"


# ---- the summary contract (photonid's summary.schema.json, vendored in tests/directory_contract) ----

def test_every_kind_of_line_fits_the_summary_contract():
    """The routes wrap these in the contract's answer (tests/api/test_monitor_pane_api.py validates them through the API too): site ids
    are UUIDs there, the summary at most 120 characters, the states the contract's four."""
    import json
    import pathlib
    import uuid

    import jsonschema
    schema = json.loads((pathlib.Path(__file__).resolve().parents[1] / "directory_contract" / "summary.schema.json").read_text())
    ids = {s: str(uuid.uuid5(uuid.NAMESPACE_URL, s)) for s in (A, B, C)}
    names = [(ids[k], n) for k, n in SITES]
    eps = [replace(e, site_id=ids[e.site_id]) for e in OFFICE] + [ep("104", ids[A], state="offline", since=-30)]
    long = [problem("site_offline", f"site:{ids[A]}", site=ids[A]), problem("trunk_trouble", "trunk:t1"), problem("emergency_call", "call:c"),
            problem("emergency_address_invalid", "location:l"), problem("emergency_route_down", "emergency:i:t")]
    lines = [org_line(BASE, True, True, stored(*eps, problems=probs, sites=sites), names, T0) for probs, sites in (
        ((), {ids[A]: "some_offline", ids[B]: "ok"}), (long, {ids[A]: "outage", ids[B]: "unknown"}))]
    lines += [org_line(BASE, True, True, stored(*eps, **kw), names, T0)
              for kw in ({"live_at": None}, {"live_at": at(-300)}, {"live_ok": False, "instance": "blind"}, {"instance": "engine_down"})]
    lines += [org_line(BASE, True, False, stored(*eps), names, T0), org_line(("unknown", "Being set up"), False, True, stored(), names, T0)]
    held = [replace(e, state="unknown", reason="engine") for e in eps[:3]] + eps[3:5]           # a restart's grace; a 933 call
    lines += [org_line(BASE, True, True, stored(*held, sites={ids[A]: "unknown", ids[B]: "ok"}, restarted_at=at(-30)), names, T0),
              org_line(BASE, True, True, stored(*eps[:5], problems=[problem("emergency_call", "call:x", data={"dialed": "933"})]), names, T0)]
    assert {ln.state for ln in lines} == {"ok", "attention", "down", "unknown"}
    for ln in lines:
        jsonschema.validate({"product": "vox", "organization_id": str(uuid.uuid4()), "as_of": T0.isoformat(), "state": ln.state,
                             "summary": ln.summary, "sites": [{"site_id": i, "state": s, "summary": w} for i, s, w in ln.sites]}, schema)
    st, words = across(lines, len(lines), 3)
    jsonschema.validate({"product": "vox", "organization_id": None, "as_of": T0.isoformat(), "state": st, "summary": words, "sites": []}, schema)


def test_where_a_call_rule_sends_calls_to_an_offline_phone_is_said_in_the_rules_words():
    """docs/CALL-HANDLING-PLAN.md: the monitor reads the same resolution the phones are built from (app/document/calls.py `offline_by_extension`)."""
    probs = [problem("site_offline", f"site:{A}", site=A), problem("site_offline", f"site:{B}", site=B),
             problem("phone_offline", "endpoint:e101", site=A, data={"extension": "101"}),
             problem("phone_offline", "endpoint:e102", site=A, data={"extension": "102"}),
             problem("phone_offline", "endpoint:e200", site=B, data={"extension": "200"})]
    got = meanwhile(probs, {A: "voicemail", B: "none"}, {"101": True, "102": True, "200": True}, None,
                    {"101": "go to the General mailbox", "102": "end", "200": "ring Pat"}, {A: "go to the General mailbox"})
    assert got == {f"site:{A}": "Meanwhile, calls to these phones go to the General mailbox.", f"site:{B}": pane.SITE_UNANSWERED,
                   "endpoint:e101": "Meanwhile, calls to this phone go to the General mailbox.", "endpoint:e102": "Meanwhile, calls to this phone go unanswered.",
                   "endpoint:e200": "Meanwhile, calls to this phone ring Pat."}
    assert pane.routed_words("end", True) == "Meanwhile, calls to these phones go unanswered."
    # the app connected on the extension still rings first: the words stay the app's
    app = meanwhile(probs[2:3], {A: "voicemail"}, {"101": True}, {"101": A}, {"101": "go to the General mailbox"})
    assert app == {"endpoint:e101": pane.PHONE_APP_VOICEMAIL}
