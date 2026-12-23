"""The monitor's parts that need no database (docs/STEP5-PLAN.md §3.2, WP5): how a read of vox-agent becomes the rules' input, what is
stored of a `live` read (counts, never a number or an address), 911 and 933 calls found in `live` and in call records, the usage
timezones, the schedule, the stand-by loop, the phone providers and the worker's watchdog. The collector against Postgres, a scripted
agent and a fake engine database is tests/api/test_monitor_collector.py; the usage SQL is tests/api/test_monitor_usage_sql.py."""
from __future__ import annotations

import uuid
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

import httpx
import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.exc import OperationalError, ProgrammingError

from app import dashboard
from app.config import settings
from app.document.model import PhoneSystem as Document
from app.engine.agent import AgentError, AgentTimeout, NoAgentError
from app.engine.upstreams import gateway_uuid
from app.models import MonitorState, SyncState, PbxInstance
from app.monitor import collector, providers, rules, usage, watchdog
from app.monitor.classify import MonitorSettings
from app.monitor.rules import Endpoint, EndpointSpec, GatewayState, InstanceState, Snapshot, System

NOW = datetime(2026, 12, 14, 15, 0, tzinfo=timezone.utc)
A1, A2 = "11111111-1111-4111-8111-111111111111", "22222222-2222-4222-8222-222222222222"
DOC = Document.model_validate({
    "sites": {s: {"emergency_location": "main", "emergency_number": "+17245550100", "caller_id": "+17245550100"} for s in (A1, A2)},
    "users": {"pastor": {"name": "Pat Pastor", "site": A1, "extension": "101"}, "office": {"name": "Olive Office", "site": A1, "extension": "102"}},
    "doors": {"gate": {"name": "Side gate", "site": A2, "extension": "150", "open": {"user": "pastor"}}},
})
SHAPE = dashboard.shape(DOC)
SYSTEM = System("ps1", "t1", rules.expected_endpoints("ps1", "t1", DOC), site_names={A1: "Main office", A2: "Annex"})


def epoch(seconds_before: int) -> int:
    return int((NOW - timedelta(seconds=seconds_before)).timestamp())


class Agent:
    def __init__(self, status: Any = None, live: Any = None):
        self._status, self._live = status, live

    def status(self):
        if isinstance(self._status, BaseException):
            raise self._status
        return self._status

    def live(self, domain):
        if isinstance(self._live, BaseException):
            raise self._live
        return self._live


# ---- reading an engine ----

def test_a_failure_is_stored_as_its_kind_never_its_message():
    assert collector.error_name(AgentTimeout("vox-agent /v1/live: no answer within 10 s")) == "AgentTimeout"
    assert collector.error_name(AgentError("vox-agent /v1/live: HTTP 404 no such operation", 404, "no such operation")) == "AgentError 404"
    assert collector.error_name(httpx.ConnectError("connection to 10.2.1.21:8780 refused")) == "ConnectError"
    assert collector.error_name(NoAgentError("this instance has no vox-agent (status)")) == "NoAgentError"
    assert "10.2.1.21" not in collector.error_name(RuntimeError("http://10.2.1.21:8780 failed"))


def test_a_status_read_is_answered_only_when_the_agent_answered_or_said_the_engine_failed():
    ok = collector.read_status(Agent({"agent": "0.3.0", "uptime_s": 9, "profiles": [{"name": "internal", "state": "RUNNING"}]}), NOW)
    assert (ok.at, ok.answered, ok.error, ok.agent, ok.profiles) == (NOW, True, None, "0.3.0", (("internal", "RUNNING"),))
    esl = collector.read_status(Agent(AgentError("vox-agent /v1/status: HTTP 500 TimeoutError", 500, "TimeoutError")), NOW)
    assert (esl.answered, esl.error) == (True, "TimeoutError")                       # the engine's own word: its event socket failed
    for e, name in ((AgentError("HTTP 500", 500, ""), "AgentError 500"),              # a proxy's page says nothing about the engine
                    (AgentTimeout("no answer"), "AgentTimeout"), (AgentError("HTTP 401", 401, "bad signature"), "AgentError 401"),
                    (NoAgentError("no agent"), "NoAgentError"), (httpx.ConnectTimeout("x"), "ConnectTimeout")):
        r = collector.read_status(Agent(e), NOW)
        assert (r.answered, r.error) == (False, name), name
    assert (collector.read_status(Agent(["not", "an", "object"]), NOW).error) == "AgentError 200"


def test_a_live_read_keeps_only_objects_and_its_three_lists():
    r = collector.read_live(Agent(live={"registrations": [{"extension": "101"}, "junk", None], "channels": "nope", "parked": [{"slot": "1"}],
                                        "gateways": [{"gateway": "g"}]}), "cedar.vox.test", NOW)
    assert r.at == NOW and r.answer == {"registrations": [{"extension": "101"}], "channels": [], "gateways": [{"gateway": "g"}]}
    failed = collector.read_live(Agent(live=AgentError("HTTP 404", 404, "domain not allowed")), "x", NOW)
    assert (failed.answer, failed.error) == (None, "AgentError 404")
    assert collector.read_live(Agent(live=[1]), "x", NOW).error == "AgentError 200"


class Slow:
    """An agent whose every read takes `took` seconds on the round's clock, then gives what it was scripted with (in turn, the last one
    again and again). A scripted (value, seconds) takes its own time."""

    def __init__(self, clock, took, *script):
        self.clock, self.took, self.script, self.asked = clock, took, list(script), 0

    def _read(self):
        self.asked += 1
        v = self.script.pop(0) if len(self.script) > 1 else self.script[0]
        v, took = v if isinstance(v, tuple) else (v, self.took)
        self.clock[0] += timedelta(seconds=took)
        if isinstance(v, BaseException):
            raise v
        return v

    def status(self):
        return self._read()

    def live(self, domain):
        return self._read()


def ask_all(agent, n):
    """A round as collect makes it: status, then `live` for each of n phone systems."""
    return [collector.read_status(agent, NOW)] + [collector.read_live(agent, f"d{i}.vox.test", NOW) for i in range(n)]


def test_an_agent_that_cannot_be_reached_is_asked_once_a_round():
    for e, name in ((httpx.ConnectTimeout("timed out"), "ConnectTimeout"), (httpx.ConnectError("refused"), "ConnectError"),
                    (NoAgentError("no agent"), "NoAgentError")):
        t = [NOW]
        slow = Slow(t, 5, e)
        reads = ask_all(collector.RoundAgent(slow, lambda: t[0]), 6)
        assert slow.asked == 1 and t[0] == NOW + timedelta(seconds=5), name
        assert [r.error for r in reads] == [name] * 7 and not reads[0].answered


def test_two_slow_failures_in_a_row_end_the_rounds_reads_of_the_agent():
    t = [NOW]
    silent = Slow(t, 10, AgentTimeout("no answer within 10 s"))
    reads = ask_all(collector.RoundAgent(silent, lambda: t[0]), 6)
    assert silent.asked == 2 and t[0] == NOW + timedelta(seconds=20)
    assert [r.error for r in reads] == ["AgentTimeout"] * 7
    # a hung FreeSWITCH: the agent answers its own 500 after its 7 s wait, which is the engine's word, kept as it is
    t = [NOW]
    hung = Slow(t, 7, AgentError("vox-agent /v1/status: HTTP 500 TimeoutError", 500, "TimeoutError"))
    reads = ask_all(collector.RoundAgent(hung, lambda: t[0]), 6)
    assert hung.asked == 2 and (reads[0].answered, reads[0].error) == (True, "TimeoutError")
    assert {r.error for r in reads[1:]} == {"AgentError 500"}


def test_an_answer_or_a_quick_failure_starts_the_count_again():
    t = [NOW]
    answer = {"registrations": [], "channels": [], "gateways": []}
    timeout = AgentTimeout("no answer within 10 s")
    # status silent, then `live` answers (an agent that answers half): every phone system is still read
    half = Slow(t, 10, timeout, answer, timeout, answer, timeout, answer)
    reads = ask_all(collector.RoundAgent(half, lambda: t[0]), 5)
    assert half.asked == 6 and [r.error for r in reads] == ["AgentTimeout", None, "AgentTimeout", None, "AgentTimeout", None]
    # a quick failure (a refusal) between slow ones starts the count again
    t = [NOW]
    refusal = (AgentError("HTTP 404", 404, "no such domain"), 0.2)
    mixed = Slow(t, 10, timeout, refusal, timeout, refusal)
    assert [r.error for r in ask_all(collector.RoundAgent(mixed, lambda: t[0]), 3)] == ["AgentTimeout", "AgentError 404", "AgentTimeout",
                                                                                         "AgentError 404"]
    assert mixed.asked == 4
    t = [NOW]
    quick = Slow(t, 4, AgentTimeout("earlier reads are still running past their deadline"))
    ask_all(collector.RoundAgent(quick, lambda: t[0]), 4)
    assert quick.asked == 5


class NoConnect:
    """An engine whose database cannot be connected to."""

    def __init__(self):
        self.tried = 0

    def connect(self):
        self.tried += 1
        raise OperationalError("connect", {}, Exception("timeout expired"))


def test_an_engine_database_that_fails_its_connection_is_not_tried_again_in_the_round():
    dark = NoConnect()
    eng = collector.RoundEngine(dark)
    for _ in range(3):
        with pytest.raises(OperationalError):
            with eng.connect():
                pass                                                               # pragma: no cover - never reached
    assert dark.tried == 1 and isinstance(eng.gone, OperationalError)
    # a statement cut by the engine's limit (OperationalError) ends the round's reads; a query one domain's data breaks ends only its own
    for e, gone in ((OperationalError("select", {}, Exception("canceling statement due to statement timeout")), True),
                    (ProgrammingError("select", {}, Exception("no such column")), False)):
        eng = collector.RoundEngine(create_engine("sqlite://"))
        with pytest.raises(type(e)):
            with eng.connect() as c:
                assert c.execute(text("select 1")).scalar() == 1
                raise e
        assert (eng.gone is e) is gone
        if not gone:
            with eng.connect() as c:
                assert c.execute(text("select 2")).scalar() == 2


def test_the_instances_gateways_by_key_as_the_publisher_names_them():
    i = PbxInstance(id=uuid.UUID("0b5e8c1a-0000-4000-8000-000000000001"), upstreams=[{"key": "htc"}, {"key": "b2"}, {"proxy": "x"}],
                    own_gateways={"own": "0b5e8c1a-0000-4000-8000-0000000000aa"})
    assert collector.gateway_ids(i) == {"htc": gateway_uuid(str(i.id), "htc"), "b2": gateway_uuid(str(i.id), "b2"),
                                        "own": "0b5e8c1a-0000-4000-8000-0000000000aa"}
    assert collector.gateway_ids(PbxInstance(id=i.id, upstreams=None, own_gateways=None)) == {}


def test_calls_in_progress_and_trunk_channels_are_counts_only():
    legs = [{"uuid": "a", "call": "c1", "profile": "internal"}, {"uuid": "b", "call": "c1", "profile": "htc"},
            {"uuid": "c", "call": "c2", "profile": "internal"}, {"uuid": "d", "profile": None}, {"uuid": "e", "call": "c3", "profile": "external"}]
    answer = {"channels": legs}
    assert collector.active_calls(answer) == 4 and collector.active_calls({}) == 0
    htc = MonitorSettings(trunk_profiles=(("external", "b2"), ("htc", "htc")))
    assert collector.trunk_channels(answer, htc, True) == {"b2": 1, "htc": 1}
    assert collector.trunk_channels({"channels": []}, htc, True) == {"b2": 0, "htc": 0}      # an agent that sends profiles: none in use
    assert collector.trunk_channels({"channels": []}, htc, False) is None                    # an older agent: not known
    assert collector.trunk_channels({"channels": [{"uuid": "a", "call": "c"}]}, htc, True) is None   # its channels carry no profile
    assert collector.trunk_channels(answer, MonitorSettings(), True) is None                  # no trunk profile set


def test_the_organizations_carrier_gateways_as_the_rules_judged_them():
    def snap(**gws):
        return Snapshot(InstanceState("i1"), gateways={k: GatewayState(k, down=d, since=NOW - timedelta(seconds=s)) for k, (d, s) in gws.items()})
    s = replace_carriers(SYSTEM, "g1", "g2")
    assert collector.carrier_state(snap(g1=(False, 600), g2=(False, 60)), s) == {"state": "up", "since": "2026-12-14T14:59:00Z"}
    assert collector.carrier_state(snap(g1=(True, 90), g2=(False, 60)), s) == {"state": "some_down", "since": "2026-12-14T14:58:30Z"}
    assert collector.carrier_state(snap(g1=(True, 90), g2=(True, 30)), s) == {"state": "down", "since": "2026-12-14T14:58:30Z"}
    assert collector.carrier_state(snap(g3=(True, 30)), s) is None and collector.carrier_state(snap(), SYSTEM) is None
    none = Snapshot(InstanceState("i1"), gateways={"g1": GatewayState("g1", down=True), "g2": GatewayState("g2")})
    assert collector.carrier_state(none, s) == {"state": "some_down", "since": None}
    assert collector.carrier_state(Snapshot(InstanceState("i1"), gateways={"g1": GatewayState("g1")}), s) == {"state": "up", "since": None}


def replace_carriers(system, *gws):
    return replace(system, carrier_gateways=frozenset(gws))


def test_outside_calls_failing_is_the_dashboards_test():
    def call(ago, cause="NORMAL_TEMPORARY_FAILURE", dest="4125550100"):
        return {"direction": "outbound", "destination_number": dest, "start_epoch": epoch(ago), "hangup_cause": cause}
    assert collector.outbound_failing([call(300), call(200), call(100)], NOW)
    assert not collector.outbound_failing([call(300), call(200), call(100, "NORMAL_CLEARING")], NOW)
    assert not collector.outbound_failing([call(200), call(100)], NOW)                         # fewer than 3
    assert not collector.outbound_failing([call(4000), call(200), call(100)], NOW)             # one is older than an hour
    assert not collector.outbound_failing([call(300), call(200), call(100, dest="911"), call(50, "NORMAL_CLEARING")], NOW)   # 911 aside
    assert collector.outbound_failing([call(400, "NORMAL_CLEARING"), call(300), call(200), call(100)], NOW)                  # the last 3


# ---- 911 and 933 ----

def test_a_call_in_progress_to_911_or_933_is_found_in_live_once_per_call():
    legs = [{"uuid": "c1", "call": "c1", "cid_num": "101", "presence": "101", "dest": "9911", "created": epoch(20)},
            {"uuid": "c2", "call": "c1", "dest": "911", "created": epoch(19), "gateway": True},
            {"uuid": "c3", "call": "c3", "cid_num": "102", "dest": "933", "created": 0},
            {"uuid": "c4", "call": "c4", "cid_num": "150", "dest": "101"},
            {"uuid": "c5", "call": "c5", "cid_num": "4125550100", "dest": "911"},
            {"uuid": "c6", "call": "c6", "cid_num": "101", "dest": "+1 911"},
            {"call": "", "dest": "911"}]
    found = collector.live_emergency_calls({"channels": legs}, SHAPE)
    assert [(c.subject, c.dialed, c.extension, c.started, c.source) for c in found] == [
        ("call:c1", "911", "101", NOW - timedelta(seconds=20), "live"), ("call:c3", "933", "102", None, "live"),
        ("call:c5", "911", None, None, "live")]
    assert collector.live_emergency_calls({}, SHAPE) == []


def test_a_911_record_counts_once_its_call_ended_in_the_last_day():
    def rec(i, dest="911", ended=30, **kw):
        return {"id": f"r{i}", "direction": "outbound", "destination_number": dest, "start_epoch": epoch(ended + 5), "end_epoch": epoch(ended),
                "extension": "102", **kw}
    found = collector.recorded_emergency_calls([rec(1), rec(2, "933"), rec(3, "4125550100"), rec(4, ended=86500), rec(7, ended=80000),
                                                rec(5, end_epoch=None, start_epoch=epoch(40)), rec(6, start_epoch=None, extension=None)], NOW)
    assert [(c.subject, c.dialed, c.extension, c.source) for c in found] == [
        ("call:r1", "911", "102", "record"), ("call:r2", "933", "102", "record"), ("call:r7", "911", "102", "record"),
        ("call:r5", "911", "102", "record"), ("call:r6", "911", None, "record")]
    assert found[0].started == NOW - timedelta(seconds=35) and found[4].started is None
    assert [c.result for c in found] == [None] * 5                            # nothing is said that the record does not say
    ends = collector.recorded_emergency_calls([rec(1, billsec=30, hangup_cause="NORMAL_CLEARING"), rec(2, billsec=0, hangup_cause="NORMAL_TEMPORARY_FAILURE"),
                                               rec(3, billsec=None, hangup_cause=None)], NOW)
    assert [c.result for c in ends] == ["answered", "not_connected", None]


def test_a_911_problem_says_who_and_where_in_plain_words():
    call = collector.EmergencyCall("call:c1", "911", "101", NOW, "live")
    w = collector.emergency_want(call, SYSTEM, SHAPE, "i1")
    assert (w.kind, w.subject, w.since, w.tenant_id, w.site_id, w.instance_id) == ("emergency_call", "call:c1", NOW, "t1", A1, "i1")
    assert w.words == "911 was called from Pat Pastor (101) at Main office."
    assert w.data == {"dialed": "911", "extension": "101", "phone_system": "ps1", "source": "live"}
    other = collector.emergency_want(collector.EmergencyCall("call:x", "933", "199", None, "record"), SYSTEM, SHAPE, "i1")
    assert other.words == "933 was called from extension 199. (933 is the 911 address check.)" and other.site_id is None
    assert collector.emergency_want(collector.EmergencyCall("call:y", "911", None, None, "record"), SYSTEM, SHAPE, "i1").words \
        == "911 was called from a phone."
    for result, words in (("answered", " The call was answered."), ("not_connected", " The call did not connect.")):
        w = collector.emergency_want(collector.EmergencyCall("call:z", "911", "101", NOW, "record", result), SYSTEM, SHAPE, "i1")
        assert w.words == "911 was called from Pat Pastor (101) at Main office." + words and w.data["result"] == result


@dataclass
class P:
    subject: str
    data: Dict[str, Any]
    since: Optional[datetime]


def test_a_record_of_a_call_already_told_is_the_same_call():
    call = collector.EmergencyCall("call:r1", "911", "101", NOW, "record")
    told = {"phone_system": "ps1", "extension": "101"}
    assert collector.same_call(P("call:r1", {}, None), call, "ps1")
    assert collector.same_call(P("call:c1", told, NOW - timedelta(seconds=60)), call, "ps1")
    assert not collector.same_call(P("call:c1", told, NOW - timedelta(seconds=61)), call, "ps1")
    assert not collector.same_call(P("call:c1", told, NOW), call, "ps2")
    assert not collector.same_call(P("call:c1", {**told, "extension": "102"}, NOW), call, "ps1")
    assert not collector.same_call(P("call:c1", told, None), call, "ps1")
    assert not collector.same_call(P("call:c1", told, NOW), collector.EmergencyCall("call:r2", "911", None, NOW, "record"), "ps1")


# ---- usage timezones, the schedule, the loop ----

@dataclass
class S:
    timezone: Optional[str]
    status: str = "active"


def test_the_usage_timezones_are_the_documents_sites_first_each_once_at_most_five():
    sites = {A2: S("America/Chicago"), A1: S("America/New_York"), "z": S("America/Denver"), "y": S("Not/AZone"), "x": S(None),
             "w": S("Europe/Paris", "removed"), "v": S("America/New_York"), "u": S("Asia/Tokyo"), "t": S("America/Havana")}
    assert collector.site_timezones(DOC, sites) == ("America/New_York", "America/Chicago", "America/Havana", "Asia/Tokyo", "UTC")
    assert collector.site_timezones(DOC, {}) == ()


def test_a_read_is_due_on_its_interval_with_a_second_of_slack():
    assert collector._is_due(None, 30, NOW) and collector._next(None, 30, NOW) == 0
    assert not collector._is_due(NOW - timedelta(seconds=28), 30, NOW) and collector._next(NOW - timedelta(seconds=28), 30, NOW) == 1
    assert collector._is_due(NOW - timedelta(seconds=29), 30, NOW) and collector._next(NOW - timedelta(seconds=40), 30, NOW) == 0
    assert collector._is_due(NOW + timedelta(seconds=5), 30, NOW) and collector._next(NOW + timedelta(seconds=5), 30, NOW) == 0   # clock back


class Lock:
    def __init__(self, held): self.held_now = held
    def held(self): return self.held_now


class Spy:
    def __init__(self): self.passes = 0
    def run_once(self):
        self.passes += 1
        return 2.5


def test_a_monitor_without_the_lock_stands_by_and_one_with_it_collects(caplog):
    lock, spy, state, t = Lock(False), Spy(), {}, [0.0]
    caplog.set_level("INFO", "photonvox.monitor")
    assert collector.step(lock, spy, state, lambda: t[0]) == collector.LOCK_RETRY_S and spy.passes == 0
    t[0] = 30
    collector.step(lock, spy, state, lambda: t[0])
    t[0] = 61
    collector.step(lock, spy, state, lambda: t[0])
    assert [r.message for r in caplog.records].count("monitor: another monitor holds the lock: standing by") == 2     # once a minute
    lock.held_now = True
    assert collector.step(lock, spy, state, lambda: t[0]) == 2.5 and spy.passes == 1
    assert collector.step(lock, spy, state, lambda: t[0]) == 2.5 and spy.passes == 2
    assert [r.message for r in caplog.records].count("monitor: the lock is ours: collecting") == 1


def test_python_m_app_monitor_runs_the_collectors_loop():
    import importlib
    assert importlib.import_module("app.monitor.__main__").main is collector.main


def test_the_monitor_refuses_an_unsafe_production_configuration(monkeypatch):
    monkeypatch.setattr(settings, "environment", "production")
    monkeypatch.setattr(settings, "oidc_issuer", "")
    with pytest.raises(RuntimeError, match="Unsafe production configuration"):
        collector.check_config()
    monkeypatch.setattr(settings, "environment", "development")
    collector.check_config()


# ---- the usage helpers ----

def test_usage_rounds_as_photonconsole_and_cuts_numbers_as_the_dashboard():
    assert usage.minutes(1215) == 20.2 and usage.minutes(1216) == 20.3 and usage.minutes(0) == 0.0
    assert usage.digits10("+1 (724) 555-0100") == "7245550100" == dashboard._digits10("+1 (724) 555-0100") and usage.digits10(None) == ""
    assert usage.digits10("101") == "101"
    assert usage.iso(datetime(2026, 12, 1, 0, 0, tzinfo=timezone(timedelta(hours=-5)))) == "2026-12-01T05:00:00Z"


# ---- phone providers ----

def ep(kind, ext, state, site=A1, **kw):
    spec = EndpointSpec(rules.endpoint_id("ps1", kind, ext), "ps1", "t1", kind, ext, ext, f"Phone {ext}", site)
    return replace(Endpoint.new(spec), state=state, **kw)


def test_door_stations_and_extensions_are_phones_and_desk_and_app_wait_for_their_steps():
    eps = [ep("user", "101", "working", state_since=NOW), ep("user", "102", "offline"), ep("user", "103", "unknown"),
           ep("door", "150", "working_unverified", site=A2), ep("user", "104", "removed"), ep("user", "105", "never_seen")]
    got = providers.phones(eps)
    assert [(p.kind, p.extension, p.registered) for p in got] == [
        ("extension", "101", True), ("extension", "102", False), ("extension", "103", None), ("extension", "105", False),
        ("door", "150", True)]
    door = providers.phones(eps, kinds=providers.FEED_KINDS)
    assert [(p.id, p.kind, p.endpoint_id, p.online) for p in door] == [(eps[3].id, "door", eps[3].id, None)]
    assert providers.DeskProvider().phones(eps) == [] and providers.AppProvider().phones(eps) == []
    assert got[0].since == NOW and providers.registered(ep("user", "1", "removed")) is None


# ---- the worker's watchdog ----

class DB:
    def __init__(self, last=None, engines=(), copy=SyncState(id=1, last_ok_at=NOW + timedelta(days=30))):
        self.row = MonitorState(id=1, last_cycle_at=last) if last is not None else None
        self.engines = list(engines)                     # (id, name, collected_at) of the active and standby instances
        self.copy = copy                                 # the directory copy's state: up to date unless a test says otherwise
    def get(self, model, _id): return self.copy if model is SyncState else self.row
    def execute(self, _stmt): return self
    def all(self): return self.engines


def test_the_watchdog_tells_staff_once_then_hourly_and_when_it_is_back(monkeypatch):
    monkeypatch.setattr(settings, "ops_alert_email", "ops@photon.test")
    sent: List[tuple] = []
    send = lambda to, subject, body: sent.append((to, subject, body))   # noqa: E731
    state: Dict[str, Any] = {}
    db = DB()
    assert watchdog.check(db, state, NOW, send) is None                                         # never ran, but the watch just began
    assert watchdog.check(db, state, NOW + timedelta(minutes=5), send) == "stopped"
    assert "not since the worker started" in sent[-1][2] and sent[-1][:2] == ("ops@photon.test", watchdog.STOPPED)
    assert watchdog.check(db, state, NOW + timedelta(minutes=6), send) is None
    db = DB(NOW + timedelta(minutes=7))
    assert watchdog.check(db, state, NOW + timedelta(minutes=8), send) == "resumed" and sent[-1][1] == watchdog.RESUMED
    assert watchdog.check(db, state, NOW + timedelta(minutes=11), send) is None
    assert watchdog.check(db, state, NOW + timedelta(minutes=12), send) == "stopped"           # 5 minutes since its last pass
    assert "(5 minutes ago)" in sent[-1][2] and "2026-12-14 15:07 UTC" in sent[-1][2]
    assert watchdog.check(db, state, NOW + timedelta(minutes=71), send) is None
    assert watchdog.check(db, state, NOW + timedelta(minutes=72), send) == "stopped"           # hourly while it lasts
    assert len(sent) == 4


def test_without_a_staff_address_the_watchdog_only_logs(monkeypatch, caplog):
    monkeypatch.setattr(settings, "ops_alert_email", "")
    sent: List[tuple] = []
    state = {"monitor_watch_since": NOW}
    assert watchdog.check(DB(NOW - timedelta(hours=2)), state, NOW, lambda *a: sent.append(a)) == "stopped"
    assert sent == [] and any("OPS_ALERT_EMAIL is not set" in r.message for r in caplog.records)


def test_the_watchdog_tells_staff_of_engines_the_monitor_no_longer_completes(monkeypatch):
    monkeypatch.setattr(settings, "ops_alert_email", "ops@photon.test")
    sent: List[tuple] = []
    send = lambda to, subject, body: sent.append((to, subject, body))   # noqa: E731
    state: Dict[str, Any] = {}
    a, b, c = (uuid.uuid4() for _ in range(3))

    def look(minutes, engines, beat=None):
        t = NOW + timedelta(minutes=minutes)
        return watchdog.check(DB(t - timedelta(seconds=beat or 10), engines), state, t, send)

    def ago(minutes, m):
        return NOW + timedelta(minutes=minutes - m)

    # engine-a is collected, engine-b has not been since 15:00, and a new engine-c has never been: seen by the worker from now
    assert look(0, [(a, "engine-a", NOW), (b, "engine-b", NOW), (c, "engine-c", None)]) is None
    assert look(4, [(a, "engine-a", ago(4, 0)), (b, "engine-b", NOW), (c, "engine-c", None)]) is None
    assert look(5, [(a, "engine-a", ago(5, 0)), (b, "engine-b", NOW), (c, "engine-c", None)]) == "engines"
    assert sent[-1][:2] == ("ops@photon.test", watchdog.ENGINES)
    assert "- engine-b: last collected 2026-12-14 15:00 UTC\n- engine-c: last collected never" in sent[-1][2]
    assert "engine-a" not in sent[-1][2]
    assert look(30, [(a, "engine-a", ago(30, 0)), (b, "engine-b", NOW), (c, "engine-c", None)]) is None     # told: hourly
    # engine-a joins them: told again at once
    assert look(40, [(a, "engine-a", ago(40, 5)), (b, "engine-b", NOW), (c, "engine-c", None)]) == "engines"
    assert "engine-a" in sent[-1][2] and len(sent) == 2
    assert look(100, [(a, "engine-a", ago(100, 5)), (b, "engine-b", NOW), (c, "engine-c", None)]) == "engines"   # an hour on
    # while the monitor itself is stopped, its own email says it all
    assert look(110, [(a, "engine-a", NOW), (b, "engine-b", NOW)], beat=600) == "stopped"
    assert look(120, [(a, "engine-a", NOW), (b, "engine-b", NOW)], beat=1200) is None
    # back: the monitor's pass and every engine's round
    assert look(121, [(a, "engine-a", ago(121, 0)), (b, "engine-b", ago(121, 0))]) == "resumed, engines back"
    assert [x[1] for x in sent[-2:]] == [watchdog.RESUMED, watchdog.ENGINES_BACK]
    assert sent[-1][2] == "PhotonVox's monitor is completing its rounds of every engine again (engine-a, engine-b, engine-c)."
    assert look(122, [(a, "engine-a", ago(122, 0)), (b, "engine-b", ago(122, 0))]) is None


def test_the_watchdog_tells_staff_when_the_directory_copy_stops(monkeypatch):
    """December audit VOX-A-4: a pull that failed every time left removed people their access, and only a staff page said so."""
    monkeypatch.setattr(settings, "ops_alert_email", "ops@photon.test")
    sent: List[tuple] = []
    state: Dict[str, Any] = {}

    def look(minutes, ok=None, error=None, row=True):
        t = NOW + timedelta(minutes=minutes)
        copy = SyncState(id=1, last_ok_at=NOW + timedelta(minutes=ok) if ok is not None else None, last_error=error) if row else None
        return watchdog.check(DB(t, [], copy), state, t, lambda *a: sent.append(a))
    assert look(0, ok=-3000) is None                                     # the worker was down for two days: it pulls within its first pass
    assert look(14, ok=-3000, error="DirectoryError: 401 for https://directory.test") is None
    assert look(15, ok=-3000, error="DirectoryError: 401 for https://directory.test") == "copy"
    assert sent[-1][:2] == ("ops@photon.test", watchdog.COPY)
    assert "a person removed there keeps their access here" in sent[-1][2] and "failed with: DirectoryError." in sent[-1][2]
    assert "https://directory.test" not in sent[-1][2]                      # the kind of failure only: the whole of it is on Platform
    assert look(30, ok=-3000) is None and look(75, ok=-3000) == "copy"      # hourly while it lasts
    assert look(80, ok=79) == "copy back" and sent[-1][1] == watchdog.COPY_BACK and "16:19 UTC" in sent[-1][2]
    assert look(93, ok=79) is None and look(94, ok=79) == "copy"
    state.clear()
    assert look(200, row=False) is None and look(215, row=False) == "copy" and "nothing was recorded" in sent[-1][2]        # never pulled at all
    monkeypatch.setattr(settings, "directory_url", "")
    assert look(400, row=False) is None                                     # no directory configured: no copy to watch


def test_an_engine_back_in_the_monitors_roles_is_given_its_time_again():
    sent: List[tuple] = []
    state: Dict[str, Any] = {}
    a = uuid.uuid4()
    long_ago = NOW - timedelta(days=3)                                     # collected before it was drained
    assert watchdog.check(DB(NOW, [(a, "engine-a", long_ago)]), state, NOW, lambda *x: sent.append(x)) is None
    later = NOW + timedelta(minutes=10)
    assert watchdog.check(DB(later, []), state, later, lambda *x: sent.append(x)) is None            # draining: not watched
    back = later + timedelta(minutes=1)
    assert watchdog.check(DB(back, [(a, "engine-a", long_ago)]), state, back, lambda *x: sent.append(x)) is None   # seen afresh
    assert sent == []
