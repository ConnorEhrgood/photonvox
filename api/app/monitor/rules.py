"""Monitoring's rules (docs/STEP5-PLAN.md §3.3–§3.8): what each read of an engine says about every phone, every site, the engine itself and
its carrier gateways, and which problems are open, each saying whose problem it is. Pure: no I/O and no clock (every function is given
`now`); the collector (app/monitor/collector.py, WP5) reads the engines and writes the snapshots around it. CRITICAL (tests/check_critical.py):
this decides what customers and Photon's staff are told.

The pieces, each tested with plain rows (tests/unit/test_monitor_*.py):
- `observe`: one read of one extension's registrations -> up, up_unverified, unreachable or absent.
- `step`: an endpoint's state machine (never_seen, working, working_unverified, offline, unknown, removed), with the two-read rule.
- `instance_step`, `own_event`, `gateway_step`: the engine's own health and its trouble, the moments its readings cannot be trusted, its
  carrier gateways. `infer`: PhotonVox's inferences, which hold only the sites taking part.
- `site_verdict`: every phone at a site offline together is one site problem, not one per phone.
- `phone_verdict`: the engine and (from Step 4) GDMS read together, in plain words.
- `track`: which problems open, stay, clear and close. `cycle`: all of it for one instance and one round of reads.
- `actions_for`: what the pane may offer on an extension.

Who is told what (decision 7): customers (through their partner) only what the engine itself reports; PhotonVox being unable to see an
engine is Photon's own problem. An engine reports itself in trouble with 2 broken `status` reads, or by restarting again within
ENGINE_GRACE_S of its last restart. Its trouble lasts until it has read well for ENGINE_GRACE_S with no restart; silence does not end it.
Staff are told at once; customers once the trouble has lasted ENGINE_GRACE_S while the engine still reads broken (silence after its own word
counts as broken), so a short breakage that a restart fixes (2026-12-11) stays a staff problem while the pane shows the phones as unknown.
What PhotonVox only infers (registrations collapsing across sites, sites of two organizations dropping together) holds only the sites taking
part, each for at most ENGINE_GRACE_S from its own drop, and tells staff; each of those sites is then told to its customer in words that do
not blame the site.

An engine that fails shows in its phones before `status` says so (as on 2026-12-11), so a drop is judged only once a `status` read taken in
the same cycle or later showed the engine well (or `status` has failed for longer than STATUS_FAILED_HOLD_S, when `live` alone judges), and
a phone or site that went offline just before the engine reported itself broken is the engine's. The collector stamps every read of one
cycle with that cycle's `now`. Outside calling and 911 are judged from the gateways and the call records whatever the engine is doing.
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from typing import Any, Collection, Dict, FrozenSet, Iterable, List, Mapping, Optional, Sequence, Set, Tuple

from app.monitor import classify
from app.monitor.classify import Device, MonitorSettings, describe

# ---- constants (§3.8; each named in tests/unit/test_monitor_rules.py) ----
LIVE_EVERY_S = classify.LIVE_EVERY_S           # `live` per phone system; an instance may set more (monitor.live_every_s)
LIVE_EVERY_MIN_S = classify.LIVE_EVERY_MIN_S   # but never less than this
LIVE_EVERY_MAX_S = classify.LIVE_EVERY_MAX_S   # nor more (below STALE_AFTER_S)
STATUS_EVERY_S = 30            # engine-wide `status`
USAGE_EVERY_S = 300            # call-record figures
EMERGENCY_EVERY_S = 60         # the 911 backstop over recent call records
STALE_AFTER_S = 60             # about 4 missed reads: the state reads unknown
CONFIRM_GAP_S = 10             # the two reads that take a phone offline are at least this far apart
SITE_WINDOW_S = 180            # "together", where the profile pings
SITE_WINDOW_MAX_S = 3600       # where it does not: the longest registration expiry, capped here
ENGINE_GRACE_S = 300           # time for phones to re-register after a restart; how long trouble lasts before customers are told
ENGINE_DROP_RATIO = 0.5        # how far the engine-wide registration count must fall
ENGINE_DROP_MIN = 3            # and by at least this many registrations (one phone on a small engine is not a collapse)
ENGINE_FOLD_S = 2 * STATUS_EVERY_S   # a site or phone problem that began this soon before the engine reported itself broken is the engine's
STATUS_FAILED_HOLD_S = 2 * STATUS_EVERY_S   # an unanswered `status` holds the site rule this long at most; then `live` alone judges
BLIND_AFTER_S = 180            # before staff are told PhotonVox can't see an engine (or one phone system on it)
SITE_CONFIRM_MIN = 5           # a site outage is mailed after this (1–15 per site): a blip is shown, not mailed
SITE_CONFIRM_RANGE = (1, 15)
PHONE_OFFLINE_RANGE = (5, 1440)  # the per-phone alert, off by default
NOTIFY_AFTER = timedelta(minutes=5)       # engine and carrier problems, to partners
RECOVER_AFTER = timedelta(minutes=5)      # a cleared problem closes after this long good
REANNOUNCE_AFTER = timedelta(hours=1)     # a problem back within this of its recovery email is not announced again
PER_HOUR, PER_DAY, ALL_PER_HOUR = 6, 20, 200   # email ceilings per person and for the installation; 911 is exempt
EXTRA_EMAILS_MAX = 5
EVENT_RETENTION_DAYS = 90
COMPANIONS_MAX = 4             # unrecognized User-Agents remembered per extension as seen beside a known desk phone

WORKING = ("working", "working_unverified")
ENDPOINT_STATES = ("never_seen", "working", "working_unverified", "offline", "unknown", "removed")
INSTANCE_STATES = ("unknown", "ok", "engine_down", "blind")
SITE_STATES = ("none", "unknown", "outage", "phone_or_site", "some_offline", "ok")
EXPECT = ("auto", "yes", "no")
KNOWN_FIXED = frozenset({"desk", "door"})  # fixed devices the table (or the document) recognizes
OFFLINE_REASONS = ("unreachable", "absent")   # an offline endpoint: its OPTIONS went unanswered, or nothing is registered
HOLD_REASONS = ("engine", "held")          # an endpoint held unknown by an event: the engine's own word, or PhotonVox's inference or silence
UNKNOWN_REASONS = HOLD_REASONS + ("stale", "blind")   # an unknown endpoint: held, no fresh read, or PhotonVox cannot see the engine
REASONS = OFFLINE_REASONS + UNKNOWN_REASONS  # endpoint_status.reason (migration 0015 checks it)
NO_ANSWER = "NO ANSWER"        # `gateway_word`: the carrier does not answer, whatever FreeSWITCH calls the gateway
GATEWAY_DOWN_STATES = frozenset({"FAIL_WAIT", "FAILED", "UNREGED", NO_ANSWER})     # the tests dashboard._trunk already uses
GATEWAY_MISSING = "MISSING"    # an expected gateway absent from `live.gateways` (its profile stopped, or it was removed): down too
CUSTOMER_ENGINE_WORDS = "Photon's phone engine isn't working right. Photon is on it."
RESTART_WORDS = "The phone engine restarted; phones are reconnecting."
AFTER_DOWN_WORDS = "The engine reported itself broken and restarted; phones are reconnecting."
SETTLING_WORDS = "The engine reported itself broken and reads well again; phones are reconnecting."
AFTER_BLIND_WORDS = "PhotonVox could not reach this engine's agent, and the engine restarted meanwhile; phones are reconnecting."
LOOP_WHY = "FreeSWITCH restarted again within 5 minutes"
TOGETHER_WORDS = "Sites of two or more organizations went offline together: the engine, or a network they share."
TIED_WORDS = "Phones that went offline with the engine's trouble have not reconnected, at sites: {n}."
HELD_WORDS = "Checking whether the site or the phone system is the cause."
EMERGENCY_WORDS = ("911 calls will not go through right now: Photon's emergency carrier line is down. Photon is on it. Use a mobile phone "
                   "for 911 until this clears.")
# The same where some phones have a second way out for 911 that works now (docs/911-SECOND-WAY-OUT.md): the others are named.
EMERGENCY_SOME_WORDS = ("911 calls from {where} will not go through right now: Photon's emergency carrier line is down. Photon is on it. Use a mobile "
                        "phone for 911 there until this clears.")
SECOND_WAY_WORDS = " 911's second way out goes through it at {n} organization{s}."
FOLDED_SITE = "folded into the site's problem"
FOLDED_ENGINE = "folded into the engine's problem"


# ---- problem kinds (§3.7) ----

@dataclass(frozen=True)
class Kind:
    audience: str              # customer | staff (a row may say otherwise: engine_down's platform row is staff)
    whose: str                 # phone | site | photon | carrier | config
    severity: str              # error | warning
    hold: timedelta = RECOVER_AFTER   # from cleared to closed


KINDS: Dict[str, Kind] = {
    "site_offline": Kind("customer", "site", "error"),
    "phone_offline": Kind("customer", "phone", "warning"),
    "engine_down": Kind("customer", "photon", "error"),
    "trunk_trouble": Kind("customer", "carrier", "error"),
    "emergency_route_down": Kind("customer", "carrier", "error"),          # 911 would not go through: mailed at once, like a 911 call
    "upstream_down": Kind("staff", "carrier", "error"),
    "engine_restarted": Kind("staff", "photon", "warning"),
    "monitoring_blind": Kind("staff", "photon", "error"),
    "registrations_drop": Kind("staff", "photon", "warning"),
    "emergency_call": Kind("customer", "site", "error", timedelta(0)),    # closes when the call ends
    "emergency_address_invalid": Kind("customer", "config", "error"),
    "fraud_breaker": Kind("staff", "carrier", "error"),                    # reserved for Step 2: never opened here
    # Telnyx (docs/TELNYX.md), opened and closed by the alerts' sweep (outbox.Outbox._carrier), no cycle owns them: staff's own.
    "carrier_key_refused": Kind("staff", "carrier", "error"),               # Telnyx refused PhotonVox's key
    "e911_lost": Kind("staff", "carrier", "error"),                         # a number a published phone system uses for 911 is no longer registered
    # A change that did not go through (a publish, its put-back, a phone's enrollment, a push to the app's gateway): Outbox._changes, staff's own.
    "change_stuck": Kind("staff", "photon", "error"),
    # 911 dialed in the app on a phone whose own dialer could not be opened (the phone's report): Outbox._dials, staff's own.
    "app_dialer_failed": Kind("staff", "phone", "error"),
    # A 911 or 933 call the first carrier did not take, so that it went out the second way, or that neither took: opened by the collector with the call
    # (app/monitor/collector.py), staff's own.
    "emergency_second_way": Kind("staff", "carrier", "error"),
    # 911 as the engine's own dial plans take it, read around a publish where the read only reports (LIVE_911_CHECK): Outbox._changes, staff's own.
    "emergency_read_differs": Kind("staff", "photon", "error"),
    # Telnyx's prepaid balance is under CARRIER_LOW_BALANCE: Outbox._carrier, staff's own.
    "carrier_balance_low": Kind("staff", "carrier", "warning"),
    # Numbers on their way in from another provider (docs/PORTING.md): Outbox._transfers, staff's own. Somebody refused something; the day is near and a number would ring
    # nobody; the day has passed and the numbers aren't here.
    "port_attention": Kind("staff", "carrier", "warning"),
    "port_not_ready": Kind("staff", "photon", "error"),
    "port_late": Kind("staff", "carrier", "error"),
}
AUDIENCES = ("customer", "staff")
WHOSE = ("phone", "site", "photon", "carrier", "config")
SEVERITIES = ("error", "warning")
# The kinds `cycle` opens and closes. Any other open problem (911, a rejected address, the breaker, Telnyx's) belongs to its own code path: `cycle`
# carries it through untouched and never puts it in `tracked`.
CYCLE_KINDS = frozenset({"site_offline", "phone_offline", "engine_down", "trunk_trouble", "emergency_route_down", "upstream_down",
                         "engine_restarted", "monitoring_blind", "registrations_drop"})


def _listed(names: Sequence[str], most: int = 5) -> str:
    shown = list(names[:most]) + ([f"{len(names) - most} more"] if len(names) > most else [])
    return shown[0] if len(shown) == 1 else ", ".join(shown[:-1]) + " and " + shown[-1]


def _iso(t: Optional[datetime]) -> Optional[str]:
    return t.strftime("%Y-%m-%dT%H:%M:%SZ") if t else None


def _age(now: datetime, t: datetime) -> float:
    return (now - t).total_seconds()


SUBJECT_TYPES = ("endpoint", "instance", "gateway", "site")   # status_event.subject_type (migration 0015 checks it)


@dataclass(frozen=True)
class Event:
    """One `status_event` row: a state change, never a repeat."""
    at: datetime
    subject_type: str          # one of SUBJECT_TYPES
    subject_id: str
    from_state: Optional[str]
    to_state: str
    detail: Optional[str] = None
    tenant_id: Optional[str] = None
    site_id: Optional[str] = None


# ---- endpoints: each user's extension and each door station in the published document (decision 5) ----

ENDPOINT_NAMESPACE = uuid.UUID("50e1ae83-a861-4ad2-bc08-38dc8411a5e1")   # fixed: endpoint ids never change


def endpoint_id(phone_system_id: str, kind: str, doc_key: str) -> str:
    """The deterministic id: uuid5(phone_system:kind:doc_key). A renumbered extension keeps its id (its doc key is the same)."""
    return str(uuid.uuid5(ENDPOINT_NAMESPACE, f"{phone_system_id}:{kind}:{doc_key}"))


@dataclass(frozen=True)
class EndpointSpec:
    id: str
    phone_system_id: str
    tenant_id: str
    kind: str                  # user | door
    doc_key: str
    extension: str
    name: str
    site_id: str


def expected_endpoints(phone_system_id: str, tenant_id: str, doc: Any) -> Tuple[EndpointSpec, ...]:
    """The endpoints a published document names: every user's extension and every door station."""
    out = [EndpointSpec(endpoint_id(phone_system_id, kind, key), phone_system_id, tenant_id, kind, key, x.extension, x.name, x.site)
           for kind, items in (("user", doc.users), ("door", doc.doors)) for key, x in items.items()]
    return tuple(sorted(out, key=lambda s: (s.site_id, s.extension)))


@dataclass(frozen=True)
class Obs:
    """What one read says about one endpoint. "Fixed" devices are those classed desk, door or unknown."""
    kind: str                                  # up | up_unverified | unreachable | absent
    strong: bool = False                       # unreachable by vox-agent's three-way ping (0.3.0 on): FreeSWITCH already retried
    devices: Tuple[Device, ...] = ()           # fixed devices and softphones
    app_devices: Tuple[Device, ...] = ()
    pinged: Optional[bool] = None              # a fixed device is on a pinging profile (None: no fixed device)
    expires_s: Optional[int] = None            # the longest time until a fixed device must register again

    @property
    def good(self) -> bool:
        return self.kind in ("up", "up_unverified")


def observe(devices: Sequence[Device], pinging: Collection[str], agent_has_ping: bool) -> Obs:
    """`pinging`: the instance's pinging profiles. `agent_has_ping`: the agent sends the three-way `ping` (0.3.0 on)."""
    fixed = [d for d in devices if d.fixed]
    others = tuple(d for d in devices if d.cls != "app")
    apps = tuple(d for d in devices if d.cls == "app")
    if not fixed:
        return Obs("absent", devices=others, app_devices=apps)
    seen: Set[str] = set()
    for d in fixed:
        if d.profile not in pinging:
            seen.add("up_unverified")
        elif agent_has_ping and d.ping is not None:
            seen.add({"reachable": "up", "unreachable": "strong"}.get(d.ping, "up_unverified"))
        else:
            seen.add("up" if d.reachable else "weak")
    kind = "up" if "up" in seen else "up_unverified" if "up_unverified" in seen else "unreachable"
    expires = [d.expires_s for d in fixed if d.expires_s is not None]
    return Obs(kind, strong=seen == {"strong"}, devices=others, app_devices=apps, pinged=any(d.profile in pinging for d in fixed),
               expires_s=max(expires) if expires else None)


@dataclass(frozen=True)
class Endpoint:
    """One `endpoint_status` row (§3.9)."""
    id: str
    phone_system_id: str
    tenant_id: str
    kind: str
    doc_key: str
    extension: str
    name: str
    site_id: str
    state: str = "never_seen"
    reason: Optional[str] = None               # offline: OFFLINE_REASONS; unknown: UNKNOWN_REASONS
    state_since: Optional[datetime] = None
    pending_state: Optional[str] = None        # offline, after one bad read
    pending_since: Optional[datetime] = None   # the first bad read: an offline state's since
    pending_reads: int = 0
    remembered_state: Optional[str] = None     # while unknown: the state before, and its since
    remembered_since: Optional[datetime] = None
    first_seen_at: Optional[datetime] = None   # a fixed device was registered: monitored from then on (expect auto)
    last_seen_at: Optional[datetime] = None
    devices: Tuple[Device, ...] = ()
    app_devices: Tuple[Device, ...] = ()
    monitored: bool = False
    removed_at: Optional[datetime] = None
    pinged: Optional[bool] = None
    expires_s: Optional[int] = None            # the longest registration expiry seen: an estimate of its interval
    companions: Tuple[str, ...] = ()           # unrecognized User-Agents seen registered beside a known desk phone: second devices
    engine_drop: bool = False                  # offline since the engine's own trouble, and not back since

    @classmethod
    def new(cls, spec: EndpointSpec) -> "Endpoint":
        return cls(spec.id, spec.phone_system_id, spec.tenant_id, spec.kind, spec.doc_key, spec.extension, spec.name, spec.site_id)


@dataclass(frozen=True)
class StepCtx:
    expect: str = "auto"                       # auto | yes | no (endpoint_setting)
    engine: Optional["EngineEvent"] = None     # an event holds this endpoint's site: a phone that would go offline reads unknown instead
    blind: bool = False                        # PhotonVox cannot see the engine nor read this phone system: everything reads unknown
    last_read_at: Optional[datetime] = None    # the phone system's last good `live` read
    renumbered: bool = False                   # its extension changed in the new published version
    removed: bool = False                      # gone from the published document


def _unknown(e: Endpoint, now: datetime, why: str) -> Endpoint:
    if e.state == "unknown":
        return replace(e, reason=why)
    return replace(e, state="unknown", reason=why, state_since=now, remembered_state=e.state, remembered_since=e.state_since)


def _settle(e: Endpoint, state: str, reason: Optional[str], since: Optional[datetime], engine_drop: bool = False) -> Endpoint:
    return replace(e, state=state, reason=reason, state_since=since, pending_state=None, pending_since=None, pending_reads=0,
                   remembered_state=None, remembered_since=None, engine_drop=engine_drop)


def _with_engine(ctx: StepCtx, since: Optional[datetime]) -> bool:
    """An offline since `since` went with the engine: a reported event holds, and it began at most ENGINE_FOLD_S before the event."""
    ev = ctx.engine
    return ev is not None and ev.reported and since is not None and since >= ev.since - timedelta(seconds=ENGINE_FOLD_S)


def _read(e: Endpoint, obs: Obs, ctx: StepCtx, now: datetime) -> Endpoint:
    seen = obs.kind != "absent"
    held_by_engine = e.state == "unknown" and e.reason == "engine"
    companions = e.companions
    if any(d.cls in KNOWN_FIXED for d in obs.devices):
        companions = tuple(sorted(set(companions) | {d.ua for d in obs.devices if d.cls == "unknown"}))[:COMPANIONS_MAX]
    e = replace(e, devices=obs.devices, app_devices=obs.app_devices, companions=companions,
                first_seen_at=e.first_seen_at or (now if seen else None), last_seen_at=now if seen else e.last_seen_at,
                pinged=obs.pinged if seen else e.pinged, expires_s=max(e.expires_s or 0, obs.expires_s or 0) or None)
    unknown = e.state == "unknown"
    base = (e.remembered_state if unknown else e.state) or "never_seen"
    since = e.remembered_since if unknown else e.state_since
    if obs.good:
        # one read is enough; an unknown that agrees gets its state back with its original since
        return _settle(e, "working" if obs.kind == "up" else "working_unverified", None, since if base in WORKING else now)
    reason = "unreachable" if obs.kind == "unreachable" else "absent"
    if base == "offline":
        if _with_engine(ctx, since):
            return _unknown(e, now, "engine")                 # it dropped with the engine (before `status` said so): the engine's
        return _settle(e, "offline", reason, since, e.engine_drop or held_by_engine)
    if base == "never_seen" and obs.kind == "absent" and ctx.expect != "yes":
        return _settle(e, "never_seen", None, since)          # no phone connected: not "offline"
    # Going offline. At once for an expected extension never seen, and for 0.3.0's "unreachable" (FreeSWITCH has retried its OPTIONS);
    # otherwise on the second consecutive bad read at least CONFIRM_GAP_S after the first, which is the state's since.
    first = e.pending_since or now
    confirmed = (base == "never_seen" and obs.kind == "absent") or obs.strong or (
        e.pending_state == "offline" and e.pending_reads >= 1 and _age(now, first) >= CONFIRM_GAP_S)
    e = replace(e, pending_state="offline", pending_since=first, pending_reads=e.pending_reads + 1)
    if not confirmed:
        return e
    if ctx.engine is not None:                                # the pending read is kept: it confirms at once when the event ends
        return _unknown(e, now, "engine" if ctx.engine.reported else "held")
    return _settle(e, "offline", reason, first, held_by_engine)


def step(prev: Endpoint, obs: Optional[Obs], ctx: StepCtx, now: datetime) -> Tuple[Endpoint, List[Event]]:
    """One endpoint, one cycle. `obs` is None when there is no fresh read of its phone system this cycle."""
    e = prev
    if ctx.removed:
        e = replace(_settle(e, "removed", None, e.state_since if e.state == "removed" else now), removed_at=e.removed_at or now, monitored=False)
    else:
        if e.state == "removed" or ctx.renumbered:
            # back in the document, or another extension: a new start (its problems closed as "extension changed")
            e = replace(_settle(e, "never_seen", None, now), removed_at=None, first_seen_at=None, last_seen_at=None, devices=(),
                        app_devices=(), pinged=None, expires_s=None, companions=())
        if ctx.blind:
            e = _unknown(e, now, "blind")
        elif obs is not None:
            e = _read(e, obs, ctx, now)
        elif ctx.last_read_at is None or _age(now, ctx.last_read_at) >= STALE_AFTER_S:
            e = _unknown(e, now, "stale")
        elif e.state == "offline" and _with_engine(ctx, e.state_since):
            e = _unknown(e, now, "engine")                    # the event came between its phone system's reads
        e = replace(e, monitored=ctx.expect == "yes" or (ctx.expect == "auto" and e.first_seen_at is not None))
    events = []
    if e.state != prev.state or ctx.renumbered:
        events.append(Event(now, "endpoint", e.id, prev.state, e.state, "extension changed" if ctx.renumbered else e.reason,
                            e.tenant_id, e.site_id))
    return e, events


# ---- the engine (`status` every 30 s) ----

def _int(v: Any) -> Optional[int]:
    return v if isinstance(v, int) and not isinstance(v, bool) else None


@dataclass(frozen=True)
class StatusRead:
    """One `status` read. `answered`: the agent answered; with `error` it answered that the engine failed (its event socket)."""
    at: datetime
    answered: bool
    error: Optional[str] = None                # a type name, at most 80 characters
    profiles: Tuple[Tuple[str, str], ...] = ()   # (name, state)
    uptime_s: Optional[int] = None
    registrations: Optional[int] = None
    agent: Optional[str] = None
    freeswitch: Optional[str] = None
    operations: Optional[Tuple[str, ...]] = None   # vox-agent 0.3.0 on; None from older agents
    calls: Optional[int] = None
    gateways: Optional[Tuple[Tuple[str, str, str], ...]] = None   # (gateway, profile, state) from `sofia status gateway`; None: not sent

    @classmethod
    def from_answer(cls, at: datetime, answer: Mapping[str, Any]) -> "StatusRead":
        profiles = tuple((str(p.get("name") or ""), str(p.get("state") or "")) for p in answer.get("profiles") or [] if isinstance(p, Mapping))
        ops = answer.get("operations")
        gws = answer.get("gateways")
        return cls(at, True, None, profiles, _int(answer.get("uptime_s")), _int(answer.get("registrations")),
                   str(answer.get("agent") or "")[:20] or None, str(answer.get("freeswitch") or "")[:80] or None,
                   tuple(str(o) for o in ops) if isinstance(ops, list) else None, _int(answer.get("calls")),
                   tuple((str(g.get("gateway") or ""), str(g.get("profile") or ""), gateway_word(g))
                         for g in gws if isinstance(g, Mapping)) if isinstance(gws, list) else None)

    @classmethod
    def failed(cls, at: datetime, error: str, answered: bool = False) -> "StatusRead":
        return cls(at, answered, (error or "Error")[:80])


def broken(read: StatusRead, settings: MonitorSettings) -> Optional[str]:
    """Why an answered read says the engine is broken, or None when it is well."""
    if read.error:
        return f"event socket: {read.error}"
    running = {n for n, s in read.profiles if s.upper() == "RUNNING"}
    down = sorted(settings.required_profiles - running)
    return f"profile {', '.join(down)} not running" if down else None


def _dropped(before: int, now: int) -> bool:
    return before - now >= max(ENGINE_DROP_MIN, before * ENGINE_DROP_RATIO)


@dataclass(frozen=True)
class InstanceState:
    """One `instance_health` row (§3.9), plus what the engine-event tests need between reads."""
    id: str
    state: str = "unknown"                     # ok | engine_down | blind | unknown (never read, or not yet clear)
    state_since: Optional[datetime] = None
    last: Optional[StatusRead] = None          # the latest read
    last_answer_at: Optional[datetime] = None
    fail_since: Optional[datetime] = None      # the first of the unanswered reads in a row
    bad_reads: int = 0                         # answered reads saying the engine is broken, with no well read between (silence does not count)
    bad_since: Optional[datetime] = None
    why: Optional[str] = None                  # the latest broken read's reason (kept while the trouble lasts)
    uptime_s: Optional[int] = None             # the latest known (kept through a read without it)
    registrations: Optional[int] = None
    restarted_at: Optional[datetime] = None
    restart_folded: Optional[str] = None       # engine_down | blind: that restart came while the engine was in trouble or unseen; it is told as
                                               # part of that problem
    drop_at: Optional[datetime] = None         # the registration count collapsed here, from drop_from (cleared when it recovers)
    drop_from: Optional[int] = None
    trouble: Optional[str] = None              # event_socket | profile_down | restarted: the engine reported itself in trouble, and has not read
    trouble_since: Optional[datetime] = None   # well for ENGINE_GRACE_S with no restart since
    looping: bool = False                      # its latest restart came within ENGINE_GRACE_S of the one before


def instance_step(prev: InstanceState, read: StatusRead, settings: MonitorSettings, now: datetime) -> Tuple[InstanceState, List[Event]]:
    """ok when `status` answers and every required profile is RUNNING; engine_down after 2 answered reads with no well read between saying a
    required profile is not RUNNING or the event socket failed, and while the engine's trouble lasts and it cannot be read; blind when the
    agent has not answered for BLIND_AFTER_S. The trouble also starts when FreeSWITCH restarts again within ENGINE_GRACE_S of its last
    restart, and ends once the engine has read well for ENGINE_GRACE_S with no restart."""
    s = replace(prev, last=read)
    if not read.answered:
        fail = s.fail_since or read.at
        s = replace(s, fail_since=fail)                           # silence neither breaks a run of broken reads nor ends the trouble
        if _age(now, fail) >= BLIND_AFTER_S and s.state not in ("blind", "engine_down"):
            s = replace(s, state="engine_down" if s.trouble else "blind", state_since=fail)
    else:
        s = replace(s, last_answer_at=read.at, fail_since=None)
        if read.uptime_s is not None:
            went_down = s.uptime_s is not None and read.uptime_s < s.uptime_s
            if went_down or (s.uptime_s is None and read.uptime_s < ENGINE_GRACE_S):
                at = read.at - timedelta(seconds=read.uptime_s)
                loop = prev.restarted_at is not None and _age(at, prev.restarted_at) < ENGINE_GRACE_S
                s = replace(s, restarted_at=at, looping=loop, drop_at=None, drop_from=None)
                if loop:
                    s = replace(s, trouble=s.trouble or "restarted", trouble_since=s.trouble_since or prev.restarted_at, why=LOOP_WHY)
                s = replace(s, restart_folded="engine_down" if s.trouble else "blind" if prev.state == "blind" else None)
            s = replace(s, uptime_s=read.uptime_s)
        why = broken(read, settings)
        if read.registrations is not None:
            restarted_now = s.restarted_at is not None and s.restarted_at != prev.restarted_at
            if s.drop_from is not None and not _dropped(s.drop_from, read.registrations):
                s = replace(s, drop_at=None, drop_from=None)            # recovered
            elif (s.drop_at is None and s.registrations is not None and not restarted_now and why is None and prev.state == "ok"
                  and _dropped(s.registrations, read.registrations)):
                s = replace(s, drop_at=read.at, drop_from=s.registrations)
            s = replace(s, registrations=read.registrations)
        if why:
            s = replace(s, bad_reads=s.bad_reads + 1, bad_since=s.bad_since or read.at, why=why)
            if s.bad_reads >= 2 and s.state != "engine_down":
                s = replace(s, state="engine_down", state_since=s.bad_since)
            elif s.state == "blind":
                s = replace(s, state="unknown", state_since=read.at)    # it answers again, but the engine is not clearly well yet
            if s.state == "engine_down" and s.trouble is None:
                s = replace(s, trouble="event_socket" if read.error else "profile_down", trouble_since=s.state_since)
        else:
            s = replace(s, bad_reads=0, bad_since=None, why=s.why if s.trouble else None)
            if s.state != "ok":
                s = replace(s, state="ok", state_since=read.at)
            if (s.trouble and _age(now, s.state_since) >= ENGINE_GRACE_S
                    and (s.restarted_at is None or _age(now, s.restarted_at) >= ENGINE_GRACE_S)):
                s = replace(s, trouble=None, trouble_since=None, why=None, looping=False)   # well for the grace, with no restart: over
    if s.state == prev.state:
        return s, []
    detail = s.why if s.state == "engine_down" else read.error if s.state == "blind" else None
    return s, [Event(now, "instance", s.id, prev.state, s.state, detail)]


def _silent(h: InstanceState) -> bool:
    """The agent has not answered for BLIND_AFTER_S, as of the latest `status` read."""
    last = h.last
    return last is not None and not last.answered and h.fail_since is not None and _age(last.at, h.fail_since) >= BLIND_AFTER_S


@dataclass(frozen=True)
class EngineEvent:
    """A moment the readings of a site's phones cannot be trusted: phones that would go offline read unknown, and no site or phone problem
    opens there."""
    reason: str                # status_failed | event_socket | profile_down | restarted | registrations_drop | orgs_together
    since: datetime

    @property
    def reported(self) -> bool:
        """The engine's own word (not PhotonVox's silence, nor an inference): problems that began just before it are the engine's."""
        return self.reason in ENGINE_REPORTED


ENGINE_REPORTED = frozenset({"event_socket", "profile_down", "restarted"})     # not status_failed (silence) nor the two inferences


def own_event(health: InstanceState, now: datetime) -> Optional[EngineEvent]:
    """What the engine says about itself, for every site on it: its trouble while it lasts; an unanswered `status` for at most
    STATUS_FAILED_HOLD_S; one broken read; the grace after a restart."""
    if health.trouble is not None and health.trouble_since is not None:
        return EngineEvent(health.trouble, health.trouble_since)
    last = health.last
    if last is not None and not last.answered:
        fail = health.fail_since or last.at
        if _age(now, fail) < STATUS_FAILED_HOLD_S:
            return EngineEvent("status_failed", fail)
    elif last is not None and health.bad_reads:
        return EngineEvent("event_socket" if last.error else "profile_down", health.bad_since or last.at)
    if health.restarted_at is not None and _age(now, health.restarted_at) < ENGINE_GRACE_S:
        return EngineEvent("restarted", health.restarted_at)
    return None


def orgs_together(drops: Iterable[Tuple[str, str, datetime]]) -> Dict[str, datetime]:
    """The sites that went all-offline within SITE_WINDOW_S of a site of another organization: site id -> its own drop. `drops`: (tenant id,
    site id, when the site went all-offline together)."""
    drops = list(drops)
    return {site: at for tenant, site, at in drops
            if any(other != tenant and abs(_age(at, when)) <= SITE_WINDOW_S for other, _s, when in drops)}


@dataclass(frozen=True)
class Inference:
    """PhotonVox's inferences this cycle, never the engine's word."""
    held: Mapping[str, EngineEvent] = field(default_factory=dict)   # site id -> the inference holding it (at most ENGINE_GRACE_S from its start)
    wide: FrozenSet[str] = frozenset()         # every site taking part, held or not: its outage is told in words that do not blame the site
    collapse: bool = False                     # the registration collapse spans two or more sites
    together: Optional[datetime] = None        # the earliest drop of the sites of two or more organizations together


def infer(health: InstanceState, drops: Iterable[Tuple[str, str, datetime]], dropping: Collection[str], now: datetime) -> Inference:
    """§3.4's inferences, holding only the sites taking part:
    - a registration collapse (`instance_step`'s drop_at) with phones dropping at two or more sites (`dropping`, from `_dropping`), each held
      until drop_at + ENGINE_GRACE_S. A collapse at one site is that site losing its internet, which its own rule tells at once;
    - sites of two or more organizations gone all-offline together (`drops`: tenant, site, since), each held until its own drop +
      ENGINE_GRACE_S, so a rolling series of drops never holds a site longer. An instance with one organization cannot use this."""
    together = orgs_together(drops)
    collapse = health.drop_at is not None and len(dropping) >= 2
    held: Dict[str, EngineEvent] = {}
    if collapse and health.drop_at is not None and _age(now, health.drop_at) < ENGINE_GRACE_S:
        held.update((site, EngineEvent("registrations_drop", health.drop_at)) for site in dropping)
    for site, at in together.items():
        if _age(now, at) < ENGINE_GRACE_S:
            held.setdefault(site, EngineEvent("orgs_together", at))
    wide = frozenset(together) | (frozenset(dropping) if collapse else frozenset())
    return Inference(held, wide, collapse, min(together.values(), default=None))


@dataclass(frozen=True)
class GatewayState:
    """A carrier gateway as `live.gateways` shows it."""
    name: str
    profile: str = ""
    state: str = ""
    status: str = ""
    down: bool = False
    bad_reads: int = 0
    bad_since: Optional[datetime] = None
    since: Optional[datetime] = None           # down since its first bad read, or up since


def gateway_word(gw: Mapping[str, Any]) -> str:
    """A gateway's state as the rules read it: FreeSWITCH's own, or NO_ANSWER when vox-agent says that nobody answers there (`reach` down, 0.7.0;
    December audit, VOX-B-2). A trunk that signs in by address is NOREG and UP for FreeSWITCH whether its carrier is there or not. An older
    agent sends no `reach`, and "not_checked" says nothing: neither is a sign that the carrier is there."""
    state = str(gw.get("state") or "")
    return NO_ANSWER if gw.get("reach") == "down" and state.upper() not in GATEWAY_DOWN_STATES else state


def gateway_step(prev: Optional[GatewayState], gw: Mapping[str, Any], now: datetime) -> Tuple[GatewayState, List[Event]]:
    """Down when its state is FAIL_WAIT, FAILED, UNREGED, NO ANSWER (`gateway_word`) or MISSING (`cycle` gives MISSING to an expected gateway
    the engine no longer lists), or its status DOWN, in 2 reads in a row."""
    p = prev or GatewayState(str(gw.get("gateway") or ""), since=now)
    if p.down and gw.get("reach") == "not_checked" and gw.get("checked_by"):
        return p, []            # FreeSWITCH has just started and its first question is still open: no word that the carrier is back
    state, status = gateway_word(gw), str(gw.get("status") or "")
    p = replace(p, profile=str(gw.get("profile") or p.profile), state=state, status=status)
    if status.upper() == "DOWN" or state.upper() in GATEWAY_DOWN_STATES or state == GATEWAY_MISSING:
        first = p.bad_since or now
        down = p.down or p.bad_reads >= 1
        g = replace(p, bad_reads=p.bad_reads + 1, bad_since=first, down=down, since=p.since if p.down or not down else first)
    else:
        g = replace(p, bad_reads=0, bad_since=None, down=False, since=now if p.down else p.since)
    events = [Event(now, "gateway", g.name, "down" if p.down else "up", "down" if g.down else "up", g.state)] if g.down != p.down else []
    return g, events


# ---- the site rule (§3.5) ----

@dataclass(frozen=True)
class SiteVerdict:
    state: str                                 # none | unknown | outage | phone_or_site | some_offline | ok
    since: Optional[datetime] = None           # outage: the earliest of the drops that came together; phone_or_site: that phone's
    offline: Tuple[str, ...] = ()              # the endpoints offline
    total: int = 0
    window_s: int = SITE_WINDOW_S
    together: Tuple[str, ...] = ()             # outage, phone_or_site: the recent drops (a phone offline before them is not one)


def site_members(endpoints: Iterable[Endpoint]) -> List[Endpoint]:
    """E: the site's monitored endpoints, excluding never_seen and removed ones. An endpoint only an app or a softphone has ever used is
    never_seen (neither counts as a fixed device), so it is left out too."""
    return [e for e in endpoints if e.monitored and e.kind in ("user", "door") and e.state not in ("never_seen", "removed")]


def site_pings(members: Sequence[Endpoint]) -> bool:
    known = [e.pinged for e in members if e.pinged is not None]
    return bool(known) and all(known)


def kept_by_unknown(e: Endpoint) -> bool:
    """Working only through devices the table does not know, each seen before registered beside a known desk phone (so a second device,
    most likely a softphone the table does not know yet): for the site rule it does not hold off an outage."""
    fixed = [d for d in e.devices if d.fixed]
    return e.state in WORKING and bool(fixed) and all(d.cls == "unknown" and d.ua in e.companions for d in fixed)


def site_verdict(endpoints: Iterable[Endpoint], engine: Optional[EngineEvent], pinging: Optional[bool] = None) -> SiteVerdict:
    """`pinging` None: from the endpoints' own profiles. Where the profile does not ping, "together" widens to the site's longest registration
    expiry (capped at an hour), because drops are seen only as registrations expire. When every phone is down, the recent drops decide: two
    or more within the window of the latest are an outage, one alone is the phone or the site. A phone offline before them, an expected one
    no phone has ever used, and one kept up only by a second device the table does not know count as down but are not drops."""
    members = site_members(endpoints)
    if not members:
        return SiteVerdict("none")
    pings = site_pings(members) if pinging is None else pinging
    window = SITE_WINDOW_S if pings else min(SITE_WINDOW_MAX_S, max([SITE_WINDOW_S] + [e.expires_s or 0 for e in members]))
    total = len(members)
    if engine is not None or any(e.state == "unknown" for e in members):
        return SiteVerdict("unknown", total=total, window_s=window)
    offline = sorted((e for e in members if e.state == "offline"), key=lambda e: (e.state_since, e.extension))
    ids = tuple(e.id for e in offline)
    if offline and len(offline) + sum(1 for e in members if kept_by_unknown(e)) == total:
        drops = [e for e in offline if e.first_seen_at is not None]
        if drops:
            latest = drops[-1].state_since
            together = [e for e in drops if _age(latest, e.state_since) <= window]
            return SiteVerdict("outage" if len(together) >= 2 else "phone_or_site", together[0].state_since, ids, total, window,
                               tuple(e.id for e in together))
    if offline:
        return SiteVerdict("some_offline", offline[0].state_since, ids, total, window)
    return SiteVerdict("ok", total=total, window_s=window)


# ---- the phone verdict: the engine and GDMS read together (§3.6) ----

TONES = ("good", "info", "neutral", "warning", "error")
VERDICTS = ("working", "unknown", "no_phone", "app_only", "offline", "site_offline", "config_problem", "removed")
GDMS_STATES = (None, "online", "offline", "abnormal", "unknown", "stale")
OFFLINE_WORDS = "Not connected: the phone, its network cable or its power."
UNKNOWN_WORDS = {"engine": "The phone engine is reconnecting phones.", "held": HELD_WORDS}


@dataclass(frozen=True)
class Verdict:
    code: str
    tone: str
    whose: Optional[str]
    words: str
    action: Optional[str] = None               # reprovision, for a configuration problem
    since: Optional[datetime] = None


def phone_verdict(ep: Endpoint, gdms: Optional[str], site: str, instance: str) -> Verdict:
    """`gdms`: Grandstream's view of the phone (None until Step 4; unknown or stale counts as None). `site`: the site's state. `instance`:
    the instance's. A blind instance (its `status` unanswered) still shows a phone its phone system's `live` reads."""
    if instance == "engine_down":
        return Verdict("unknown", "warning", "photon", CUSTOMER_ENGINE_WORDS)
    if instance == "unknown" or (instance == "blind" and ep.state == "unknown"):
        return Verdict("unknown", "neutral", "photon", "We can't see the phone system right now.")
    g = gdms if gdms in ("online", "offline", "abnormal") else None
    s, since = ep.state, ep.state_since
    extra = (" The PhotonVox app is still connected." if ep.app_devices else
             " A softphone is still connected." if any(d.cls == "soft" for d in ep.devices) else "")
    if s == "removed":
        return Verdict("removed", "neutral", None, "No longer in the phone system.")
    if s == "unknown":
        return Verdict("unknown", "neutral", None, UNKNOWN_WORDS.get(ep.reason or "", "Live status isn't available right now."), since=since)
    if g in ("online", "abnormal") and s in ("never_seen", "offline"):
        return Verdict("config_problem", "warning", "config", "The phone is on but can't sign in to the phone system.", "reprovision")
    if s == "never_seen":
        if g == "offline":
            return Verdict("offline", "error", "phone", OFFLINE_WORDS)
        if extra:
            return Verdict("app_only", "info", None, "Only the PhotonVox app is connected." if ep.app_devices
                           else "Only a softphone is connected; no desk phone has connected yet.")
        return Verdict("no_phone", "neutral", None, "No phone has connected to this extension yet.")
    if s in WORKING:
        if g == "offline":
            return Verdict("working", "warning", "phone", "Working. Grandstream's cloud can't reach it, so remote changes won't arrive.", since=since)
        if s == "working_unverified":
            return Verdict("working", "info", None, "Registered. This engine doesn't ping phones, so a pulled cable shows only when the "
                           "registration expires.", since=since)
        return Verdict("working", "good", None, "Working.", since=since)
    if ep.engine_drop:
        return Verdict("offline", "error", "photon", "Not connected since Photon's phone engine had trouble." + extra, since=since)
    if site == "unknown":                     # not judged yet (no well `status` read since it dropped), or an event holds its site
        return Verdict("unknown", "neutral", None, HELD_WORDS, since=since)
    if site == "outage":
        return Verdict("site_offline", "error", "site", "The site's internet or power is down.", since=since)
    if site == "phone_or_site":
        return Verdict("offline", "error", "phone", "Not connected: the phone, or the site's internet or power." + extra, since=since)
    return Verdict("offline", "error", "phone", OFFLINE_WORDS + extra, since=since)


# ---- problems: open, keep, clear, close (§3.7) ----

@dataclass(frozen=True)
class Want:
    """A problem that should be open now."""
    kind: str
    subject: str               # at most 200 characters: site:<id>, endpoint:<id>, instance:<id>, engine:<instance>:<tenant>, ...
    words: str
    since: Optional[datetime]
    audience: Optional[str] = None     # the kind's when None
    tenant_id: Optional[str] = None    # None: a platform row
    site_id: Optional[str] = None
    instance_id: Optional[str] = None
    data: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class Problem:
    """One `problem` row. The notification and acknowledgement fields belong to alerts and the routes; `track` carries them unchanged."""
    kind: str
    subject: str
    audience: str
    whose: str
    severity: str
    words: str
    since: Optional[datetime]
    opened_at: datetime
    last_seen_at: datetime
    tenant_id: Optional[str] = None
    site_id: Optional[str] = None
    instance_id: Optional[str] = None
    data: Mapping[str, Any] = field(default_factory=dict)
    cleared_at: Optional[datetime] = None
    closed_at: Optional[datetime] = None
    close_reason: Optional[str] = None
    id: Optional[str] = None
    notified_at: Optional[datetime] = None
    recovery_notified_at: Optional[datetime] = None
    acknowledged_at: Optional[datetime] = None
    acknowledged_by: Optional[str] = None
    note: Optional[str] = None


@dataclass(frozen=True)
class Tracked:
    opened: Tuple[Problem, ...] = ()
    kept: Tuple[Problem, ...] = ()             # still open (a cleared one inside its hold too)
    cleared: Tuple[Problem, ...] = ()          # the good state seen first now
    closed: Tuple[Problem, ...] = ()

    @property
    def still_open(self) -> Tuple[Problem, ...]:
        return self.opened + self.kept + self.cleared


def track(open_problems: Iterable[Problem], wants: Iterable[Want], now: datetime, frozen: Collection[Any] = frozenset(),
          forced: Optional[Mapping[Any, str]] = None) -> Tracked:
    """One open problem per (kind, subject). A wanted problem opens, or stays (a cleared one coming back inside its hold is the same problem,
    cleared no more). One no longer wanted is cleared when the good state is first seen and closed after its hold (RECOVER_AFTER). `frozen`
    subjects (their state is unknown) are neither opened, cleared nor closed; an entry is a subject (every kind) or a (kind, subject) pair.
    `forced`: subject (or a (kind, subject) pair) -> reason, closed now even when frozen (removed, extension changed, not monitored, folded
    into a site's or the engine's problem); a problem still wanted stays."""
    forced = forced or {}

    def cold(kind: str, subject: str) -> bool:
        return subject in frozen or (kind, subject) in frozen

    wanted = {(w.kind, w.subject): w for w in wants if not cold(w.kind, w.subject)}
    opened: List[Problem] = []
    kept: List[Problem] = []
    cleared: List[Problem] = []
    closed: List[Problem] = []
    for p in open_problems:
        w = wanted.pop((p.kind, p.subject), None)
        if w is not None:
            kept.append(replace(p, words=w.words, data=dict(w.data), site_id=w.site_id, last_seen_at=now, cleared_at=None))
        elif (p.kind, p.subject) in forced or p.subject in forced:
            reason = forced.get((p.kind, p.subject)) or forced[p.subject]
            closed.append(replace(p, cleared_at=p.cleared_at or now, closed_at=now, close_reason=reason))
        elif cold(p.kind, p.subject):
            kept.append(p)
        elif p.cleared_at is None and KINDS[p.kind].hold:
            cleared.append(replace(p, cleared_at=now))
        elif p.cleared_at is None or now - p.cleared_at >= KINDS[p.kind].hold:
            closed.append(replace(p, cleared_at=p.cleared_at or now, closed_at=now, close_reason="recovered"))
        else:
            kept.append(p)
    for w in wanted.values():
        k = KINDS[w.kind]
        opened.append(Problem(w.kind, w.subject, w.audience or k.audience, k.whose, k.severity, w.words, w.since or now, now, now,
                              w.tenant_id, w.site_id, w.instance_id, dict(w.data)))
    return Tracked(tuple(opened), tuple(kept), tuple(cleared), tuple(closed))


# ---- what the pane may offer on an extension (§3.12) ----

ACTIONS = (
    ("check", "Check now", "vox.phone_system.view"),
    ("expect", "Monitor this extension", "vox.phone_system.build"),
    ("acknowledge", "Acknowledge the problem", "vox.phone_system.build"),
    ("unreachable", "Where calls go while this phone is offline", "vox.phone_system.build"),
    ("reboot", "Reboot", "vox.phone.control"),
    ("reprovision", "Re-provision", "vox.phone.control"),
    ("factory_reset", "Factory reset", "vox.phone.control"),
    ("move", "Move to another user", "vox.phone.enroll"),
)
# Why the phone's own controls are listed disabled: what is missing, not a step (Step 4's GDMS client adds and removes phones and reads their
# status, but cannot reboot, re-provision, reset or move one yet).
NEEDS_GDMS = "Not available yet: PhotonVox can't reboot, re-provision or reset a phone through Grandstream GDMS."
NEEDS_ENROLLMENT = "Not available yet: moving a phone to another user isn't built."
NO_PROBLEM = "There is no open problem to acknowledge."


def actions_for(ep: Endpoint, capabilities: Collection[str], open_problem: bool = False, gdms: bool = False,
                enrollment: bool = False) -> List[Dict[str, Any]]:
    """{key, label, available, why}, only those the person's capabilities allow; the web shows only these. Rebooting over SIP and
    unregistering are not offered: they would need a write operation in vox-agent on the live engine."""
    if ep.state == "removed":
        return []
    out = []
    for key, label, capability in ACTIONS:
        if capability not in capabilities or (ep.kind == "door" and key in ("unreachable", "move")):
            continue
        why = (NO_PROBLEM if key == "acknowledge" and not open_problem else
               NEEDS_GDMS if key in ("reboot", "reprovision", "factory_reset") and not gdms else
               NEEDS_ENROLLMENT if key == "move" and not enrollment else None)
        out.append({"key": key, "label": label, "available": why is None, "why": why})
    return out


# ---- one instance, one round of reads ----

@dataclass(frozen=True)
class EmergencyLine:
    """The phones whose 911 calls show one number: what they are called, and the engine's gateways their 911 tries, in order."""
    name: str
    gateways: Tuple[str, ...]


@dataclass(frozen=True)
class System:
    """A published phone system on the instance, as the collector knows it this cycle."""
    id: str
    tenant_id: str
    endpoints: Tuple[EndpointSpec, ...]
    expects: Mapping[str, str] = field(default_factory=dict)        # endpoint id -> auto | yes | no
    site_names: Mapping[str, str] = field(default_factory=dict)
    carrier_gateways: FrozenSet[str] = frozenset()                  # the gateways its outside calls use (FusionPBX gateway ids)
    outbound_failing: Optional[bool] = None                         # its last 3 outbound calls failed with carrier causes
    emergency_gateway: Optional[str] = None                         # its 911's first gateway, when that is not the instance's
    emergency_lines: Tuple[EmergencyLine, ...] = ()                 # its 911 lines, when at least one has a second way out


@dataclass(frozen=True)
class LiveRead:
    at: datetime
    answer: Optional[Mapping[str, Any]] = None                      # None: the read failed
    error: Optional[str] = None


@dataclass(frozen=True)
class Snapshot:
    """What the monitor holds for one instance between cycles. Every field carries state the next cycle needs, so WP4 and WP5 store all of
    it (`health` and `gateways` whole, not only the columns the pane shows): see STEP5-PLAN WP1 "as built"."""
    health: InstanceState
    endpoints: Mapping[str, Endpoint] = field(default_factory=dict)
    live_at: Mapping[str, datetime] = field(default_factory=dict)   # phone system -> its last good live read
    gateways: Mapping[str, GatewayState] = field(default_factory=dict)
    sites: Mapping[str, str] = field(default_factory=dict)          # site id -> state
    problems: Tuple[Problem, ...] = ()                               # the open ones, platform and tenant rows (kinds outside CYCLE_KINDS
                                                                     # pass through untouched)
    live_failing: Mapping[str, Tuple[datetime, Optional[str]]] = field(default_factory=dict)   # phone system -> (its first failed live
                                                                                                 # read in a row, the latest error)


@dataclass(frozen=True)
class Cycle:
    snapshot: Snapshot
    events: Tuple[Event, ...]
    tracked: Tracked
    engine: Optional[EngineEvent]              # the engine's own event, for every site on it
    sites: Mapping[str, SiteVerdict]
    held: Mapping[str, EngineEvent] = field(default_factory=dict)   # site id -> the inference holding it


def _step_systems(prev: Snapshot, systems: Sequence[System], lives: Mapping[str, LiveRead], live_at: Mapping[str, datetime],
                  settings: MonitorSettings, own: Optional[EngineEvent], held: Mapping[str, EngineEvent], blind: Collection[str],
                  now: datetime) -> Tuple[Dict[str, Endpoint], List[Event], Set[str]]:
    out: Dict[str, Endpoint] = {}
    events: List[Event] = []
    renumbered: Set[str] = set()
    wanted: Set[str] = set()
    for s in systems:
        read = lives.get(s.id)
        regs: Optional[Dict[str, List[Mapping[str, Any]]]] = None
        if read is not None and read.answer is not None:
            regs = {}
            for r in read.answer.get("registrations") or []:
                regs.setdefault(str(r.get("extension") or ""), []).append(r)
        has_ping = regs is not None and any("ping" in r for rs in regs.values() for r in rs)
        doors = {x.extension for x in s.endpoints if x.kind == "door"}
        for spec in s.endpoints:
            wanted.add(spec.id)
            old = prev.endpoints.get(spec.id)
            moved = old is not None and old.state != "removed" and old.extension != spec.extension
            e = replace(old, kind=spec.kind, extension=spec.extension, name=spec.name, site_id=spec.site_id) if old else Endpoint.new(spec)
            obs = observe([describe(r, settings, doors) for r in regs.get(spec.extension, [])], settings.pinging_profiles, has_ping) \
                if regs is not None else None
            ctx = StepCtx(s.expects.get(spec.id, "auto"), own or held.get(spec.site_id), s.id in blind, live_at.get(s.id), moved)
            e, ev = step(e, obs, ctx, now)
            out[e.id] = e
            events += ev
            if moved:
                renumbered.add(e.id)
    for old in prev.endpoints.values():
        if old.id not in wanted and old.state != "removed":       # gone from the document (an endpoint removed before is dropped)
            e, ev = step(old, None, StepCtx(removed=True), now)
            out[e.id] = e
            events += ev
    return out, events, renumbered


def _sites(systems: Sequence[System], endpoints: Mapping[str, Endpoint], own: Optional[EngineEvent], held: Mapping[str, EngineEvent]
           ) -> Dict[str, Tuple[System, List[Endpoint], SiteVerdict]]:
    out = {}
    for s in systems:
        by_site: Dict[str, List[Endpoint]] = {}
        for spec in s.endpoints:
            by_site.setdefault(spec.site_id, []).append(endpoints[spec.id])
        for site_id, group in sorted(by_site.items()):
            out[site_id] = (s, group, site_verdict(group, own or held.get(site_id)))
    return out


def _unheld(e: Endpoint) -> Endpoint:
    """The endpoint as its own reads say, without an event holding it: one held unknown is offline since its first bad read (or since it went
    offline, for one the engine's word turned unknown)."""
    if e.state == "unknown" and e.reason in HOLD_REASONS:
        return replace(e, state="offline", state_since=e.remembered_since if e.remembered_state == "offline" else e.pending_since)
    return e


def _dropping(raw: Mapping[str, Tuple[System, List[Endpoint], SiteVerdict]], at: datetime) -> FrozenSet[str]:
    """The sites taking part in a registration collapse at `at`: within the site window around it, every phone there that was up went offline
    (or read its first bad read), or at least ENGINE_DROP_MIN of them did. One phone unplugged at another site does not make it two sites,
    nor does a drop long before or after the collapse."""
    lo, hi = at - timedelta(seconds=SITE_WINDOW_S), at + timedelta(seconds=SITE_WINDOW_S)
    out = set()
    for site_id, (_s, group, _v) in raw.items():
        seen = [e for e in site_members(group) if e.first_seen_at is not None]
        when = [e.state_since if e.state == "offline" else e.pending_since for e in seen]
        recent = sum(1 for w in when if w is not None and lo <= w <= hi)
        before = sum(1 for w in when if w is not None and w < lo)
        if recent and (recent >= ENGINE_DROP_MIN or recent + before == len(seen)):
            out.add(site_id)
    return frozenset(out)


def _judged(v: SiteVerdict, group: Sequence[Endpoint], well_at: Optional[datetime], alone: bool) -> SiteVerdict:
    """A drop is judged only once a `status` read taken in the same cycle or later showed the engine well: a failing engine shows in its
    phones before `status` says so (2026-12-11). Until then (at most STATUS_EVERY_S) the site reads unknown. `alone`: `status` has failed for
    longer than STATUS_FAILED_HOLD_S, so `live` alone judges."""
    if v.state not in ("outage", "phone_or_site", "some_offline"):
        return v
    latest = max(e.state_since for e in site_members(group) if e.state == "offline")
    return v if alone or (well_at is not None and well_at >= latest) else SiteVerdict("unknown", total=v.total, window_s=v.window_s)


def _site_cause(v: SiteVerdict, group: Sequence[Endpoint], wide: bool) -> str:
    """engine: every drop came with the engine's own trouble; wide: part of an inferred drop across sites; otherwise site."""
    ids = set(v.together)
    if all(e.engine_drop for e in group if e.id in ids):
        return "engine"
    return "wide" if wide else "site"


SITE_WORDS = {
    "site": "{name} lost its connection: {who} went offline together. Usually the site's internet or power.",
    "wide": ("{name} lost its connection: {who} went offline together, at the same time as phones at other sites. Photon is checking "
             "whether a network they share or the phone engine is the cause."),
    "engine": "{name}'s phones went offline when Photon's phone engine had trouble and have not reconnected. Photon is checking.",
}
PHONE_WORDS = {
    "never": "{name} ({ext}) is expected, but no phone has connected to it yet.",
    "engine": "{name} ({ext}) went offline when Photon's phone engine had trouble and has not reconnected.",
    "site": "{name} ({ext}) is offline: the phone, or the site's internet or power.",
    "phone": "{name} ({ext}) is offline: the phone, its cable or its power.",
}


def cycle(prev: Snapshot, systems: Sequence[System], now: datetime, settings: MonitorSettings, status: Optional[StatusRead] = None,
          lives: Optional[Mapping[str, LiveRead]] = None, upstreams: Optional[Mapping[str, str]] = None,
          emergency: Optional[str] = None) -> Cycle:
    """One instance, one cycle: this round's `status` read (None when not due) and `live` reads (by phone system; missing when not due), over
    the previous snapshot. Every read of the cycle is stamped with `now`. `upstreams`: Photon's carrier gateways on the instance, gateway
    id -> upstream key. `emergency`: the gateway its 911 calls use first (`pbx_instance.emergency_upstream`; a system may say otherwise). Returns the next snapshot, the state
    changes, and what `track` decided about the kinds `cycle` owns (CYCLE_KINDS)."""
    lives = lives or {}
    upstreams = upstreams or {}
    iid = prev.health.id
    events: List[Event] = []
    health = prev.health
    if status is not None:
        health, ev = instance_step(health, status, settings, now)
        events += ev

    # Carrier gateways: every live answer carries every gateway (the first is used); without one, this cycle's `status` answer lists them
    # too (their state only). One expected (an upstream, the 911 gateway, or a system's carrier gateway) that the engine no longer lists is
    # MISSING, which is down: its profile stopped, or it was removed.
    answers = [lives[s.id].answer for s in systems if s.id in lives and lives[s.id].answer is not None]
    listing: Optional[List[Mapping[str, Any]]] = None
    if answers:
        listing = list(answers[0].get("gateways") or [])
    elif status is not None and status.gateways is not None:
        listing = [{"gateway": g, "profile": p, "state": st} for g, p, st in status.gateways]
    gateways: Dict[str, GatewayState] = dict(prev.gateways)
    if listing is not None:
        listed = {str(g["gateway"]): g for g in listing if g.get("gateway")}
        expected = set(upstreams) | {g for s in systems for g in s.carrier_gateways} | ({emergency} if emergency else set())
        expected |= {g for s in systems for ln in s.emergency_lines for g in ln.gateways} | {s.emergency_gateway for s in systems if s.emergency_gateway}
        listed.update({name: {"gateway": name, "state": GATEWAY_MISSING} for name in expected - set(listed)})
        gateways = {}
        for name in sorted(listed):
            gateways[name], ev = gateway_step(prev.gateways.get(name), listed[name], now)
            events += ev
    live_at = dict(prev.live_at)
    failing = dict(prev.live_failing)
    for s in systems:
        read = lives.get(s.id)
        if read is not None and read.answer is not None:
            live_at[s.id] = read.at
            failing.pop(s.id, None)
        elif read is not None:
            failing[s.id] = (failing[s.id][0] if s.id in failing else read.at, read.error)

    # Endpoints with the engine's own event; then what the sites say by themselves (an endpoint an event holds counts as offline since its
    # first bad read), and from that PhotonVox's inferences, which hold only the sites taking part. If one holds, step again with it. Blind
    # only where neither `status` nor the phone system's `live` answers.
    silent = _silent(health)
    blind = {s.id for s in systems if silent and (s.id not in live_at or _age(now, live_at[s.id]) >= STALE_AFTER_S)}
    own = own_event(health, now)
    endpoints, step_events, renumbered = _step_systems(prev, systems, lives, live_at, settings, own, {}, blind, now)
    raw = _sites(systems, {k: _unheld(e) for k, e in endpoints.items()}, None, {})
    drops = [(s.tenant_id, site_id, v.since) for site_id, (s, _g, v) in raw.items() if v.state == "outage" and v.since is not None]
    dropping = _dropping(raw, health.drop_at) if health.drop_at is not None else frozenset()
    inf = infer(health, drops, dropping, now) if own is None else Inference()
    if inf.held:
        endpoints, step_events, renumbered = _step_systems(prev, systems, lives, live_at, settings, None, inf.held, blind, now)
    events += step_events
    last = health.last
    well_at = last.at if last is not None and last.answered and not health.bad_reads else None
    alone = last is not None and not last.answered and _age(now, health.fail_since or last.at) >= STATUS_FAILED_HOLD_S
    sites = {k: (s, g, _judged(v, g, well_at, alone)) for k, (s, g, v) in _sites(systems, endpoints, own, inf.held).items()}
    for site_id, (s, _g, v) in sites.items():
        if prev.sites.get(site_id) != v.state:
            events.append(Event(now, "site", site_id, prev.sites.get(site_id), v.state, None, s.tenant_id, site_id))

    wants: List[Want] = []
    frozen: Set[Any] = set()
    forced: Dict[Any, str] = {}
    tenants = sorted({s.tenant_id for s in systems})
    mine = [p for p in prev.problems if p.kind in CYCLE_KINDS]
    open_now = {(p.kind, p.subject): p for p in mine}

    # Platform rows (staff)
    inst = f"instance:{iid}"
    grace = health.restarted_at is not None and _age(now, health.restarted_at) < ENGINE_GRACE_S
    folded = health.restart_folded if grace else None
    restart = {"restarted_at": _iso(health.restarted_at)} if folded else {}
    unseen = health.state in ("blind", "unknown") or (last is not None and not last.answered)
    broken_now = health.state == "engine_down" or (health.looping and grace)
    trouble_since = health.trouble_since
    # The engine's trouble: staff at once, and until it has read well for ENGINE_GRACE_S with no restart
    if trouble_since is not None:
        restarted = ({"restarted_at": _iso(health.restarted_at)}
                     if health.restarted_at is not None and health.restarted_at >= trouble_since else {})
        if broken_now:
            words, data = f"The engine reports itself broken: {health.why}.", {"why": health.why, **restarted}
        elif restarted:
            words, data = AFTER_DOWN_WORDS, restarted
        else:
            words, data = SETTLING_WORDS, {"why": health.why}
        wants.append(Want("engine_down", inst, words, trouble_since, "staff", instance_id=iid, data=data))
        forced[("engine_restarted", inst)] = FOLDED_ENGINE        # a restart told on its own before the trouble began (a crash loop's first)
    elif unseen:
        frozen.add(("engine_down", inst))                     # PhotonVox cannot see the engine: no recovery for what may still go on
    if silent:
        error = last.error if last is not None else None
        words = (f"PhotonVox can't read this engine's status ({error}); its phones are still read." if len(blind) < len(systems)
                 else f"PhotonVox can't reach this engine's agent ({error}).")
        wants.append(Want("monitoring_blind", inst, words, health.fail_since, instance_id=iid, data={"error": error, **restart}))
    elif folded == "blind":
        wants.append(Want("monitoring_blind", inst, AFTER_BLIND_WORDS, health.restarted_at, instance_id=iid, data=restart))
    if grace and not folded:
        wants.append(Want("engine_restarted", inst, RESTART_WORDS, health.restarted_at, instance_id=iid,
                          data={"restarted_at": _iso(health.restarted_at)}))
    for name, key in sorted(upstreams.items()):
        subject = f"gateway:{iid}:{key}"
        g = gateways.get(name)                   # with a listing every upstream is listed (MISSING when the engine no longer lists it)
        if g is None or listing is None:
            frozen.add(subject)
        elif g.down:
            words = (f"The carrier gateway {key} is missing from the engine (its profile may be stopped)." if g.state == GATEWAY_MISSING
                     else f"The carrier gateway {key} is down ({g.state or g.status}).")
            behind = len({s.tenant_id for s in systems for ln in s.emergency_lines if name in ln.gateways[1:]})
            words += SECOND_WAY_WORDS.format(n=behind, s="" if behind == 1 else "s") if behind else ""
            wants.append(Want("upstream_down", subject, words, g.since, instance_id=iid,
                              data={"gateway": name, "state": g.state, "status": g.status}))
    # One phone system the agent will not read (VOX_AGENT_DOMAINS, say) while the engine itself answers: staff are told
    for s in systems:
        subject = f"system:{s.id}"
        if health.state != "ok":
            frozen.add(("monitoring_blind", subject))
        elif s.id in failing and _age(now, failing[s.id][0]) >= BLIND_AFTER_S:
            since, error = failing[s.id]
            wants.append(Want("monitoring_blind", subject, f"PhotonVox can't read this phone system on the engine ({error}).", since,
                              tenant_id=s.tenant_id, instance_id=iid, data={"error": error, "phone_system": s.id}))

    # The engine's trouble reaches customers once it has lasted ENGINE_GRACE_S while the engine still reads broken (engine_down, which
    # silence after its own word keeps, or a crash loop), and stays until the trouble is over: one well read, or one unanswered read while
    # it settles, changes nothing. So does an engine that answers `status` but cannot list any phone system's registrations (every `live`
    # failing) for ENGINE_GRACE_S. While PhotonVox cannot see the engine, rows no longer wanted are held as they are: no recovery for an
    # outage that may still be going on.
    dead = [failing[s.id][0] for s in systems if s.id in failing]
    live_dead = min(dead) if dead and len(dead) == len(systems) and health.state == "ok" else None
    for t in tenants:
        subject = f"engine:{iid}:{t}"
        if trouble_since is not None and (("engine_down", subject) in open_now
                                          or (broken_now and _age(now, trouble_since) >= ENGINE_GRACE_S)):
            wants.append(Want("engine_down", subject, CUSTOMER_ENGINE_WORDS, trouble_since, "customer", t, instance_id=iid))
        elif live_dead is not None and _age(now, live_dead) >= ENGINE_GRACE_S:
            wants.append(Want("engine_down", subject, CUSTOMER_ENGINE_WORDS, live_dead, "customer", t, instance_id=iid,
                              data={"live_failing": True}))
        elif unseen:
            frozen.add(("engine_down", subject))

    # 911 goes through the emergency gateway alone, but for the phones that have a second way out: every organization with a phone whose 911 has no way
    # left is told at once, whatever the engine is doing
    for t in tenants:
        mine_systems = [s for s in systems if s.tenant_id == t]
        first = next((s.emergency_gateway for s in mine_systems if s.emergency_gateway), emergency)
        subject = f"emergency:{iid}:{t}"
        if not first:
            continue
        if listing is None:
            frozen.add(subject)
        elif gateways[first].down:
            g = gateways[first]
            lines = [ln for s in mine_systems for ln in s.emergency_lines]
            left = [ln.name for ln in lines if all(gateways[x].down for x in ln.gateways)]
            if left or not lines:
                words = EMERGENCY_WORDS if len(left) == len(lines) else EMERGENCY_SOME_WORDS.format(where=_listed(left))
                wants.append(Want("emergency_route_down", subject, words, g.since, tenant_id=t, instance_id=iid,
                                  data={"gateway": first, "state": g.state, "status": g.status}))

    # A site or phone problem that began just before the engine reported itself broken is the engine's (its phones dropped first)
    if own is not None and own.reported:
        start = own.since - timedelta(seconds=ENGINE_FOLD_S)
        ours = {f"site:{k}" for k in sites} | {f"endpoint:{k}" for k in endpoints}
        for p in mine:
            if p.kind in ("site_offline", "phone_offline") and p.subject in ours and (p.since or p.opened_at) >= start:
                forced[p.subject] = FOLDED_ENGINE

    # Sites and phones
    tied: List[datetime] = []
    for site_id, (s, group, v) in sites.items():
        members = {e.id for e in site_members(group)}
        outage = open_now.get(("site_offline", f"site:{site_id}"))
        # phones that went offline with an outage and are still offline when it clears get their own problems once its problem has closed
        # (§3.5), not while it recovers; a phone offline before it keeps its own problem throughout
        recovering = outage is not None and (outage.cleared_at is None or now - outage.cleared_at < KINDS["site_offline"].hold)
        if v.state == "unknown":
            if site_verdict(group, None).state != "ok":       # every phone reads working: their problems may clear, whatever the engine
                frozen.add(f"site:{site_id}")
                frozen.update(f"endpoint:{e.id}" for e in group)
        elif v.state == "outage" and v.since is not None:
            cause = (outage.data.get("cause") if outage is not None else None) or _site_cause(v, group, site_id in inf.wide)
            if cause == "engine":
                tied.append(v.since)
            n = len(v.together)
            who = f"all {v.total} phones" if n == v.total else f"{n} of {v.total} phones"
            wants.append(Want("site_offline", f"site:{site_id}", SITE_WORDS[cause].format(name=s.site_names.get(site_id, "The site"), who=who),
                              v.since, tenant_id=s.tenant_id, site_id=site_id, instance_id=iid,
                              data={"phones": v.total, "together": n, "cause": cause}))
        for e in group:
            subject = f"endpoint:{e.id}"
            if e.id in renumbered:
                forced[subject] = "extension changed"       # and no want now: the new extension's problem starts afresh next cycle
            elif not e.monitored:
                forced[subject] = "not monitored"
            elif v.state == "outage" and e.id in v.together:
                forced.setdefault(subject, FOLDED_SITE)
            elif (e.id in members and e.state == "offline" and v.state in ("outage", "some_offline", "phone_or_site")
                  and not (outage is not None and recovering and e.state_since is not None and outage.since is not None
                           and e.state_since >= outage.since)):
                cause = ("never" if e.first_seen_at is None else "engine" if e.engine_drop else
                         "site" if v.state == "phone_or_site" and e.id in v.together else "phone")
                wants.append(Want("phone_offline", subject, PHONE_WORDS[cause].format(name=e.name, ext=e.extension), e.state_since,
                                  tenant_id=s.tenant_id, site_id=site_id, instance_id=iid, data={"extension": e.extension, "cause": cause}))
    for e in endpoints.values():
        if e.state == "removed":
            forced[f"endpoint:{e.id}"] = "removed"

    # PhotonVox's inferences, and phones that never came back after the engine's trouble, are staff's alone (decision 7). A collapse is told
    # only within its hold (and stays while it lasts): one long past is no news.
    told = open_now.get(("registrations_drop", inst))
    if inf.collapse and health.drop_at is not None and (_age(now, health.drop_at) < ENGINE_GRACE_S or (told is not None and "from" in told.data)):
        wants.append(Want("registrations_drop", inst, f"Registrations on the engine fell from {health.drop_from} to {health.registrations}.",
                          health.drop_at, instance_id=iid, data={"from": health.drop_from, "to": health.registrations}))
    elif inf.together is not None:
        wants.append(Want("registrations_drop", inst, TOGETHER_WORDS, inf.together, instance_id=iid, data={"together": _iso(inf.together)}))
    elif tied:
        wants.append(Want("registrations_drop", inst, TIED_WORDS.format(n=len(tied)), min(tied), instance_id=iid, data={"sites": len(tied)}))

    # Outside calling, per organization: all its carrier gateways down, or its last 3 outbound calls failed, whatever the engine is doing
    for t in tenants:
        mine_systems = [s for s in systems if s.tenant_id == t]
        carriers = sorted({g for s in mine_systems for g in s.carrier_gateways})
        all_down = listing is not None and bool(carriers) and all(gateways[g].down for g in carriers)
        failing_calls = any(s.outbound_failing for s in mine_systems)
        subject = f"trunk:{t}"
        if listing is None and not failing_calls:
            frozen.add(subject)
        elif all_down or failing_calls:
            since = min(gateways[g].since or now for g in carriers) if all_down else now
            wants.append(Want("trunk_trouble", subject, "Outside calls are not getting through.", since, tenant_id=t, instance_id=iid,
                              data={"gateways_down": all_down, "calls_failing": failing_calls}))

    tracked = track(mine, wants, now, frozen, forced)
    others = tuple(p for p in prev.problems if p.kind not in CYCLE_KINDS)
    snap = Snapshot(health, endpoints, live_at, gateways, {k: v.state for k, (_s, _g, v) in sites.items()}, tracked.still_open + others,
                    failing)
    return Cycle(snap, tuple(events), tracked, own, {k: v for k, (_s, _g, v) in sites.items()}, dict(inf.held))
