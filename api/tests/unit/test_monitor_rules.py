"""Monitoring's rules row by row (app/monitor/rules.py; STEP5-PLAN §3.4–§3.8): what one read says about an extension, the endpoint's state
machine, the engine's health and its events, carrier gateways, the site rule, the phone verdict (every combination of its inputs), the
problems' lifecycle, the phone actions, and the constants. The recorded timelines are in test_monitor_timelines.py."""
import itertools
from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest

from app.demo import ORG, document
from app.document.model import PhoneSystem
from app.monitor import rules as r
from app.monitor.classify import Device, MonitorSettings
from app.monitor.rules import (Endpoint, EndpointSpec, EngineEvent, Inference, InstanceState, Obs, StatusRead, StepCtx, Want, actions_for,
                               gateway_step, infer, instance_step, kept_by_unknown, observe, orgs_together, own_event, phone_verdict,
                               site_verdict, step, track)

T0 = datetime(2026, 12, 11, 15, 0, tzinfo=timezone.utc)


def at(seconds):
    return T0 + timedelta(seconds=seconds)


SPEC = EndpointSpec("e1", "ps1", "t1", "user", "pastor", "101", "Pastor", "site-a")


def ep(**kw):
    return replace(Endpoint.new(SPEC), **kw)


def dev(cls="desk", profile="internal", ping=None, reachable=True, expires_s=300):
    return Device(cls, profile, ping, reachable, expires_s)


UP = Obs("up", devices=(dev(),), pinged=True, expires_s=300)
UNVERIFIED = Obs("up_unverified", devices=(dev(),), pinged=False, expires_s=600)
WEAK = Obs("unreachable", devices=(dev(reachable=False),), pinged=True, expires_s=300)
STRONG = Obs("unreachable", strong=True, devices=(dev(ping="unreachable"),), pinged=True, expires_s=300)
ABSENT = Obs("absent")
APP_ONLY = Obs("absent", app_devices=(dev("app", "apps"),))
SETTINGS = MonitorSettings(pinging_profiles=frozenset({"internal"}))


def test_the_constants():
    assert (r.LIVE_EVERY_S, r.LIVE_EVERY_MIN_S, r.LIVE_EVERY_MAX_S, r.STATUS_EVERY_S, r.USAGE_EVERY_S, r.EMERGENCY_EVERY_S) == (
        15, 10, 30, 30, 300, 60)
    assert r.LIVE_EVERY_MAX_S < r.STALE_AFTER_S
    assert (r.STALE_AFTER_S, r.CONFIRM_GAP_S, r.SITE_WINDOW_S, r.SITE_WINDOW_MAX_S) == (60, 10, 180, 3600)
    assert (r.ENGINE_GRACE_S, r.ENGINE_DROP_RATIO, r.ENGINE_DROP_MIN, r.BLIND_AFTER_S, r.ENGINE_FOLD_S) == (300, 0.5, 3, 180, 60)
    assert (r.STATUS_FAILED_HOLD_S, r.COMPANIONS_MAX) == (60, 4)
    assert (r.SITE_CONFIRM_MIN, r.SITE_CONFIRM_RANGE, r.PHONE_OFFLINE_RANGE) == (5, (1, 15), (5, 1440))
    assert (r.NOTIFY_AFTER, r.RECOVER_AFTER, r.REANNOUNCE_AFTER) == (timedelta(minutes=5), timedelta(minutes=5), timedelta(hours=1))
    assert (r.PER_HOUR, r.PER_DAY, r.ALL_PER_HOUR, r.EXTRA_EMAILS_MAX, r.EVENT_RETENTION_DAYS) == (6, 20, 200, 5, 90)


def test_the_problem_kinds_and_who_they_are_for():
    assert set(r.KINDS) == {"site_offline", "phone_offline", "engine_down", "trunk_trouble", "emergency_route_down", "upstream_down",
                            "engine_restarted", "monitoring_blind", "registrations_drop", "emergency_call", "emergency_address_invalid",
                            "fraud_breaker", "carrier_key_refused", "e911_lost", "change_stuck", "app_dialer_failed", "emergency_read_differs",
             "carrier_balance_low", "emergency_second_way", "port_attention", "port_not_ready", "port_late"}
    assert r.CYCLE_KINDS == set(r.KINDS) - {"emergency_call", "emergency_address_invalid", "fraud_breaker", "carrier_key_refused", "e911_lost", "change_stuck", "app_dialer_failed", "emergency_read_differs",
             "carrier_balance_low", "emergency_second_way", "port_attention", "port_not_ready", "port_late"}
    for k in r.KINDS.values():
        assert k.audience in r.AUDIENCES and k.whose in r.WHOSE and k.severity in ("error", "warning")
    staff = {n for n, k in r.KINDS.items() if k.audience == "staff"}
    assert staff == {"upstream_down", "engine_restarted", "monitoring_blind", "registrations_drop", "fraud_breaker", "carrier_key_refused", "e911_lost", "change_stuck", "app_dialer_failed", "emergency_read_differs",
             "carrier_balance_low", "emergency_second_way", "port_attention", "port_not_ready", "port_late"}
    assert r.KINDS["emergency_call"].hold == timedelta(0) and r.KINDS["site_offline"].hold == r.RECOVER_AFTER
    assert (r.KINDS["emergency_route_down"].audience, r.KINDS["emergency_route_down"].whose) == ("customer", "carrier")


# ---- endpoints from the document ----

def test_endpoint_ids_are_deterministic_and_come_from_the_document():
    assert r.endpoint_id("ps1", "user", "pastor") == r.endpoint_id("ps1", "user", "pastor") != r.endpoint_id("ps1", "door", "pastor")
    assert r.endpoint_id("ps1", "user", "pastor") == "52e351ad-9e1c-5e3e-b26c-8174e3e3c41d"                     # pinned: ids never change
    doc = PhoneSystem.model_validate(document())
    specs = r.expected_endpoints("ps-demo", ORG, doc)
    assert len(specs) == 23 and {s.kind for s in specs} == {"user"}
    conference = next(s for s in specs if s.extension == "110")
    assert (conference.name, conference.doc_key, conference.tenant_id) == ("Conference room", "conference", ORG)
    assert conference.id == r.endpoint_id("ps-demo", "user", "conference")

    class Doc:
        users = {"pastor": type("U", (), {"extension": "101", "name": "Pastor", "site": "s1"})()}
        doors = {"front": type("D", (), {"extension": "150", "name": "Front door", "site": "s1"})()}
    kinds = [(s.kind, s.extension) for s in r.expected_endpoints("ps1", "t1", Doc)]
    assert kinds == [("user", "101"), ("door", "150")]


# ---- one read of one extension (§3.4 "What one read says") ----

@pytest.mark.parametrize("devices,pinging,has_ping,kind,strong", [
    ([dev()], {"internal"}, False, "up", False),                                         # 0.1.0: reachable on a pinging profile
    ([dev(reachable=False)], {"internal"}, False, "unreachable", False),                 # 0.1.0's false: two reads needed
    ([dev(ping="reachable")], {"internal"}, True, "up", False),
    ([dev(ping="unreachable", reachable=False)], {"internal"}, True, "unreachable", True),   # 0.2.0: one read is enough
    ([dev(ping="other", reachable=False)], {"internal"}, True, "up_unverified", False),     # not confirmed either way: no false offline
    ([dev(ping=None, reachable=False)], {"internal"}, True, "unreachable", False),          # an old registration field on a new agent
    ([dev(reachable=False)], set(), False, "up_unverified", False),                      # a profile that does not ping: registered
    ([dev(ping="unreachable"), dev(ping="reachable")], {"internal"}, True, "up", False),  # one of two devices answers
    ([dev(ping="unreachable"), dev(profile="other")], {"internal"}, True, "up_unverified", False),
    ([dev(ping="unreachable"), dev(reachable=False)], {"internal"}, True, "unreachable", False),
    ([dev("unknown")], {"internal"}, False, "up", False),                                # an unknown model is a fixed device
    ([dev("door")], {"internal"}, False, "up", False),
    ([dev("soft"), dev("app", "apps")], {"internal"}, True, "absent", False),           # a softphone and the app are not fixed devices
    ([], {"internal"}, True, "absent", False),
])
def test_observe(devices, pinging, has_ping, kind, strong):
    o = observe(devices, pinging, has_ping)
    assert (o.kind, o.strong) == (kind, strong)
    assert o.good == (kind in ("up", "up_unverified"))


def test_observe_records_devices_apps_ping_and_expiry():
    o = observe([dev(expires_s=120), dev("soft"), dev("app", "apps"), dev("unknown", expires_s=None)], {"internal"}, False)
    assert [d.cls for d in o.devices] == ["desk", "soft", "unknown"] and [d.cls for d in o.app_devices] == ["app"]
    assert (o.pinged, o.expires_s) == (True, 120)
    assert observe([dev(expires_s=None)], set(), False).expires_s is None and observe([dev()], set(), False).pinged is False
    only_apps = observe([dev("app", "apps"), dev("soft")], {"internal"}, False)
    assert (only_apps.pinged, only_apps.expires_s, len(only_apps.devices), len(only_apps.app_devices)) == (None, None, 1, 1)


# ---- the endpoint's state machine (§3.4's table, row by row) ----

def run(e, steps, ctx=StepCtx()):
    """steps: [(seconds, obs or None)] -> the endpoint after each."""
    out = []
    for s, obs in steps:
        e, _ev = step(e, obs, replace(ctx, last_read_at=at(s)) if obs is not None else ctx, at(s))
        out.append(e)
    return out


def test_never_seen_auto_one_good_read_is_enough_and_it_is_monitored_from_then_on():
    e, ev = step(ep(), UP, StepCtx(), at(0))
    assert (e.state, e.state_since, e.first_seen_at, e.last_seen_at, e.monitored) == ("working", at(0), at(0), at(0), True)
    assert [(x.subject_type, x.subject_id, x.from_state, x.to_state, x.tenant_id, x.site_id) for x in ev] == [
        ("endpoint", "e1", "never_seen", "working", "t1", "site-a")]
    assert step(ep(), UNVERIFIED, StepCtx(), at(0))[0].state == "working_unverified"


def test_never_seen_auto_stays_no_phone_connected_even_with_the_app():
    e, ev = step(ep(), ABSENT, StepCtx(), at(0))
    assert (e.state, e.monitored, ev) == ("never_seen", False, [])
    e, _ = step(ep(), APP_ONLY, StepCtx(), at(0))
    assert (e.state, e.monitored, len(e.app_devices)) == ("never_seen", False, 1)


def test_never_seen_expected_is_offline_at_the_first_good_read():
    e, _ = step(ep(), ABSENT, StepCtx(expect="yes"), at(0))
    assert (e.state, e.reason, e.state_since, e.monitored, e.first_seen_at) == ("offline", "absent", at(0), True, None)


def test_never_seen_registered_but_not_answering_is_seen_and_goes_offline_on_the_two_read_rule():
    a, b = run(ep(), [(0, WEAK), (15, WEAK)])
    assert (a.state, a.first_seen_at, a.monitored, a.pending_reads) == ("never_seen", at(0), True, 1)
    assert (b.state, b.reason, b.state_since) == ("offline", "unreachable", at(0))


def test_working_goes_offline_on_one_read_of_the_three_way_ping():
    e, ev = step(ep(state="working", state_since=at(-600), first_seen_at=at(-600)), STRONG, StepCtx(), at(0))
    assert (e.state, e.reason, e.state_since) == ("offline", "unreachable", at(0))
    assert ev[0].detail == "unreachable"


@pytest.mark.parametrize("bad", [ABSENT, WEAK, APP_ONLY])
def test_working_goes_offline_on_two_consecutive_bad_reads_10s_apart_since_the_first(bad):
    w = ep(state="working", state_since=at(-600), first_seen_at=at(-600))
    a, b = run(w, [(0, bad), (15, bad)])
    assert (a.state, a.pending_state, a.pending_since, a.pending_reads) == ("working", "offline", at(0), 1)
    assert (b.state, b.state_since, b.pending_state, b.pending_reads) == ("offline", at(0), None, 0)
    assert b.reason == ("unreachable" if bad is WEAK else "absent")
    quick = run(w, [(0, bad), (5, bad), (12, bad)])                 # a second read 5 s on does not count; the next one does
    assert [x.state for x in quick] == ["working", "working", "offline"] and quick[-1].state_since == at(0)


def test_a_good_read_between_bad_ones_starts_again():
    w = ep(state="working", state_since=at(-600), first_seen_at=at(-600))
    states = run(w, [(0, ABSENT), (15, UP), (30, ABSENT), (45, ABSENT)])
    assert [x.state for x in states] == ["working", "working", "working", "offline"]
    assert states[1].state_since == at(-600) and states[-1].state_since == at(30)


def test_offline_back_on_one_read_and_offline_stays_offline_with_its_since():
    off = ep(state="offline", reason="unreachable", state_since=at(-900), first_seen_at=at(-3600))
    assert step(off, UP, StepCtx(), at(0))[0].state_since == at(0)
    assert step(off, UNVERIFIED, StepCtx(), at(0))[0].state == "working_unverified"
    still, ev = step(off, ABSENT, StepCtx(), at(0))
    assert (still.state, still.reason, still.state_since, ev) == ("offline", "absent", at(-900), [])


def test_working_and_working_unverified_are_one_family_with_one_since():
    w = ep(state="working", state_since=at(-600), first_seen_at=at(-600))
    e, ev = step(w, UNVERIFIED, StepCtx(), at(0))
    assert (e.state, e.state_since, ev[0].to_state) == ("working_unverified", at(-600), "working_unverified")
    assert step(w, UP, StepCtx(), at(0))[1] == []


def test_no_fresh_read_for_stale_after_reads_unknown_and_an_agreeing_read_restores_the_original_since():
    w = ep(state="working", state_since=at(-600), first_seen_at=at(-600))
    ctx = StepCtx(last_read_at=at(0))
    assert step(w, None, ctx, at(45))[0].state == "working"                       # before STALE_AFTER_S: unchanged
    u, ev = step(w, None, ctx, at(60))
    assert (u.state, u.reason, u.state_since, u.remembered_state, u.remembered_since) == ("unknown", "stale", at(60), "working", at(-600))
    assert step(u, None, ctx, at(75))[0] == u                                    # already unknown
    back, _ = step(u, UP, StepCtx(last_read_at=at(90)), at(90))
    assert (back.state, back.state_since, back.remembered_state) == ("working", at(-600), None)
    assert step(w, None, StepCtx(), at(0))[0].state == "unknown"                   # never read: unknown


def test_unknown_agreeing_offline_or_never_seen_gets_them_back():
    off = ep(state="unknown", reason="stale", state_since=at(-60), remembered_state="offline", remembered_since=at(-900),
             first_seen_at=at(-3600))
    e, _ = step(off, WEAK, StepCtx(), at(0))
    assert (e.state, e.state_since, e.reason) == ("offline", at(-900), "unreachable")
    never = ep(state="unknown", reason="stale", state_since=at(-60), remembered_state="never_seen", remembered_since=None)
    assert step(never, ABSENT, StepCtx(), at(0))[0].state == "never_seen"
    assert step(replace(never, remembered_state=None), ABSENT, StepCtx(), at(0))[0].state == "never_seen"


def test_unknown_disagreeing_follows_the_normal_rules():
    u = ep(state="unknown", reason="stale", state_since=at(-60), remembered_state="working", remembered_since=at(-600), first_seen_at=at(-600))
    a, b = run(u, [(0, ABSENT), (15, ABSENT)])
    assert (a.state, a.pending_reads) == ("unknown", 1)
    assert (b.state, b.state_since) == ("offline", at(0))
    off = ep(state="unknown", reason="stale", remembered_state="offline", remembered_since=at(-900), first_seen_at=at(-3600))
    assert step(off, UP, StepCtx(), at(0))[0].state_since == at(0)


def test_during_an_engine_event_a_phone_that_would_go_offline_reads_unknown_and_confirms_when_it_ends():
    w = ep(state="working", state_since=at(-600), first_seen_at=at(-600))
    event = StepCtx(engine=EngineEvent("restarted", at(-5)))
    e, _ = step(w, STRONG, event, at(0))
    assert (e.state, e.reason, e.remembered_state, e.remembered_since, e.pending_since) == ("unknown", "engine", "working", at(-600), at(0))
    e2, _ = step(e, ABSENT, event, at(15))
    assert (e2.state, e2.pending_reads) == ("unknown", 2)
    after, _ = step(e2, ABSENT, StepCtx(), at(320))                              # the event is over, the phone did not come back
    assert (after.state, after.state_since) == ("offline", at(0))
    up, _ = step(e2, UP, event, at(30))                                           # it came back: its original since
    assert (up.state, up.state_since) == ("working", at(-600))
    off = ep(state="offline", reason="absent", state_since=at(-900), first_seen_at=at(-3600))
    assert step(off, ABSENT, event, at(0))[0].state == "offline"                  # already offline before the event: still offline
    exp, _ = step(ep(), ABSENT, replace(event, expect="yes"), at(0))
    assert (exp.state, exp.remembered_state) == ("unknown", "never_seen")


def test_a_phone_that_went_offline_with_the_engine_is_the_engines_and_stays_marked_until_it_is_back():
    """Review 2026-12-11 (round 2): the phones show a hang before `status` does. One confirmed offline then (the three-way ping needs one
    read) reads unknown once the engine reports itself broken, and if it is still offline when the event ends it is marked as gone with the
    engine, not blamed on its cable."""
    off = ep(state="offline", reason="unreachable", state_since=at(0), first_seen_at=at(-600))
    event = StepCtx(engine=EngineEvent("profile_down", at(r.ENGINE_FOLD_S)))     # it went offline exactly ENGINE_FOLD_S before
    e, ev = step(off, ABSENT, event, at(60))
    assert (e.state, e.reason, e.remembered_state, e.remembered_since, ev[0].to_state) == ("unknown", "engine", "offline", at(0), "unknown")
    assert step(e, ABSENT, event, at(75))[0].state_since == at(60)               # still held: its unknown since is kept
    gap, _ = step(off, None, replace(event, last_read_at=at(50)), at(60))        # the event came between its phone system's reads
    assert (gap.state, gap.reason) == ("unknown", "engine")
    assert step(replace(off, state_since=at(-1)), ABSENT, event, at(60))[0].state == "offline"    # before the fold window: its own
    assert step(off, ABSENT, StepCtx(engine=EngineEvent("orgs_together", at(30))), at(60))[0].state == "offline"   # an inference: its own
    after, _ = step(e, ABSENT, StepCtx(), at(400))
    assert (after.state, after.state_since, after.engine_drop) == ("offline", at(0), True)
    assert step(after, ABSENT, StepCtx(), at(415))[0].engine_drop                # kept while it stays offline
    back, _ = step(after, UP, StepCtx(), at(430))
    assert (back.state, back.state_since, back.engine_drop) == ("working", at(430), False)
    w = ep(state="working", state_since=at(-600), first_seen_at=at(-600))
    held, _ = step(w, STRONG, event, at(60))
    assert (held.state, held.reason) == ("unknown", "engine")
    assert step(held, ABSENT, StepCtx(), at(400))[0].engine_drop                  # confirmed while the engine's word held it
    inferred, _ = step(w, STRONG, StepCtx(engine=EngineEvent("orgs_together", at(30))), at(60))
    assert (inferred.state, inferred.reason) == ("unknown", "held")
    assert not step(inferred, ABSENT, StepCtx(), at(400))[0].engine_drop         # PhotonVox's inference is not the engine's word


def test_an_unrecognized_device_seen_beside_a_known_desk_phone_is_remembered_as_a_second_device():
    """Review 2026-12-11 (round 2): a softphone the table does not know is classed unknown, a fixed device. Seen registered beside a known
    desk phone it is a second device, so it does not keep the extension holding off a site outage once the desk phone has gone."""
    desk, soft = dev(), Device("unknown", "internal", None, True, 300, ua="SoftFone 9.9")
    e, _ = step(ep(), Obs("up", devices=(desk, soft), pinged=True), StepCtx(), at(0))
    assert e.companions == ("SoftFone 9.9",) and not kept_by_unknown(e)
    alone, _ = step(e, Obs("up", devices=(soft,), pinged=True), StepCtx(), at(15))
    assert alone.state == "working" and kept_by_unknown(alone)                   # it still works: only the site rule sees through it
    acme = Device("unknown", "internal", None, True, 300, ua="AcmePhone 2000")
    swapped, _ = step(ep(), Obs("up", devices=(acme,), pinged=True), StepCtx(), at(0))
    assert swapped.companions == () and not kept_by_unknown(swapped)             # an unknown model alone is the phone
    many = tuple(Device("unknown", ua=f"x{i}") for i in range(6))
    assert len(step(ep(), Obs("up", devices=(desk,) + many), StepCtx(), at(0))[0].companions) == r.COMPANIONS_MAX
    assert step(e, ABSENT, StepCtx(renumbered=True), at(30))[0].companions == ()
    door, _ = step(ep(), Obs("up", devices=(Device("door", "internal", None, True, 300), soft), pinged=True), StepCtx(), at(0))
    assert door.companions == ("SoftFone 9.9",)


def test_blind_makes_everything_unknown():
    e, ev = step(ep(state="working", state_since=at(-600), first_seen_at=at(-600)), UP, StepCtx(blind=True), at(0))
    assert (e.state, e.reason, ev[0].detail) == ("unknown", "blind", "blind")


def test_a_renumbered_extension_starts_again():
    w = ep(state="working", state_since=at(-600), first_seen_at=at(-600), devices=(dev(),), pinged=True, expires_s=300)
    e, ev = step(w, ABSENT, StepCtx(renumbered=True), at(0))
    assert (e.state, e.first_seen_at, e.devices, e.monitored, e.expires_s) == ("never_seen", None, (), False, None)
    assert [(x.from_state, x.to_state, x.detail) for x in ev] == [("working", "never_seen", "extension changed")]
    e, ev = step(w, ABSENT, StepCtx(renumbered=True, expect="yes"), at(0))
    assert (e.state, e.reason, e.monitored) == ("offline", "absent", True)
    same, ev = step(ep(), ABSENT, StepCtx(renumbered=True), at(0))
    assert same.state == "never_seen" and ev[0].detail == "extension changed"   # told even when the state is the same


def test_removed_and_back_again():
    w = ep(state="working", state_since=at(-600), first_seen_at=at(-600), monitored=True)
    gone, ev = step(w, UP, StepCtx(removed=True), at(0))
    assert (gone.state, gone.removed_at, gone.monitored, ev[0].to_state) == ("removed", at(0), False, "removed")
    again, ev = step(gone, None, StepCtx(removed=True), at(60))
    assert (again.state_since, again.removed_at, ev) == (at(0), at(0), [])
    back, _ = step(gone, UP, StepCtx(), at(120))
    assert (back.state, back.removed_at, back.first_seen_at, back.state_since) == ("working", None, at(120), at(120))


@pytest.mark.parametrize("expect,first_seen,monitored", [("auto", None, False), ("auto", at(-60), True), ("yes", None, True),
                                                          ("no", at(-60), False), ("no", None, False)])
def test_expectation_sets_monitored_and_leaves_the_state(expect, first_seen, monitored):
    w = ep(state="working" if first_seen else "never_seen", state_since=at(-60), first_seen_at=first_seen)
    e, _ = step(w, UP if first_seen else ABSENT, StepCtx(expect=expect), at(0))
    assert e.monitored is monitored
    assert e.state == ("working" if first_seen else "offline" if expect == "yes" else "never_seen")


# ---- the engine's health (§3.4 "Instance") ----

def ok_read(s, uptime=86400, regs=40, profiles=(("internal", "RUNNING"), ("external", "RUNNING")), **kw):
    return StatusRead(at(s), True, profiles=profiles, uptime_s=uptime, registrations=regs, **kw)


def health(*reads, settings=SETTINGS, start=None):
    h = start or InstanceState("i1")
    events = []
    for rd in reads:
        h, ev = instance_step(h, rd, settings, rd.at)
        events += ev
    return h, events


def test_status_answers_parse_from_the_agent_and_failures_keep_only_a_type_name():
    rd = StatusRead.from_answer(at(0), {"agent": "0.2.0", "freeswitch": "FreeSWITCH Version 1.10.12", "uptime_s": 1234, "registrations": 22,
                                         "profiles": [{"name": "internal", "state": "RUNNING"}, "junk"], "operations": ["status", "live"],
                                         "calls": 3, "domains_limited": True,
                                         "gateways": [{"profile": "external", "gateway": "gw-1", "state": "FAIL_WAIT"}, "junk"]})
    assert (rd.answered, rd.error, rd.profiles, rd.uptime_s, rd.registrations, rd.agent, rd.operations, rd.calls, rd.gateways) == (
        True, None, (("internal", "RUNNING"),), 1234, 22, "0.2.0", ("status", "live"), 3, (("gw-1", "external", "FAIL_WAIT"),))
    old = StatusRead.from_answer(at(0), {"agent": "0.1.0", "uptime_s": None, "registrations": True})
    assert (old.operations, old.calls, old.uptime_s, old.registrations, old.freeswitch, old.profiles, old.gateways) == (
        None, None, None, None, None, (), None)
    assert StatusRead.failed(at(0), "ReadTimeout").answered is False
    assert StatusRead.failed(at(0), "x" * 200, answered=True).error == "x" * 80
    assert StatusRead.failed(at(0), "").error == "Error"


def test_ok_when_status_answers_and_every_required_profile_is_running():
    h, ev = health(ok_read(0))
    assert (h.state, h.state_since, h.last_answer_at, h.registrations, h.uptime_s) == ("ok", at(0), at(0), 40, 86400)
    assert [(e.subject_type, e.subject_id, e.from_state, e.to_state) for e in ev] == [("instance", "i1", "unknown", "ok")]
    assert health(ok_read(0), ok_read(30))[1] == ev                               # no event without a change


@pytest.mark.parametrize("bad,why", [
    (ok_read(30, profiles=(("external", "RUNNING"),)), "profile internal not running"),               # gone from `sofia status`
    (ok_read(30, profiles=(("internal", "DOWN"), ("external", "RUNNING"))), "profile internal not running"),
    (StatusRead.failed(at(30), "ConnectionRefusedError", answered=True), "event socket: ConnectionRefusedError"),
])
def test_engine_down_after_two_broken_reads_since_the_first(bad, why):
    h, _ = health(ok_read(0), bad)
    assert (h.state, h.bad_reads, h.bad_since, h.why) == ("ok", 1, at(30), why)
    second = replace(bad, at=at(60))
    h, ev = health(ok_read(0), bad, second)
    assert (h.state, h.state_since, h.bad_reads) == ("engine_down", at(30), 2)
    assert ev[-1].to_state == "engine_down" and ev[-1].detail == why
    h, ev = instance_step(h, ok_read(90), SETTINGS, at(90))
    assert (h.state, h.state_since, h.bad_reads, h.trouble_since, h.why) == ("ok", at(90), 0, at(30), why)   # well, but the trouble goes on


def test_required_profiles_come_from_the_settings():
    htc = MonitorSettings(required_profiles=frozenset({"internal", "htc"}))
    h, _ = health(ok_read(0), ok_read(30), settings=htc)
    assert h.why == "profile htc not running"


def test_blind_when_the_agent_has_not_answered_for_blind_after():
    reads = [ok_read(0)] + [StatusRead.failed(at(s), "ReadTimeout") for s in (30, 60, 90, 120, 150, 180, 210)]
    h, ev = health(*reads[:-1])
    assert (h.state, h.fail_since, h.last_answer_at) == ("ok", at(30), at(0))       # 150 s without an answer: not yet
    h, ev = health(*reads)
    assert (h.state, h.state_since) == ("blind", at(30)) and ev[-1].detail == "ReadTimeout"
    h2, ev2 = instance_step(h, StatusRead.failed(at(240), "ReadTimeout"), SETTINGS, at(240))
    assert (h2.state_since, ev2) == (at(30), [])
    again, _ = instance_step(h, ok_read(240), SETTINGS, at(240))
    assert (again.state, again.state_since, again.fail_since) == ("ok", at(240), None)
    half, _ = instance_step(h, ok_read(240, profiles=()), SETTINGS, at(240))      # it answers, but the engine is not clearly well
    assert (half.state, half.bad_reads) == ("unknown", 1)
    never, _ = health(StatusRead.failed(at(0), "ConnectError"), StatusRead.failed(at(180), "ConnectError"))
    assert never.state == "blind"


def test_an_unanswered_read_between_broken_ones_keeps_engine_down():
    broken_read = ok_read(30, profiles=())
    h, _ = health(ok_read(0), broken_read, replace(broken_read, at=at(60)), StatusRead.failed(at(90), "ReadTimeout"))
    assert (h.state, h.bad_reads) == ("engine_down", 2)


def test_an_unanswered_read_neither_breaks_nor_ends_a_run_of_broken_reads():
    """Review 2026-12-11 (round 2): `status` alternating between "the profile is down" and a timeout is a broken engine, not a well one."""
    broken_read = ok_read(30, profiles=())
    h, ev = health(ok_read(0), broken_read, StatusRead.failed(at(60), "ReadTimeout"), replace(broken_read, at=at(90)))
    assert (h.state, h.state_since, h.bad_reads, h.trouble, h.trouble_since) == ("engine_down", at(30), 2, "profile_down", at(30))
    assert own_event(h, at(90)) == EngineEvent("profile_down", at(30)) and ev[-1].detail == "profile internal not running"
    esl, _ = health(ok_read(0), StatusRead.failed(at(30), "ConnectionRefusedError", answered=True),
                    StatusRead.failed(at(60), "ConnectionRefusedError", answered=True))
    assert esl.trouble == "event_socket"


def test_the_trouble_lasts_until_the_engine_has_read_well_for_the_grace_with_no_restart():
    """Review 2026-12-11 (round 2): a flapping engine (broken, broken, well, ...) is one trouble from its first broken read. One well read
    between broken ones neither ends it nor starts it again; the engine's own word holds the sites meanwhile."""
    down = ok_read(0, profiles=())
    h, _ = health(ok_read(-30), down, replace(down, at=at(30)))
    assert (h.state, h.trouble, h.trouble_since, h.why) == ("engine_down", "profile_down", at(0), "profile internal not running")
    h, _ = instance_step(h, ok_read(60), SETTINGS, at(60))
    assert (h.state, h.state_since, h.trouble_since, h.why) == ("ok", at(60), at(0), "profile internal not running")   # well, not over
    assert own_event(h, at(60)) == EngineEvent("profile_down", at(0))
    flap, _ = health(replace(down, at=at(90)), replace(down, at=at(120)), start=h)
    assert (flap.state, flap.state_since, flap.trouble_since) == ("engine_down", at(90), at(0))
    still, _ = instance_step(h, ok_read(60 + 299), SETTINGS, at(60 + 299))
    assert still.trouble_since == at(0)
    over, _ = instance_step(still, ok_read(60 + 300), SETTINGS, at(60 + 300))
    assert (over.trouble, over.trouble_since, over.why, over.looping) == (None, None, None, False)
    assert own_event(over, at(360)) is None


def test_silence_after_the_engine_reported_itself_broken_is_the_trouble_going_on():
    """Review 2026-12-11 (round 2): a hung engine reports itself broken and then its agent stops answering. It stays engine_down, so the pane
    keeps saying so and customers are told; it is not merely blind. Silence before the trouble is over does the same."""
    down = ok_read(0, profiles=())
    h, _ = health(ok_read(-30), down, replace(down, at=at(30)))
    h, _ = health(*[StatusRead.failed(at(t), "ReadTimeout") for t in range(60, 300, 30)], start=h)
    assert (h.state, h.state_since, h.trouble_since) == ("engine_down", at(0), at(0)) and r._silent(h)
    assert own_event(h, at(270)) == EngineEvent("profile_down", at(0))
    well, _ = instance_step(h, ok_read(300), SETTINGS, at(300))
    assert (well.state, well.trouble_since) == ("ok", at(0))
    quiet, ev = health(*[StatusRead.failed(at(t), "ReadTimeout") for t in range(330, 540, 30)], start=well)
    assert (quiet.state, quiet.state_since, ev[-1].to_state, ev[-1].detail) == ("engine_down", at(330), "engine_down",
                                                                                "profile internal not running")


def test_freeswitch_restarting_again_within_the_grace_is_the_engine_in_trouble():
    """Review 2026-12-11 (round 2): a crash loop. One restart is a grace; another within ENGINE_GRACE_S of it is the engine in trouble from
    the first, until it has run ENGINE_GRACE_S with no restart."""
    h, _ = health(ok_read(0), ok_read(30, uptime=10))
    assert (h.restarted_at, h.looping, h.trouble, h.restart_folded) == (at(20), False, None, None)
    h, _ = health(ok_read(60, uptime=40), ok_read(90, uptime=5), start=h)
    assert (h.restarted_at, h.looping, h.trouble, h.trouble_since, h.why, h.restart_folded) == (
        at(85), True, "restarted", at(20), r.LOOP_WHY, "engine_down")
    assert own_event(h, at(90)) == EngineEvent("restarted", at(20)) and own_event(h, at(90)).reported
    still, _ = instance_step(h, ok_read(384, uptime=299), SETTINGS, at(384))
    assert (still.trouble, still.why) == ("restarted", r.LOOP_WHY)
    over, _ = instance_step(still, ok_read(385, uptime=300), SETTINGS, at(385))
    assert (over.trouble, over.looping) == (None, False)
    apart, _ = health(ok_read(0), ok_read(30, uptime=10), ok_read(325, uptime=5))
    assert (apart.restarted_at, apart.looping, apart.trouble) == (at(320), False, None)    # ENGINE_GRACE_S apart: two restarts, not a loop
    near, _ = health(ok_read(0), ok_read(30, uptime=10), ok_read(324, uptime=5))
    assert (near.restarted_at, near.looping, near.trouble_since) == (at(319), True, at(20))


def test_a_restart_is_seen_from_the_uptime_and_folded_when_the_engine_was_already_down():
    h, _ = health(ok_read(0), ok_read(30, uptime=20))
    assert (h.restarted_at, h.restart_folded) == (at(10), None)
    h, _ = health(ok_read(0, uptime=100))                                          # first read ever, started 100 s ago
    assert h.restarted_at == at(-100)
    h, _ = health(ok_read(0, uptime=4000))
    assert h.restarted_at is None
    h, _ = health(ok_read(0), ok_read(30, profiles=()), ok_read(60, profiles=()), ok_read(90, uptime=15))
    assert (h.state, h.restarted_at, h.restart_folded) == ("ok", at(75), "engine_down")
    h, _ = health(ok_read(0), ok_read(30, uptime=86430), StatusRead.failed(at(60), "ConnectionRefusedError", answered=True))
    assert (h.uptime_s, h.registrations) == (86430, 40)                           # kept through a read without them


def test_registrations_collapse_by_half_and_at_least_three():
    h, _ = health(ok_read(0, regs=40), ok_read(30, regs=12))
    assert (h.drop_at, h.drop_from, h.registrations) == (at(30), 40, 12)
    h2, _ = instance_step(h, ok_read(60, regs=15), SETTINGS, at(60))
    assert h2.drop_at == at(30)                                                    # not recovered
    h3, _ = instance_step(h, ok_read(60, regs=30), SETTINGS, at(60))
    assert (h3.drop_at, h3.drop_from) == (None, None)                              # recovered
    assert health(ok_read(0, regs=4), ok_read(30, regs=2))[0].drop_at is None       # half, but two phones are not a collapse
    assert health(ok_read(0, regs=6), ok_read(30, regs=3))[0].drop_at == at(30)     # exactly half and exactly ENGINE_DROP_MIN
    assert health(ok_read(0, regs=6), ok_read(30, regs=4))[0].drop_at is None
    assert health(ok_read(0, regs=40), ok_read(30, regs=25))[0].drop_at is None
    assert health(ok_read(0, regs=40), ok_read(30, regs=0, uptime=10))[0].drop_at is None   # a restart explains it
    assert health(ok_read(0, regs=40), ok_read(30, regs=0, profiles=()))[0].drop_at is None  # a broken engine explains it
    assert health(ok_read(0, regs=None), ok_read(30, regs=0))[0].drop_at is None
    assert health(ok_read(0, regs=40), ok_read(30, regs=None))[0].registrations == 40
    unknown_start = health(ok_read(0, regs=40, profiles=()), ok_read(30, regs=10))[0]
    assert unknown_start.drop_at is None                                           # the instance was not ok before
    restart_clears, _ = instance_step(h, ok_read(60, regs=12, uptime=5), SETTINGS, at(60))
    assert restart_clears.drop_at is None


def test_the_engines_own_events():
    assert own_event(InstanceState("i1"), at(0)) is None
    h, _ = health(ok_read(0), StatusRead.failed(at(30), "ReadTimeout"))
    assert own_event(h, at(30)) == EngineEvent("status_failed", at(30)) and not own_event(h, at(30)).reported
    assert own_event(h, at(30 + r.STATUS_FAILED_HOLD_S - 1)) is not None
    assert own_event(h, at(30 + r.STATUS_FAILED_HOLD_S)) is None                # then `live` alone judges the sites
    h, _ = health(ok_read(0), StatusRead.failed(at(30), "ConnectionRefusedError", answered=True))
    assert own_event(h, at(30)) == EngineEvent("event_socket", at(30)) and own_event(h, at(30)).reported
    h, _ = health(ok_read(0), ok_read(30, profiles=()))
    assert own_event(h, at(30)) == EngineEvent("profile_down", at(30)) and own_event(h, at(30)).reported
    h, _ = health(ok_read(0), ok_read(30, uptime=20))
    assert own_event(h, at(30)) == EngineEvent("restarted", at(10)) and own_event(h, at(30)).reported
    assert own_event(h, at(10 + 299)) is not None and own_event(h, at(10 + 300)) is None
    quiet, _ = health(ok_read(0), ok_read(30, uptime=20), StatusRead.failed(at(60), "ReadTimeout"))
    assert own_event(quiet, at(120)) == EngineEvent("restarted", at(10))       # silence past its hold: the restart's grace still holds


def test_a_registration_collapse_holds_only_the_sites_dropping_and_for_the_grace_at_most():
    h, _ = health(ok_read(0, regs=40), ok_read(30, regs=10))
    inf = infer(h, [], {"s1", "s2"}, at(60))
    assert (dict(inf.held), inf.wide, inf.collapse, inf.together) == (
        {"s1": EngineEvent("registrations_drop", at(30)), "s2": EngineEvent("registrations_drop", at(30))}, {"s1", "s2"}, True, None)
    assert infer(h, [], {"s1"}, at(60)) == Inference()                           # one site: that site's own outage
    late = infer(h, [], {"s1", "s2"}, at(30 + 300))
    assert (dict(late.held), late.wide, late.collapse) == ({}, {"s1", "s2"}, True)   # judged, in words that do not blame the site
    assert infer(InstanceState("i1"), [], {"s1", "s2"}, at(60)) == Inference()      # no collapse seen
    assert not EngineEvent("registrations_drop", at(30)).reported
    both = infer(h, [("t1", "s1", at(40)), ("t2", "s3", at(45))], {"s1", "s2"}, at(60))
    assert dict(both.held) == {"s1": EngineEvent("registrations_drop", at(30)), "s2": EngineEvent("registrations_drop", at(30)),
                               "s3": EngineEvent("orgs_together", at(45))}


def test_sites_of_two_organizations_together_are_each_held_for_the_grace_from_their_own_drop():
    """Review 2026-12-11 (round 2): a rolling series of drops (a regional ISP, say) never holds a site beyond its own drop + ENGINE_GRACE_S,
    whatever later drops do."""
    ok, _ = health(ok_read(0))
    drops = [("t1", "s1", at(0)), ("t2", "s2", at(100)), ("t3", "s3", at(200)), ("t4", "s4", at(300))]
    inf = infer(ok, drops, (), at(350))
    assert dict(inf.held) == {"s2": EngineEvent("orgs_together", at(100)), "s3": EngineEvent("orgs_together", at(200)),
                              "s4": EngineEvent("orgs_together", at(300))}      # s1 dropped 350 s ago: its own rule judges it
    assert (inf.wide, inf.together, inf.collapse) == ({"s1", "s2", "s3", "s4"}, at(0), False)
    assert infer(ok, [("t1", "s1", at(-10)), ("t1", "s1b", at(0))], (), at(0)) == Inference()   # one organization: never
    assert not EngineEvent("orgs_together", at(0)).reported


def test_two_organizations_together_within_the_site_window():
    assert orgs_together([]) == {}
    assert orgs_together([("t1", "s1", at(0)), ("t2", "s2", at(180))]) == {"s1": at(0), "s2": at(180)}
    assert orgs_together([("t1", "s1", at(0)), ("t2", "s2", at(181))]) == {}
    assert orgs_together([("t1", "s1", at(-7200)), ("t2", "s2", at(0)), ("t3", "s3", at(-60))]) == {"s2": at(0), "s3": at(-60)}
    assert orgs_together([("t1", "s1", at(0)), ("t1", "s1b", at(10))]) == {}


def test_a_site_takes_part_in_a_collapse_only_with_a_material_share_of_its_phones_around_it():
    """Review 2026-12-11 (round 2): one phone unplugged at another site is not a second site, nor is a drop long after the collapse."""
    def site(*ms):
        return (None, list(ms), None)
    raw = {"big": site(*[member(i, "offline", 0) for i in range(1, 4)], member(4)),               # 3 of 4: at least ENGINE_DROP_MIN
           "office": site(member(5, "offline", 0), member(6)),                                     # one of two: a phone, not the site
           "small": site(member(7, "offline", 10), member(8, "offline", -600)),                    # every phone that was up went
           "late": site(member(9, "offline", 181), member(10, "offline", 200)),                     # after the window around it
           "edge": site(member(13, "offline", 180), member(14, "offline", -180)),                   # exactly at its two ends
           "pending": site(replace(member(11), pending_state="offline", pending_since=at(5)),
                           replace(member(12, "offline", 0), first_seen_at=None))}                 # never connected: did not drop
    assert r._dropping(raw, at(0)) == {"big", "small", "pending", "edge"}


# ---- carrier gateways ----

def gw(state="REGED", status="UP", name="gw-1"):
    return {"gateway": name, "profile": "external", "state": state, "status": status}


def test_a_gateway_is_down_after_two_bad_reads_since_the_first():
    g, ev = gateway_step(None, gw(), at(0))
    assert (g.name, g.down, g.since, ev) == ("gw-1", False, at(0), [])
    g1, ev = gateway_step(g, gw("FAIL_WAIT"), at(15))
    assert (g1.down, g1.bad_reads, ev) == (False, 1, [])
    g2, ev = gateway_step(g1, gw("FAIL_WAIT", "DOWN"), at(30))
    assert (g2.down, g2.since, [(e.from_state, e.to_state, e.detail) for e in ev]) == (True, at(15), [("up", "down", "FAIL_WAIT")])
    g3, ev = gateway_step(g2, gw("UNREGED"), at(45))
    assert (g3.down, g3.since, ev) == (True, at(15), [])
    up, ev = gateway_step(g3, gw(), at(60))
    assert (up.down, up.since, up.bad_reads, ev[0].to_state) == (False, at(60), 0, "up")
    assert gateway_step(g1, gw(), at(30))[0].since == at(0)                        # one bad read was nothing
    for state, status in (("FAILED", "UP"), ("REGED", "DOWN"), ("fail_wait", "")):
        assert gateway_step(gateway_step(None, gw(state, status), at(0))[0], gw(state, status), at(15))[0].down


# ---- the site rule (§3.5) ----

def member(i, state="working", since=0, **kw):
    spec = EndpointSpec(f"e{i}", "ps1", "t1", "user", f"k{i}", f"10{i}", f"Phone {i}", "site-a")
    return replace(Endpoint.new(spec), state=state, state_since=at(since), monitored=True, first_seen_at=at(-86400), pinged=True, **kw)


def test_e_leaves_out_never_seen_removed_unmonitored_and_app_only():
    left_out = [replace(member(1), state="never_seen", app_devices=(dev("app", "apps"),)), member(2, "removed"),
                replace(member(3, "offline"), monitored=False)]
    assert site_verdict(left_out, None).state == "none"
    assert site_verdict(left_out + [member(4, "offline")], None).state == "phone_or_site"


def test_unknown_while_an_engine_event_holds_or_a_member_is_unknown():
    assert site_verdict([member(1), member(2)], EngineEvent("restarted", at(0))).state == "unknown"
    assert site_verdict([member(1, "offline"), member(2, "unknown")], None).state == "unknown"


def test_outage_when_all_are_offline_and_at_least_two_dropped_together():
    v = site_verdict([member(1, "offline", 0), member(2, "offline", 30), member(3, "offline", 170)], None)
    assert (v.state, v.since, v.total, v.window_s, len(v.offline), v.together) == ("outage", at(0), 3, 180, 3, ("e1", "e2", "e3"))
    edge = site_verdict([member(1, "offline", 0), member(2, "offline", 180)], None)
    assert (edge.state, edge.since) == ("outage", at(0))                          # exactly SITE_WINDOW_S apart is together
    apart = site_verdict([member(1, "offline", 0), member(2, "offline", 181)], None)
    assert (apart.state, apart.since, apart.together) == ("phone_or_site", at(181), ("e2",))


def test_a_phone_offline_for_days_does_not_block_an_outage_and_is_not_part_of_it():
    v = site_verdict([member(1, "offline", -3 * 86400), member(2, "offline", 0), member(3, "offline", 20)], None)
    assert (v.state, v.since, v.together, v.total) == ("outage", at(0), ("e2", "e3"), 3)


def test_the_last_working_phone_dropping_after_the_others_is_the_phone_or_the_site():
    """Review 2026-12-11 (round 2): every phone is offline but only one dropped recently: that phone, or the site's internet or power."""
    v = site_verdict([member(1, "offline", -3 * 86400), member(2, "offline", 0)], None)
    assert (v.state, v.since, v.offline, v.together) == ("phone_or_site", at(0), ("e1", "e2"), ("e2",))


def test_an_expected_extension_no_phone_has_used_is_offline_but_never_a_drop():
    """Review 2026-12-11 (round 2): renumbering an expected site (or publishing one before its phones arrive) is not a site outage."""
    never = [replace(member(i, "offline", 0), first_seen_at=None) for i in (1, 2, 3)]
    assert site_verdict(never, None).state == "some_offline"
    v = site_verdict(never[:1] + [member(2, "offline", 0), member(3, "offline", 10)], None)
    assert (v.state, v.together, v.total) == ("outage", ("e2", "e3"), 3)


def test_a_phone_kept_up_only_by_a_second_unrecognized_device_does_not_hold_off_an_outage():
    soft = Device("unknown", "internal", None, True, 300, ua="SoftFone 9.9")
    home = replace(member(1), devices=(soft,), companions=("SoftFone 9.9",))
    v = site_verdict([home, member(2, "offline", 0), member(3, "offline", 10)], None)
    assert (v.state, v.together, v.offline, v.total) == ("outage", ("e2", "e3"), ("e2", "e3"), 3)
    assert site_verdict([replace(home, companions=()), member(2, "offline", 0), member(3, "offline", 10)], None).state == "some_offline"
    assert site_verdict([home, member(2)], None).state == "ok"


def test_one_endpoint_all_offline_is_the_phone_or_the_site():
    v = site_verdict([member(1, "offline", 10)], None)
    assert (v.state, v.since, v.offline, v.together) == ("phone_or_site", at(10), ("e1",), ("e1",))


def test_some_offline_and_ok():
    assert site_verdict([member(1, "offline", 10), member(2)], None).state == "some_offline"
    assert site_verdict([member(1), member(2, "working_unverified")], None).state == "ok"


def test_the_window_widens_to_the_longest_registration_expiry_where_the_profile_does_not_ping():
    drops = [member(1, "offline", 0, expires_s=900), member(2, "offline", 600, expires_s=600)]
    assert site_verdict(drops, None, pinging=True).state == "phone_or_site"         # 600 s apart: not together where pings show drops
    v = site_verdict([replace(e, pinged=False) for e in drops], None)
    assert (v.state, v.window_s) == ("outage", 900)
    capped = site_verdict([replace(e, pinged=False, expires_s=7200) for e in drops], None)
    assert capped.window_s == 3600
    short = site_verdict([replace(e, pinged=None, expires_s=None) for e in drops], None)   # nothing known: not pinging, at least 180 s
    assert short.window_s == 180


# ---- the phone verdict (§3.6) ----

def phone(state="working", reason=None, apps=False, soft=False, since=0):
    return replace(member(1, state, since), reason=reason, app_devices=(dev("app", "apps"),) if apps else (),
                   devices=(dev("soft"),) if soft else ())


@pytest.mark.parametrize("ep_,gdms,site,instance,code,tone,whose,words", [
    (phone("unknown", "blind"), None, "unknown", "blind", "unknown", "neutral", "photon", "We can't see the phone system right now."),
    (phone("offline"), None, "outage", "blind", "site_offline", "error", "site", "The site's internet or power is down."),   # live still read
    (phone("unknown", "held"), None, "unknown", "ok", "unknown", "neutral", None, r.HELD_WORDS),
    (phone("offline"), None, "unknown", "ok", "unknown", "neutral", None, r.HELD_WORDS),          # not judged yet: never blamed
    (replace(phone("offline"), engine_drop=True), None, "outage", "ok", "offline", "error", "photon",
     "Not connected since Photon's phone engine had trouble."),
    (phone(), None, "ok", "unknown", "unknown", "neutral", "photon", "We can't see the phone system right now."),
    (phone(), None, "ok", "engine_down", "unknown", "warning", "photon", "Photon's phone engine isn't working right. Photon is on it."),
    (phone("unknown", "stale"), "online", "unknown", "ok", "unknown", "neutral", None, "Live status isn't available right now."),
    (phone("unknown", "engine"), None, "unknown", "ok", "unknown", "neutral", None, "The phone engine is reconnecting phones."),
    (phone("never_seen"), None, "ok", "ok", "no_phone", "neutral", None, "No phone has connected to this extension yet."),
    (phone(), None, "ok", "ok", "working", "good", None, "Working."),
    (phone(), "online", "ok", "ok", "working", "good", None, "Working."),
    (phone("working_unverified"), None, "ok", "ok", "working", "info", None,
     "Registered. This engine doesn't ping phones, so a pulled cable shows only when the registration expires."),
    (phone("offline"), None, "outage", "ok", "site_offline", "error", "site", "The site's internet or power is down."),
    (phone("offline"), "offline", "outage", "ok", "site_offline", "error", "site", "The site's internet or power is down."),
    (phone("offline"), None, "some_offline", "ok", "offline", "error", "phone", "Not connected: the phone, its network cable or its power."),
    (phone("offline"), "offline", "some_offline", "ok", "offline", "error", "phone", "Not connected: the phone, its network cable or its power."),
    (phone("offline"), None, "phone_or_site", "ok", "offline", "error", "phone", "Not connected: the phone, or the site's internet or power."),
    (phone(), "offline", "ok", "ok", "working", "warning", "phone", "Working. Grandstream's cloud can't reach it, so remote changes won't arrive."),
    (phone("working_unverified"), "offline", "ok", "ok", "working", "warning", "phone",
     "Working. Grandstream's cloud can't reach it, so remote changes won't arrive."),
    (phone("offline"), "online", "outage", "ok", "config_problem", "warning", "config", "The phone is on but can't sign in to the phone system."),
    (phone("offline"), "abnormal", "some_offline", "ok", "config_problem", "warning", "config",
     "The phone is on but can't sign in to the phone system."),
    (phone("never_seen"), "online", "ok", "ok", "config_problem", "warning", "config", "The phone is on but can't sign in to the phone system."),
    (phone("never_seen"), "offline", "ok", "ok", "offline", "error", "phone", "Not connected: the phone, its network cable or its power."),
    (phone("never_seen", apps=True), None, "ok", "ok", "app_only", "info", None, "Only the PhotonVox app is connected."),
    (phone("never_seen", soft=True), None, "ok", "ok", "app_only", "info", None, "Only a softphone is connected; no desk phone has connected yet."),
    (phone("offline", apps=True), None, "some_offline", "ok", "offline", "error", "phone",
     "Not connected: the phone, its network cable or its power. The PhotonVox app is still connected."),
    (phone("offline", soft=True), None, "some_offline", "ok", "offline", "error", "phone",
     "Not connected: the phone, its network cable or its power. A softphone is still connected."),
    (phone("offline"), "unknown", "some_offline", "ok", "offline", "error", "phone", "Not connected: the phone, its network cable or its power."),
    (phone(), "stale", "ok", "ok", "working", "good", None, "Working."),
    (phone("removed"), None, "ok", "ok", "removed", "neutral", None, "No longer in the phone system."),
])
def test_phone_verdict_rows(ep_, gdms, site, instance, code, tone, whose, words):
    v = phone_verdict(ep_, gdms, site, instance)
    assert (v.code, v.tone, v.whose, v.words) == (code, tone, whose, words)
    assert v.action == ("reprovision" if code == "config_problem" else None)


def test_phone_verdict_every_combination_has_one_valid_verdict():
    endpoints = [replace(phone(s, reason, apps, soft), engine_drop=drop) for s in r.ENDPOINT_STATES
                 for reason in (None, "engine", "held", "stale", "blind") for apps, soft in ((False, False), (True, False), (False, True))
                 for drop in (False, True)]
    n = 0
    for e, gdms, site, instance in itertools.product(endpoints, r.GDMS_STATES, r.SITE_STATES, r.INSTANCE_STATES):
        v = phone_verdict(e, gdms, site, instance)
        assert v.code in r.VERDICTS and v.tone in r.TONES and (v.whose is None or v.whose in r.WHOSE)
        assert v.words and v.words.endswith(".") and (v.action is None or v.code == "config_problem")
        if instance in ("engine_down", "unknown") or (instance == "blind" and e.state == "unknown"):
            assert (v.code, v.whose) == ("unknown", "photon")
        elif instance == "blind":
            assert v == phone_verdict(e, gdms, site, "ok")                           # a phone its `live` reads is shown as read
        if gdms in (None, "unknown", "stale") and instance == "ok":
            assert v == phone_verdict(e, None, site, instance)                       # GDMS unknown or stale: the engine-only row
        n += 1
    assert n == len(endpoints) * 6 * 6 * 4


def test_the_verdict_carries_the_state_since():
    assert phone_verdict(phone("offline", since=-300), None, "some_offline", "ok").since == at(-300)


# ---- problems (§3.7 lifecycle) ----

def want(kind="phone_offline", subject="endpoint:e1", words="Pastor (101) is offline.", since=at(0), **kw):
    return Want(kind, subject, words, since, tenant_id="t1", site_id="site-a", instance_id="i1", **kw)


def test_a_wanted_problem_opens_once_and_stays_with_fresh_words():
    t = track([], [want()], at(0))
    p = t.opened[0]
    assert (p.kind, p.subject, p.audience, p.whose, p.severity, p.since, p.opened_at, p.tenant_id) == (
        "phone_offline", "endpoint:e1", "customer", "phone", "warning", at(0), at(0), "t1")
    t2 = track(t.still_open, [replace(want(words="new words"), site_id="site-b")], at(15))
    assert (t2.opened, t2.kept[0].words, t2.kept[0].last_seen_at, t2.kept[0].opened_at) == ((), "new words", at(15), at(0))
    assert t2.kept[0].site_id == "site-b"                                         # a user moved to another site: the problem follows
    assert track([], [want(since=None)], at(5)).opened[0].since == at(5)
    assert track([], [want(kind="engine_down", audience="staff")], at(0)).opened[0].audience == "staff"


def test_cleared_when_good_closed_after_recover_after_and_back_inside_the_hold_is_the_same_problem():
    p = track([], [want()], at(0)).opened[0]
    p = replace(p, id="p1", notified_at=at(300), note="ISP ticket 123")
    t = track([p], [], at(400))
    assert t.cleared[0].cleared_at == at(400) and t.cleared[0].note == "ISP ticket 123"
    held = track(t.still_open, [], at(400 + 299))
    assert held.kept[0].cleared_at == at(400) and not held.closed
    closed = track(t.still_open, [], at(400 + 300)).closed[0]
    assert (closed.closed_at, closed.close_reason, closed.id, closed.notified_at) == (at(700), "recovered", "p1", at(300))
    back = track(t.still_open, [want()], at(500))
    assert (back.opened, back.kept[0].cleared_at, back.kept[0].id) == ((), None, "p1")


def test_frozen_subjects_are_neither_opened_cleared_nor_closed_and_forced_ones_close_now():
    p = replace(track([], [want()], at(0)).opened[0], id="p1")
    t = track([p], [want(subject="endpoint:e2")], at(60), frozen={"endpoint:e1", "endpoint:e2"})
    assert t.kept == (p,) and not t.opened and not t.cleared
    f = track([p], [], at(60), frozen={"endpoint:e1"}, forced={"endpoint:e1": "removed"})
    assert (f.closed[0].close_reason, f.closed[0].cleared_at) == ("removed", at(60))
    w = track([p], [want()], at(60), forced={"endpoint:e1": "folded into the site's problem"})
    assert w.kept and not w.closed                                               # still wanted: it stays


def test_a_frozen_kind_and_subject_holds_that_kind_alone():
    """While PhotonVox is blind, `engine_down` on instance:<id> is held while `monitoring_blind` opens on the same subject."""
    down = replace(track([], [want("engine_down", "instance:i1", audience="staff")], at(0)).opened[0], id="p1")
    t = track([down], [want("monitoring_blind", "instance:i1")], at(60), frozen={("engine_down", "instance:i1")})
    assert t.kept == (down,) and [p.kind for p in t.opened] == ["monitoring_blind"] and not t.cleared
    t2 = track([down], [want("engine_down", "instance:i1", words="new")], at(60), frozen={("engine_down", "instance:i1")})
    assert t2.kept == (down,)                                                     # wanted but held: not even its words change
    assert track([down], [], at(60), frozen={("monitoring_blind", "instance:i1")}).cleared[0].cleared_at == at(60)


def test_an_emergency_call_closes_when_the_call_ends():
    p = track([], [want("emergency_call", "call:abc")], at(0)).opened[0]
    assert (p.audience, p.whose) == ("customer", "site")
    done = track([p], [], at(15))
    assert (done.closed[0].close_reason, done.closed[0].cleared_at, done.cleared) == ("recovered", at(15), ())


# ---- phone actions (§3.12) ----

ALL = {"vox.phone_system.view", "vox.phone_system.build", "vox.phone.control", "vox.phone.enroll"}


def test_actions_before_step_4_and_who_sees_them():
    acts = {a["key"]: a for a in actions_for(member(1), ALL)}
    assert list(acts) == ["check", "expect", "acknowledge", "unreachable", "reboot", "reprovision", "factory_reset", "move"]
    assert acts["check"] == {"key": "check", "label": "Check now", "available": True, "why": None}
    assert acts["acknowledge"]["why"] == r.NO_PROBLEM and acts["reboot"]["why"] == r.NEEDS_GDMS and acts["move"]["why"] == r.NEEDS_ENROLLMENT
    later = {a["key"]: a["available"] for a in actions_for(member(1), ALL, open_problem=True, gdms=True, enrollment=True)}
    assert all(later.values())
    assert [a["key"] for a in actions_for(member(1), {"vox.phone_system.view"})] == ["check"]
    assert actions_for(member(1), set()) == []                                    # a viewer without the capability: no buttons
    door = replace(member(1), kind="door")
    assert "unreachable" not in [a["key"] for a in actions_for(door, ALL)] and "move" not in [a["key"] for a in actions_for(door, ALL)]
    assert actions_for(member(1, "removed"), ALL) == []
