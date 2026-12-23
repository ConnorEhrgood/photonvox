"""The monitor (docs/STEP5-PLAN.md §3.2, WP5): its own service (`python -m app.monitor`, docker-compose.yml `monitor`), the same image as the
API and the worker. It reads every engine through vox-agent and the engine's database, runs the rules over what it read and what it kept
(app/monitor/rules.py `cycle`), and stores the result in migration 0015's tables (app/monitor/store.py's shapes). The pane, the alerts and
the PhotonConsole feed are served from what it stored and never read an engine themselves.

Cadence, for each instance whose role is active or standby, one instance after another:
- `live` for each published phone system every MonitorSettings.live_every_s (15 s; 10 to 30), and `status` every STATUS_EVERY_S (30 s),
  the first pass included: one round of the rules for each, every read of a round stamped with the round's time (`now`);
- the call records every EMERGENCY_EVERY_S (60 s): 911 and 933 calls that ended in the last day (a hang-up shorter than a `live` read is still
  found, and a call made while this monitor was down), and whether the last 3 outbound calls failed with carrier causes (outside calling: `trunk_trouble`). A call
  in progress to 911 or 933 is seen in `live`, and opens its problem within one read;
- the usage figures every USAGE_EVERY_S (300 s), with PhotonConsole's semantics (app/monitor/usage.py), for each of the organization's
  site timezones (at most TIMEZONES_MAX).

What it never does: write to an engine (its database sessions are read only, and its agent client has no operation that writes); read the
agent inside an engine connection; hold more than one connection to an engine's database at a time (service.connect_monitor); store a
raw channel, a caller's number, an address, a secret, or an error's message (a failure is stored as its type name). One engine failing (its
agent silent, its database refusing) never stops the others: each instance's round is its own, every wait is bounded (10 s for an agent
read, 5 s to connect to a database, 15 s for a database connection whole), and an instance whose round fails is logged and skipped (the
worker's watchdog tells staff once it lasts). Instances wait their turn, so a failing engine's round stops early, whatever its number of
phone systems: once its agent cannot be reached or two reads in a row failed slowly (RoundAgent), and once its database could not be
connected to or lost its connection (RoundEngine), the round's other reads of it fail at once as the last one did. A dark engine (nothing
answers a connect) costs its round at most 10 s (one agent connect, one database connect), a hung one (connections taken, nothing answered)
at most 35 s (two agent reads, one database connection), so one such engine keeps every other engine's reads inside STALE_AFTER_S.

One monitor at a time (decision 1): a Postgres advisory lock (`Lock`), held on a connection of its own for as long as the process runs. A
second one (a deploy's overlap, a container started twice) stands by until the lock is free. Everything the next round needs is in the
database, so a restart, a deploy or the lock's handover loses nothing. After each pass in which a round stored what the rules decided,
and while nothing is due but no instance's latest round failed, it writes `monitor_state.last_cycle_at`; the worker emails staff when that goes stale, and when
one engine's `instance_health.collected_at` does (app/monitor/watchdog.py). Its heartbeat file
(MONITOR_HEARTBEAT_FILE) feeds the container's healthcheck. Demo organizations and simulated instances are collected like any other: only
external mail (WP7) leaves them out.

After each pass the alerts' sweep runs (app/monitor/outbox.py, WP7, at most every 5 s): it records what is due to be mailed, from what the
rounds stored, and sends nothing itself; the outbox's own thread sends, only while this monitor holds the lock, so a slow or failing mail
service never delays a round.
"""
from __future__ import annotations

import contextlib
import logging
import os
import socket
import time
import uuid
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import MappingProxyType
from typing import Any, Callable, ContextManager, Dict, Iterable, Iterator, List, Mapping, Optional, Sequence, Tuple
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import httpx
from sqlalchemy import create_engine, delete, or_, select, text, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session
from sqlalchemy.pool import NullPool

from app import dashboard, retention, ways911
from app.carrier import carrier as carrier_of
from app.config import settings
from app.db import SystemSession
from app.document.model import PhoneSystem as Document
from app.document.validate import emergency_lines
from app.engine import service, upstreams
from app.engine.agent import AgentError, NoAgentError, ReadAgent, engine_failure
from app.models import (EndpointSetting, EndpointStatus, HeldNumber, InstanceHealth, MonitorProblem, MonitorState, PbxInstance, PhoneSystem,
                        PhoneSystemVersion, Site, StatusEvent, SystemStatus, utcnow)
from app.monitor import classify, rules, store, usage
from app.monitor.classify import MonitorSettings
from app.monitor.rules import EMERGENCY_EVERY_S, EVENT_RETENTION_DAYS, STATUS_EVERY_S, USAGE_EVERY_S

log = logging.getLogger("photonvox.monitor")

ACTIVE_ROLES = ("active", "standby")
SLACK_S = 1.0                  # a read due within this is read now (the loop's own jitter): a 15 s round reads `status` every other time
TICK_MAX_S = 5.0               # the loop looks again at least this often (a new instance, a changed setting)
LOCK_RETRY_S = 10.0            # a monitor standing by tries the lock again this often
LOCK_KEY = int.from_bytes(b"vox-mon\x01", "big")    # the advisory lock's key: the same in every monitor, used by nothing else
BEAT_EVERY_S = 15              # monitor_state.last_cycle_at at least this often while every instance is idle (or there is none)
RETENTION_EVERY = timedelta(days=1)
TIMEZONES_MAX = 5              # usage figures for at most this many of an organization's site timezones
EMERGENCY_LOOKBACK = timedelta(days=1)        # 911 records of calls that ended this recently are looked at: a call made while this monitor was
                                              # stopped, or could not read the engine, is told once it can (late, with its own time)
EMERGENCY_SAME_CALL_S = 60     # until a live channel's id is proven to be its record's id (STEP5-PLAN §5): same extension, start this close
EMERGENCY_REMEMBER = timedelta(days=1, minutes=30)     # a record is matched against 911 problems open, or closed this recently (EMERGENCY_LOOKBACK
                                              # and more: a record is read for that long after its call ended, however long the call was)
OUTBOUND_LOOKBACK = timedelta(hours=1)        # the last 3 outbound calls are judged within this, as dashboard._trunk does
CDR_ROWS_MAX = 200
# What dashboard.is_emergency reads of a record, as SQL: the number dialed, its digits and stars
DIALED_SQL = "regexp_replace(coalesce(nullif(destination_number, ''), caller_destination, ''), '[^0-9*]', '', 'g')"
CALL_ENDED = "call ended"
SECOND_WAY_FOR = timedelta(hours=1)           # staff's problem of a 911 call that went the second way stays open this long: told, and nothing puts it right
HEARTBEAT_FILE = os.environ.get("MONITOR_HEARTBEAT_FILE", "/tmp/monitor.ok")   # the container healthcheck reads its age
AGENT_SLOW_S = 5.0             # an agent read that failed after this long failed slowly (no answer; its 500 after a hung engine's wait)
AGENT_SLOW_MAX = 2             # this many slow failures in a row end the round's reads of the agent
UNREACHABLE = (httpx.ConnectError, httpx.ConnectTimeout, NoAgentError)   # the agent could not be reached at all: one is enough
NEVER = datetime.min.replace(tzinfo=timezone.utc)

Connector = Callable[[PbxInstance], ContextManager[Tuple[Engine, ReadAgent]]]
Clock = Callable[[], datetime]


def error_name(e: BaseException) -> str:
    """What is stored of a failed read: the exception's type name, never its message (which may hold an address or a URL), with vox-agent's
    HTTP status when it answered ("AgentError 404": an operation or a domain this engine does not allow)."""
    code = e.code if isinstance(e, AgentError) else None
    return (f"{type(e).__name__} {code}" if isinstance(code, int) else type(e).__name__)[:80]


class RoundAgent:
    """An instance's agent for one round. Instances are read one after another, so a failing agent must not cost a wait for every phone
    system: once it cannot be reached (its connection refused or not made within 5 s, or no agent), or once AGENT_SLOW_MAX reads in a row
    failed slowly (each after AGENT_SLOW_S or more: no answer within the 10 s deadline, or the agent's own 500 after a hung FreeSWITCH's
    7 s wait), the round's other reads are not made and fail at once as the last one did. An answer, or a failure quicker than that, starts
    the count again, so an agent that answers `live` but not `status` is still read (STEP5-PLAN WP1, an agent that answers half)."""

    def __init__(self, agent: ReadAgent, clock: Callable[[], datetime]) -> None:
        self.agent, self.clock = agent, clock
        self.gone: Optional[BaseException] = None
        self.slow = 0

    def status(self) -> Dict[str, Any]:
        return self._ask(self.agent.status)

    def live(self, domain_name: str) -> Dict[str, Any]:
        return self._ask(lambda: self.agent.live(domain_name))

    def _ask(self, read: Callable[[], Dict[str, Any]]) -> Dict[str, Any]:
        if self.gone is not None:
            raise self.gone
        started = self.clock()
        try:
            answer = read()
        except UNREACHABLE as e:
            self.gone = e
            raise
        except Exception as e:  # noqa: BLE001 - the caller makes it a failed read
            self.slow = self.slow + 1 if _age(self.clock(), started) >= AGENT_SLOW_S else 0
            if self.slow >= AGENT_SLOW_MAX:
                self.gone = e
            raise
        self.slow = 0
        return answer


class RoundEngine:
    """An instance's engine database for one round, as `Engine.connect()`: once a connection could not be opened (refused, timed out, or
    the monitor's one connection to it still held: service.EngineBusy), or was lost, cut or ran past the engine's statement limit
    (OperationalError), the round's other reads of it are not made and fail at once as that one did. A failure inside a connection that
    leaves it working (a query that one domain's data breaks) ends only that read."""

    def __init__(self, eng: Engine) -> None:
        self.eng = eng
        self.gone: Optional[BaseException] = None

    @contextlib.contextmanager
    def connect(self) -> Iterator[Connection]:
        if self.gone is not None:
            raise self.gone
        opened = False
        try:
            with self.eng.connect() as c:
                opened = True
                yield c
        except Exception as e:  # noqa: BLE001 - noted, then the caller's
            if not opened or isinstance(e, OperationalError):
                self.gone = e
            raise


def _iso(t: Optional[datetime]) -> Optional[str]:
    return t.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ") if t is not None else None


def _age(now: datetime, t: datetime) -> float:
    return (now - t).total_seconds()


# ---- reading an engine ----

def read_status(agent: ReadAgent, now: datetime) -> rules.StatusRead:
    """vox-agent's `status`, as the rules take it. Answered only when the agent answered, or answered that the engine failed (its own 500:
    agent.engine_failure); anything else (no answer, a refusal, a proxy's page, no agent) is unanswered (STEP5-PLAN WP3 as built)."""
    try:
        answer = agent.status()
    except Exception as e:  # noqa: BLE001 - every failure is a read that failed
        kind = engine_failure(e)
        return rules.StatusRead.failed(now, kind or error_name(e), answered=kind is not None)
    if not isinstance(answer, Mapping):
        return rules.StatusRead.failed(now, "AgentError 200")
    return rules.StatusRead.from_answer(now, answer)


def read_live(agent: ReadAgent, domain_name: str, now: datetime) -> rules.LiveRead:
    """vox-agent's `live` for one domain: its registrations, channels and gateways (each entry an object; anything else is dropped)."""
    try:
        answer = agent.live(domain_name)
    except Exception as e:  # noqa: BLE001
        return rules.LiveRead(now, None, error_name(e))
    if not isinstance(answer, Mapping):
        return rules.LiveRead(now, None, "AgentError 200")
    return rules.LiveRead(now, {k: [x for x in (answer.get(k) or []) if isinstance(x, Mapping)]
                                for k in ("registrations", "channels", "gateways")})


def gateway_ids(instance: PbxInstance) -> Dict[str, str]:
    """The instance's carrier gateways: key -> their id on the engine (the name vox-agent lists them by), as service.target makes them."""
    out = {u["key"]: upstreams.gateway_uuid(str(instance.id), u["key"]) for u in instance.upstreams or [] if u.get("key")}
    out.update({k: str(v) for k, v in (instance.own_gateways or {}).items()})
    return out


def active_calls(answer: Mapping[str, Any]) -> int:
    """Calls in progress in the domain: its channels grouped by call."""
    return len({c.get("call") or c.get("uuid") for c in answer.get("channels") or []})


def trunk_channels(answer: Mapping[str, Any], settings_: MonitorSettings, agent_sends_profiles: bool) -> Optional[Dict[str, int]]:
    """Channels in use per trunk key: legs on a profile that `trunk_profiles` maps to a trunk (§3.10; `sofia/htc/...` on CT 600). Null
    while not known: no trunk profiles set, or an agent older than 0.3.0 (its channels carry no `profile`)."""
    trunks = dict(settings_.trunk_profiles)
    channels = list(answer.get("channels") or [])
    if not trunks or (not all("profile" in c for c in channels) if channels else not agent_sends_profiles):
        return None
    out = {k: 0 for k in sorted(set(trunks.values()))}
    for c in channels:
        key = trunks.get(c.get("profile") or "")
        if key:
            out[key] += 1
    return out


def registrations(answer: Mapping[str, Any], settings_: MonitorSettings, system: rules.System) -> Dict[str, Dict[str, Any]]:
    """The PhotonConsole feed's per-extension registration figures from one `live` read (`system_status.registrations`, WP10's source):
    {extension: {registered, fixed, soft, app}} for every extension with a registration, by PhotonConsole's rule
    (contract/console-feed/figures.py `registration`): registered when some registration, of any class, answers FreeSWITCH's pings
    (vox-agent lists registered contacts only, and `reachable` is the raw ping-status "Reachable"), with the counts by class (fixed: desk,
    door and unrecognized User-Agents, decision 6)."""
    doors = {x.extension for x in system.endpoints if x.kind == "door"}
    out: Dict[str, Dict[str, Any]] = {}
    for reg in answer.get("registrations") or []:
        ext = str(reg.get("extension") or "")
        if not ext:
            continue
        cls = classify.classify_registration(reg, settings_, doors)
        row = out.setdefault(ext, {"registered": False, "fixed": 0, "soft": 0, "app": 0})
        row["registered"] = row["registered"] or reg.get("reachable") is True
        row[cls if cls in ("soft", "app") else "fixed"] += 1
    return out


def carrier_state(snap: rules.Snapshot, system: rules.System) -> Optional[Dict[str, Any]]:
    """The organization's carrier gateways as the rules last judged them (two reads to go down): {state: up | some_down | down, since}.
    Null while none of them has been read."""
    gws = [snap.gateways[g] for g in sorted(system.carrier_gateways) if g in snap.gateways]
    if not gws:
        return None
    down = [g for g in gws if g.down]
    if down:
        since = [g.since for g in down if g.since is not None]
        return {"state": "down" if len(down) == len(gws) else "some_down", "since": _iso(min(since)) if since else None}
    since = [g.since for g in gws if g.since is not None]
    return {"state": "up", "since": _iso(max(since)) if since else None}


def outbound_failing(rows: Sequence[Mapping[str, Any]], now: datetime) -> bool:
    """dashboard._trunk's test: the last 3 outbound calls of the last hour (911 and 933 aside) all failed with carrier causes."""
    hour_ago = int((now - OUTBOUND_LOOKBACK).timestamp())
    recent = sorted((r for r in rows if dashboard.kind_of(r) == "outbound" and not dashboard.is_emergency(r)
                     and dashboard._int(r.get("start_epoch")) >= hour_ago), key=lambda r: dashboard._int(r.get("start_epoch")))
    last3 = recent[-3:]
    return len(last3) == 3 and all((r.get("hangup_cause") or "") in dashboard.TRUNK_TROUBLE for r in last3)


# ---- 911 and 933 (§3.7 `emergency_call`) ----

@dataclass(frozen=True)
class EmergencyCall:
    subject: str                       # call:<a-leg uuid> (a live call's `call`, a record's xml_cdr_uuid)
    dialed: str                        # 911 | 933
    extension: Optional[str]
    started: Optional[datetime]
    source: str                        # live | record
    result: Optional[str] = None       # answered | not_connected, from the call's record only; None: not known
    second: Optional[ways911.Ways] = None    # the first carrier did not take it, so it went out the second way (docs/911-SECOND-WAY-OUT.md)
    hung_up: bool = False              # the caller hung up before anybody answered (the record's cause)


RESULT_WORDS = {"answered": " The call was answered.", "not_connected": " The call did not connect."}
SECOND_WORDS = {None: " The first carrier did not take the call, so it went out the second way.",
                "answered": " The first carrier did not take the call; it went out the second way and was answered.",
                "not_connected": " Neither the first carrier nor the second took the call: nobody answered it."}
HUNG_UP_WORDS = " The first carrier did not take the call. The caller hung up before anybody answered the second way."


def _on_second(legs: Sequence[Mapping[str, Any]], ways: Optional[ways911.Ways], profiles: Mapping[str, str]) -> bool:
    """Whether a call in progress is on its second way: one of its legs goes out on that gateway's SIP profile. Where both gateways share a profile the
    legs do not tell, and the call's record does, once it ended."""
    first, second = [profiles.get(g) for g in ways.gateways] if ways else (None, None)
    return bool(second and first != second and any(c.get("direction") == "outbound" and c.get("profile") == second for c in legs))


def live_emergency_calls(answer: Mapping[str, Any], sh: dashboard.Shape, ways: Mapping[str, ways911.Ways] = MappingProxyType({})) -> List[EmergencyCall]:
    """Calls in progress in which a leg dialed 911 or 933 (with an outside line's 8 or 9 too): one per call."""
    profiles = {str(g.get("gateway")): str(g.get("profile") or "") for g in answer.get("gateways") or []}
    calls: Dict[str, List[Mapping[str, Any]]] = {}
    for c in answer.get("channels") or []:
        calls.setdefault(str(c.get("call") or c.get("uuid") or ""), []).append(c)
    out = []
    for call, legs in sorted(calls.items()):
        dialed = next((d for c in legs for d in [dashboard.emergency_code(c.get("dest"))] if d), None)
        if not call or dialed is None:
            continue
        ext = next((x for c in legs for x in (c.get("presence"), c.get("cid_num")) if x in sh.ext_name), None)
        created = [dashboard._int(c.get("created")) for c in legs if dashboard._int(c.get("created"))]
        out.append(EmergencyCall(f"call:{call}", dialed, ext, datetime.fromtimestamp(min(created), timezone.utc) if created else None,
                                 "live", second=ways[ext] if _on_second(legs, ways.get(ext or ""), profiles) else None))
    return out


def recorded_emergency_calls(rows: Iterable[Mapping[str, Any]], now: datetime, ways: Mapping[str, ways911.Ways] = MappingProxyType({})) -> List[EmergencyCall]:
    """Call records of 911 and 933 calls (dashboard.is_emergency) whose record arrived (the call ended) within EMERGENCY_LOOKBACK."""
    since = int((now - EMERGENCY_LOOKBACK).timestamp())
    out = []
    for r in rows:
        if not dashboard.is_emergency(r):
            continue
        ended = dashboard._int(r.get("end_epoch")) or dashboard._int(r.get("start_epoch"))
        if ended < since:
            continue
        start = dashboard._int(r.get("start_epoch"))
        # (`billsec` is whole seconds: a call answered and gone within one has 0 of them, and its answer's time)
        result = ("answered" if dashboard._int(r.get("billsec")) > 0 or dashboard._int(r.get("answer_epoch")) > 0
                  else "not_connected" if r.get("hangup_cause") else None)
        out.append(EmergencyCall(f"call:{r['id']}", dashboard.emergency_code(r.get("destination_number") or r.get("caller_destination")) or "911",
                                 r.get("extension") or None, datetime.fromtimestamp(start, timezone.utc) if start else None, "record", result,
                                 ways.get(r.get("extension") or "") if ways911.went(ways.get(r.get("extension") or ""), r) == ways911.SECOND else None,
                                 result == "not_connected" and r.get("hangup_cause") == "ORIGINATOR_CANCEL"))
    return out


def _caller(call: EmergencyCall, system: rules.System, sh: dashboard.Shape) -> Tuple[str, Optional[str]]:
    """Who called, in words ("Ada Front (100) at Main office"), and their site's id when known."""
    ext = call.extension
    who = f"{sh.ext_name[ext]} ({ext})" if ext in sh.ext_name else f"extension {ext}" if ext else "a phone"
    site = sh.ext_site.get(ext or "")
    return who + (f" at {system.site_names[site]}" if site in system.site_names else ""), site


CHECK_WORDS = " (933 is the 911 address check.)"


def emergency_want(call: EmergencyCall, system: rules.System, sh: dashboard.Shape, iid: str) -> rules.Want:
    """The problem a 911 or 933 call opens: the organization's, at the caller's site when the extension is known. Plain words; never
    described as a Kari's Law notification; never a caller's number; and whether it was answered only when the call's record says."""
    who, site = _caller(call, system, sh)
    result = RESULT_WORDS.get(call.result or "", "") if call.second is None else HUNG_UP_WORDS if call.hung_up else SECOND_WORDS[call.result]
    words = f"{call.dialed} was called from {who}.{result}" + (CHECK_WORDS if call.dialed == "933" else "")
    return rules.Want("emergency_call", call.subject, words, call.started, tenant_id=system.tenant_id, site_id=site, instance_id=iid,
                      data={"dialed": call.dialed, "extension": call.extension, "phone_system": system.id, "source": call.source,
                            **({"result": call.result} if call.result else {}), **({"way": ways911.SECOND} if call.second else {})})


def second_way_want(call: EmergencyCall, system: rules.System, sh: dashboard.Shape, iid: str) -> rules.Want:
    """Staff's own problem for a 911 or 933 call the first carrier did not take: told at once, with the carriers' names, and once more should the
    second not take it either (a subject of its own). What is said is only what the engine saw."""
    assert call.second is not None
    a, b = call.second.carriers
    who, site = _caller(call, system, sh)
    neither = call.result == "not_connected" and not call.hung_up
    if neither:
        words = (f"{call.dialed} was called from {who}, and neither {a} nor {b} took the call: nobody answered it. Call there now. Until this is put right, 911 from "
                 "there may not go through: tell them to use a cell phone.")
    else:
        then = (f"The caller hung up before {b} answered: check on them." if call.hung_up else f"It went out the second way, through {b}"
                + (", and was answered." if call.result else "; whether it is answered shows when it ends."))
        words = f"{call.dialed} was called from {who}, and {a} did not take the call. {then} Find out what is wrong with {a} now: until then 911 there depends on {b} alone."
    return rules.Want("emergency_second_way", f"{'neither' if neither else 'second'}:{call.subject.partition(':')[2]}", words + (CHECK_WORDS if call.dialed == "933" else ""),
                      call.started, tenant_id=system.tenant_id, site_id=site, instance_id=iid,
                      data={"dialed": call.dialed, "extension": call.extension, "phone_system": system.id, "carriers": [a, b],
                            **({"result": call.result} if call.result else {})})


def same_call(p: Any, call: EmergencyCall, system_id: str) -> bool:
    """A record of a call already told from `live`: the same subject, or (until a channel's id is proven to be its record's) the same phone
    system and extension with starts within EMERGENCY_SAME_CALL_S."""
    if p.subject == call.subject:
        return True
    data = p.data or {}
    return (data.get("phone_system") == system_id and call.extension is not None and data.get("extension") == call.extension
            and p.since is not None and call.started is not None and abs(_age(p.since, call.started)) <= EMERGENCY_SAME_CALL_S)


# ---- what one round of an instance works with ----

@dataclass(frozen=True)
class Placed:
    """A published phone system on the instance, as this round reads it."""
    system: rules.System
    domain_name: str
    domain_uuid: str
    shape: dashboard.Shape
    doc: Document
    timezones: Tuple[str, ...]
    held: Mapping[str, str]                   # the organization's numbers: ten digits -> carrier
    ways: Mapping[str, ways911.Ways] = field(default_factory=dict)    # extension -> its two ways, where 911 has a second one


@dataclass
class Round:
    instance: PbxInstance
    settings: MonitorSettings
    placed: List[Placed]
    snapshot: rules.Snapshot
    gateways: Dict[str, str]                  # key -> gateway id
    recent_emergency: List[MonitorProblem]    # emergency_call problems open, or closed within EMERGENCY_REMEMBER
    recent_second: List[MonitorProblem]       # and emergency_second_way ones
    agent_sends_profiles: bool


@dataclass
class Due:
    """When each kind of read was last made for one instance (this process's memory: a restart reads everything at once)."""
    status: Optional[datetime] = None
    live: Optional[datetime] = None
    calls: Optional[datetime] = None
    usage: Optional[datetime] = None
    outbound_failing: Dict[str, Optional[bool]] = field(default_factory=dict)   # phone system -> from the last call records read
    usage_last: Dict[str, Tuple[bool, datetime]] = field(default_factory=dict)   # phone system -> its last usage read: (failed, when)
    failing: bool = False                     # its latest round raised (cleared by one that completes): no idle heartbeat meanwhile


def _is_due(last: Optional[datetime], every: float, now: datetime) -> bool:
    return last is None or now < last or _age(now, last) >= every - SLACK_S


def _next(last: Optional[datetime], every: float, now: datetime) -> float:
    return 0.0 if last is None or now < last else max(0.0, every - SLACK_S - _age(now, last))


def site_timezones(doc: Document, sites: Mapping[str, Site]) -> Tuple[str, ...]:
    """The organization's site timezones for the usage figures: the published document's sites first, in its order, then the others; each
    once, only real ones, at most TIMEZONES_MAX."""
    order = [sites[k] for k in doc.sites if k in sites] + [s for k, s in sorted(sites.items()) if k not in doc.sites]
    out: List[str] = []
    for s in order:
        tz = s.timezone or "UTC"
        if tz in out or s.status != "active":
            continue
        try:
            ZoneInfo(tz)
        except (ZoneInfoNotFoundError, ValueError):
            continue
        out.append(tz)
    return tuple(out[:TIMEZONES_MAX])


def second_ways(doc: Document, first: str, gateways: Mapping[str, str], site_names: Mapping[str, str]) -> Tuple[rules.EmergencyLine, ...]:
    """Every 911 line of a phone system in which some have a second way out, as the rules read them: its name, and the gateways it can go through."""
    out, seconds = [], ways911.seconds(doc)
    for ln in emergency_lines(doc):
        keys = (first, *((carrier_of(seconds[ln.number].carrier).gateway,) if ln.number in seconds else ()))
        out.append(rules.EmergencyLine(ln.name or site_names.get(ln.site, "a site"), tuple(gateways[k] for k in keys if gateways.get(k))))
    return tuple(out)


class Collector:
    """The monitor's work for every instance: `run_once` is one pass, reading what is due. `sessions` is PhotonVox's own database as the
    system; `connect` reaches an engine as the monitor does (service.connect_monitor); `clock` gives the time (a fake one in tests)."""

    def __init__(self, sessions: Callable[[], Session] = SystemSession, connect: Connector = service.connect_monitor,
                 clock: Clock = utcnow, outbox: Optional[Any] = None) -> None:
        self.sessions, self.connect, self.clock = sessions, connect, clock
        self.outbox = outbox            # app/monitor/outbox.Outbox: the alerts' sweep after each pass (WP7); None: no alerts
        self.due: Dict[str, Due] = {}
        self.docs: Dict[Tuple[str, int], Document] = {}
        self.beat_at: Optional[datetime] = None
        self.retention_at: Optional[datetime] = None
        self.host = socket.gethostname()[:120]

    # ---- one pass ----

    def run_once(self) -> float:
        """Every instance's due reads, one instance after another; then the heartbeat and the daily clean-up. Returns the seconds until
        something is due again (at most TICK_MAX_S)."""
        with self.sessions() as db:
            instances = db.execute(select(PbxInstance).where(PbxInstance.role.in_(ACTIVE_ROLES)).order_by(PbxInstance.name)).scalars().all()
        ran = 0
        for inst in instances:
            d = self.due.setdefault(str(inst.id), Due())
            try:
                done = self.collect(inst)
            except Exception:  # noqa: BLE001 - one instance's failure never stops the others
                d.failing = True
                log.exception("monitor: the round of instance %s failed", inst.name)
                continue
            if done:
                ran += 1
                d.failing = False
        now = self.clock()
        # The heartbeat says the monitor is collecting: after a pass in which a round stored what the rules decided, or, with nothing due
        # (or no instance at all), every BEAT_EVERY_S, but only while no instance's latest such round failed. So a monitor whose every
        # round fails writes nothing (its reads are marked done before they are made, so the passes between failed rounds are idle ones,
        # and a round of the usage figures alone proves nothing), and the worker's watchdog tells staff once it lasts; one instance failing
        # beside others that complete is the watchdog's per-engine look (collected_at).
        failing = any(self.due[str(i.id)].failing for i in instances)
        if ran or (not failing and (self.beat_at is None or _age(now, self.beat_at) >= BEAT_EVERY_S)):
            self._beat(now)
        if self.retention_at is None or now - self.retention_at >= RETENTION_EVERY:
            self.retention_at = now
            self._retention(now)
        if self.outbox is not None:
            # The alerts' sweep: it records what is due and never sends (the outbox's own thread does), so mail never delays collection.
            self.outbox.maybe_sweep(now)
        waits = [TICK_MAX_S]
        for inst in instances:
            d = self.due.get(str(inst.id), Due())
            every = MonitorSettings.from_json(inst.monitor).live_every_s
            waits += [_next(d.live, every, now), _next(d.status, STATUS_EVERY_S, now)]
        return min(waits)

    def collect(self, inst: PbxInstance) -> int:
        """One instance's round: whatever reads are due. Returns 1 when it stored a round of the rules or the call records, else 0 (nothing
        was due, or only the usage figures, which say nothing of whether phones and problems are being kept: the heartbeat's test)."""
        now = self.clock()
        iid = str(inst.id)
        d = self.due.setdefault(iid, Due())
        settings_ = MonitorSettings.from_json(inst.monitor)
        want_status = _is_due(d.status, STATUS_EVERY_S, now)
        want_live = _is_due(d.live, settings_.live_every_s, now)
        want_calls = _is_due(d.calls, EMERGENCY_EVERY_S, now)
        want_usage = _is_due(d.usage, USAGE_EVERY_S, now)
        if not (want_status or want_live or want_calls or want_usage):
            return 0
        for name, wanted in (("status", want_status), ("live", want_live), ("calls", want_calls), ("usage", want_usage)):
            if wanted:
                setattr(d, name, now)
        with self.sessions() as db:
            r = self._load(db, inst, settings_, now)
        with self.connect(inst) as (engine, agent_):
            # The agent first, then the engine's database: never the agent inside a database connection. Each stops early for the round
            # once it is failing (RoundAgent, RoundEngine), so a dark engine never holds the other instances up for each phone system.
            agent, eng = RoundAgent(agent_, self.clock), RoundEngine(engine)
            status = read_status(agent, now) if want_status else None
            lives = {p.system.id: read_live(agent, p.domain_name, now) for p in r.placed} if want_live else {}
            calls = self._read_calls(eng, r, now) if want_calls else None
            if calls is not None:
                d.outbound_failing.update({k: outbound_failing(v, now) for k, v in calls.items()})
            if status is not None and status.answered and status.error is None:
                r.agent_sends_profiles = status.operations is not None
            cycle = None
            if status is not None or lives:
                systems = [replace(p.system, outbound_failing=d.outbound_failing.get(p.system.id)) for p in r.placed]
                g = r.gateways
                emergency = g.get(inst.emergency_upstream or "")
                cycle = store.with_problem_ids(rules.cycle(r.snapshot, systems, now, settings_, status, lives,
                                                           {gid: key for key, gid in g.items()}, emergency))
            stored = cycle is not None or calls is not None
            if stored:
                self._store_round(r, cycle, status, lives, calls, now)
            if want_usage:
                self._usage(eng, r, d, now)
        return 1 if stored else 0

    # ---- reading PhotonVox's own database ----

    def _doc(self, db: Session, ps: PhoneSystem) -> Optional[Document]:
        key = (str(ps.id), int(ps.published_version or 0))
        if key not in self.docs:
            v = db.execute(select(PhoneSystemVersion).where(PhoneSystemVersion.phone_system_id == ps.id,
                                                            PhoneSystemVersion.number == ps.published_version)).scalar_one_or_none()
            if v is None:
                return None
            self.docs = {k: x for k, x in self.docs.items() if k[0] != key[0]}     # an older version of it is no longer wanted
            self.docs[key] = Document.model_validate(v.document)
        return self.docs[key]

    def _load(self, db: Session, inst: PbxInstance, settings_: MonitorSettings, now: datetime) -> Round:
        iid = str(inst.id)
        pss = db.execute(select(PhoneSystem).where(PhoneSystem.instance_id == inst.id).order_by(PhoneSystem.id)).scalars().all()
        ids = [ps.id for ps in pss]
        expects = db.execute(select(EndpointSetting).where(EndpointSetting.phone_system_id.in_(ids))).scalars().all() if ids else []
        g = gateway_ids(inst)
        carrier = frozenset(g[k] for ks in (inst.routing or {}).values() for k in ks or [] if k in g)
        placed: List[Placed] = []
        for ps in pss:
            if ps.published_version is None:
                continue
            doc = self._doc(db, ps)
            if doc is None:
                log.warning("monitor: phone system %s has no version %s: not read", ps.id, ps.published_version)
                continue
            sites = {str(s.id): s for s in db.execute(select(Site).where(Site.tenant_id == ps.tenant_id)).scalars()}
            held = {usage.digits10(n): c for n, c in db.execute(select(HeldNumber.number, HeldNumber.carrier)
                                                                  .where(HeldNumber.tenant_id == ps.tenant_id))}
            names = {k: sites[k].name for k in doc.sites if k in sites}
            # 911's first gateway is the version's own where it was published on a carrier's routes; the two ways only where some line has a second one.
            own = (db.execute(select(PhoneSystemVersion.carrier).where(PhoneSystemVersion.phone_system_id == ps.id,
                                                                       PhoneSystemVersion.number == ps.published_version)).scalar() or {}).get("emergency_gateway")
            ways = ways911.by_extension(doc, own or inst.emergency_upstream or "", g)
            system = rules.System(str(ps.id), str(ps.tenant_id), rules.expected_endpoints(str(ps.id), str(ps.tenant_id), doc),
                                  store.expects_of(str(ps.id), expects), names, carrier, emergency_gateway=g.get(own or ""),
                                  emergency_lines=second_ways(doc, own or inst.emergency_upstream or "", g, names) if ways else ())
            placed.append(Placed(system, ps.domain_name, str(ps.domain_uuid), dashboard.shape(doc), doc, site_timezones(doc, sites), held, ways))
        health = db.get(InstanceHealth, inst.id)
        systems = db.execute(select(SystemStatus).where(SystemStatus.phone_system_id.in_(ids))).scalars().all() if ids else []
        endpoints = db.execute(select(EndpointStatus).where(EndpointStatus.phone_system_id.in_(ids),
                                                            EndpointStatus.state != "removed")).scalars().all() if ids else []
        problems = db.execute(select(MonitorProblem).where(MonitorProblem.instance_id == inst.id,
                                                           MonitorProblem.closed_at.is_(None))).scalars().all()
        # Open, or closed recently: a call's record is read until a day after the call ended, and a call seen in `live` closes its
        # problem when it ends, however long ago that problem opened (a 40-minute call to 911 is told once).
        recent = db.execute(select(MonitorProblem).where(
            MonitorProblem.instance_id == inst.id, MonitorProblem.kind.in_(("emergency_call", "emergency_second_way")),
            or_(MonitorProblem.closed_at.is_(None), MonitorProblem.closed_at >= now - EMERGENCY_REMEMBER))).scalars().all()
        snap = store.load(iid, health.rules_state if health is not None else None, systems, endpoints, problems)
        return Round(inst, settings_, placed, snap, g, [p for p in recent if p.kind == "emergency_call"], [p for p in recent if p.kind != "emergency_call"],
                     health is not None and health.operations is not None)

    # ---- reading the engine's database (a few short reads per connection, never the agent inside one) ----

    def _read_calls(self, eng: RoundEngine, r: Round, now: datetime) -> Optional[Dict[str, List[Dict[str, Any]]]]:
        """The outbound a-legs of the last hour, and the 911 and 933 calls that ended in the last day, per phone system (dashboard.records: not the
        publisher's check calls, a page as the internal call it is). The 911 calls first, so a flood of other calls never pushes one past
        CDR_ROWS_MAX. None when the engine's database could not be read."""
        if not r.placed:
            return {}
        hour, recent = int((now - OUTBOUND_LOOKBACK).timestamp()), int((now - EMERGENCY_LOOKBACK).timestamp())
        out: Dict[str, List[Dict[str, Any]]] = {}
        try:
            with eng.connect() as c:
                for p in r.placed:
                    rows = c.execute(text(
                        "select xml_cdr_uuid::text as id, direction, caller_id_number, caller_destination, destination_number, start_epoch, "
                        "answer_epoch, end_epoch, billsec, hangup_cause, (select e.extension from v_extensions e where e.extension_uuid = x.extension_uuid "
                        f"limit 1) as extension{', last_app, last_arg' if p.ways else ''} from v_xml_cdr x where domain_uuid = :d and coalesce(leg, 'a') = 'a' and direction = 'outbound' "
                        f"and (start_epoch >= :hour or (end_epoch >= :recent and {DIALED_SQL} ~ :emergency)) "
                        f"order by {DIALED_SQL} ~ :emergency desc, start_epoch desc limit :n"),
                        {"d": p.domain_uuid, "hour": hour, "recent": recent, "n": CDR_ROWS_MAX, "emergency": dashboard.EMERGENCY.pattern}).mappings()
                    out[p.system.id] = [dict(x) for x in dashboard.records(p.doc, [dict(x) for x in rows])]
        except Exception as e:  # noqa: BLE001 - its 911 records and outbound calls wait for the next read
            log.warning("monitor: the call records of %s were not read: %s", r.instance.name, error_name(e))
            return None
        return out

    def _usage(self, eng: RoundEngine, r: Round, d: Due, now: datetime) -> None:
        """The usage figures of each phone system on the instance, one connection each (a few short reads), stored as they come. Once the
        engine's database fails for the round (RoundEngine), the rest are stored as that failure without a read. Those whose last read
        failed go last, and the longest unread first, so one whose read always fails (a big domain past the engine's statement limit)
        never keeps the others from theirs."""
        trunks = [usage.Trunk(k, gid) for k, gid in sorted(r.gateways.items())]
        d.usage_last = {k: v for k, v in d.usage_last.items() if k in {p.system.id for p in r.placed}}
        for p in sorted(r.placed, key=lambda p: (d.usage_last.get(p.system.id, (False, NEVER)), p.system.id)):
            read = eng.gone is None
            try:
                with eng.connect() as c:
                    figures = usage.figures(c, p.domain_uuid, now, p.timezones, trunks, p.held)
                cols: Dict[str, Any] = {"usage": figures, "usage_at": now, "usage_error": None}
            except Exception as e:  # noqa: BLE001 - kept: the figures read last time, with this failure beside them
                if read:
                    log.warning("monitor: the usage figures of %s were not read: %s", p.domain_name, error_name(e))
                cols = {"usage_error": error_name(e)}
            if read:
                d.usage_last[p.system.id] = ("usage_at" not in cols, now)
            with self.sessions() as db:
                self._upsert(db, SystemStatus, {"phone_system_id": uuid.UUID(p.system.id), "tenant_id": uuid.UUID(p.system.tenant_id), **cols},
                             "phone_system_id")
                if "usage_at" in cols:
                    self._upsert(db, MonitorState, {"id": 1, "last_usage_at": now, "host": self.host}, "id")
                db.commit()

    # ---- storing a round ----

    @staticmethod
    def _upsert(db: Session, model: Any, values: Mapping[str, Any], key: str) -> None:
        stmt = pg_insert(model).values(**values)
        db.execute(stmt.on_conflict_do_update(index_elements=[key], set_={k: stmt.excluded[k] for k in values if k != key}))

    def _store_round(self, r: Round, c: Optional[rules.Cycle], status: Optional[rules.StatusRead], lives: Mapping[str, rules.LiveRead],
                     calls: Optional[Mapping[str, List[Dict[str, Any]]]], now: datetime) -> None:
        """Everything a round decided, in one transaction: the instance's health, each phone system's snapshot, the endpoints, the events
        and the problems the rules own (written as store says: an insert for each one opened, an update of only the rules' columns for
        the others), and the 911 and 933 problems."""
        iid = str(r.instance.id)
        with self.sessions() as db:
            if c is not None:
                snap = c.snapshot
                self._upsert(db, InstanceHealth, store.health_columns(snap, now), "instance_id")
                if status is not None and status.answered and status.error is None:
                    reported = {k: v for k, v in (("agent", status.agent), ("freeswitch", status.freeswitch)) if v}
                    versions = {**(r.instance.versions or {}), **reported}
                    if versions != (r.instance.versions or {}):
                        db.execute(update(PbxInstance).where(PbxInstance.id == r.instance.id).values(versions=versions))
                for p in r.placed:
                    cols: Dict[str, Any] = {"phone_system_id": uuid.UUID(p.system.id), "tenant_id": uuid.UUID(p.system.tenant_id),
                                            "rules_state": store.system_state(snap, p.system.id), "carrier": carrier_state(snap, p.system)}
                    lr = lives.get(p.system.id)
                    if lr is not None:
                        ok = lr.answer is not None
                        cols.update(live_at=now, live_ok=ok, live_error=lr.error,
                                    active_calls=active_calls(lr.answer) if ok else None,
                                    trunk_channels=trunk_channels(lr.answer, r.settings, r.agent_sends_profiles) if ok else None,
                                    registrations=registrations(lr.answer, r.settings, p.system) if ok else None)
                    self._upsert(db, SystemStatus, cols, "phone_system_id")
                if snap.endpoints:
                    rows = [{**store.endpoint_columns(e), "updated_at": now} for e in snap.endpoints.values()]
                    stmt = pg_insert(EndpointStatus).values(rows)
                    db.execute(stmt.on_conflict_do_update(index_elements=["id"], set_={k: stmt.excluded[k] for k in rows[0] if k != "id"}))
                if c.events:
                    db.execute(pg_insert(StatusEvent).values([store.event_columns(ev) for ev in c.events]))
                t = c.tracked
                changed = [store.problem_updates(p) for p in t.kept + t.cleared + t.closed]
                if changed:
                    db.execute(update(MonitorProblem), changed)
                if t.opened:
                    db.execute(pg_insert(MonitorProblem).values([store.problem_columns(p) for p in t.opened]))
            self._store_emergency(db, r, lives, calls, now, iid)
            db.commit()

    def _store_emergency(self, db: Session, r: Round, lives: Mapping[str, rules.LiveRead],
                         calls: Optional[Mapping[str, List[Dict[str, Any]]]], now: datetime, iid: str) -> None:
        """911 and 933 calls (§3.7): a call seen in `live` opens its problem at once, kept while the call lasts and closed on the first read
        of its phone system that no longer shows it; a call found only in its record (shorter than a read) opens and closes at once. A call
        told from `live` learns from its record whether it was answered (its words say so from then on). Its own path, apart from the rules'
        cycle, which carries these problems through untouched."""
        if not lives and calls is None:
            return
        by_id = {p.system.id: p for p in r.placed}
        read = {k for k, lr in lives.items() if lr.answer is not None}
        wants: List[rules.Want] = []
        second: List[rules.Want] = []
        for k in sorted(read):
            p = by_id[k]
            for call in live_emergency_calls(lives[k].answer or {}, p.shape, p.ways):
                wants.append(emergency_want(call, p.system, p.shape, iid))
                second += [second_way_want(call, p.system, p.shape, iid)] if call.second else []
        open_now = [p for p in r.snapshot.problems if p.kind == "emergency_call"]
        frozen = {p.subject for p in open_now if (p.data or {}).get("phone_system") not in read}
        forced = {("emergency_call", p.subject): CALL_ENDED for p in open_now if p.subject not in frozen}
        t = rules.track(open_now, wants, now, frozen, forced)
        opened = [replace(p, id=str(uuid.uuid4())) for p in t.opened]
        changed = [store.problem_updates(p) for p in t.kept + t.cleared + t.closed]
        if changed:
            db.execute(update(MonitorProblem), changed)
        known: List[Any] = list(r.recent_emergency) + opened
        learned: Dict[Any, Dict[str, Any]] = {}
        for k, rows in sorted((calls or {}).items()):
            p = by_id.get(k)
            if p is None:
                continue
            for call in recorded_emergency_calls(rows, now, p.ways):
                w = emergency_want(call, p.system, p.shape, iid)
                second += [second_way_want(call, p.system, p.shape, iid)] if call.second else []
                told = next((x for x in known if same_call(x, call, k)), None)
                if told is not None:
                    # by its own id only: a second try within the minute is the same problem, and its record is not this call's
                    if call.result and told.subject == call.subject and not (told.data or {}).get("result"):
                        learned[told.id] = {"id": uuid.UUID(str(told.id)), "words": w.words,
                                            "data": {**told.data, "result": call.result, **({"way": ways911.SECOND} if call.second else {})}}
                    continue
                first = rules.track([], [w], now)
                [ended] = rules.track(first.opened, [], now, forced={("emergency_call", w.subject): CALL_ENDED}).closed
                ended = replace(ended, id=str(uuid.uuid4()))
                opened.append(ended)
                known.append(ended)
        if opened:
            db.execute(pg_insert(MonitorProblem).values([store.problem_columns(p) for p in opened]))
        if learned:
            db.execute(update(MonitorProblem), list(learned.values()))
        self._store_second(db, r, second, now)

    @staticmethod
    def _store_second(db: Session, r: Round, wants: Sequence[rules.Want], now: datetime) -> None:
        """Staff's problems of 911 calls that went the second way: one per call when it is seen there, live or in its record (which then says how it ended),
        and one more for a call neither carrier took. Put away SECOND_WAY_FOR later: a call can't be put right, and staff have been told."""
        known = {p.subject: p for p in r.recent_second}
        new: Dict[str, rules.Want] = {w.subject: w for w in wants if w.subject not in known}
        opened = [replace(p, id=str(uuid.uuid4())) for p in rules.track([], new.values(), now).opened]
        if opened:
            db.execute(pg_insert(MonitorProblem).values([store.problem_columns(p) for p in opened]))
        for w in wants:
            p = known.get(w.subject)
            if p is not None and w.data.get("result") and not (p.data or {}).get("result"):
                db.execute(update(MonitorProblem).where(MonitorProblem.id == p.id).values(words=w.words, data=dict(w.data)))
        over = [p.id for p in r.recent_second if p.closed_at is None and now - p.opened_at >= SECOND_WAY_FOR]
        if over:
            db.execute(update(MonitorProblem).where(MonitorProblem.id.in_(over)).values(cleared_at=now, closed_at=now, close_reason=CALL_ENDED))

    # ---- the heartbeat and the clean-up ----

    def _beat(self, now: datetime) -> None:
        self.beat_at = now
        with self.sessions() as db:
            self._upsert(db, MonitorState, {"id": 1, "last_cycle_at": now, "host": self.host}, "id")
            db.commit()

    def _retention(self, now: datetime) -> None:
        """status_event is kept EVENT_RETENTION_DAYS (§3.2); records of 911 and alert email as app/retention.py says (nothing deleted by default)."""
        try:
            with self.sessions() as db:
                gone = db.execute(delete(StatusEvent).where(StatusEvent.at < now - timedelta(days=EVENT_RETENTION_DAYS))).rowcount
                db.commit()
            if gone:
                log.info("monitor: %d state change(s) older than %d days removed", gone, EVENT_RETENTION_DAYS)
        except Exception:  # noqa: BLE001 - tried again tomorrow
            log.exception("monitor: the clean-up of old state changes failed")
        try:
            with self.sessions() as db:
                for kind, n in retention.run(db, now).items():
                    log.info("monitor: %d record(s) of %s past their period deleted", n, kind)
        except Exception:  # noqa: BLE001 - tried again tomorrow
            log.exception("monitor: the clean-up of 911 records and alert email failed")


class Lock:
    """One monitor at a time (decision 1): a session-level Postgres advisory lock on PhotonVox's own database, held on a connection of its
    own for as long as the process runs. The lock goes with the connection, so a monitor that stops frees it at once; a lost connection is
    noticed on the next look and the lock taken again if it is still free."""

    def __init__(self, url: Optional[str] = None, key: int = LOCK_KEY) -> None:
        self.engine = create_engine(url or settings.system_database_url or settings.database_url, poolclass=NullPool)
        self.key = key
        self.conn: Any = None

    def held(self) -> bool:
        """True while this process holds the lock (taking it when it is free), False while another monitor does or the database cannot be
        reached."""
        if self.conn is not None:
            try:
                self.conn.execute(text("select 1"))
                return True
            except Exception:  # noqa: BLE001 - the connection, and the lock with it, is gone
                log.warning("monitor: the lock's connection was lost")
                self._close()
        try:
            conn = self.engine.connect().execution_options(isolation_level="AUTOCOMMIT")
        except Exception as e:  # noqa: BLE001
            log.warning("monitor: PhotonVox's database cannot be reached for the lock: %s", error_name(e))
            return False
        try:
            got = bool(conn.execute(text("select pg_try_advisory_lock(:k)"), {"k": self.key}).scalar())
        except Exception:  # noqa: BLE001
            got = False
        if got:
            self.conn = conn
        else:
            conn.close()
        return got

    def _close(self) -> None:
        try:
            self.conn.close()
        except Exception:  # noqa: BLE001
            pass
        self.conn = None

    def release(self) -> None:
        if self.conn is not None:
            try:
                self.conn.execute(text("select pg_advisory_unlock(:k)"), {"k": self.key})
            except Exception:  # noqa: BLE001 - closing the connection frees it anyway
                pass
            self._close()


def step(lock: Lock, collector: Collector, state: Dict[str, Any], now: Callable[[], float] = time.monotonic) -> float:
    """One turn of the loop: collect when this monitor holds the lock, else stand by. Returns the seconds to wait."""
    outbox = getattr(collector, "outbox", None)
    if not lock.held():
        if outbox is not None:
            outbox.active.clear()                    # only the monitor that holds the lock sends the email
        if now() - state.get("told", float("-inf")) >= 60:
            state["told"] = now()
            log.info("monitor: another monitor holds the lock: standing by")
        return LOCK_RETRY_S
    if state.pop("told", None) is not None:
        log.info("monitor: the lock is ours: collecting")
    if outbox is not None:
        outbox.active.set()
    return collector.run_once()


def check_config() -> None:
    """The monitor refuses to start on an unsafe production configuration, as the API and the worker do, and in any environment on alert
    settings that cannot work (MONITOR_ALERTS=on with no Postmark token)."""
    problem = settings.production_safe()
    if problem:
        raise RuntimeError(f"Unsafe production configuration: {problem}")
    problem = settings.alerts_problem()
    if problem:
        raise RuntimeError(f"Unsafe alert configuration: {problem}")


def main() -> None:  # pragma: no cover - the loop around step(); tests drive step() and Collector.run_once()
    from app.monitor.outbox import Outbox
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    check_config()
    outbox = Outbox()
    outbox.start()                    # the sender's thread: it sends only while this monitor holds the lock (step)
    log.info("monitor: alerts %s", settings.monitor_alerts)
    lock, collector, state = Lock(), Collector(outbox=outbox), {}
    while True:
        wait = step(lock, collector, state)
        try:
            Path(HEARTBEAT_FILE).touch()
        except OSError:
            log.exception("could not write the heartbeat file")
        time.sleep(max(0.5, wait))
