"""The monitor (app/monitor/collector.py; docs/STEP5-PLAN.md §3.2, WP5) in Postgres, with a scripted vox-agent, a fake clock and a fake
engine database (the `fpbx_test` schema with FusionPBX's call records, read through service.connect_monitor's own connection as a login
that cannot read what GATE 1c withholds). It proves WP5's done-when:
1. a cable pull opens one phone problem at the read that shows it;
2. three phones dropping together give one site_offline problem and no phone problems;
3. an engine that reports itself broken gives engine_down (staff at once, customers after the grace) and no site problems;
4. a silent agent makes everything unknown and opens only monitoring_blind, no customer problem;
5. one failing engine does not stop the others from being collected, also when it fails only after every wait (a dark or a hung engine
   with many phone systems), and staff are told of an engine whose rounds keep failing;
6. one failing `live` read turns only that phone system unknown;
7. a second monitor is refused by the lock;
8. at most one engine connection is held per instance, and the agent is never read inside one;
9. no snapshot holds an address from the fixtures;
10. stale data reads unknown (a monitor stopped, then started again from what it stored);
11. demo and simulated instances are collected;
12. the usage figures are stored per timezone (their SQL against hand-worked values is tests/api/test_monitor_usage_sql.py);
13. the watchdog sends its email, also when the monitor runs but every round fails.
And 911 and 933 calls (a long one told once), outside calls failing, the expectation setting, the engine's versions, the usage figures'
order and the clean-up of old state changes.
"""
from __future__ import annotations

import contextlib
import logging
import re
import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from typing import Any, Dict, List

import httpx
import pytest
from sqlalchemy import event, select, text, update
from sqlalchemy.exc import OperationalError

from app import crypto, dashboard, worker
from app.config import settings
from app.db import SystemSession, owner_engine
from app.engine import service
from app.engine.agent import AgentError, AgentTimeout
from app.models import (EndpointSetting, EndpointStatus, InstanceHealth, MonitorProblem, MonitorState, PbxInstance, PhoneSystem,
                        PhoneSystemVersion, Site, StatusEvent, SystemStatus, Tenant)
from app.monitor import collector, rules, usage, watchdog
from tests.api import fpbx

T0 = datetime(2026, 12, 14, 15, 0, tzinfo=timezone.utc)
HTC = "0b5e8c1a-0000-4000-8000-0000000000a1"           # the instances' own carrier gateway (own_gateways: htc)
DESK = "Grandstream GXP2170 1.0.11.23"
DOOR = "Grandstream GDS3710 1.0.11.13"
GATEWAYS = [{"gateway": HTC, "profile": "external", "state": "NOREG", "status": "UP"}]


def at(s: int) -> datetime:
    return T0 + timedelta(seconds=s)


def epoch(s: int) -> int:
    return int(at(s).timestamp())


def reg(ext, ua=DESK, ping="reachable", profile="internal", expires=300, **extra):
    return {"extension": ext, "agent": ua, "expires_s": expires, "reachable": ping == "reachable", "ping": ping, "profile": profile, **extra}


def status(profile_state="RUNNING", uptime=864000, regs=40, **extra):
    return {"agent": "0.3.0", "freeswitch": "FreeSWITCH Version 1.10.12-release", "uptime_s": uptime, "registrations": regs, "calls": 0,
            "profiles": [{"name": "internal", "state": profile_state}, {"name": "external", "state": "RUNNING"}],
            "gateways": [{"profile": "external", "gateway": HTC, "state": "NOREG"}], "operations": ["live", "status"],
            "domains_limited": True, **extra}


def live(*regs, channels=(), gateways=None):
    return {"registrations": list(regs), "channels": list(channels), "gateways": list(GATEWAYS if gateways is None else gateways),
            "parked": []}


def doc(sites, users, doors=()):
    return {"sites": {s: {"emergency_location": "main", "emergency_number": "+17245550100", "caller_id": "+17245550100"} for s in sites},
            "users": {k: {"name": n, "site": s, "extension": e} for k, e, n, s in users},
            "doors": {k: {"name": n, "site": s, "extension": e, "open": {"user": u}} for k, e, n, s, u in doors}}


def doc_a(w):
    return doc([w.a1, w.a2], [("pastor", "101", "Pat Pastor", w.a1), ("office", "102", "Olive Office", w.a1),
                              ("youth", "103", "Yan Youth", w.a1), ("annex", "200", "Cy Annex", w.a2)],
               [("gate", "150", "Side gate", w.a2, "pastor")])


def doc_b(w):
    return doc([w.b1], [("shop", "301", "Sam Shop", w.b1), ("desk", "302", "Dee Desk", w.b1)])


def everyone_a(**over):
    """Cedar Works' phones, all registered: 101-103 at the main office, 200 and the side gate at the annex."""
    regs = {"101": reg("101"), "102": reg("102"), "103": reg("103"), "200": reg("200"), "150": reg("150", DOOR)}
    regs.update(over)
    return [r for r in regs.values() if r is not None]


def everyone_b():
    return [reg("301"), reg("302")]


# ---- the engines, as the monitor reaches them ----

@pytest.fixture(scope="module")
def engine_db():
    e = fpbx.create()
    fpbx.create_call_records(e)
    readers = [fpbx.reader(e, "fpbx_monitor_one"), fpbx.reader(e, "fpbx_monitor_two"), fpbx.reader(e, "fpbx_monitor_three")]
    yield e, readers
    fpbx.drop(e)


class Counted:
    """Engine connections open per instance in this process, counted where service.connect_monitor makes them (one_connection)."""

    def __init__(self):
        self.open: Dict[str, int] = {}
        self.peak: Dict[str, int] = {}


@pytest.fixture(autouse=True)
def counted(monkeypatch):
    c = Counted()
    real = service.one_connection

    def counting(eng, key, *a, **k):
        eng = real(eng, key, *a, **k)

        @event.listens_for(eng, "connect")
        def opened(_dbapi, _record):
            c.open[key] = c.open.get(key, 0) + 1
            c.peak[key] = max(c.peak.get(key, 0), c.open[key])

        @event.listens_for(eng, "close")
        def closed(_dbapi, _record):
            c.open[key] -= 1
        return eng
    monkeypatch.setattr(service, "one_connection", counting)
    return c


class FakeAgent:
    """vox-agent as scripted: `answer` for status, `lives` by domain; an exception is raised. Each read notes how many engine connections
    its instance had open at that moment (always 0: never read inside one)."""

    def __init__(self, counted: Counted):
        self.counted, self.iid = counted, ""
        self.answer: Any = status()
        self.lives: Dict[str, Any] = {}
        self.inside: List[int] = []
        self.asked: List[str] = []

    def _give(self, what, v):
        self.inside.append(self.counted.open.get(self.iid, 0))
        self.asked.append(what)
        if isinstance(v, BaseException):
            raise v
        return v

    def status(self):
        return self._give("status", self.answer)

    def live(self, domain):
        return self._give(f"live {domain}", self.lives.get(domain, AgentError("HTTP 404", 404, "no such domain")))


class Clock:
    def __init__(self):
        self.t = T0

    def __call__(self):
        return self.t


class Rig:
    """The monitor with its engines: instances, phone systems, agents and the clock."""

    def __init__(self, world, readers, counted, monkeypatch):
        self.world, self.readers, self.counted = world, readers, counted
        self.agents: Dict[str, FakeAgent] = {}
        self.clock = Clock()
        monkeypatch.setattr(service, "MonitorAgent", lambda url, secret, **_k: self.agents[url])
        self.mon = collector.Collector(clock=self.clock)

    def instance(self, name, reader=0, url=None, **kw) -> PbxInstance:
        agent_url = f"http://{name}.agent.test:8780"
        i = PbxInstance(id=uuid.uuid4(), name=name, hostname="fusionpbx", database_url_sealed=crypto.seal(url or self.readers[reader]),
                        agent={"kind": "http", "url": agent_url}, agent_secret_sealed=crypto.seal("s" * 40), routing={"national": ["htc"]},
                        emergency_upstream="htc", own_gateways={"htc": HTC}, monitor={"pinging_profiles": ["internal"]}, **kw)
        with SystemSession() as s:
            s.add(i)
            s.commit()
        a = self.agents[agent_url] = FakeAgent(self.counted)
        a.iid = str(i.id)
        i.fake = a
        return i

    def publish(self, tenant, instance, document, domain) -> PhoneSystem:
        ps = PhoneSystem(id=uuid.uuid4(), tenant_id=uuid.UUID(tenant), instance_id=instance.id, domain_name=domain, domain_uuid=uuid.uuid4(),
                         draft=document, published_version=1, status="ready")
        with SystemSession() as s:
            s.add(ps)
            s.flush()
            s.add(PhoneSystemVersion(tenant_id=ps.tenant_id, phone_system_id=ps.id, number=1, document=document, state="ready"))
            s.commit()
        return ps

    def run(self, start, end, script=None, step=15):
        for s in range(start, end + 1, step):
            self.clock.t = at(s)
            if script:
                script(s)
            self.mon.run_once()


@pytest.fixture()
def rig(world, engine_db, counted, monkeypatch):
    owner, readers = engine_db
    with owner.begin() as c:
        c.execute(text("truncate v_xml_cdr, v_extensions"))
    return Rig(world, readers, counted, monkeypatch)


@pytest.fixture()
def office(rig):
    """Cedar Works on engine-1, every phone registered."""
    rig.i1 = rig.instance("engine-1")
    rig.a = rig.publish(rig.world.a, rig.i1, doc_a(rig.world), "cedar.vox.test")
    rig.i1.fake.lives["cedar.vox.test"] = live(*everyone_a())
    return rig


def eid(ps, key, kind="user"):
    return rules.endpoint_id(str(ps.id), kind, key)


def problems(open_only=True, **where):
    with SystemSession() as s:
        q = select(MonitorProblem).order_by(MonitorProblem.opened_at, MonitorProblem.kind, MonitorProblem.subject)
        if open_only:
            q = q.where(MonitorProblem.closed_at.is_(None))
        for k, v in where.items():
            q = q.where(getattr(MonitorProblem, k) == v)
        return s.execute(q).scalars().all()


def endpoint(ps, key, kind="user") -> EndpointStatus:
    with SystemSession() as s:
        return s.get(EndpointStatus, uuid.UUID(eid(ps, key, kind)))


def endpoints(ps) -> Dict[str, EndpointStatus]:
    with SystemSession() as s:
        return {e.extension: e for e in s.execute(select(EndpointStatus).where(EndpointStatus.phone_system_id == ps.id)).scalars()}


def system(ps) -> SystemStatus:
    with SystemSession() as s:
        return s.get(SystemStatus, ps.id)


def health(i) -> InstanceHealth:
    with SystemSession() as s:
        return s.get(InstanceHealth, i.id)


# ---- 1, 2, 3, 4: what the rules decide, stored ----

def test_a_cable_pull_opens_one_phone_problem_at_the_read_that_shows_it(office):
    o = office
    def script(s):
        pulled = [] if s >= 75 else [reg("101", ping="unreachable")] if s >= 60 else [reg("101")]
        o.i1.fake.lives["cedar.vox.test"] = live(*everyone_a(**{"101": None}), *pulled)
    o.run(0, 45, script)
    assert problems() == [] and {e.state for e in endpoints(o.a).values()} == {"working"}
    o.run(60, 60, script)
    [p] = problems()
    assert (p.kind, p.subject, p.since, p.opened_at, p.audience, p.whose) == ("phone_offline", f"endpoint:{eid(o.a, 'pastor')}", at(60),
                                                                              at(60), "customer", "phone")
    assert (str(p.tenant_id), str(p.site_id), p.instance_id) == (o.world.a, o.world.a1, o.i1.id)
    assert p.words == "Pat Pastor (101) is offline: the phone, its cable or its power."
    o.run(75, 150, script)
    assert len(problems(open_only=False)) == 1 and problems(kind="site_offline", open_only=False) == []
    e = endpoint(o.a, "pastor")
    assert (e.state, e.state_since, e.reason, e.monitored) == ("offline", at(60), "absent", True)
    with SystemSession() as s:
        changes = s.execute(select(StatusEvent.at, StatusEvent.from_state, StatusEvent.to_state).where(
            StatusEvent.subject_id == eid(o.a, "pastor")).order_by(StatusEvent.id)).all()
    assert changes == [(at(0), "never_seen", "working"), (at(60), "working", "offline")]
    assert all(n == 0 for n in o.i1.fake.inside)


def test_three_phones_dropping_together_are_one_site_problem_and_no_phone_problems(office):
    o = office
    def script(s):
        o.i1.fake.lives["cedar.vox.test"] = live(*(everyone_a(**{"101": None, "102": None, "103": None}) if s >= 60 else everyone_a()))
    o.run(0, 120, script)
    [p] = problems(open_only=False)
    assert (p.kind, p.subject, p.since, p.opened_at, str(p.site_id), p.whose) == ("site_offline", f"site:{o.world.a1}", at(60), at(75),
                                                                                  o.world.a1, "site")
    assert p.words == "Main office lost its connection: all 3 phones went offline together. Usually the site's internet or power."
    assert p.data == {"phones": 3, "together": 3, "cause": "site"}
    states = {x: e.state for x, e in endpoints(o.a).items()}
    assert states == {"101": "offline", "102": "offline", "103": "offline", "200": "working", "150": "working"}


def test_an_engine_that_reports_itself_broken_is_engine_down_and_never_a_site_problem(office):
    o = office
    def script(s):
        broken = s >= 60
        o.i1.fake.answer = status("DOWN" if broken else "RUNNING")
        o.i1.fake.lives["cedar.vox.test"] = live(*([] if broken else everyone_a()))
    o.run(0, 345, script)
    [staff] = problems()
    assert (staff.kind, staff.subject, staff.audience, staff.since, staff.tenant_id) == ("engine_down", f"instance:{o.i1.id}", "staff",
                                                                                         at(60), None)
    assert staff.opened_at == at(90) and staff.words == "The engine reports itself broken: profile internal not running."
    o.run(360, 420, script)                                                     # the trouble has lasted ENGINE_GRACE_S: customers too
    customer = problems(kind="engine_down", audience="customer")
    assert [(p.subject, str(p.tenant_id), p.since, p.opened_at) for p in customer] == [(f"engine:{o.i1.id}:{o.world.a}", o.world.a, at(60),
                                                                                         at(360))]
    assert customer[0].words == rules.CUSTOMER_ENGINE_WORDS
    assert problems(open_only=False, kind="site_offline") == [] and problems(open_only=False, kind="phone_offline") == []
    assert {(e.state, e.reason) for e in endpoints(o.a).values()} == {("unknown", "engine")}
    h = health(o.i1)
    assert (h.state, h.state_since, h.agent_ok, h.profiles[0]) == ("engine_down", at(60), True, {"name": "internal", "state": "DOWN"})


def test_a_registration_collapse_across_organizations_is_staffs_and_each_site_is_told_without_blame(office):
    """STEP5-PLAN WP1 as built, departure (2), for the lead: a collapse PhotonVox only infers (the engine's count halves while phones at sites of
    two organizations drop) never reaches customers as engine_down. Staff get registrations_drop at once; the sites read unknown for
    ENGINE_GRACE_S, then each organization is told of its own site in words that do not blame the site."""
    o = office
    b = o.publish(o.world.b, o.i1, doc_b(o.world), "birch.vox.test")
    def script(s):
        gone = s >= 60
        o.i1.fake.answer = status(regs=10 if gone else 40)
        o.i1.fake.lives["cedar.vox.test"] = live(*everyone_a(**({"101": None, "102": None, "103": None} if gone else {})))
        o.i1.fake.lives["birch.vox.test"] = live(*([] if gone else everyone_b()))
    o.run(0, 345, script)
    [p] = problems()
    assert (p.kind, p.subject, p.audience, p.since, p.opened_at) == ("registrations_drop", f"instance:{o.i1.id}", "staff", at(60), at(60))
    assert p.words == "Registrations on the engine fell from 40 to 10."
    assert {(e.state, e.reason) for x, e in endpoints(o.a).items() if x in ("101", "102", "103")} == {("unknown", "held")}
    o.run(360, 375, script)
    sites = problems(kind="site_offline")
    assert sorted((str(x.tenant_id), x.subject, x.since, x.opened_at, x.data["cause"]) for x in sites) == sorted([
        (o.world.a, f"site:{o.world.a1}", at(60), at(360), "wide"), (o.world.b, f"site:{o.world.b1}", at(60), at(360), "wide")])
    assert next(x for x in sites if x.tenant_id == uuid.UUID(o.world.a)).words == (
        "Main office lost its connection: all 3 phones went offline together, at the same time as phones at other sites. Photon is "
        "checking whether a network they share or the phone engine is the cause.")
    assert problems(open_only=False, kind="engine_down") == [] and problems(open_only=False, kind="phone_offline") == []
    assert {e.state for e in endpoints(b).values()} == {"offline"}


def test_a_silent_agent_reads_unknown_and_tells_only_staff(office):
    o = office
    def script(s):
        if s >= 60:
            o.i1.fake.answer = AgentTimeout("vox-agent /v1/status: no answer within 10 s")
            o.i1.fake.lives["cedar.vox.test"] = AgentTimeout("vox-agent /v1/live: no answer within 10 s")
    o.run(0, 300, script)
    [p] = problems()
    assert (p.kind, p.subject, p.audience, p.since, p.tenant_id) == ("monitoring_blind", f"instance:{o.i1.id}", "staff", at(60), None)
    assert p.words == "PhotonVox can't reach this engine's agent (AgentTimeout)."
    assert [x for x in problems(open_only=False) if x.audience == "customer"] == []
    assert {(e.state, e.reason) for e in endpoints(o.a).values()} == {("unknown", "blind")}
    h = health(o.i1)
    assert (h.state, h.state_since, h.agent_ok, h.error) == ("blind", at(60), False, "AgentTimeout")
    assert (h.agent_version, h.freeswitch) == ("0.3.0", "FreeSWITCH Version 1.10.12-release")       # what it last said, kept
    st = system(o.a)
    assert (st.live_ok, st.live_error, st.live_at, st.active_calls) == (False, "AgentTimeout", at(300), None)


# ---- 5, 6: one failure stays where it is ----

def test_one_failing_engine_does_not_stop_the_others(rig, caplog):
    w = rig.world
    broken = rig.instance("a-broken")
    with SystemSession() as s:
        s.execute(update(PbxInstance).where(PbxInstance.id == broken.id).values(database_url_sealed="not sealed"))
        s.commit()
    refused = rig.instance("b-refused", url=rig.readers[1].replace("readerpassword0123456789", "wrongpassword0123456789"))
    good = rig.instance("c-good", reader=2)
    a = rig.publish(w.a, refused, doc_a(w), "cedar.vox.test")
    b = rig.publish(w.b, good, doc_b(w), "birch.vox.test")
    refused.fake.answer = httpx.ConnectError("connection to 10.2.1.21:8780 refused")
    refused.fake.lives["cedar.vox.test"] = httpx.ConnectError("connection to 10.2.1.21:8780 refused")
    good.fake.lives["birch.vox.test"] = live(*everyone_b())
    caplog.set_level(logging.WARNING, "photonvox.monitor")
    rig.run(0, 90)
    assert {x: e.state for x, e in endpoints(b).items()} == {"301": "working", "302": "working"}
    ok, failed = system(b), system(a)
    assert (ok.usage_at, ok.usage_error, ok.live_ok) == (T0, None, True) and list(ok.usage) == ["America/New_York"]
    assert (failed.usage_at, failed.usage_error, failed.live_ok, failed.live_error) == (None, "OperationalError", False, "ConnectError")
    assert health(refused).error == "ConnectError" and health(good).state == "ok" and health(broken) is None
    assert any("the round of instance a-broken failed" in r.message for r in caplog.records)
    assert not any("10.2.1.21" in (r.getMessage() + str(r.exc_text or "")) for r in caplog.records if r.name == "photonvox.monitor"
                   and "the round" not in r.getMessage())
    with SystemSession() as s:
        assert s.get(MonitorState, 1).last_cycle_at == at(90)


class SlowAgent(FakeAgent):
    """An agent that fails only once its wait is over: every read takes `took` seconds on the monitor's clock, then raises `error`."""

    def __init__(self, counted, clock, took, error):
        super().__init__(counted)
        self.clock, self.took, self.error = clock, took, error

    def _give(self, what, v):
        self.clock.t += timedelta(seconds=self.took)
        return super()._give(what, self.error)


class TimedAgent(FakeAgent):
    """A well agent that notes when each `live` read was made."""

    def __init__(self, counted, clock):
        super().__init__(counted)
        self.clock, self.live_at = clock, []

    def live(self, domain):
        self.live_at.append(self.clock.t)
        return super().live(domain)


class SlowDatabase:
    """An engine database that fails only once its wait is over: each connect takes `took` seconds, then fails."""

    def __init__(self, clock, took):
        self.clock, self.took, self.tried = clock, took, 0

    def connect(self):
        self.tried += 1
        self.clock.t += timedelta(seconds=self.took)
        raise OperationalError("connect", {}, Exception("timeout expired"))


def drive(rig, until_s):
    """The monitor's own loop (collector.main): a pass, then the wait it asked for, on the fake clock."""
    while rig.clock.t < at(until_s):
        wait = rig.mon.run_once()
        rig.clock.t += timedelta(seconds=max(0.5, wait))


def organization(name):
    """Another organization with one site and one phone, published on whatever instance it is given."""
    tenant, site = uuid.uuid4(), uuid.uuid4()
    with SystemSession() as s:
        s.add(Tenant(id=tenant, name=name, slug=name.lower().replace(" ", "-"), status="active", products=["vox"]))
        s.add(Site(id=site, tenant_id=tenant, slug=f"{name.lower().replace(' ', '-')}-main", name="Main", timezone="America/New_York"))
        s.commit()
    return str(tenant), doc([str(site)], [("desk", "401", "Desk", str(site))])


@pytest.mark.parametrize("how, took, error, db_took, round_max", [
    ("dark: nothing answers a connect", 5, httpx.ConnectTimeout("timed out"), 5, 10),
    ("hung: connections taken, nothing answered", 10, AgentTimeout("vox-agent: no answer within 10 s"), 15, 35),
])
def test_an_engine_that_fails_slowly_never_holds_the_others_up_whatever_its_phone_systems(rig, how, took, error, db_took, round_max):
    """Review: instances are read one after another, so a failing engine's round must stop early. Five phone systems on an engine whose
    agent and database fail only after their waits (scaled 1:1 on the fake clock): its round costs at most `round_max` seconds whatever
    their number, the other engine's `live` reads stay well inside STALE_AFTER_S and its phones never read unknown."""
    w = rig.world
    dark = rig.instance("a-dark")
    rig.agents[dark.agent["url"]] = slow = SlowAgent(rig.counted, rig.clock, took, error)
    good = rig.instance("c-good", reader=2)
    rig.agents[good.agent["url"]] = timed = TimedAgent(rig.counted, rig.clock)
    timed.iid = str(good.id)
    placed = []
    for n in range(5):
        tenant, document = organization(f"Dark {n}")
        placed.append(rig.publish(tenant, dark, document, f"dark{n}.vox.test"))
    b = rig.publish(w.b, good, doc_b(w), "birch.vox.test")
    timed.lives["birch.vox.test"] = live(*everyone_b())
    database = SlowDatabase(rig.clock, db_took)
    real_connect, real_collect, rounds = rig.mon.connect, rig.mon.collect, []

    @contextlib.contextmanager
    def connect(inst):
        with real_connect(inst) as (eng, agent):
            yield (database if inst.id == dark.id else eng), agent

    def collect(inst):
        start = rig.clock.t
        try:
            return real_collect(inst)
        finally:
            if inst.id == dark.id and rig.clock.t > start:
                rounds.append((rig.clock.t - start).total_seconds())
    rig.mon.connect, rig.mon.collect = connect, collect
    drive(rig, 390)                                                        # two usage rounds, 911's every minute, `live` all along
    assert rounds and max(rounds) <= round_max, (how, max(rounds))
    assert len(slow.asked) <= collector.AGENT_SLOW_MAX * len(rounds) and database.tried <= len(rounds)
    gaps = [(y - x).total_seconds() for x, y in zip(timed.live_at, timed.live_at[1:])]
    assert max(gaps) < rules.STALE_AFTER_S - 10, (how, max(gaps))
    with SystemSession() as s:
        held = s.execute(select(StatusEvent.to_state).where(StatusEvent.subject_id.in_([eid(b, "shop"), eid(b, "desk")]),
                                                            StatusEvent.to_state != "working")).scalars().all()
    assert held == [] and {e.state for e in endpoints(b).values()} == {"working"}
    # every phone system of the dark engine is read as failed, with the failure that ended the round
    name = collector.error_name(error)
    assert {(system(ps).live_ok, system(ps).live_error, system(ps).usage_error) for ps in placed} == {(False, name, "OperationalError")}
    assert health(dark).state == "blind" and [p.kind for p in problems(instance_id=dark.id)] == ["monitoring_blind"]


def test_one_failing_live_read_turns_only_that_phone_system_unknown(office):
    o = office
    b = o.publish(o.world.b, o.i1, doc_b(o.world), "birch.vox.test")
    def script(s):
        o.i1.fake.lives["birch.vox.test"] = AgentError("vox-agent /v1/live: HTTP 404", 404, "no such domain") if s >= 60 else live(*everyone_b())
    o.run(0, 90, script)
    assert {e.state for e in endpoints(b).values()} == {"working"}                  # its last good read is 45 s old
    o.run(105, 120, script)
    assert {(e.state, e.reason) for e in endpoints(b).values()} == {("unknown", "stale")}
    assert {e.state for e in endpoints(o.a).values()} == {"working"}
    st = system(b)
    assert (st.live_ok, st.live_error) == (False, "AgentError 404") and system(o.a).live_ok
    o.run(135, 240, script)
    [p] = problems()
    assert (p.kind, p.subject, p.audience, str(p.tenant_id), p.since) == ("monitoring_blind", f"system:{b.id}", "staff", o.world.b, at(60))
    assert health(o.i1).state == "ok"


# ---- 7, 8: one monitor, one connection ----

def test_a_second_monitor_is_refused_by_the_lock_and_takes_over_when_it_is_free():
    import time
    first, second = collector.Lock(), collector.Lock()
    try:
        assert first.held() and first.held()
        assert not second.held()
        spy = SimpleNamespace(passes=0, run_once=lambda: spy.__setattr__("passes", spy.passes + 1) or 1.0)
        assert collector.step(second, spy, {}) == collector.LOCK_RETRY_S and spy.passes == 0
        pid = first.conn.execute(text("select pg_backend_pid()")).scalar()
        with owner_engine.begin() as c:                              # the first one's connection dies: the lock goes with it
            assert c.execute(text("select pg_terminate_backend(:p)"), {"p": pid}).scalar()
        deadline = time.monotonic() + 5
        while not second.held() and time.monotonic() < deadline:
            time.sleep(0.05)
        assert second.held() and not first.held()
        assert collector.step(second, spy, {}) == 1.0 and spy.passes == 1
        second.release()
        assert first.held()
    finally:
        first.release()
        second.release()


def test_at_most_one_engine_connection_per_instance_and_never_the_agent_inside_one(office, counted, monkeypatch):
    o = office
    monkeypatch.setattr(service, "MONITOR_DB_CONNECT_S", 0.5)                 # a second connection while one is open would fail at once
    b = o.publish(o.world.b, o.i1, doc_b(o.world), "birch.vox.test")
    o.i1.fake.lives["birch.vox.test"] = live(*everyone_b())
    o.run(0, 60)                                                              # every kind of read: status, live, call records, usage
    iid = str(o.i1.id)
    assert counted.peak == {iid: 1} and counted.open == {iid: 0}
    assert o.i1.fake.inside and set(o.i1.fake.inside) == {0}
    assert {system(o.a).usage_error, system(b).usage_error} == {None} and system(o.a).usage and system(b).usage
    assert o.i1.fake.asked[0] == "status" and set(o.i1.fake.asked[1:3]) == {"live cedar.vox.test", "live birch.vox.test"}


# ---- 9: no address ----

ADDRESSES = ("203.0.113.7", "198.51.100.23", "2001:db8::1f", "192.0.2.44", "203.0.113.50", "203.0.113.9", "192.0.2.10", "203.0.113.200",
             "00:1a:2b:3c:4d:5e", "001a2b3c4d5f")


def test_no_address_from_the_engine_reaches_a_snapshot(office, engine_db):
    o = office
    owner, _ = engine_db
    noisy = [reg("101", "Grandstream GXP2170 1.0.11.23 203.0.113.7", network_ip="198.51.100.23", contact="sip:101@198.51.100.23:5060"),
             reg("102", "Yealink SIP-T46U 108.86.0.20 2001:db8::1f", host="2001:db8::1f"),
             reg("103", "Fanvil X4U 001a2b3c4d5f", mac="00:1a:2b:3c:4d:5e"),
             reg("200", "MicroSIP/3.21.3 192.0.2.44"), reg("150", "Grandstream GDS3710 1.0.11.13 at 203.0.113.9.")]
    channels = [{"uuid": "c1", "call": "c1", "direction": "outbound", "gateway": True, "profile": "external", "cid_num": "4125550100",
                 "dest": "911", "name": "sofia/external/+1911@203.0.113.9", "presence": "101", "created": epoch(0), "network_addr": "203.0.113.9"}]
    gateways = [{**GATEWAYS[0], "proxy": "203.0.113.50", "register_proxy": "sip:203.0.113.50"}]
    with owner.begin() as c:
        c.execute(text("insert into v_xml_cdr (xml_cdr_uuid, domain_uuid, leg, direction, caller_id_number, destination_number, start_epoch, "
                       "end_epoch, billsec, hangup_cause, start_stamp, end_stamp, network_addr) values (gen_random_uuid(), :d, 'a', 'outbound', "
                       "'102', '911', :s, :e, 30, 'NORMAL_CLEARING', :ss, :es, '203.0.113.200')"),
                  {"d": str(o.a.domain_uuid), "s": epoch(10), "e": epoch(40), "ss": at(10), "es": at(40)})
    def script(s):
        o.i1.fake.answer = status(host_address="192.0.2.10")
        o.i1.fake.lives["cedar.vox.test"] = live(*noisy, channels=channels if s < 30 else [], gateways=gateways) if s < 120 else \
            live(gateways=gateways)
    o.run(0, 105, script)
    assert [d["ua"] for d in endpoint(o.a, "pastor").devices] == ["Grandstream GXP2170 1.0.11.23 …"]      # what is kept of the phone
    o.run(120, 240, script)
    assert problems(kind="emergency_call", open_only=False) and problems(kind="site_offline", open_only=False)   # every table was written
    dump = []
    with owner_engine.connect() as c:
        for table in ("instance_health", "system_status", "endpoint_status", "status_event", "problem", "monitor_state"):
            dump += [r[0] for r in c.execute(text(f"select row_to_json(t)::text from {table} t"))]
        dump += [r[0] for r in c.execute(text("select versions::text from pbx_instance"))]
    found = [a for a in ADDRESSES if any(a in d for d in dump)]
    assert found == [], found
    assert not any(re.search(r"(?<![\d.])(?:203\.0\.113|198\.51\.100|192\.0\.2)\.\d", d) for d in dump)


# ---- 10, 11: stale data, demo and simulated ----

def test_stale_data_reads_unknown_and_a_restarted_monitor_goes_on_from_what_it_stored(office):
    o = office
    o.run(0, 45)
    since = {x: e.state_since for x, e in endpoints(o.a).items()}
    assert set(since.values()) == {T0}
    # The monitor stops for two minutes, and a new one starts: everything it needs comes from the database.
    o.mon = collector.Collector(clock=o.clock)
    o.i1.fake.lives["cedar.vox.test"] = AgentTimeout("no answer")
    o.run(165, 165)
    assert {(e.state, e.reason) for e in endpoints(o.a).values()} == {("unknown", "stale")}        # its last good read is 120 s old
    o.i1.fake.lives["cedar.vox.test"] = live(*everyone_a())
    o.run(180, 180)
    back = endpoints(o.a)
    assert {e.state for e in back.values()} == {"working"} and {x: e.state_since for x, e in back.items()} == since   # its since, kept
    assert problems(open_only=False) == []


def test_demo_and_simulated_instances_are_collected(rig):
    w = rig.world
    with SystemSession() as s:
        s.execute(update(Tenant).where(Tenant.id == uuid.UUID(w.a)).values(demo=True))
        s.commit()
    sim = rig.instance("staging-sim", simulated=True)
    a = rig.publish(w.a, sim, doc_a(w), "demo.vox.test")
    sim.fake.lives["demo.vox.test"] = live(*everyone_a(**{"103": None}))
    rig.run(0, 60)
    assert {x: e.state for x, e in endpoints(a).items()} == {"101": "working", "102": "working", "103": "never_seen", "200": "working",
                                                            "150": "working"}
    assert health(sim).state == "ok" and system(a).usage and system(a).live_ok


# ---- 12: the usage figures, stored per timezone ----

def test_the_usage_figures_are_stored_for_each_site_timezone_and_read_again_every_five_minutes(office, engine_db):
    o = office
    owner, _ = engine_db
    with SystemSession() as s:
        s.execute(update(Site).where(Site.id == uuid.UUID(o.world.a2)).values(timezone="America/Chicago"))
        s.commit()
    with owner.begin() as c:
        for ext, on in (("101", True), ("102", True), ("103", False)):
            c.execute(text("insert into v_extensions (extension_uuid, domain_uuid, extension, enabled) values (gen_random_uuid(), :d, :e, :on)"),
                      {"d": str(o.a.domain_uuid), "e": ext, "on": on})
        c.execute(text("insert into v_xml_cdr (xml_cdr_uuid, domain_uuid, leg, direction, start_stamp, end_stamp, start_epoch, end_epoch, billsec, "
                       "last_app, last_arg) values (gen_random_uuid(), :d, 'a', 'outbound', :s, :e, :se, :ee, 1215, 'bridge', :arg)"),
                  {"d": str(o.a.domain_uuid), "s": at(-3600), "e": at(-3600 + 1215), "se": epoch(-3600), "ee": epoch(-3600 + 1215),
                   "arg": f"sofia/gateway/{HTC}/14125551234"})
    o.run(0, 15)
    st = system(o.a)
    assert st.usage_at == T0 and set(st.usage) == {"America/New_York", "America/Chicago"}
    ny, chi = st.usage["America/New_York"], st.usage["America/Chicago"]
    assert (ny["dayStart"], chi["dayStart"], ny["monthStart"]) == ("2026-12-14T05:00:00Z", "2026-12-14T06:00:00Z", "2026-12-01T05:00:00Z")
    assert (ny["cdrCount7d"], ny["enabledExtensions"], ny["totalExtensions"], ny["concurrentCallsPeakMonth"]) == (1, 2, 3, 1)
    assert ny["trunks"] == [{"id": "htc", "engineGatewayId": HTC, "minutesToday": 20.2, "minutesMonth": 20.2, "minutesMonthInbound": 0.0,
                             "minutesMonthOutbound": 20.2, "inboundAttribution": "dialed_number_carrier", "channelsPeakMonth": 1}]
    o.run(30, 285)
    assert system(o.a).usage_at == T0
    o.run(300, 300)
    assert system(o.a).usage_at == at(300)
    with SystemSession() as s:
        assert s.get(MonitorState, 1).last_usage_at == at(300)


# ---- 13: the watchdog ----

def test_the_watchdog_sends_its_email_when_the_monitor_stops(office, monkeypatch):
    o = office
    monkeypatch.setattr(settings, "ops_alert_email", "ops@photon.test")
    sent: List[tuple] = []
    send = lambda to, subject, body: sent.append((to, subject, body))   # noqa: E731
    o.run(0, 30)
    state: Dict[str, Any] = {}
    with SystemSession() as db:
        assert watchdog.check(db, state, at(270), send) is None                    # its last pass, 4 minutes ago
        assert watchdog.check(db, state, at(330), send) == "stopped"
        assert watchdog.check(db, state, at(390), send) is None
    assert [(to, subject) for to, subject, _b in sent] == [("ops@photon.test", watchdog.STOPPED)]
    assert "since 2026-12-14 15:00 UTC (5 minutes ago)" in sent[0][2]
    o.run(400, 400)
    with SystemSession() as db:
        assert watchdog.check(db, state, at(410), send) == "resumed"
    assert sent[-1][1] == watchdog.RESUMED and len(sent) == 2


def test_the_worker_looks_at_the_monitor_once_a_minute(monkeypatch):
    looks = []
    monkeypatch.setattr(worker.watchdog, "check", lambda db, state, now: looks.append(now))
    monkeypatch.setattr(worker, "get_directory", lambda: None)
    state, t = {}, [1000.0]
    for advance in (0, 15, 30, 15, 59, 1):
        t[0] += advance
        worker.access_jobs(state, t[0])
    assert len(looks) == 3                       # at 1000, 1060 and 1120


# ---- 911 and 933 ----

def emergency_legs(call="c911", ext="101", dest="911", created=0):
    return [{"uuid": call, "call": call, "direction": "inbound", "gateway": False, "profile": "internal", "cid_num": ext, "dest": dest,
             "presence": ext, "callstate": "ACTIVE", "created": created},
            {"uuid": f"{call}-b", "call": call, "direction": "outbound", "gateway": True, "profile": "external", "cid_num": ext, "dest": dest,
             "callstate": "ACTIVE", "created": created}]


def record(eng, ps, ext, dest, start, end, uid=None, cause="NORMAL_CLEARING", billsec=30):
    with eng.begin() as c:
        ext_uuid = c.execute(text("select extension_uuid from v_extensions where domain_uuid = :d and extension = :e"),
                             {"d": str(ps.domain_uuid), "e": ext}).scalar()
        if ext_uuid is None:
            ext_uuid = uuid.uuid4()
            c.execute(text("insert into v_extensions (extension_uuid, domain_uuid, extension, enabled) values (:u, :d, :e, true)"),
                      {"u": ext_uuid, "d": str(ps.domain_uuid), "e": ext})
        c.execute(text("insert into v_xml_cdr (xml_cdr_uuid, domain_uuid, leg, direction, caller_id_number, destination_number, start_epoch, "
                       "end_epoch, billsec, hangup_cause, extension_uuid, start_stamp, end_stamp) values (:id, :d, 'a', 'outbound', :ext, :dest, "
                       ":s, :e, :b, :cause, :eu, :ss, :es)"),
                  {"id": uid or str(uuid.uuid4()), "d": str(ps.domain_uuid), "ext": ext, "dest": dest, "s": epoch(start), "e": epoch(end),
                   "b": billsec, "cause": cause, "eu": ext_uuid, "ss": at(start), "es": at(end)})


def test_a_911_call_in_progress_opens_its_problem_at_once_and_closes_when_it_ends(office, engine_db):
    o = office
    owner, _ = engine_db
    call = str(uuid.uuid4())
    def script(s):
        legs = emergency_legs(call, created=epoch(20)) if 30 <= s < 45 else []
        o.i1.fake.lives["cedar.vox.test"] = live(*everyone_a(), channels=legs)
    o.run(0, 30, script)
    [p] = problems(kind="emergency_call")
    assert (p.subject, p.since, p.opened_at, p.audience, str(p.tenant_id), str(p.site_id)) == (f"call:{call}", at(20), at(30), "customer",
                                                                                              o.world.a, o.world.a1)
    assert p.words == "911 was called from Pat Pastor (101) at Main office."
    assert p.data == {"dialed": "911", "extension": "101", "phone_system": str(o.a.id), "source": "live"}
    assert system(o.a).active_calls == 1
    o.run(45, 45, script)
    [ended] = problems(kind="emergency_call", open_only=False)
    assert (ended.closed_at, ended.close_reason) == (at(45), "call ended")
    # its record arrives: the same call (the channel's id is the record's), and one with another id within the minute is the same too
    record(owner, o.a, "101", "911", 20, 44, uid=call)
    record(owner, o.a, "101", "911", 21, 44)
    o.run(60, 60, script)
    [ended] = problems(kind="emergency_call", open_only=False)
    assert ended.words == "911 was called from Pat Pastor (101) at Main office. The call was answered." and ended.data["result"] == "answered"
    assert ended.closed_at == at(45)


def test_a_911_call_told_from_live_says_it_did_not_connect_once_its_record_does_and_never_from_another_calls(office, engine_db):
    """December audit VOX-B-3: nothing is said about the call's end until its own record arrives."""
    o = office
    owner, _ = engine_db
    call = str(uuid.uuid4())
    def script(s):
        o.i1.fake.lives["cedar.vox.test"] = live(*everyone_a(), channels=emergency_legs(call, created=epoch(20)) if s == 30 else [])
    o.run(0, 45, script)
    record(owner, o.a, "101", "911", 25, 50)                              # a second try within the minute, answered: the same problem, another call
    o.run(60, 60, script)
    [p] = problems(kind="emergency_call", open_only=False)
    assert p.words == "911 was called from Pat Pastor (101) at Main office." and "result" not in p.data
    record(owner, o.a, "101", "911", 20, 24, uid=call, cause="NORMAL_TEMPORARY_FAILURE", billsec=0)
    o.run(75, 120, script)
    [p] = problems(kind="emergency_call", open_only=False)
    assert p.words == "911 was called from Pat Pastor (101) at Main office. The call did not connect." and p.data["result"] == "not_connected"


def test_a_911_call_shorter_than_a_read_is_found_in_its_record_and_933_says_what_it_is(office, engine_db):
    o = office
    owner, _ = engine_db
    o.run(0, 15)
    record(owner, o.a, "102", "911", 20, 25)                                          # never seen in `live`
    record(owner, o.a, "200", "9933", 21, 30)
    record(owner, o.a, "103", "911", -90000, -86500)                                  # it ended more than a day ago
    o.run(30, 60)
    found = sorted(problems(kind="emergency_call", open_only=False), key=lambda p: p.data["extension"])
    assert [(p.data["extension"], p.data["dialed"], p.data["source"], p.since, p.opened_at, p.closed_at, p.close_reason) for p in found] \
        == [("102", "911", "record", at(20), at(60), at(60), "call ended"), ("200", "933", "record", at(21), at(60), at(60), "call ended")]
    assert found[0].words == "911 was called from Olive Office (102) at Main office. The call was answered."
    assert found[1].words == "933 was called from Cy Annex (200) at Annex. The call was answered. (933 is the 911 address check.)"
    o.run(75, 120)                                                                    # read again: nothing new
    assert len(problems(kind="emergency_call", open_only=False)) == 2


def test_a_911_call_while_the_engine_could_not_be_read_or_the_monitor_was_stopped_is_told_once_afterward(office, engine_db):
    """Reviewed 2026-12-23: only records of the last ten minutes were looked at, so a call made in a longer outage was never told."""
    o = office
    owner, _ = engine_db
    o.run(0, 60)
    read, o.mon._read_calls = o.mon._read_calls, lambda *_a: None                     # the engine's database is not reached for an hour
    o.i1.fake.lives["cedar.vox.test"] = TimeoutError("no answer")
    o.run(75, 3600, step=60)
    record(owner, o.a, "102", "911", 300, 310)
    assert problems(kind="emergency_call", open_only=False) == []
    o.mon._read_calls = read
    o.i1.fake.lives["cedar.vox.test"] = live(*everyone_a())
    o.run(3660, 3700)
    [p] = problems(kind="emergency_call", open_only=False)
    assert (p.since, p.closed_at, p.data["source"]) == (at(300), p.opened_at, "record")
    # a monitor started again looks a day back, and tells nothing twice; one made while it was stopped is told
    record(owner, o.a, "101", "9911", 4000, 4100)
    o.mon = collector.Collector(clock=o.clock)
    o.run(20000, 20060)
    o.run(80000, 80060)
    assert sorted((p.data["extension"], p.since) for p in problems(kind="emergency_call", open_only=False)) == [("101", at(4000)), ("102", at(300))]


def test_a_flood_of_other_calls_never_hides_a_911_call(office, engine_db, monkeypatch):
    o = office
    owner, _ = engine_db
    monkeypatch.setattr(collector, "CDR_ROWS_MAX", 5)
    record(owner, o.a, "102", "911", 5, 9)
    for n in range(8):
        record(owner, o.a, "101", "4125550100", 10 + n, 12 + n)
    o.run(15, 90)
    [p] = problems(kind="emergency_call", open_only=False)
    assert p.data["extension"] == "102"


@pytest.mark.parametrize("dest, code", [("911", "911"), ("8911", "911"), ("9911", "911"), ("*67911", "911"), ("*679933", "933"), ("67911", None),
                                        ("19115550100", None), ("*911", None), ("", None), (None, None)])
def test_an_emergency_call_is_known_however_it_was_dialed(dest, code):
    assert dashboard.emergency_code(dest) == code


def test_a_911_call_answered_for_less_than_a_second_was_answered(office, engine_db):
    o = office
    owner, _ = engine_db
    uid = str(uuid.uuid4())
    record(owner, o.a, "102", "*67911", 20, 25, uid=uid, billsec=0)
    with owner.begin() as c:
        c.execute(text("update v_xml_cdr set answer_epoch = :a where xml_cdr_uuid = :u"), {"a": epoch(25), "u": uid})
    record(owner, o.a, "101", "911", 20, 26, billsec=0, cause="ORIGINATOR_CANCEL")    # hung up while it rang
    o.run(30, 90)
    assert sorted(p.words for p in problems(kind="emergency_call", open_only=False)) == [
        "911 was called from Olive Office (102) at Main office. The call was answered.", "911 was called from Pat Pastor (101) at Main office. The call did not connect."]


def test_the_last_three_outside_calls_failing_is_outside_calling_down(office, engine_db):
    o = office
    owner, _ = engine_db
    for n, start in enumerate((-300, -200, -100)):
        record(owner, o.a, "101", f"412555010{n}", start, start + 5, cause="NORMAL_TEMPORARY_FAILURE", billsec=0)
    o.run(0, 15)
    [p] = problems()
    assert (p.kind, p.subject, str(p.tenant_id), p.data) == ("trunk_trouble", f"trunk:{o.world.a}", o.world.a,
                                                            {"gateways_down": False, "calls_failing": True})
    record(owner, o.a, "102", "4125550199", 20, 50)                                   # a call goes through
    o.run(30, 60)
    assert problems()[0].cleared_at == at(60)


# ---- the rest of what a round stores ----

def test_an_expected_extension_and_the_engines_facts(office):
    o = office
    with SystemSession() as s:
        s.add(EndpointSetting(phone_system_id=o.a.id, endpoint_id=uuid.UUID(eid(o.a, "youth")), tenant_id=uuid.UUID(o.world.a), expect="yes"))
        # a row under another phone system with the same endpoint id never counts here (store.expects_of)
        s.add(EndpointSetting(phone_system_id=uuid.uuid4(), endpoint_id=uuid.UUID(eid(o.a, "annex")), tenant_id=uuid.UUID(o.world.a),
                              expect="no"))
        s.execute(update(PbxInstance).where(PbxInstance.id == o.i1.id).values(
            monitor={"pinging_profiles": ["internal"], "trunk_profiles": {"external": "htc"}}, versions={"fusionpbx": "5.4"}))
        s.commit()
    o.i1.fake.lives["cedar.vox.test"] = live(*everyone_a(**{"103": None}), channels=emergency_legs("c1", dest="4125550100"))
    o.run(0, 30)
    [p] = problems()
    assert (p.kind, p.subject, p.words) == ("phone_offline", f"endpoint:{eid(o.a, 'youth')}",
                                            "Yan Youth (103) is expected, but no phone has connected to it yet.")
    assert endpoint(o.a, "annex").monitored
    st = system(o.a)
    assert (st.active_calls, st.trunk_channels, st.carrier) == (1, {"htc": 1}, {"state": "up", "since": "2026-12-14T15:00:00Z"})
    with SystemSession() as s:
        assert s.get(PbxInstance, o.i1.id).versions == {"fusionpbx": "5.4", "agent": "0.3.0", "freeswitch": "FreeSWITCH Version 1.10.12-release"}
    h = health(o.i1)
    assert (h.state, h.operations, h.gateways[0]["gateway"], h.gateways[0]["down"]) == ("ok", ["live", "status"], HTC, False)


def test_state_changes_older_than_ninety_days_are_removed(office):
    with SystemSession() as s:
        s.add(StatusEvent(at=T0 - timedelta(days=91), subject_type="site", subject_id="old", to_state="ok"))
        s.add(StatusEvent(at=T0 - timedelta(days=89), subject_type="site", subject_id="kept", to_state="ok"))
        s.commit()
    office.run(0, 0)
    with SystemSession() as s:
        ids = set(s.execute(select(StatusEvent.subject_id).where(StatusEvent.subject_type == "site")).scalars())
    assert "old" not in ids and "kept" in ids


def test_a_pass_whose_every_round_fails_writes_no_heartbeat_and_one_with_nothing_due_reads_nothing(rig):
    broken = rig.instance("broken")
    with SystemSession() as s:
        s.execute(update(PbxInstance).where(PbxInstance.id == broken.id).values(database_url_sealed="not sealed"))
        s.commit()
    rig.run(0, 0)
    with SystemSession() as s:
        assert s.get(MonitorState, 1) is None                                # the watchdog would tell staff if it lasted
    empty = rig.instance("empty", reader=1)                                  # nothing published on it: its engine is still read
    rig.run(15, 15)
    with SystemSession() as s:
        assert s.get(MonitorState, 1).last_cycle_at == at(15)
    assert empty.fake.asked == ["status"] and health(empty).state == "ok"
    rig.run(15, 15)                                                          # the same instant again: nothing is due
    assert empty.fake.asked == ["status"]


def test_a_phone_system_no_longer_published_is_removed_and_one_without_its_version_is_skipped(office, caplog):
    o = office
    o.run(0, 15)
    with SystemSession() as s:
        s.execute(update(PhoneSystem).where(PhoneSystem.id == o.a.id).values(published_version=None))
        s.commit()
    b = o.publish(o.world.b, o.i1, doc_b(o.world), "birch.vox.test")
    with SystemSession() as s:
        s.execute(PhoneSystemVersion.__table__.delete().where(PhoneSystemVersion.phone_system_id == b.id))
        s.commit()
    caplog.set_level(logging.WARNING, "photonvox.monitor")
    o.run(30, 30)
    assert {e.state for e in endpoints(o.a).values()} == {"removed"} and endpoints(b) == {}
    assert any(f"phone system {b.id} has no version 1" in r.getMessage() for r in caplog.records)
    o.run(45, 45)                                                            # removed once: not stepped again
    assert {(e.state, e.removed_at) for e in endpoints(o.a).values()} == {("removed", at(30))}


def test_a_lock_that_cannot_reach_the_database_is_not_held():
    lock = collector.Lock(url="postgresql+psycopg://nobody:nothing@127.0.0.1:1/none")
    assert not lock.held()
    lock.release()


# ---- review: the heartbeat, an engine whose rounds keep failing, the usage order, a long 911 call ----

def test_a_monitor_whose_every_round_fails_is_told_to_staff(office, monkeypatch):
    """Review: the passes between failed rounds have nothing due (each read is marked done before it is made), so they must not write the
    heartbeat while an instance's latest round failed: else the watchdog never fires."""
    o = office
    monkeypatch.setattr(settings, "ops_alert_email", "ops@photon.test")
    sent: List[tuple] = []
    state: Dict[str, Any] = {}
    with SystemSession() as db:
        assert watchdog.check(db, state, T0, lambda *a: sent.append(a)) is None
    drive(o, 60)
    with SystemSession() as s:
        last = s.get(MonitorState, 1).last_cycle_at
    assert at(45) <= last <= at(60)

    def boom(*_a, **_k):
        raise RuntimeError("a write the database refused")
    o.mon._store_round = boom                                                # every round fails from now on, after its reads
    told = []
    for minute in range(2, 9):
        drive(o, minute * 60)
        with SystemSession() as db:
            told.append(watchdog.check(db, state, o.clock.t, lambda *a: sent.append(a)))
    with SystemSession() as s:
        assert s.get(MonitorState, 1).last_cycle_at == last                     # no pass collected anything since
    assert told == [None, None, None, None, "stopped", None, None]           # 5 minutes after its last pass
    assert [x[1] for x in sent] == [watchdog.STOPPED] and len(o.i1.fake.asked) > 30   # it kept reading all along
    del o.mon._store_round
    drive(o, 600)
    with SystemSession() as db:
        assert watchdog.check(db, state, o.clock.t, lambda *a: sent.append(a)) == "resumed"


def test_an_engine_whose_rounds_keep_failing_beside_a_good_one_is_told_to_staff(rig, monkeypatch, caplog):
    """Review: one engine's rounds failing every time (a login that cannot be unsealed) while another is collected kept the heartbeat
    fresh and told nobody. The worker's watchdog looks at each engine's collected_at too."""
    monkeypatch.setattr(settings, "ops_alert_email", "ops@photon.test")
    broken = rig.instance("a-broken")
    good = rig.instance("c-good", reader=2)
    rig.publish(rig.world.b, good, doc_b(rig.world), "birch.vox.test")
    good.fake.lives["birch.vox.test"] = live(*everyone_b())
    with SystemSession() as s:
        s.execute(update(PbxInstance).where(PbxInstance.id == broken.id).values(database_url_sealed="not sealed"))
        s.commit()
    sent: List[tuple] = []
    state: Dict[str, Any] = {}
    caplog.set_level(logging.WARNING, "photonvox.monitor")
    told = []
    for minute in range(0, 7):
        drive(rig, minute * 60)
        with SystemSession() as db:
            told.append(watchdog.check(db, state, rig.clock.t, lambda *a: sent.append(a)))
    assert told[:5] == [None] * 5 and told[5] == "engines" and told[6] is None
    assert [x[1] for x in sent] == [watchdog.ENGINES]
    assert "- a-broken: last collected never" in sent[0][2] and "c-good" not in sent[0][2]
    assert health(broken) is None and health(good).state == "ok"
    with SystemSession() as s:
        s.execute(update(PbxInstance).where(PbxInstance.id == broken.id).values(database_url_sealed=crypto.seal(rig.readers[0])))
        s.commit()
    drive(rig, 450)
    with SystemSession() as db:
        assert watchdog.check(db, state, rig.clock.t, lambda *a: sent.append(a)) == "engines back"
    assert health(broken).state == "ok" and sent[-1][1] == watchdog.ENGINES_BACK


def test_the_usage_figures_go_on_after_a_failure_and_one_that_always_fails_never_keeps_the_others_from_theirs(office, monkeypatch):
    """A failure of the engine's database ends the round's usage reads (each phone system's is stored as that failure); the phone systems
    read longest ago go first, so a big domain that always runs past the engine's statement limit does not starve the others."""
    o = office
    b = o.publish(o.world.b, o.i1, doc_b(o.world), "birch.vox.test")
    o.i1.fake.lives["birch.vox.test"] = live(*everyone_b())
    first, second = sorted([o.a, b], key=lambda ps: str(ps.id))
    real = usage.figures

    def figures(c, domain_uuid, *a, **k):
        if domain_uuid == str(first.domain_uuid):
            raise OperationalError("select", {}, Exception("canceling statement due to statement timeout"))
        return real(c, domain_uuid, *a, **k)
    monkeypatch.setattr(usage, "figures", figures)
    o.run(0, 0)
    assert [(system(ps).usage_at, system(ps).usage_error) for ps in (first, second)] == [(None, "OperationalError"), (None, "OperationalError")]
    o.run(300, 300)
    assert [(system(ps).usage_at, system(ps).usage_error) for ps in (first, second)] == [(None, "OperationalError"), (at(300), None)]
    o.run(600, 600)
    assert system(second).usage_at == at(600)


def test_a_911_call_longer_than_the_problems_memory_is_told_once(office, engine_db):
    """Review: records used to be matched against 911 problems opened in the last 30 minutes, so the record of a call that lasted longer
    opened a second problem (a second 911 email in WP7). It is matched against problems open, or closed in the last 30 minutes."""
    o = office
    owner, _ = engine_db
    call = str(uuid.uuid4())
    end = 20 + 40 * 60                                                   # 40 minutes on the phone

    def script(s):
        legs = emergency_legs(call, created=epoch(20)) if 30 <= s < end else []
        o.i1.fake.lives["cedar.vox.test"] = live(*everyone_a(), channels=legs)
    o.run(0, 30, script)
    o.run(90, end - 50, script, step=60)
    [p] = problems(kind="emergency_call")
    assert (p.opened_at, p.since) == (at(30), at(20))
    o.run(end + 10, end + 10, script)
    [p] = problems(kind="emergency_call", open_only=False)
    assert (p.closed_at, p.close_reason) == (at(end + 10), "call ended")
    record(owner, o.a, "101", "911", 20, end, uid=call)                  # its record: the same id
    record(owner, o.a, "101", "911", 21, end + 1)                        # and one with another id, the same extension and start
    o.run(end + 25, end + 25 + 11 * 60, script, step=60)                 # read for as long as the records are looked at
    assert len(problems(kind="emergency_call", open_only=False)) == 1
