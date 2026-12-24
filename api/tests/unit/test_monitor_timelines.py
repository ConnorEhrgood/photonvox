"""Recorded timelines fed through the whole cycle (app/monitor/rules.py `cycle`; STEP5-PLAN WP1): sequences of `status` and `live` answers
in vox-agent's own shapes, and the problems they open. A cable pull with and without pings, site outages, a blip, flapping, the 2026-12-11
demo outage replayed from its fixture and at every alignment of the reads, two organizations dropping together, app-only and softphone
extensions, an unknown model, a renumbered extension, the expectation setting, an engine that does not ping, an old agent, GDMS present and
absent, a silent agent, carrier gateways (one that vanishes too), a phone system the agent will not read, phones booting after an outage, a
911 problem passing through, and that no address read from an engine survives into a snapshot.

Every timeline runs twice (the `monitor` fixture): as a monitor that keeps running, and as one restarted before every cycle, its snapshot
stored and loaded again the way the database holds it (app/monitor/store.py, migration 0015; STEP5-PLAN WP4). Restarted, each cycle's
snapshot comes back from storage equal to the one the running monitor holds, and the cycle run from it gives the same result (snapshot,
events, problems, verdicts) as the cycle run from the one kept: a restart, a deploy or the advisory lock's handover between any two reads
changes nothing. Both ways, every cycle writes only what migration 0015's checks accept (the rules' own vocabularies), and changes a stored
problem only in what store.problem_updates writes."""
import json
import re
import sys
from dataclasses import fields, replace
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from app import demo
from app.document.model import PhoneSystem
from app.monitor import store
from app.monitor.classify import MonitorSettings
from app.monitor.rules import (AUDIENCES, BLIND_AFTER_S, CUSTOMER_ENGINE_WORDS, EMERGENCY_WORDS, ENDPOINT_STATES, EmergencyLine, ENGINE_FOLD_S, ENGINE_GRACE_S,
                               FOLDED_ENGINE, HELD_WORDS, INSTANCE_STATES, KINDS, LOOP_WHY, REASONS, RECOVER_AFTER, SEVERITIES,
                               SITE_CONFIRM_MIN, STATUS_FAILED_HOLD_S, SUBJECT_TYPES, TOGETHER_WORDS, WHOSE, EndpointSpec, EngineEvent,
                               InstanceState, LiveRead, Snapshot, StatusRead, System, Want, cycle, endpoint_id, expected_endpoints,
                               phone_verdict, track)

T0 = datetime(2026, 12, 11, 15, 0, tzinfo=timezone.utc)
DESK = "Grandstream GXP2170 1.0.11.23"
PINGING = MonitorSettings(pinging_profiles=frozenset({"internal"}))
NOT_PINGING = MonitorSettings()


def at(seconds):
    return T0 + timedelta(seconds=seconds)


def _as_stored(value):
    """A JSON column's value as the database gives it back."""
    return json.loads(json.dumps(value))


def reloaded(snap):
    """The snapshot as a restarted monitor loads it: written out as instance_health.rules_state, system_status.rules_state, endpoint_status
    and problem rows, and read back."""
    systems = [{"phone_system_id": k, "rules_state": _as_stored(store.system_state(snap, k))} for k in store.systems_of(snap)]
    endpoints = [{k: _as_stored(v) if isinstance(v, (dict, list)) else v for k, v in store.endpoint_columns(e).items()}
                 for e in snap.endpoints.values()]
    problems = [{"id": None, **{k: _as_stored(v) if isinstance(v, dict) else v for k, v in store.problem_columns(p).items()}}
                for p in snap.problems]
    return store.load(snap.health.id, _as_stored(store.health_state(snap)), systems, endpoints, problems)


def storable(prev, c):
    """What migration 0015's checks would take of the cycle's writes (the rules' own vocabularies and the columns' lengths), and a stored
    problem changed only in what store.problem_updates writes (PROBLEM_RULES): anything else would be lost, or refused, at the database."""
    h = c.snapshot.health
    assert h.state in INSTANCE_STATES, h
    for e in c.snapshot.endpoints.values():
        assert (e.kind in ("user", "door") and e.state in ENDPOINT_STATES and e.reason in (None,) + REASONS
                and e.pending_state in (None, "offline") and e.remembered_state in (None,) + ENDPOINT_STATES), e
    for ev in c.events:
        assert ev.subject_type in SUBJECT_TYPES and len(ev.subject_id) <= 200 and ev.to_state is not None, ev
    before = {(p.kind, p.subject): p for p in prev.problems}
    for p in c.tracked.still_open + c.tracked.closed:
        assert (p.kind in KINDS and p.audience in AUDIENCES and p.whose in WHOSE and p.severity in SEVERITIES and len(p.subject) <= 200
                and len(p.close_reason or "") <= 60 and (p.audience == "staff" or p.tenant_id is not None)
                and (p.closed_at is None or p.cleared_at is not None)), p
    for p in c.tracked.kept + c.tracked.cleared + c.tracked.closed:
        old = before[(p.kind, p.subject)]
        assert [f.name for f in fields(p) if f.name not in store.PROBLEM_RULES and getattr(p, f.name) != getattr(old, f.name)] == [], p


@pytest.fixture(autouse=True, params=["running", "restarted"])
def monitor(request, monkeypatch):
    """running: as written. restarted: every cycle starts from the snapshot stored and loaded again, which must equal the one kept (but for
    an endpoint already removed, which `load` leaves out as the running rules drop it), and must give the same cycle. These timelines' ids
    are not UUIDs, so they are stored as they are; tests/api/test_monitor_models.py stores real ones in Postgres."""
    real = cycle

    def running(prev, *a, **kw):
        c = real(prev, *a, **kw)
        storable(prev, c)
        return c

    def restarted(prev, *a, **kw):
        back = reloaded(prev)
        assert back == replace(prev, endpoints={k: e for k, e in prev.endpoints.items() if e.state != "removed"})
        c = real(back, *a, **kw)
        assert c == real(prev, *a, **kw)
        storable(back, c)
        return c
    if request.param == "restarted":
        monkeypatch.setattr(store, "_uuid", lambda v: v)
    monkeypatch.setattr(sys.modules[__name__], "cycle", restarted if request.param == "restarted" else running)
    return request.param


def reg(ext, ua=DESK, ping="reachable", profile="internal", expires=300):
    """One registration as vox-agent's `live` gives it (0.2.0 sends `ping`; ping=None is 0.1.0's shape)."""
    r = {"extension": ext, "agent": ua, "expires_s": expires, "reachable": ping in ("reachable", None), "profile": profile}
    return r if ping is None else {**r, "ping": ping}


def status(uptime=864000, regs=40, profiles=("internal", "external"), gateways=None):
    answer = {"agent": "0.2.0", "freeswitch": "FreeSWITCH Version 1.10.12", "uptime_s": uptime, "registrations": regs, "calls": 0,
              "profiles": [{"name": p, "state": "RUNNING"} for p in profiles], "operations": ["status", "live"], "domains_limited": True}
    return answer if gateways is None else {**answer, "gateways": [{"profile": g["profile"], "gateway": g["gateway"], "state": g["state"]}
                                                                    for g in gateways]}


def live(*regs, gateways=()):
    return {"registrations": list(regs), "channels": [], "gateways": list(gateways)}


def spec(ext, site="site-a", tenant="t1", system="ps1", kind="user", key=None):
    key = key or f"k{ext}"
    return EndpointSpec(endpoint_id(system, kind, key), system, tenant, kind, key, ext, f"Phone {ext}", site)


def office(*exts, tenant="t1", system="ps1", site="site-a", **kw):
    return System(system, tenant, tuple(spec(x, site, tenant, system) for x in exts), site_names={site: "Main campus"}, **kw)


class Run:
    """The monitor for one instance, cycle after cycle, keeping every problem it ever opened."""

    def __init__(self, systems, settings=PINGING, upstreams=None, emergency=None):
        self.systems, self.settings, self.upstreams, self.emergency = list(systems), settings, upstreams or {}, emergency
        self.snap = Snapshot(InstanceState("i1"))
        self.opened, self.closed = [], []

    def tick(self, t, status_answer=None, lives=None):
        """status_answer: the agent's answer, "timeout", ("esl", type name) or None (not due). lives: system id -> answer or an error name."""
        now = at(t) if isinstance(t, int) else t
        st = (StatusRead.from_answer(now, status_answer) if isinstance(status_answer, dict) else
              StatusRead.failed(now, "ReadTimeout") if status_answer == "timeout" else
              StatusRead.failed(now, status_answer[1], answered=True) if status_answer else None)
        lr = {k: LiveRead(now, v) if isinstance(v, dict) else LiveRead(now, None, v) for k, v in (lives or {}).items()}
        c = cycle(self.snap, self.systems, now, self.settings, st, lr, self.upstreams, self.emergency)
        self.snap = c.snapshot
        self.opened += c.tracked.opened
        self.closed += c.tracked.closed
        return c

    def play(self, start, end, phones, status_answer=None, gateways=()):
        """Every 15 s from start to end: `live` from phones(t) -> {system id: [registrations]}; `status` every 30 s."""
        c = None
        for t in range(start, end + 1, 15):
            st = (status_answer(t) if callable(status_answer) else status_answer or status()) if t % 30 == 0 else None
            gws = gateways(t) if callable(gateways) else gateways
            c = self.tick(t, st, {sid: live(*rs, gateways=gws) for sid, rs in phones(t).items()})
        return c

    def problems(self, kind=None, audience=None, ever=False):
        return [p for p in (self.opened if ever else self.snap.problems)
                if (kind is None or p.kind == kind) and (audience is None or p.audience == audience)]

    def ep(self, ext, system="ps1"):
        return next(e for e in self.snap.endpoints.values() if e.extension == ext and e.phone_system_id == system)


def all_of(*exts, **kw):
    return [reg(x, **kw) for x in exts]


# ---- a cable pull ----

def test_cable_pull_with_the_three_way_ping_is_one_phone_problem_at_the_first_read():
    run = Run([office("101", "102", "103")])

    def phones(t):
        pulled = 60 <= t < 300
        return {"ps1": all_of("102", "103") + ([reg("101", ping="unreachable")] if 60 <= t < 120 else [] if pulled else [reg("101")])}
    run.play(0, 45, phones)
    assert {e.state for e in run.snap.endpoints.values()} == {"working"}
    run.play(60, 60, phones)
    assert (run.ep("101").state, run.ep("101").state_since) == ("offline", at(60))      # one read: FreeSWITCH already retried
    [p] = run.problems()
    assert (p.kind, p.subject, p.since, p.audience, p.whose) == ("phone_offline", f"endpoint:{run.ep('101').id}", at(60), "customer", "phone")
    assert p.words == "Phone 101 (101) is offline: the phone, its cable or its power."
    run.play(75, 285, phones)                                                            # the registration goes too: still one problem
    assert len(run.problems(ever=True)) == 1 and run.ep("101").reason == "absent"
    run.play(300, 300, phones)
    assert run.ep("101").state == "working" and run.problems()[0].cleared_at == at(300)
    run.play(315, 600, phones)
    assert run.problems() == [] and [(p.closed_at, p.close_reason) for p in run.closed] == [(at(600), "recovered")]


def test_cable_pull_where_the_profile_does_not_ping_shows_when_the_registration_expires():
    run = Run([office("101", "102", "103")], settings=NOT_PINGING)

    def phones(t):
        return {"ps1": all_of("102", "103", ping=None) + ([reg("101", ping=None, expires=max(1, 240 - t))] if t < 240 else [])}
    run.play(0, 225, phones)                                                             # pulled at 60: still registered
    e = run.ep("101")
    assert e.state == "working_unverified" and run.problems() == []
    assert phone_verdict(e, None, "ok", "ok").words.startswith("Registered. This engine doesn't ping phones")
    run.play(240, 240, phones)
    assert run.ep("101").state == "working_unverified"                                   # one read of absence is not enough
    run.play(255, 255, phones)
    assert (run.ep("101").state, run.ep("101").state_since) == ("offline", at(240))
    assert [p.kind for p in run.problems()] == ["phone_offline"]


def test_an_agent_without_the_three_way_ping_needs_two_reads():
    run = Run([office("101", "102", "103")])

    def phones(t):
        return {"ps1": all_of("102", "103", ping=None) + [reg("101", ping=None if t < 60 else "x")]}
    run.play(0, 45, phones)
    run.tick(60, None, {"ps1": live(*all_of("102", "103", ping=None), {**reg("101", ping=None), "reachable": False})})
    assert run.ep("101").state == "working" and run.ep("101").pending_reads == 1
    run.tick(75, None, {"ps1": live(*all_of("102", "103", ping=None), {**reg("101", ping=None), "reachable": False})})
    assert (run.ep("101").state, run.ep("101").reason, run.ep("101").state_since) == ("offline", "unreachable", at(60))


# ---- site outages ----

@pytest.mark.parametrize("n", [2, 3, 4, 5])
def test_a_site_outage_of_2_to_5_phones_with_one_already_offline_for_days_is_one_problem(n):
    exts = [f"10{i}" for i in range(n + 1)]                 # 100 has been unplugged for days; the others drop together
    run = Run([office(*exts)])
    days = -3 * 86400
    run.play(days, days, lambda t: {"ps1": all_of(*exts)})
    run.play(days + 15, days + 30, lambda t: {"ps1": all_of(*exts[1:])})
    assert (run.ep("100").state, run.ep("100").state_since) == ("offline", at(days + 15))
    assert [p.kind for p in run.problems()] == ["phone_offline"]

    def uplink(t):
        return {"ps1": [] if 60 <= t < 600 else all_of(*exts[1:])}
    run.play(0, 45, uplink)
    run.play(60, 90, uplink)
    [p] = run.problems("site_offline")
    assert (p.kind, p.since, p.subject, p.words, p.data) == ("site_offline", at(60), "site:site-a",
                                                             f"Main campus lost its connection: {n} of {n + 1} phones went offline together. "
                                                             "Usually the site's internet or power.", {"phones": n + 1, "together": n,
                                                                                                        "cause": "site"})
    # Review 2026-12-11 (round 2): 100 went long before the outage: its own problem stays, the same row (its notice and acknowledgement too)
    [old] = run.problems("phone_offline")
    assert (old.subject, old.opened_at) == (f"endpoint:{run.ep('100').id}", at(days + 30)) and run.closed == []
    assert len(run.problems("site_offline", ever=True)) == 1 and len(run.problems(ever=True)) == 2
    for x in exts[1:]:
        assert phone_verdict(run.ep(x), None, "outage", "ok").code == "site_offline"
    run.play(105, 585, uplink)
    run.play(600, 885, uplink)                                                           # the uplink is back; 100 is still unplugged
    site = run.problems("site_offline")[0]
    assert site.cleared_at == at(600)
    assert [p.opened_at for p in run.problems("phone_offline")] == [at(days + 30)]
    run.play(900, 900, uplink)
    [phone] = run.problems()
    assert (phone.kind, phone.since, phone.subject, phone.opened_at) == ("phone_offline", at(days + 15), f"endpoint:{run.ep('100').id}",
                                                                         at(days + 30))     # the same problem throughout
    assert [(p.kind, p.closed_at) for p in run.closed] == [("site_offline", at(900))]


def test_a_60_second_blip_is_shown_and_cleared_before_the_confirm_time():
    run = Run([office("101", "102", "103")])
    run.play(0, 300, lambda t: {"ps1": [] if 60 <= t < 120 else all_of("101", "102", "103")})
    [p] = run.problems(ever=True)
    assert (p.kind, p.since, p.opened_at) == ("site_offline", at(60), at(75))            # on the pane within a minute
    cleared = run.problems()[0].cleared_at
    assert cleared == at(120) and cleared - p.since < timedelta(minutes=SITE_CONFIRM_MIN)   # cleared before the email is due
    run.play(315, 420, lambda t: {"ps1": all_of("101", "102", "103")})
    assert run.problems() == [] and run.closed[0].close_reason == "recovered"


def test_flapping_is_the_same_problem_and_its_notice_is_kept():
    run = Run([office("101", "102", "103")])
    down = [(60, 120), (180, 240), (300, 420), (540, 600)]
    phones = lambda t: {"ps1": [] if any(a <= t < b for a, b in down) else all_of("101", "102", "103")}    # noqa: E731
    run.play(0, 90, phones)
    # alerts (WP7) recorded the start notice on the problem
    run.snap = replace(run.snap, problems=tuple(replace(p, id="p1", notified_at=at(90)) for p in run.snap.problems))
    run.play(105, 900, phones)
    assert len(run.problems(ever=True)) == 1                                             # never a second problem, so never a second email
    assert run.problems() == []                                                          # back at 600, closed after RECOVER_AFTER
    [p] = run.closed
    assert (p.id, p.notified_at, p.since, p.cleared_at, p.closed_at) == ("p1", at(90), at(60), at(600), at(600) + RECOVER_AFTER)


# ---- the 2026-12-11 demo outage, replayed ----

REPLAY = json.loads((Path(__file__).parent / "fixtures" / "demo-outage-2026-12-11.json").read_text())


def replay_run(variant):
    doc = PhoneSystem.model_validate(demo.document())
    specs = expected_endpoints("ps-demo", demo.ORG, doc)
    system = System("ps-demo", demo.ORG, specs, expects={s.id: "yes" for s in specs},          # `demo seed` marks every endpoint expected
                    site_names={k: v[1] for k, v in demo.SITES.items()})
    run = Run([system], settings=NOT_PINGING)                                            # staging's pinging was never checked
    phones = REPLAY["phones"]

    def regs(exts):
        return [{"extension": x, "agent": phones["user_agent"], "expires_s": phones["expires_s"], "reachable": True,
                 "profile": phones["profile"]} for x in exts]
    seen = []
    for row in REPLAY["variants"][variant]:
        now = datetime.fromisoformat(f"{REPLAY['date']}T{row['at']}+00:00")
        st = row.get("status")
        st = None if st is None else st if "error" not in st else "timeout" if not st["answered"] else ("esl", st["error"])
        lv = row["live"]
        lv = live(*regs(phones["registered"] if lv == "registered" else lv)) if not isinstance(lv, dict) else lv["error"]
        seen.append((now, run.tick(now, st, {"ps-demo": lv})))
    return run, seen


@pytest.mark.parametrize("variant,staff_kind", [("profile_gone", "engine_down"), ("agent_silent", "engine_restarted")])
def test_the_2026_12_11_demo_outage_replayed_is_one_staff_problem_and_no_customer_problem(variant, staff_kind):
    run, seen = replay_run(variant)
    conference = run.ep("110", "ps-demo")
    staff = run.problems(audience="staff", ever=True)
    assert [(p.kind, p.subject, p.tenant_id) for p in staff] == [(staff_kind, "instance:i1", None)]
    customer = run.problems(audience="customer", ever=True)
    # Before the outage: the conference room is unplugged on purpose (expected, so offline). Nothing else opens, and it is never cleared.
    assert [(p.kind, p.subject) for p in customer] == [("phone_offline", f"endpoint:{conference.id}")]
    assert all(p.cleared_at is None for p in run.snap.problems if p.audience == "customer")
    assert not [c for c in run.closed if c.audience == "customer"]
    # The pane: phones unknown while it lasted, never offline; then every one working with its original since
    hung, back = (datetime(2026, 12, 11, 19, 13, 45, tzinfo=timezone.utc), datetime(2026, 12, 11, 19, 16, 30, tzinfo=timezone.utc))
    during = [c for now, c in seen if hung <= now < back]
    for c in during:
        assert {e.state for e in c.snapshot.endpoints.values() if e.extension != "110"} <= {"working_unverified", "unknown"}
        assert {v.state for v in c.sites.values()} <= {"unknown", "some_offline"}
    first = datetime(2026, 12, 11, 19, 11, 0, tzinfo=timezone.utc)
    assert all(e.state == "working_unverified" and e.state_since == first
               for e in run.snap.endpoints.values() if e.extension != "110")
    assert (conference.state, conference.reason) == ("offline", "absent")
    # The staff problem cleared once the engine was well and closed after the hold
    [p] = run.closed
    assert (p.kind, p.audience, p.close_reason) == (staff_kind, "staff", "recovered")
    if variant == "profile_gone":
        assert p.since == datetime(2026, 12, 11, 19, 13, 30, tzinfo=timezone.utc)
        assert staff[0].words == "The engine reports itself broken: profile internal not running."
        assert p.words == "The engine reported itself broken and restarted; phones are reconnecting."   # kept current while it lasted
        assert p.data == {"restarted_at": "2026-12-11T19:15:25Z"}                       # the restart, told as part of it
        assert p.cleared_at == datetime(2026, 12, 11, 19, 21, 0, tzinfo=timezone.utc)    # once it has read well for ENGINE_GRACE_S
    else:
        assert p.since == datetime(2026, 12, 11, 19, 15, 25, tzinfo=timezone.utc)
        assert p.words == "The phone engine restarted; phones are reconnecting."


def demo_system():
    doc = PhoneSystem.model_validate(demo.document())
    specs = expected_endpoints("ps-demo", demo.ORG, doc)
    return System("ps-demo", demo.ORG, specs, expects={s.id: "yes" for s in specs}, site_names={k: v[1] for k, v in demo.SITES.items()})


def hang(phase, start, agent):
    """The 2026-12-11 hang at any alignment: `status` every 30 s at `phase`, `live` every 15 s; the profile hangs at `start`, FreeSWITCH
    restarts 135 s later and the phones are back 30 s after that (as in the fixture). agent "0.1.0": the registrations vanish from `live`
    and nothing pings; "0.2.0": the profile pings, and for the first 30 s the hung phones read the three-way ping's "unreachable"."""
    run = Run([demo_system()], settings=PINGING if agent == "0.2.0" else NOT_PINGING)
    restart, back = start + 135, start + 165
    phones = REPLAY["phones"]["registered"]
    seen = []
    for t in range(0, 900, 5):
        st = (None if t % 30 != phase else status(uptime=864000 + t, regs=22) if t < start
              else status(uptime=864000 + t, regs=0, profiles=("external",)) if t < restart else status(uptime=t - restart, regs=22))
        lv = None
        if t % 15 == 0:
            ping = "reachable" if agent == "0.2.0" else None
            lv = (live(*[reg(x, "PhotonVox-demo-sim", ping=ping, expires=600) for x in phones]) if t < start or t >= back else
                  live(*[reg(x, "PhotonVox-demo-sim", ping="unreachable", expires=600) for x in phones]) if agent == "0.2.0" and t < start + 30
                  else live())
        if st is not None or lv is not None:
            seen.append(run.tick(t, st, {"ps-demo": lv} if lv else None))
    return run, seen


@pytest.mark.parametrize("agent", ["0.1.0", "0.2.0"])
@pytest.mark.parametrize("start", [107, 111, 118])
@pytest.mark.parametrize("phase", [0, 5, 10, 15, 20, 25])
def test_the_hang_at_every_alignment_of_status_and_live_is_no_customer_problem(phase, start, agent):
    """Review 2026-12-11: the phones show the hang before `status` does, by up to 30 s. A site problem must neither open then (to be frozen
    and mailed as an outage through the engine's trouble) nor at any other alignment of the reads, with or without the three-way ping."""
    run, seen = hang(phase, start, agent)
    conference = run.ep("110", "ps-demo")
    assert [(p.kind, p.subject) for p in run.problems(audience="customer", ever=True)] == [("phone_offline", f"endpoint:{conference.id}")]
    assert not [c for c in run.closed if c.audience == "customer"]
    assert [(p.kind, p.subject) for p in run.problems(audience="staff", ever=True)] == [("engine_down", "instance:i1")]
    assert all(v.state != "outage" for c in seen for v in c.sites.values())
    assert all(e.state in ("working", "working_unverified") for e in run.snap.endpoints.values() if e.extension != "110")
    # Review 2026-12-11 (round 2): nor does the pane blame a phone at any moment (with 0.2.0 the phones read offline before `status` says)
    for c in seen:
        for e in c.snapshot.endpoints.values():
            v = phone_verdict(e, None, c.sites[e.site_id].state, c.snapshot.health.state)
            assert e.extension == "110" or v.whose != "phone", (e.extension, v)


def test_a_site_problem_that_began_just_before_the_engine_reported_itself_broken_is_folded_into_it():
    """The status read of a cycle came a moment before the profile hung, the live read a moment after: the drop is judged (that read showed
    the engine well) and the site's problem opens. When `status` reports the engine broken a cycle later, the problem is the engine's."""
    run = Run([office("101", "102", "103")])
    run.play(0, 45, lambda t: {"ps1": all_of("101", "102", "103")})
    run.tick(60, status(), {"ps1": live()})
    run.tick(75, None, {"ps1": live()})
    [p] = run.problems()
    assert (p.kind, p.since) == ("site_offline", at(60))
    run.tick(90, status(profiles=("external",)), {"ps1": live()})
    assert [(c.kind, c.close_reason, c.closed_at) for c in run.closed] == [("site_offline", FOLDED_ENGINE, at(90))]
    run.play(105, 60 + ENGINE_GRACE_S, lambda t: {"ps1": []}, status_answer=lambda t: status(profiles=("external",)))
    assert [(p.kind, p.audience) for p in run.problems()] == [("engine_down", "staff")]
    assert len(run.problems("site_offline", ever=True)) == 1


def test_a_site_problem_open_before_an_engine_event_clears_once_every_phone_is_back():
    """A real outage at 60; the engine restarts at 310 and the phones are back at 345, inside the restart's grace: every phone verifiably
    works, so the site's problem clears then, not when the grace ends."""
    run = Run([office("101", "102", "103")])
    run.play(0, 45, lambda t: {"ps1": all_of("101", "102", "103")})
    run.play(60, 315, lambda t: {"ps1": []})
    assert [(p.kind, p.since) for p in run.problems()] == [("site_offline", at(60))]
    c = run.play(330, 360, lambda t: {"ps1": [] if t < 345 else all_of("101", "102", "103")}, status_answer=lambda t: status(uptime=t - 310))
    assert c.engine.reason == "restarted"
    site = run.problems("site_offline")[0]
    assert site.cleared_at == at(345)                             # not folded into the engine's: it began long before the restart
    run.play(375, 660, lambda t: {"ps1": all_of("101", "102", "103")}, status_answer=lambda t: status(uptime=t - 310))
    assert [(p.kind, p.close_reason, p.closed_at) for p in run.closed] == [("site_offline", "recovered", at(645))]


# ---- two organizations at once is the engine ----

def two_orgs():
    return [office("101", "102", "103", tenant="t1", system="ps1", site="s1"), office("201", "202", tenant="t2", system="ps2", site="s2")]


def test_two_organizations_dropping_together_hold_the_sites_for_the_grace_and_tell_only_staff():
    run = Run(two_orgs())
    both = lambda t: {"ps1": [] if t >= 60 else all_of("101", "102", "103"), "ps2": [] if t >= 60 else all_of("201", "202")}    # noqa: E731
    run.play(0, 45, both)
    c = run.play(60, 75, both)
    assert c.engine is None and dict(c.held) == {"s1": EngineEvent("orgs_together", at(60)), "s2": EngineEvent("orgs_together", at(60))}
    assert {(e.state, e.reason) for e in run.snap.endpoints.values()} == {("unknown", "held")}
    assert phone_verdict(run.ep("101"), None, "unknown", "ok").words == HELD_WORDS              # never "the engine is reconnecting"
    [p] = run.problems()
    assert (p.kind, p.subject, p.audience, p.tenant_id, p.since, p.words) == ("registrations_drop", "instance:i1", "staff", None, at(60),
                                                                              TOGETHER_WORDS)
    run.play(90, 60 + ENGINE_GRACE_S - 15, both)
    assert [p.kind for p in run.problems()] == ["registrations_drop"]
    c = run.play(60 + ENGINE_GRACE_S, 60 + ENGINE_GRACE_S, both)                          # the hold is over: each site's own rule judges
    assert c.engine is None and not c.held
    assert sorted((p.kind, p.subject, p.audience, p.since) for p in run.problems()) == [
        ("registrations_drop", "instance:i1", "staff", at(60)), ("site_offline", "site:s1", "customer", at(60)),
        ("site_offline", "site:s2", "customer", at(60))]
    for p in run.problems("site_offline"):                       # review round 2: in words that do not blame each site's internet
        assert p.data["cause"] == "wide" and "Usually" not in p.words and "at the same time as phones at other sites" in p.words
    assert run.problems("engine_down", ever=True) == []          # PhotonVox's inference, not the engine's word: never "the engine is broken"
    back = lambda t: {"ps1": all_of("101", "102", "103"), "ps2": all_of("201", "202")}    # noqa: E731
    run.play(600, 600, back)
    assert {(e.state, e.state_since) for e in run.snap.endpoints.values()} == {("working", at(600))}   # judged offline after the hold
    assert all(p.cleared_at == at(600) for p in run.problems())


def test_two_organizations_down_together_on_a_well_engine_never_tell_a_third_its_engine_is_broken():
    """Review 2026-12-11: t1's site drops, then t2's 90 s later (a regional ISP, say); t3 keeps working and the engine reports itself well."""
    run = Run(two_orgs() + [office("301", "302", tenant="t3", system="ps3", site="s3")])

    def phones(t):
        return {"ps1": [] if t >= 60 else all_of("101", "102", "103"), "ps2": [] if t >= 150 else all_of("201", "202"),
                "ps3": all_of("301", "302")}
    run.play(0, 135, phones, status_answer=lambda t: status(regs=40 if t < 60 else 35))
    [s1] = run.problems()
    assert (s1.kind, s1.subject, s1.since, s1.opened_at) == ("site_offline", "site:s1", at(60), at(75))     # t1 alone: within the minute
    c = run.play(150, 165, phones, status_answer=lambda t: status(regs=35))
    assert dict(c.held) == {"s1": EngineEvent("orgs_together", at(60)), "s2": EngineEvent("orgs_together", at(150))}   # t3 is not held
    assert {(e.state, e.reason) for e in run.snap.endpoints.values() if e.tenant_id == "t2"} == {("unknown", "held")}
    c = run.play(180, 150 + ENGINE_GRACE_S - 15, phones, status_answer=lambda t: status(regs=35))
    assert set(c.held) == {"s2"}                                  # each site is held ENGINE_GRACE_S from its own drop, no longer
    c = run.play(150 + ENGINE_GRACE_S, 150 + ENGINE_GRACE_S, phones, status_answer=lambda t: status(regs=35))
    assert not c.held
    assert {(e.state, e.state_since) for e in run.snap.endpoints.values() if e.tenant_id == "t2"} == {("offline", at(150))}
    run.play(465, 1800, phones, status_answer=lambda t: status(regs=35))
    assert sorted((p.kind, p.subject, p.audience, p.since) for p in run.problems()) == [
        ("registrations_drop", "instance:i1", "staff", at(60)), ("site_offline", "site:s1", "customer", at(60)),
        ("site_offline", "site:s2", "customer", at(150))]
    assert run.problems("engine_down", ever=True) == [] and run.closed == []
    assert {e.state for e in run.snap.endpoints.values() if e.tenant_id == "t3"} == {"working"}


def test_one_organization_dropping_alone_is_its_site():
    run = Run(two_orgs())
    run.play(0, 90, lambda t: {"ps1": [] if t >= 60 else all_of("101", "102", "103"), "ps2": all_of("201", "202")})
    assert [(p.kind, p.tenant_id, p.subject) for p in run.problems()] == [("site_offline", "t1", "site:s1")]


# ---- app and softphone registrations never make a desk phone look online ----

APP = "PhotonVox-Gateway/0.3.1 device=6f1c2d3e-4b5a-4c6d-8e7f-0a1b2c3d4e5f"


def test_an_app_only_extension_is_not_a_phone_and_does_not_hold_off_an_outage():
    run = Run([office("101", "102", "103", "104")])

    def phones(t):
        return {"ps1": ([] if t >= 60 else all_of("101", "102", "103")) + [reg("104", APP, profile="apps")]}
    run.play(0, 45, phones)
    app = run.ep("104")
    assert (app.state, app.monitored, len(app.app_devices)) == ("never_seen", False, 1)
    assert phone_verdict(app, None, "ok", "ok").code == "app_only"
    run.play(60, 75, phones)
    assert [(p.kind, p.data) for p in run.problems()] == [("site_offline", {"phones": 3, "together": 3, "cause": "site"})]


def test_a_softphone_at_home_staying_online_while_the_desk_phones_drop_is_still_an_outage():
    run = Run([office("101", "102", "103")])
    zoiper = reg("101", "Z 5.6.6 v2.10.20.4", profile="internal")

    def phones(t):
        return {"ps1": ([] if t >= 60 else all_of("101", "102", "103")) + [zoiper]}
    run.play(0, 75, phones)
    assert [p.kind for p in run.problems()] == ["site_offline"]
    e = run.ep("101")
    assert (e.state, [d.cls for d in e.devices]) == ("offline", ["soft"])
    assert phone_verdict(e, None, "some_offline", "ok").words.endswith("A softphone is still connected.")


def test_an_unknown_model_desk_phone_counts():
    run = Run([office("101", "102")])
    acme = lambda t: {"ps1": [] if t >= 60 else all_of("101", "102", ua="AcmePhone 2000 v1")}    # noqa: E731
    run.play(0, 45, acme)
    assert [d.cls for d in run.ep("101").devices] == ["unknown"] and run.ep("101").monitored
    run.play(60, 75, acme)
    assert [p.kind for p in run.problems()] == ["site_offline"]


# ---- the document and the expectation setting ----

def test_a_renumbered_extension_starts_again_and_its_problem_closes():
    run = Run([office("101", "102", "103")])
    run.play(0, 30, lambda t: {"ps1": all_of("102", "103") + ([] if t >= 15 else [reg("101")])})
    assert [p.kind for p in run.problems()] == ["phone_offline"]
    old = run.ep("101")
    run.systems = [replace(run.systems[0], endpoints=tuple(replace(s, extension="111") if s.extension == "101" else s
                                                            for s in run.systems[0].endpoints))]
    c = run.play(45, 45, lambda t: {"ps1": all_of("102", "103")})
    e = run.ep("111")
    assert (e.id, e.state, e.monitored) == (old.id, "never_seen", False)
    assert [(x.from_state, x.to_state, x.detail) for x in c.events if x.subject_id == e.id] == [("offline", "never_seen", "extension changed")]
    assert [(p.kind, p.close_reason) for p in run.closed] == [("phone_offline", "extension changed")]
    run.play(60, 60, lambda t: {"ps1": all_of("102", "103", "111")})
    assert run.ep("111").state == "working"


def test_a_renumbered_expected_extension_closes_its_problem_and_opens_a_fresh_one():
    """Review 2026-12-11: an extension set to "expected" is offline again at once under its new number. Its old problem still closes as
    "extension changed", and a new one opens a cycle later with the new number's own since."""
    system = office("101", "102", "103")
    run = Run([replace(system, expects={system.endpoints[0].id: "yes"})])
    run.play(0, 30, lambda t: {"ps1": all_of("102", "103") + ([] if t >= 15 else [reg("101")])})
    [old] = run.problems()
    assert old.since == at(15)
    run.systems = [replace(run.systems[0], endpoints=tuple(replace(s, extension="111") if s.extension == "101" else s
                                                            for s in run.systems[0].endpoints))]
    run.play(45, 45, lambda t: {"ps1": all_of("102", "103")})
    assert [(p.kind, p.close_reason, p.words) for p in run.closed] == [("phone_offline", "extension changed", old.words)]
    assert run.problems() == [] and (run.ep("111").state, run.ep("111").state_since) == ("offline", at(45))
    run.play(60, 60, lambda t: {"ps1": all_of("102", "103")})
    [new] = run.problems()
    assert (new.since, new.words, new.data) == (at(45), "Phone 101 (111) is expected, but no phone has connected to it yet.",
                                                {"extension": "111", "cause": "never"})


def test_an_extension_gone_from_the_document_is_removed_and_then_dropped():
    run = Run([office("101", "102", "103")])
    run.play(0, 30, lambda t: {"ps1": all_of("102", "103") + ([] if t >= 15 else [reg("101")])})
    gone = run.ep("101")
    run.systems = [replace(run.systems[0], endpoints=run.systems[0].endpoints[1:])]
    run.play(45, 45, lambda t: {"ps1": all_of("102", "103")})
    assert run.snap.endpoints[gone.id].state == "removed"
    assert [(p.kind, p.close_reason) for p in run.closed] == [("phone_offline", "removed")]
    run.play(60, 60, lambda t: {"ps1": all_of("102", "103")})
    assert gone.id not in run.snap.endpoints


@pytest.mark.parametrize("expect,kinds", [("auto", []), ("yes", ["phone_offline"]), ("no", [])])
def test_an_extension_never_seen_by_expectation(expect, kinds):
    system = office("101", "102")
    run = Run([replace(system, expects={system.endpoints[0].id: expect})])
    run.play(0, 30, lambda t: {"ps1": all_of("102")})
    assert [p.kind for p in run.problems()] == kinds
    e = run.ep("101")
    assert e.state == ("offline" if expect == "yes" else "never_seen")
    assert phone_verdict(e, None, "some_offline" if kinds else "ok", "ok").code == ("offline" if kinds else "no_phone")


def test_not_monitored_closes_the_problem_and_opens_none():
    run = Run([office("101", "102", "103")])
    run.play(0, 30, lambda t: {"ps1": all_of("102", "103") + ([] if t >= 15 else [reg("101")])})
    run.systems = [replace(run.systems[0], expects={run.ep("101").id: "no"})]
    run.play(45, 60, lambda t: {"ps1": all_of("102", "103")})
    assert run.problems() == [] and [(p.kind, p.close_reason) for p in run.closed] == [("phone_offline", "not monitored")]


# ---- an engine that does not ping: the window is the registration expiry ----

def test_where_the_profile_does_not_ping_drops_seen_as_registrations_expire_still_come_together():
    run = Run([office("101", "102", "103")], settings=NOT_PINGING)
    expiry = {"101": 100, "102": 400, "103": 800}                         # the uplink failed at 0; each registration runs out in turn

    def phones(t):
        return {"ps1": [reg(x, ping=None, expires=900 if t < -60 else max(1, e - t)) for x, e in expiry.items() if t < e]}
    run.play(-120, 600, phones)
    assert [p.kind for p in run.problems()] == ["phone_offline", "phone_offline"]       # 101 and 102: not all offline yet
    run.play(615, 840, phones)
    [p] = run.problems()
    assert (p.kind, p.since) == ("site_offline", at(105))
    assert run.problems(ever=True)[-1].kind == "site_offline"
    pinging = Run([office("101", "102", "103")])
    pinging.play(-120, 840, lambda t: {"ps1": [reg(x) for x, e in expiry.items() if t < e]})
    assert sorted(p.kind for p in pinging.problems()) == ["phone_offline"] * 3          # 700 s apart where pings show drops: not together


# ---- GDMS present and absent (§3.6; GDMS arrives with Step 4) ----

@pytest.mark.parametrize("gdms,working,offline", [
    (None, "working", "offline"), ("online", "working", "config_problem"), ("offline", "working", "offline"),
    ("abnormal", "working", "config_problem"), ("stale", "working", "offline"),
])
def test_gdms_present_and_absent(gdms, working, offline):
    run = Run([office("101", "102", "103")])
    run.play(0, 30, lambda t: {"ps1": all_of("102", "103") + ([] if t >= 15 else [reg("101")])})
    assert phone_verdict(run.ep("102"), gdms, "some_offline", "ok").code == working
    assert phone_verdict(run.ep("101"), gdms, "some_offline", "ok").code == offline
    if gdms == "offline":
        assert phone_verdict(run.ep("102"), gdms, "some_offline", "ok").tone == "warning"     # the engine wins: calls work


# ---- PhotonVox unable to see the engine is Photon's problem ----

def test_a_silent_agent_makes_everything_unknown_and_tells_only_staff():
    run = Run([office("101", "102", "103")])
    run.play(0, 45, lambda t: {"ps1": all_of("101", "102", "103")})
    for t in range(60, 300, 15):
        run.tick(t, "timeout" if t % 30 == 0 else None, {"ps1": "ReadTimeout"})
    assert {e.state for e in run.snap.endpoints.values()} == {"unknown"}
    assert {e.reason for e in run.snap.endpoints.values()} == {"blind"}
    [p] = run.problems()
    assert (p.kind, p.audience, p.since, p.tenant_id) == ("monitoring_blind", "staff", at(60), None)
    assert p.words == "PhotonVox can't reach this engine's agent (ReadTimeout)."
    assert phone_verdict(run.ep("101"), None, "unknown", run.snap.health.state).words == "We can't see the phone system right now."
    run.play(300, 300, lambda t: {"ps1": all_of("101", "102", "103")})
    assert {e.state for e in run.snap.endpoints.values()} == {"working"} and run.problems()[0].cleared_at == at(300)
    assert all(e.state_since == at(0) for e in run.snap.endpoints.values())


def test_a_restart_while_the_agent_was_silent_is_told_as_part_of_that_problem():
    run = Run([office("101", "102", "103")])
    run.play(0, 45, lambda t: {"ps1": all_of("101", "102", "103")})
    for t in range(60, 300, 15):
        run.tick(t, "timeout" if t % 30 == 0 else None, {"ps1": "ReadTimeout"})
    run.play(300, 330, lambda t: {"ps1": all_of("101", "102", "103")}, status_answer=lambda t: status(uptime=t - 200))
    [p] = run.problems()
    assert (p.kind, p.cleared_at, p.data) == ("monitoring_blind", None, {"restarted_at": "2026-12-11T15:03:20Z"})
    assert p.words == "PhotonVox could not reach this engine's agent, and the engine restarted meanwhile; phones are reconnecting."
    run.play(345, 900, lambda t: {"ps1": all_of("101", "102", "103")}, status_answer=lambda t: status(uptime=t - 200))
    assert [p.kind for p in run.problems(ever=True)] == ["monitoring_blind"] and run.closed[0].close_reason == "recovered"


def test_an_engine_broken_beyond_the_grace_reaches_every_customer_on_it():
    run = Run(two_orgs())
    both = lambda t: {"ps1": all_of("101", "102", "103"), "ps2": all_of("201", "202")}    # noqa: E731
    run.play(0, 45, both)
    run.play(60, 60 + ENGINE_GRACE_S + 30, lambda t: {"ps1": [], "ps2": []}, status_answer=lambda t: status(profiles=("external",)))
    staff = run.problems("engine_down", "staff")
    assert [(p.subject, p.since) for p in staff] == [("instance:i1", at(60))]
    customer = run.problems("engine_down", "customer")
    assert sorted((p.subject, p.since) for p in customer) == [("engine:i1:t1", at(60)), ("engine:i1:t2", at(60))]
    assert run.problems("site_offline", ever=True) == [] and run.problems("phone_offline", ever=True) == []


def test_a_silent_agent_after_the_engine_broke_holds_its_problems_and_never_recovers_them():
    """Review 2026-12-11: the engine is broken beyond the grace (customers told), then its agent stops answering. Nobody can see the engine,
    so nothing about it is recovered: no recovery email for an outage still going on."""
    run = Run(two_orgs())
    run.play(0, 45, lambda t: {"ps1": all_of("101", "102", "103"), "ps2": all_of("201", "202")})
    run.play(60, 420, lambda t: {"ps1": [], "ps2": []}, status_answer=lambda t: status(profiles=("external",)))
    engine = sorted(p.subject for p in run.problems("engine_down"))
    assert engine == ["engine:i1:t1", "engine:i1:t2", "instance:i1"]
    for t in range(435, 1200, 15):
        run.tick(t, "timeout" if t % 30 == 0 else None, {"ps1": "ReadTimeout", "ps2": "ReadTimeout"})
    assert run.snap.health.state == "engine_down"               # silence after the engine's own word: the trouble goes on (review round 2)
    assert run.closed == [] and all(p.cleared_at is None for p in run.problems("engine_down"))
    assert sorted(p.subject for p in run.problems("engine_down")) == engine
    assert phone_verdict(run.ep("101"), None, "unknown", run.snap.health.state).words == CUSTOMER_ENGINE_WORDS
    assert [p.kind for p in run.problems("monitoring_blind")] == ["monitoring_blind"]
    run.tick(1200, status(profiles=("external",)), {"ps1": live(), "ps2": live()})    # it answers: still broken, not yet clear (unknown)
    assert run.closed == [] and all(p.cleared_at is None for p in run.problems("engine_down"))
    run.play(1215, 1260, lambda t: {"ps1": [], "ps2": []}, status_answer=lambda t: status(profiles=("external",)))
    assert run.snap.health.state == "engine_down"
    assert {(p.subject, p.since) for p in run.problems("engine_down", "customer")} == {("engine:i1:t1", at(60)), ("engine:i1:t2", at(60))}
    run.play(1275, 1575, lambda t: {"ps1": all_of("101", "102", "103"), "ps2": all_of("201", "202")})
    assert all(p.cleared_at is None for p in run.problems("engine_down"))                  # well since 1290: not yet ENGINE_GRACE_S
    run.play(1590, 1590, lambda t: {"ps1": all_of("101", "102", "103"), "ps2": all_of("201", "202")})
    assert {p.cleared_at for p in run.problems("engine_down")} == {at(1590)}                # well for the grace: now they recover


def test_a_911_problem_passes_through_a_cycle_untouched():
    """Review 2026-12-11: `cycle` owns its kinds only. A 911 call's problem (its own code path opens and closes it) loaded with the open
    problems is neither closed as "recovered" nor touched; nor is a rejected emergency address."""
    run = Run([office("101", "102")])
    run.play(0, 15, lambda t: {"ps1": all_of("101", "102")})
    call = track([], [Want("emergency_call", "call:abc", "A 911 call from 101.", at(15), tenant_id="t1")], at(15)).opened[0]
    address = track([], [Want("emergency_address_invalid", "location:L1", "Rejected.", at(15), tenant_id="t1")], at(15)).opened[0]
    run.snap = replace(run.snap, problems=run.snap.problems + (call, address))
    c = run.play(30, 900, lambda t: {"ps1": all_of("101", "102")})
    assert c.tracked.closed == () and c.tracked.cleared == () and call not in c.tracked.kept
    assert run.snap.problems == (call, address) and run.closed == []


def test_a_registration_collapse_at_one_site_is_that_sites_outage_within_the_minute():
    """Review 2026-12-11: on an engine of one organization (CT 600: HUEPC alone), its main campus losing its internet can halve the
    engine's registrations at once. That is the site's problem, told within the minute, not "the engine is reconnecting phones"."""
    run = Run([office("101", "102", "103")])
    run.play(0, 45, lambda t: {"ps1": all_of("101", "102", "103")})
    collapse = lambda t: status(regs=10)                                                  # noqa: E731
    run.play(60, 75, lambda t: {"ps1": []}, status_answer=collapse)
    assert run.snap.health.drop_at == at(60)
    [p] = run.problems()
    assert (p.kind, p.audience, p.since, p.opened_at) == ("site_offline", "customer", at(60), at(75))
    assert run.problems("registrations_drop", ever=True) == []                            # one site's outage is not news for staff
    assert {e.state for e in run.snap.endpoints.values()} == {"offline"}


def test_a_registration_collapse_across_two_sites_holds_off_the_sites_and_tells_staff():
    sites = System("ps1", "t1", tuple(spec(x, "s1") for x in ("101", "102", "103")) + tuple(spec(x, "s2") for x in ("201", "202")),
                   site_names={"s1": "Main campus", "s2": "Annex"})
    run = Run([sites])
    run.play(0, 45, lambda t: {"ps1": all_of("101", "102", "103", "201", "202")})
    collapse = lambda t: status(regs=10)                                                  # noqa: E731
    run.play(60, 90, lambda t: {"ps1": []}, status_answer=collapse)
    assert [(p.kind, p.audience, p.words) for p in run.problems()] == [
        ("registrations_drop", "staff", "Registrations on the engine fell from 40 to 10.")]
    assert {e.state for e in run.snap.endpoints.values()} == {"unknown"}
    run.play(105, 60 + ENGINE_GRACE_S + 15, lambda t: {"ps1": []}, status_answer=collapse)
    assert sorted((p.kind, p.subject) for p in run.problems()) == [("registrations_drop", "instance:i1"), ("site_offline", "site:s1"),
                                                                   ("site_offline", "site:s2")]   # the hold is over: the site rule judges
    assert {p.since for p in run.problems("site_offline")} == {at(60)}
    assert run.problems("engine_down", ever=True) == []


# ---- outside calling ----

def gws(*down, names=("gw-htc", "gw-b")):
    return [{"gateway": n, "profile": "external", "state": "FAIL_WAIT" if n in down else "REGED", "status": "DOWN" if n in down else "UP"}
            for n in names]


def test_one_of_two_carrier_gateways_down_tells_only_staff_and_both_tell_the_customer():
    system = office("101", "102", carrier_gateways=frozenset({"gw-htc", "gw-b"}))
    run = Run([system], upstreams={"gw-htc": "htc", "gw-b": "b"})
    phones = lambda t: {"ps1": all_of("101", "102")}                                      # noqa: E731
    run.play(0, 45, phones, gateways=gws())
    run.play(60, 75, phones, gateways=gws("gw-htc"))
    [p] = run.problems()
    assert (p.kind, p.subject, p.audience, p.since, p.words) == ("upstream_down", "gateway:i1:htc", "staff", at(60),
                                                                 "The carrier gateway htc is down (FAIL_WAIT).")
    run.play(90, 105, phones, gateways=gws("gw-htc", "gw-b"))
    trunk = run.problems("trunk_trouble")[0]
    assert (trunk.subject, trunk.audience, trunk.since, trunk.data) == ("trunk:t1", "customer", at(60), {"gateways_down": True,
                                                                                                       "calls_failing": False})
    run.play(120, 120, phones, gateways=gws())
    assert {p.kind for p in run.problems() if p.cleared_at} == {"upstream_down", "trunk_trouble"}


def test_a_carrier_gateway_the_engine_stops_listing_is_down_and_stays_down():
    """Review 2026-12-11: stopping CT 600's `htc` profile removes its gateway from `sofia xmlstatus gateway`. A gateway that was down and
    vanished stays down (no false recovery); one that vanishes from a healthy state goes down after 2 reads."""
    system = office("101", "102", carrier_gateways=frozenset({"gw-htc"}))
    phones = lambda t: {"ps1": all_of("101", "102")}                                      # noqa: E731
    run = Run([system], upstreams={"gw-htc": "htc"})
    run.play(0, 45, phones, gateways=gws(names=("gw-htc",)))
    run.play(60, 120, phones, gateways=gws("gw-htc", names=("gw-htc",)))
    assert sorted(p.kind for p in run.problems()) == ["trunk_trouble", "upstream_down"]
    run.play(135, 900, phones, gateways=[])
    assert run.closed == [] and all(p.cleared_at is None for p in run.problems())
    up = run.problems("upstream_down")[0]
    assert (up.since, up.words) == (at(60), "The carrier gateway htc is missing from the engine (its profile may be stopped).")
    assert (run.snap.gateways["gw-htc"].state, run.snap.gateways["gw-htc"].profile) == ("MISSING", "external")
    healthy = Run([system], upstreams={"gw-htc": "htc"})
    healthy.play(0, 45, phones, gateways=gws(names=("gw-htc",)))
    healthy.play(60, 60, phones, gateways=[])
    assert healthy.problems() == []                                                      # one read: not yet
    healthy.play(75, 75, phones, gateways=[])
    assert sorted((p.kind, p.audience, p.since) for p in healthy.problems()) == [("trunk_trouble", "customer", at(60)),
                                                                                 ("upstream_down", "staff", at(60))]


def test_the_last_three_outbound_calls_failing_is_trunk_trouble_even_without_a_live_read():
    run = Run([office("101", "102", outbound_failing=True)])
    run.tick(0, status(), {"ps1": "ReadTimeout"})
    assert [p.kind for p in run.problems()] == ["trunk_trouble"]
    quiet = Run([office("101", "102")], upstreams={"gw-htc": "htc"})
    quiet.tick(0, status(), {"ps1": "ReadTimeout"})                                       # nothing known: nothing judged
    assert quiet.problems() == []


def test_outside_calling_is_judged_whatever_the_engine_is_doing():
    """Review 2026-12-11 (round 2): the gateways come from the engine's `live` answer and the failed calls from its call records, neither of
    which an engine event makes untrustworthy. A restart, an unanswered `status`, PhotonVox's inferences and a crash loop delay nothing."""
    system = office("101", "102", carrier_gateways=frozenset({"gw-htc"}))
    phones = lambda t: {"ps1": all_of("101", "102")}                                      # noqa: E731
    up, down = gws(names=("gw-htc",)), gws("gw-htc", names=("gw-htc",))
    for engine in (lambda t: status(uptime=t - 50), lambda t: "timeout"):                # a restart; `status` unanswered
        run = Run([system], upstreams={"gw-htc": "htc"})
        run.play(0, 45, phones, gateways=up)
        c = run.play(60, 75, phones, gateways=down, status_answer=engine)
        assert c.engine is not None and c.engine.reason in ("restarted", "status_failed")
        [trunk] = run.problems("trunk_trouble")
        assert (trunk.since, trunk.opened_at) == (at(60), at(75))
    shared = [office("101", "102", tenant="t1", system="ps1", site="s1", carrier_gateways=frozenset({"gw-htc"})),
              office("201", "202", tenant="t2", system="ps2", site="s2", carrier_gateways=frozenset({"gw-htc"}))]
    run = Run(shared, upstreams={"gw-htc": "htc"})                                        # two organizations' sites dropping together
    run.play(0, 45, lambda t: {"ps1": all_of("101", "102"), "ps2": all_of("201", "202")}, gateways=up)
    c = run.play(60, 75, lambda t: {"ps1": [], "ps2": []}, gateways=down)
    assert set(c.held) == {"s1", "s2"}
    assert sorted((p.subject, p.opened_at) for p in run.problems("trunk_trouble")) == [("trunk:t1", at(75)), ("trunk:t2", at(75))]
    calls = Run([replace(system, outbound_failing=True)])                                # the call records during a crash loop
    calls.play(0, 600, phones, status_answer=lambda t: status(uptime=t % 240 + 1))
    assert calls.snap.health.trouble == "restarted"
    [trunk] = calls.problems("trunk_trouble", ever=True)
    assert (trunk.opened_at, trunk.data) == (at(0), {"gateways_down": False, "calls_failing": True})


# ---- one phone system the agent will not read ----

def test_a_phone_system_whose_live_read_keeps_failing_tells_staff_while_the_engine_answers():
    """Review 2026-12-11: CT 600's agent reads only the domains in VOX_AGENT_DOMAINS. A second organization published there would read
    unknown for ever; staff are told once it has lasted BLIND_AFTER_S, and it recovers when the reads come back."""
    run = Run(two_orgs())
    run.play(0, 0, lambda t: {"ps1": all_of("101", "102", "103"), "ps2": all_of("201", "202")})
    for t in range(15, 15 + BLIND_AFTER_S, 15):
        run.tick(t, status() if t % 30 == 0 else None, {"ps1": live(*all_of("101", "102", "103")), "ps2": "AgentRefused"})
    assert run.problems() == []
    run.tick(15 + BLIND_AFTER_S, status(), {"ps1": live(*all_of("101", "102", "103")), "ps2": "AgentRefused"})
    [p] = run.problems()
    assert (p.kind, p.subject, p.audience, p.tenant_id, p.since, p.words) == (
        "monitoring_blind", "system:ps2", "staff", "t2", at(15), "PhotonVox can't read this phone system on the engine (AgentRefused).")
    assert {(e.state, e.reason) for e in run.snap.endpoints.values() if e.phone_system_id == "ps2"} == {("unknown", "stale")}
    for t in range(210, 420, 15):                                         # the whole engine goes silent: held, not recovered
        run.tick(t, "timeout" if t % 30 == 0 else None, {"ps1": "ReadTimeout", "ps2": "ReadTimeout"})
    assert run.snap.health.state == "blind"
    blind = {p.subject: p for p in run.problems("monitoring_blind")}
    assert set(blind) == {"instance:i1", "system:ps2"} and blind["system:ps2"].cleared_at is None
    run.play(420, 435, lambda t: {"ps1": all_of("101", "102", "103"), "ps2": all_of("201", "202")})
    assert {p.cleared_at for p in run.problems("monitoring_blind")} == {at(420)}
    assert run.snap.live_failing == {}


# ---- recovery: a site's phones come back one by one ----

def test_phones_booting_after_a_site_outage_get_no_problems_of_their_own_while_it_recovers():
    """Review 2026-12-11: after an outage the phones come back one by one. None of them gets a problem of its own (each would be a false
    per-phone alert, since its `since` is the outage's start) until the site's problem has closed; then only one still offline does."""
    exts = ["101", "102", "103", "104", "105"]
    run = Run([office(*exts)])

    def phones(t):
        if t < 60:
            return {"ps1": all_of(*exts)}
        if t < 2460:
            return {"ps1": []}
        return {"ps1": all_of(*exts[:min(4, 1 + (t - 2460) // 15)])}          # 105 never comes back
    run.play(0, 2460, phones)
    assert [p.kind for p in run.problems()] == ["site_offline"] and run.problems()[0].cleared_at == at(2460)
    run.play(2475, 2745, phones)
    assert [p.kind for p in run.problems()] == ["site_offline"] and run.problems("phone_offline", ever=True) == []
    run.play(2760, 2760, phones)                                                         # 2460 + RECOVER_AFTER: the site's problem closes
    [p] = run.problems()
    assert (p.kind, p.subject, p.since, p.opened_at) == ("phone_offline", f"endpoint:{run.ep('105').id}", at(60), at(2760))


# ---- privacy: nothing read from an engine that looks like an address is kept ----

def test_no_address_from_the_engine_survives_into_a_snapshot():
    run = Run([office("101", "102", carrier_gateways=frozenset({"gw-1"}))])
    sneaky = [reg("101", "Yealink SIP-T46U 108.86.0.20 203.0.113.7"), reg("102", "Asterisk PBX 198.51.100.23:5060 2001:db8::42")]
    gw = [{"gateway": "gw-1", "profile": "external", "state": "REGED", "status": "UP", "pingtime": 1.5}, {"profile": "external"}]
    run.play(0, 30, lambda t: {"ps1": sneaky}, gateways=gw)
    text = repr(run.snap) + repr(run.opened)
    for address in ("203.0.113.7", "198.51.100.23", "2001:db8::42"):
        assert address not in text
    assert "108.86.0.20" in text and not re.search(r"\b(?:203\.0\.113|198\.51\.100)\.\d+", text)
    assert list(run.snap.gateways) == ["gw-1"]                                           # a gateway without a name is left out


# ---- review 2026-12-11, round 2: the engine's trouble ----

def both_up(t):
    return {"ps1": all_of("101", "102", "103"), "ps2": all_of("201", "202")}


def both_down(t):
    return {"ps1": [], "ps2": []}


def broken_status(t):
    return status(profiles=("external",))


def test_status_alternating_between_broken_and_unanswered_is_a_broken_engine_that_reaches_customers():
    """The profile is down and every other `status` read times out. The unanswered reads neither break the run of broken ones nor hide it:
    engine_down at the second broken read, customers once it has lasted ENGINE_GRACE_S, and no site problem."""
    run = Run(two_orgs())
    run.play(0, 45, both_up)
    run.play(60, 60 + ENGINE_GRACE_S + 30, both_down, status_answer=lambda t: broken_status(t) if t % 60 == 0 else "timeout")
    assert run.snap.health.state == "engine_down"
    assert [(p.subject, p.since, p.opened_at) for p in run.problems("engine_down", "staff")] == [("instance:i1", at(60), at(120))]
    assert sorted((p.subject, p.since, p.opened_at) for p in run.problems("engine_down", "customer")) == [
        ("engine:i1:t1", at(60), at(360)), ("engine:i1:t2", at(60), at(360))]
    assert run.problems("site_offline", ever=True) == [] and run.problems("phone_offline", ever=True) == []
    # the same after a silent spell: the agent's answering again closes the blindness, and the engine's word opens its own problem
    quiet = Run(two_orgs())
    quiet.play(0, 45, both_up)
    for t in range(60, 420, 15):
        quiet.tick(t, "timeout" if t % 30 == 0 else None, {"ps1": "ReadTimeout", "ps2": "ReadTimeout"})
    quiet.play(420, 480, both_down, status_answer=lambda t: broken_status(t) if t % 60 == 0 else "timeout")
    assert sorted((p.kind, p.since, p.opened_at) for p in quiet.problems(audience="staff")) == [
        ("engine_down", at(420), at(480)), ("monitoring_blind", at(60), at(240))]
    assert quiet.problems("monitoring_blind")[0].cleared_at == at(420)


@pytest.mark.parametrize("silent_from", [120, 300, 390])
def test_an_engine_that_reported_itself_broken_and_went_silent_reaches_customers_after_the_grace(silent_from):
    """A hung engine says it is broken, then its agent stops answering (vox-agent's 30 s event-socket wait outlasts the monitor's 10 s).
    Silence after the engine's own word is the trouble going on: customers are told at its start + ENGINE_GRACE_S whenever the silence
    began (even inside the grace), the pane keeps saying the engine is not working, and nothing recovers while it lasts."""
    run = Run(two_orgs())
    run.play(0, 45, both_up)
    run.play(60, silent_from - 15, both_down, status_answer=broken_status)
    for t in range(silent_from, 1800, 15):
        run.tick(t, "timeout" if t % 30 == 0 else None, {"ps1": "ReadTimeout", "ps2": "ReadTimeout"})
    assert sorted((p.subject, p.since, p.opened_at) for p in run.problems("engine_down", "customer", ever=True)) == [
        ("engine:i1:t1", at(60), at(360)), ("engine:i1:t2", at(60), at(360))]
    assert run.snap.health.state == "engine_down" and run.closed == []
    assert sorted(p.kind for p in run.problems(audience="staff")) == ["engine_down", "monitoring_blind"]
    assert phone_verdict(run.ep("101"), None, "unknown", run.snap.health.state).words == CUSTOMER_ENGINE_WORDS


@pytest.mark.parametrize("pattern", [(True, True, False), (True,) * 7 + (False,), (True, True, False, True, False)])
def test_a_flapping_engine_is_one_trouble_that_reaches_customers_without_blaming_the_sites(pattern):
    """A half-started profile that `sofia status` sometimes lists as RUNNING (the 2026-12-11 pattern). One well read between broken ones
    neither ends the trouble nor judges the sites: customers get engine_down at its start + ENGINE_GRACE_S, never "the site's internet"."""
    run = Run(two_orgs())
    run.play(0, 45, both_up)
    run.play(60, 1800, both_down, status_answer=lambda t: broken_status(t) if pattern[(t - 60) // 30 % len(pattern)] else status())
    customer = run.problems("engine_down", "customer", ever=True)
    assert {p.since for p in customer} == {at(60)} and len(customer) == 2
    assert all(at(360) <= p.opened_at <= at(360 + 2 * 30) for p in customer)
    assert run.problems("site_offline", ever=True) == [] and run.problems("phone_offline", ever=True) == []
    assert [(p.since, p.cleared_at) for p in run.problems("engine_down", "staff")] == [(at(60), None)]


def test_a_crash_looping_engine_reaches_customers_by_its_first_restart_plus_the_grace():
    """FreeSWITCH restarts every 240 s (every profile RUNNING between) and the phones never come back. Each restart alone is a grace; one
    within ENGINE_GRACE_S of the last is the engine in trouble from the first. Staff are told then, customers by the first restart +
    ENGINE_GRACE_S plus one cycle, and no site is blamed."""
    run = Run(two_orgs())
    run.play(0, 45, both_up)
    run.play(60, 1800, both_down, status_answer=lambda t: status(uptime=(t - 60) % 240 + 1))
    first = at(59)
    staff = run.problems("engine_down", "staff")
    assert [(p.since, p.opened_at, p.words) for p in staff] == [(first, at(300), f"The engine reports itself broken: {LOOP_WHY}.")]
    customer = run.problems("engine_down", "customer", ever=True)
    assert {p.since for p in customer} == {first} and all(p.opened_at <= first + timedelta(seconds=ENGINE_GRACE_S + 15) for p in customer)
    assert run.problems("site_offline", ever=True) == []
    assert [(p.kind, p.since, p.close_reason) for p in run.closed] == [("engine_restarted", first, FOLDED_ENGINE)]   # part of the trouble
    # it stops looping: the trouble ends once the engine has run ENGINE_GRACE_S with no restart
    run.play(1815, 2700, both_up, status_answer=lambda t: status(uptime=t - 1500))
    assert run.snap.health.trouble is None and all(p.cleared_at is not None for p in run.problems("engine_down"))


def test_every_live_read_failing_while_status_answers_reaches_customers_after_the_grace():
    """`status` reads the engine well but no phone system's registrations can be listed (a hung SIP profile that `sofia status` still
    lists as RUNNING). Staff are told per phone system after BLIND_AFTER_S, customers once it has lasted ENGINE_GRACE_S."""
    run = Run(two_orgs())
    run.play(0, 45, both_up)
    for t in range(60, 600, 15):
        run.tick(t, status() if t % 30 == 0 else None, {"ps1": "ReadTimeout", "ps2": "ReadTimeout"})
    assert sorted((p.subject, p.since, p.opened_at) for p in run.problems("monitoring_blind")) == [
        ("system:ps1", at(60), at(240)), ("system:ps2", at(60), at(240))]
    customer = run.problems("engine_down", "customer")
    assert sorted((p.subject, p.since, p.opened_at, p.data) for p in customer) == [
        ("engine:i1:t1", at(60), at(360), {"live_failing": True}), ("engine:i1:t2", at(60), at(360), {"live_failing": True})]
    run.play(600, 615, both_up)
    assert all(p.cleared_at == at(600) for p in run.problems("engine_down"))
    one = Run(two_orgs())                                                                # one phone system alone: its staff row only
    one.play(0, 45, both_up)
    for t in range(60, 900, 15):
        one.tick(t, status() if t % 30 == 0 else None, {"ps1": live(*all_of("101", "102", "103")), "ps2": "ReadTimeout"})
    assert [(p.kind, p.subject) for p in one.problems()] == [("monitoring_blind", "system:ps2")]


def test_status_failing_while_live_answers_judges_the_sites_from_live():
    """Only `status` fails (an agent half answering). PhotonVox still sees the phones: a site's real outage is told once `status` has
    failed for STATUS_FAILED_HOLD_S, the pane shows the phones as read, and staff are told `status` is unreadable."""
    run = Run([office("101", "102", "103")])
    run.play(0, 45, lambda t: {"ps1": all_of("101", "102", "103")})
    run.play(60, 600, lambda t: {"ps1": [] if t >= 120 else all_of("101", "102", "103")}, status_answer=lambda t: "timeout")
    [site] = run.problems("site_offline")
    assert (site.since, site.opened_at) == (at(120), at(135))
    assert at(135) - at(60) >= timedelta(seconds=STATUS_FAILED_HOLD_S)
    [blind] = run.problems("monitoring_blind")
    assert (blind.since, blind.words) == (at(60), "PhotonVox can't read this engine's status (ReadTimeout); its phones are still read.")
    assert run.snap.health.state == "blind"
    assert phone_verdict(run.ep("101"), None, "outage", run.snap.health.state).code == "site_offline"
    early = Run([office("101", "102", "103")])                                            # within the hold: not judged yet
    early.play(0, 45, lambda t: {"ps1": all_of("101", "102", "103")})
    early.play(60, 105, lambda t: {"ps1": [] if t >= 90 else all_of("101", "102", "103")}, status_answer=lambda t: "timeout")
    assert early.problems() == [] and early.snap.sites["site-a"] == "unknown"
    early.play(60 + STATUS_FAILED_HOLD_S, 60 + STATUS_FAILED_HOLD_S, lambda t: {"ps1": []}, status_answer=lambda t: "timeout")
    assert [(p.kind, p.since, p.opened_at) for p in early.problems()] == [("site_offline", at(90), at(120))]   # exactly the hold


def test_phones_not_back_after_a_restarts_grace_are_told_as_the_engines_not_the_sites():
    """FreeSWITCH restarts and the phones take longer than ENGINE_GRACE_S to register again. The site's problem says they went offline with
    the engine (and staff are told), rather than blaming the site's internet with a `since` old enough to be mailed at once."""
    run = Run([office("101", "102", "103")], settings=NOT_PINGING)
    phones = lambda t: {"ps1": all_of("101", "102", "103", ping=None) if t < 45 or t >= 420 else []}    # noqa: E731
    run.play(0, 30, phones)
    run.play(45, 405, phones, status_answer=lambda t: status(uptime=t - 36))
    [site] = run.problems("site_offline")
    assert (site.since, site.opened_at, site.data["cause"]) == (at(45), at(345), "engine")
    assert site.words == ("Main campus's phones went offline when Photon's phone engine had trouble and have not reconnected. "
                          "Photon is checking.")
    [staff] = run.problems("registrations_drop")
    assert (staff.since, staff.audience) == (at(45), "staff")
    assert phone_verdict(run.ep("101"), None, "outage", "ok").words == "Not connected since Photon's phone engine had trouble."
    run.play(420, 420, phones, status_answer=lambda t: status(uptime=t - 36))
    assert {p.kind: p.cleared_at for p in run.problems() if p.kind != "engine_restarted"} == {"site_offline": at(420),
                                                                                              "registrations_drop": at(420)}
    assert not run.ep("101").engine_drop


@pytest.mark.parametrize("seen,folded", [(120, True), (121, False)])
def test_the_fold_window_starts_exactly_engine_fold_s_before_the_engines_word(seen, folded):
    run = Run([office("101", "102", "103")])
    run.play(0, 45, lambda t: {"ps1": all_of("101", "102", "103")})
    run.play(60, 105, lambda t: {"ps1": []})
    assert [p.since for p in run.problems("site_offline")] == [at(60)]
    run.tick(seen, status(profiles=("external",)), {"ps1": live()})
    assert seen - 60 in (ENGINE_FOLD_S, ENGINE_FOLD_S + 1)
    assert [(c.kind, c.close_reason) for c in run.closed] == ([("site_offline", FOLDED_ENGINE)] if folded else [])


# ---- review 2026-12-11, round 2: PhotonVox's inferences ----

def test_sites_dropping_one_after_another_are_each_held_no_longer_than_the_grace_from_their_own_drop():
    """Six organizations' sites drop 100 s apart (a rolling upstream failure). Each is held from its own drop for at most ENGINE_GRACE_S,
    whatever later drops do, and then told in words that do not blame the site."""
    orgs = [office(f"{i}01", f"{i}02", tenant=f"t{i}", system=f"ps{i}", site=f"s{i}") for i in range(1, 7)]
    run = Run(orgs)
    drop = {i: 60 + 100 * (i - 1) for i in range(1, 7)}
    run.play(0, 1200, lambda t: {f"ps{i}": [] if t >= drop[i] else all_of(f"{i}01", f"{i}02") for i in range(1, 7)})
    opened = {p.subject: p for p in run.problems("site_offline", ever=True)}
    for i in range(1, 7):
        p = opened[f"site:s{i}"]
        assert p.since == at(-(-drop[i] // 15) * 15)                                     # its first bad read
        assert p.opened_at <= p.since + timedelta(seconds=ENGINE_GRACE_S + 15), (i, p.opened_at)
    assert opened["site:s1"].opened_at == at(75)                                         # alone at first: within the minute
    assert all(opened[f"site:s{i}"].data["cause"] == "wide" for i in range(2, 7))
    now = {p.subject: p for p in run.problems("site_offline")}
    assert (now["site:s1"].data["cause"], now["site:s1"].words) == ("site", opened["site:s1"].words)   # told once, its words kept
    assert run.problems("engine_down", ever=True) == []


def test_an_inference_holds_only_the_sites_taking_part_and_never_names_the_engine():
    """t1 and t2 drop together (a shared ISP) on a well engine; t3's phone is unplugged meanwhile. t3 is not held: its phone's problem opens
    at once. The held phones read "checking", never "the phone engine is reconnecting"."""
    run = Run(two_orgs() + [office("301", "302", tenant="t3", system="ps3", site="s3")])

    def phones(t):
        return {"ps1": [] if t >= 60 else all_of("101", "102", "103"), "ps2": [] if t >= 60 else all_of("201", "202"),
                "ps3": all_of("302") + [reg("301", ping="unreachable" if t >= 90 else "reachable")]}
    run.play(0, 45, phones)
    c = run.play(60, 150, phones)
    assert set(c.held) == {"s1", "s2"}
    [p] = run.problems("phone_offline")
    assert (p.subject, p.opened_at) == (f"endpoint:{run.ep('301', 'ps3').id}", at(90))
    for ext, sid in (("101", "ps1"), ("201", "ps2")):
        assert phone_verdict(run.ep(ext, sid), None, c.sites["s1"].state, "ok").words == HELD_WORDS


def test_one_unplugged_phone_at_another_site_does_not_turn_a_sites_outage_into_a_collapse():
    """t1's 10-phone site loses its internet (registrations 11 to 1) while one of t2's two office phones has been unplugged since before.
    That is t1's site alone: told within the minute, with no staff row."""
    exts = [str(100 + i) for i in range(10)]
    run = Run([office(*exts, site="s1"), office("201", "202", tenant="t2", system="ps2", site="s2")])

    def phones(t):
        return {"ps1": [] if t >= 60 else all_of(*exts), "ps2": all_of("201") + ([] if t >= 0 else [reg("202")])}
    run.play(-60, 120, phones, status_answer=lambda t: status(regs=12 if t < 0 else 11 if t < 60 else 1))
    assert run.snap.health.drop_at == at(60)
    [site] = run.problems("site_offline")
    assert (site.subject, site.since, site.opened_at, site.data["cause"]) == ("site:s1", at(60), at(75), "site")
    assert run.problems("registrations_drop", ever=True) == []


def test_a_registration_collapse_long_past_never_turns_a_later_unplugged_phone_into_a_staff_alarm():
    """Site A's collapse (its own outage) is never cleared while it stays down; two hours later one phone at site B is unplugged. That is
    B's phone, not a collapse across two sites."""
    sites = System("ps1", "t1", tuple(spec(x, "sA") for x in ("101", "102", "103", "104")) + tuple(spec(x, "sB") for x in ("201", "202")),
                   site_names={"sA": "Main campus", "sB": "Annex"})
    run = Run([sites])

    def phones(t):
        return {"ps1": all_of("201") + ([] if t >= 7200 else [reg("202")]) + ([] if t >= 60 else all_of("101", "102", "103", "104"))}
    run.play(0, 7290, phones, status_answer=lambda t: status(regs=6 if t < 60 else 2 if t < 7200 else 1))
    assert run.snap.health.drop_at == at(60)
    assert run.problems("registrations_drop", ever=True) == []
    assert sorted(p.kind for p in run.problems()) == ["phone_offline", "site_offline"]


# ---- review 2026-12-11, round 2: the site rule ----

def test_a_site_whose_last_working_phone_drops_is_the_phone_or_the_site():
    """One of two phones has been unplugged for days; when the other drops, every phone there is offline. That is the site's internet or
    the phone (marked `cause: site` for WP7), not two unrelated phones; the long-offline phone keeps its own words."""
    run = Run([office("100", "101")])
    days = -3 * 86400
    run.play(days, days + 30, lambda t: {"ps1": all_of("101") + ([reg("100")] if t == days else [])})
    run.play(0, 90, lambda t: {"ps1": [] if t >= 60 else all_of("101")})
    assert run.snap.sites["site-a"] == "phone_or_site"
    by = {p.data["extension"]: p for p in run.problems("phone_offline")}
    assert (by["101"].words, by["101"].data["cause"]) == ("Phone 101 (101) is offline: the phone, or the site's internet or power.", "site")
    assert (by["100"].since, by["100"].data["cause"]) == (at(days + 15), "phone")


def test_a_site_blip_never_closes_the_problem_of_a_phone_offline_before_it():
    """Phone 100 has been unplugged for days; its problem was mailed and acknowledged. Two internet blips at the site neither close it nor
    open a fresh one: it is the same row throughout, with its notice and acknowledgement."""
    exts = ["100", "101", "102", "103"]
    run = Run([office(*exts)])
    days = -3 * 86400
    run.play(days, days + 30, lambda t: {"ps1": all_of(*exts[1:]) + ([reg("100")] if t == days else [])})
    run.snap = replace(run.snap, problems=tuple(replace(p, id="P1", notified_at=at(days + 300), acknowledged_at=at(days + 3600),
                                                        note="unplugged on purpose") for p in run.snap.problems))
    for blip in (0, 21600):
        run.play(blip + 15, blip + 600, lambda t: {"ps1": [] if blip + 15 <= t < blip + 75 else all_of(*exts[1:])})
    assert len(run.problems("phone_offline", ever=True)) == 1
    [p] = run.problems("phone_offline")
    assert (p.id, p.notified_at, p.acknowledged_at, p.note, p.cleared_at) == ("P1", at(days + 300), at(days + 3600), "unplugged on purpose",
                                                                              None)
    assert [(c.kind, c.close_reason) for c in run.closed] == [("site_offline", "recovered")] * 2
    assert {c.words for c in run.closed} == {"Main campus lost its connection: 3 of 4 phones went offline together. "
                                             "Usually the site's internet or power."}


def test_an_unrecognized_softphone_at_home_does_not_hold_off_an_outage():
    """101 also runs a softphone the table does not know, seen registered beside its desk phone. When the office's internet fails it stays
    registered from home: 101 still works, but the site's outage is told. An unknown model that replaced a desk phone is still a phone."""
    run = Run([office("101", "102", "103")])
    home = reg("101", "SoftFone 9.9 (home)")
    run.play(0, 45, lambda t: {"ps1": all_of("101", "102", "103") + [home]})
    assert run.ep("101").companions == ("SoftFone 9.9 (home)",)
    run.play(60, 90, lambda t: {"ps1": [home]})
    [p] = run.problems()
    assert (p.kind, p.words) == ("site_offline", "Main campus lost its connection: 2 of 3 phones went offline together. "
                                                 "Usually the site's internet or power.")
    assert run.ep("101").state == "working"
    swapped = Run([office("101", "102")])
    swapped.play(0, 45, lambda t: {"ps1": all_of("102") + [reg("101") if t < 15 else reg("101", "AcmePhone 2000 v1")]})
    swapped.play(60, 90, lambda t: {"ps1": [reg("101", "AcmePhone 2000 v1")]})
    assert [p.kind for p in swapped.problems()] == ["phone_offline"]                     # 102 alone: the AcmePhone is a working phone


def test_renumbering_an_expected_site_is_not_a_site_outage():
    """Every extension at a site set to "expected" is renumbered; the phones keep registering under the old numbers until they are
    provisioned again. No phone dropped: each new number is expected but has no phone yet."""
    system = office("101", "102", "103")
    run = Run([replace(system, expects={s.id: "yes" for s in system.endpoints})])
    run.play(0, 45, lambda t: {"ps1": all_of("101", "102", "103")})
    run.systems = [replace(run.systems[0], endpoints=tuple(replace(s, extension=str(int(s.extension) + 100))
                                                            for s in run.systems[0].endpoints))]
    run.play(60, 600, lambda t: {"ps1": all_of("101", "102", "103")})
    assert run.problems("site_offline", ever=True) == []
    assert sorted(p.words for p in run.problems("phone_offline")) == [
        f"Phone {n} ({n + 100}) is expected, but no phone has connected to it yet." for n in (101, 102, 103)]


def test_a_cable_pull_read_every_10_seconds_goes_offline_at_the_second_read():
    """At the fastest `live` allowed, the two bad reads of an old agent are exactly CONFIRM_GAP_S apart, which is enough."""
    run = Run([office("101", "102", "103")], settings=replace(PINGING, live_every_s=10))
    for t in range(0, 80, 10):
        run.tick(t, status() if t % 30 == 0 else None,
                 {"ps1": live(*all_of("102", "103", ping=None), {**reg("101", ping=None), "reachable": t < 60})})
        assert run.ep("101").state == ("working" if t < 70 else "offline")
    assert run.ep("101").state_since == at(60)


# ---- review 2026-12-11, round 2: 911 ----

def test_the_911_gateway_down_tells_every_organization_at_once_whatever_the_engine_is_doing():
    """911 and 933 go only to the instance's emergency gateway, with no failover. When it is down every organization on the instance is told
    911 will not go through, though their national gateway carries other calls, during a restart too; and while `live` fails, `status`'s own
    gateway states are read."""
    systems = [office("101", "102", carrier_gateways=frozenset({"gw-n", "gw-e"})),
               office("201", "202", tenant="t2", system="ps2", site="s2", carrier_gateways=frozenset({"gw-n"}))]
    run = Run(systems, upstreams={"gw-n": "national", "gw-e": "emergency"}, emergency="gw-e")
    gw = lambda *down: gws(*down, names=("gw-n", "gw-e"))                               # noqa: E731
    run.play(0, 45, both_up_two(), gateways=gw())
    run.play(60, 75, both_up_two(), gateways=gw("gw-e"), status_answer=lambda t: status(uptime=t - 50))
    rows = sorted((p.subject, p.audience, p.since, p.opened_at, p.words) for p in run.problems("emergency_route_down"))
    assert rows == [("emergency:i1:t1", "customer", at(60), at(75), EMERGENCY_WORDS),
                    ("emergency:i1:t2", "customer", at(60), at(75), EMERGENCY_WORDS)]
    assert run.problems("trunk_trouble") == []                                           # gw-n still carries outside calls
    for t in range(90, 150, 15):                                                         # `live` fails; `status` says the 911 gateway is back
        run.tick(t, status(gateways=gw()) if t % 30 == 0 else None, {"ps1": "ReadTimeout", "ps2": "ReadTimeout"})
    assert {p.cleared_at for p in run.problems("emergency_route_down")} == {at(90)}
    national = [replace(x, carrier_gateways=frozenset({"gw-n"})) for x in systems]
    gone = Run(national, upstreams={"gw-n": "national"}, emergency="gw-e")              # its profile stopped: gone from the list
    gone.play(0, 45, both_up_two(), gateways=gw())
    gone.play(60, 75, both_up_two(), gateways=gws(names=("gw-n",)))
    assert sorted((p.subject, p.since) for p in gone.problems("emergency_route_down")) == [("emergency:i1:t1", at(60)),
                                                                                          ("emergency:i1:t2", at(60))]
    fresh = Run(systems, upstreams={"gw-n": "national", "gw-e": "emergency"}, emergency="gw-e")
    fresh.play(0, 45, both_up_two(), gateways=gw())
    for t in range(60, 120, 15):                                                         # seen by `status` alone
        fresh.tick(t, status(gateways=gw("gw-e")) if t % 30 == 0 else None, {"ps1": "ReadTimeout", "ps2": "ReadTimeout"})
    assert sorted((p.subject, p.since, p.opened_at) for p in fresh.problems("emergency_route_down")) == [
        ("emergency:i1:t1", at(60), at(90)), ("emergency:i1:t2", at(60), at(90))]
    assert fresh.snap.gateways["gw-e"].state == "FAIL_WAIT"


def test_with_a_second_way_out_only_the_phones_that_have_none_left_are_told_911_will_not_go_through():
    """docs/911-SECOND-WAY-OUT.md: the first gateway is down. Nobody is told while every line has a second one that is up; the lines without one are named; with
    both down it is everybody's. And a phone system whose 911 leaves first through another gateway than the instance's is judged by that one."""
    main, lift = EmergencyLine("Main campus", ("gw-e", "gw-n")), EmergencyLine("Elevator (109)", ("gw-e",))
    gw = lambda *down: gws(*down, names=("gw-n", "gw-e"))                               # noqa: E731

    def told(lines, *down, first=None):
        run = Run([office("101", "102", carrier_gateways=frozenset({"gw-n", "gw-e"}), emergency_lines=lines, emergency_gateway=first)],
                  upstreams={"gw-n": "national", "gw-e": "emergency"}, emergency="gw-e")
        phones = lambda t: {"ps1": all_of("101", "102")}                                 # noqa: E731
        run.play(0, 45, phones, gateways=gw())
        run.play(60, 75, phones, gateways=gw(*down))
        return [p.words for p in run.problems("emergency_route_down")], [p.words for p in run.problems("upstream_down")]
    assert told((main,), "gw-e") == ([], ["The carrier gateway emergency is down (FAIL_WAIT)."])
    [some], _ = told((main, lift), "gw-e")
    assert some.startswith("911 calls from Elevator (109) will not go through right now") and "Main campus" not in some
    assert told((main, lift), "gw-e", "gw-n")[0] == [EMERGENCY_WORDS] == told((), "gw-e")[0]
    assert told((main,), "gw-n") == ([], ["The carrier gateway national is down (FAIL_WAIT). 911's second way out goes through it at 1 organization."])
    turned = EmergencyLine("Main campus", ("gw-n",))
    assert told((turned,), "gw-n", first="gw-n")[0] == [EMERGENCY_WORDS] and told((turned,), "gw-e", first="gw-n")[0] == []


def both_up_two():
    return lambda t: {"ps1": all_of("101", "102"), "ps2": all_of("201", "202")}


def test_phones_gone_with_the_engines_trouble_are_told_as_that_after_it_not_as_a_collapse():
    """Two sites drop (registrations 40 to 10) and the engine reports itself broken a moment later; it recovers by itself but the phones
    never come back. The drop is the engine's (it began within ENGINE_FOLD_S of its word), so once the trouble is over staff hear that its
    phones did not come back; a registration collapse long past the hold opens nothing of its own."""
    sites = System("ps1", "t1", tuple(spec(x, "s1") for x in ("101", "102", "103")) + tuple(spec(x, "s2") for x in ("201", "202")),
                   site_names={"s1": "Main campus", "s2": "Annex"})
    run = Run([sites])
    run.play(0, 45, lambda t: {"ps1": all_of("101", "102", "103", "201", "202")})
    run.play(60, 900, lambda t: {"ps1": []}, status_answer=lambda t: status(regs=10, profiles=("external",) if t in (90, 120) else
                                                                             ("internal", "external")))
    assert run.snap.health.drop_at == at(60) and run.snap.health.trouble is None
    [staff] = run.problems("registrations_drop")
    assert (staff.words, staff.since) == ("Phones that went offline with the engine's trouble have not reconnected, at sites: 2.", at(60))
    assert {p.data["cause"] for p in run.problems("site_offline")} == {"engine"}
    assert run.problems("engine_down", "customer", ever=True) == []


def test_a_short_breakage_that_settles_tells_no_customer_even_with_an_unanswered_read_meanwhile():
    """The engine reports itself broken for a minute and reads well again (the 2026-12-11 shape). While it settles, one `status` read goes
    unanswered after the trouble began ENGINE_GRACE_S ago: that is not the trouble going on, and customers are not told."""
    run = Run(two_orgs())
    run.play(0, 45, both_up)
    run.play(60, 105, both_down, status_answer=broken_status)
    run.play(120, 375, both_up)
    run.play(390, 390, both_up, status_answer=lambda t: "timeout")
    run.play(405, 900, both_up)
    assert run.snap.health.trouble is None
    assert run.problems(audience="customer", ever=True) == []
    [staff] = run.problems("engine_down", ever=True)
    assert (staff.since, staff.audience) == (at(60), "staff")
