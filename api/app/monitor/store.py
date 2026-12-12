"""What the monitor keeps of each engine between its cycles, as the database holds it (docs/STEP5-PLAN.md §3.9 and WP1's "What WP4 must
store"; migration 0015). Pure: the rules' dataclasses (app/monitor/rules.py) become column values, and rows become the dataclasses again,
equal to what was stored. The collector (WP5) loads an instance's Snapshot with `load`, runs rules.cycle(), and writes what the functions
below give; a restart of the monitor, a deploy or the advisory lock's handover then loses nothing the next cycle needs.

Where each piece lives:
- `instance_health`: the pane's columns (`health_columns`: the instance's state and what the latest well `status` read said) and
  `rules_state` = {"instance": the whole InstanceState, its latest read included; "gateways": {name: GatewayState}; "sites": {site id:
  state}};
- `system_status.rules_state` = {"live_at": the phone system's last good `live` read, "live_failing": [the first failed read of the run in
  progress, its latest error]} (`system_state`);
- `endpoint_status`: one column per Endpoint field (`endpoint_columns`); devices as §3.9's JSON, which never holds an address
  (classify.scrub has already blanked the User-Agent);
- `problem`: one column per Problem field, `since` (the trouble's own start) included. A problem `track` opened is inserted whole
  (`problem_columns`, after `with_problem_ids` has named it); one it kept, cleared or closed is updated with only what the rules change
  (`problem_updates`). The notices are alerts' (WP7) and the acknowledgement the API's: a snapshot's copy of them is only as fresh as its
  load, so the monitor never writes them back;
- `status_event`: one row per Event (`event_columns`);
- `endpoint_setting`: read into a phone system's expectations by phone system and endpoint id together (`expects_of`).

Times in JSON are ISO 8601 with their offset and microseconds, so a time comes back equal to the one stored. Ids are text in the rules and
UUIDs in the database. A `rules_state` that cannot be read (one written by an older monitor, say) is read as nothing: the rules start that
instance again from nothing, which STEP5-PLAN describes (a broken engine debounced again, sites unknown until the next status read), and
closes nothing.
"""
from __future__ import annotations

import uuid
from dataclasses import fields, replace
from datetime import datetime
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Tuple

from app.monitor.classify import Device
from app.monitor.rules import Cycle, Endpoint, Event, GatewayState, InstanceState, Problem, Snapshot, StatusRead

DETAIL_MAX = 300           # status_event.detail
UNREADABLE = (KeyError, TypeError, ValueError, AttributeError, IndexError)

ENDPOINT_IDS = ("id", "tenant_id", "phone_system_id", "site_id")
PROBLEM_IDS = ("id", "tenant_id", "site_id", "instance_id", "acknowledged_by")
# A stored problem's columns by writer. The rules (rules.track) change only these after the insert; the kind, subject, audience, whose,
# severity, organization, instance and opened_at never change. The notices are alerts' (WP7, as the system), the acknowledgement the API's
# (migration 0015's column-level grant): the rules carry them unchanged, and the monitor never writes them.
PROBLEM_RULES = ("words", "data", "site_id", "since", "last_seen_at", "cleared_at", "closed_at", "close_reason")
PROBLEM_OTHERS = ("notified_at", "recovery_notified_at", "acknowledged_at", "acknowledged_by", "note")


def _t(v: Optional[datetime]) -> Optional[str]:
    return v.isoformat() if v is not None else None


def _dt(v: Any) -> Optional[datetime]:
    if v is None:
        return None
    t = datetime.fromisoformat(v)
    if t.tzinfo is None:
        raise ValueError(f"a stored time without its offset: {v!r}")
    return t


def _uuid(v: Optional[str]) -> Optional[uuid.UUID]:
    """An id as the database holds it (the rules hold text). tests/unit/test_monitor_timelines.py swaps this for its ids, which are not
    UUIDs; tests/api/test_monitor_models.py stores through the real one."""
    return uuid.UUID(v) if v is not None else None


def _str(v: Any) -> Optional[str]:
    return str(v) if v is not None else None


def _get(row: Any, key: str) -> Any:
    """A column of a row: a model instance or a mapping (a Core row's `_mapping`, a dict)."""
    return row[key] if isinstance(row, Mapping) else getattr(row, key)


# ---- devices (endpoint_status.devices, app_devices) ----

def device_json(d: Device) -> Dict[str, Any]:
    """§3.9's shape (classify.Device.to_json), and the 0.1.0 agent's reachable flag, which the rules read."""
    return {**d.to_json(), "reachable": d.reachable}


def device_from_json(d: Mapping[str, Any]) -> Device:
    return Device(cls=d["class"], profile=d.get("profile") or "", ping=d.get("ping"), reachable=d.get("reachable"),
                  expires_s=d.get("expires_s"), vendor=d.get("vendor"), model=d.get("model"), firmware=d.get("firmware"),
                  ua=d.get("ua") or "", device=d.get("device"))


# ---- the instance (instance_health) ----

def status_read_json(r: StatusRead) -> Dict[str, Any]:
    return {"at": _t(r.at), "answered": r.answered, "error": r.error, "profiles": [list(p) for p in r.profiles], "uptime_s": r.uptime_s,
            "registrations": r.registrations, "agent": r.agent, "freeswitch": r.freeswitch,
            "operations": list(r.operations) if r.operations is not None else None, "calls": r.calls,
            "gateways": [list(g) for g in r.gateways] if r.gateways is not None else None}


def status_read_from_json(d: Mapping[str, Any]) -> StatusRead:
    ops, gws = d["operations"], d["gateways"]
    return StatusRead(_dt(d["at"]), d["answered"], d["error"], tuple((n, s) for n, s in d["profiles"]), d["uptime_s"], d["registrations"],
                      d["agent"], d["freeswitch"], tuple(ops) if ops is not None else None, d["calls"],
                      tuple((g, p, s) for g, p, s in gws) if gws is not None else None)


_INSTANCE_TIMES = ("state_since", "last_answer_at", "fail_since", "bad_since", "restarted_at", "drop_at", "trouble_since")


def instance_json(h: InstanceState) -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    for f in fields(InstanceState):
        v = getattr(h, f.name)
        out[f.name] = (_t(v) if f.name in _INSTANCE_TIMES else status_read_json(v) if f.name == "last" and v is not None else v)
    return out


def instance_from_json(d: Mapping[str, Any]) -> InstanceState:
    kw = {f.name: d[f.name] for f in fields(InstanceState)}
    for k in _INSTANCE_TIMES:
        kw[k] = _dt(kw[k])
    kw["last"] = status_read_from_json(kw["last"]) if kw["last"] is not None else None
    return InstanceState(**kw)


def gateway_json(g: GatewayState) -> Dict[str, Any]:
    return {"name": g.name, "profile": g.profile, "state": g.state, "status": g.status, "down": g.down, "bad_reads": g.bad_reads,
            "bad_since": _t(g.bad_since), "since": _t(g.since)}


def gateway_from_json(d: Mapping[str, Any]) -> GatewayState:
    return GatewayState(d["name"], d["profile"], d["state"], d["status"], d["down"], d["bad_reads"], _dt(d["bad_since"]), _dt(d["since"]))


def health_state(snap: Snapshot) -> Dict[str, Any]:
    """instance_health.rules_state."""
    return {"instance": instance_json(snap.health), "gateways": {k: gateway_json(g) for k, g in sorted(snap.gateways.items())},
            "sites": dict(sorted(snap.sites.items()))}


def health_columns(snap: Snapshot, now: datetime) -> Dict[str, Any]:
    """instance_health's columns after a cycle. What `status` reports of the engine (versions, operations, calls, profiles) is set only from
    an answer that carried it (not a failure), so an update keeps what the latest such answer said; the state, the latest read's error, and
    the uptime and registration count the rules keep are set always."""
    h, last = snap.health, snap.health.last
    cols: Dict[str, Any] = {
        "instance_id": _uuid(h.id), "collected_at": now, "state": h.state, "state_since": h.state_since,
        "agent_ok": last is not None and last.answered, "error": last.error if last is not None else None,
        "uptime_s": h.uptime_s, "registrations": h.registrations,
        "gateways": [{"profile": g.profile, "gateway": g.name, "state": g.state, "status": g.status, "down": g.down, "since": _t(g.since)}
                     for _k, g in sorted(snap.gateways.items())],
        "rules_state": health_state(snap),
    }
    if last is not None and last.answered and last.error is None:
        cols.update(agent_version=last.agent, freeswitch=last.freeswitch, calls=last.calls,
                    operations=list(last.operations) if last.operations is not None else None,
                    profiles=[{"name": n, "state": s} for n, s in last.profiles])
    return cols


def health_from_state(instance_id: str, state: Optional[Mapping[str, Any]]
                      ) -> Tuple[InstanceState, Dict[str, GatewayState], Dict[str, str]]:
    """instance_health.rules_state read back: the instance, its gateways, its sites. Nothing stored (or nothing readable): a new instance."""
    try:
        h = instance_from_json(state["instance"])  # type: ignore[index]
        if h.id != instance_id:
            raise ValueError("another instance's state")
        gateways = {str(k): gateway_from_json(v) for k, v in state["gateways"].items()}  # type: ignore[index]
        sites = {str(k): str(v) for k, v in state["sites"].items()}  # type: ignore[index]
    except UNREADABLE:
        return InstanceState(instance_id), {}, {}
    return h, gateways, sites


# ---- a phone system (system_status.rules_state) ----

def system_state(snap: Snapshot, phone_system_id: str) -> Dict[str, Any]:
    """system_status.rules_state for one phone system."""
    failing = snap.live_failing.get(phone_system_id)
    return {"live_at": _t(snap.live_at.get(phone_system_id)), "live_failing": [_t(failing[0]), failing[1]] if failing else None}


def system_from_state(state: Optional[Mapping[str, Any]]) -> Tuple[Optional[datetime], Optional[Tuple[datetime, Optional[str]]]]:
    try:
        live_at = _dt(state["live_at"])  # type: ignore[index]
        failing = state["live_failing"]  # type: ignore[index]
        since = _dt(failing[0]) if failing is not None else None
        if failing is not None and since is None:
            raise ValueError("a run of failed reads with no start")
        return live_at, (since, failing[1]) if since is not None else None
    except UNREADABLE:
        return None, None


# ---- endpoints (endpoint_status) ----

def endpoint_columns(e: Endpoint) -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    for f in fields(Endpoint):
        v = getattr(e, f.name)
        out[f.name] = (_uuid(v) if f.name in ENDPOINT_IDS else [device_json(d) for d in v] if f.name in ("devices", "app_devices")
                       else list(v) if f.name == "companions" else v)
    return out


def endpoint_from_row(row: Any) -> Endpoint:
    kw: Dict[str, Any] = {}
    for f in fields(Endpoint):
        v = _get(row, f.name)
        kw[f.name] = (str(v) if f.name in ENDPOINT_IDS else tuple(device_from_json(d) for d in v) if f.name in ("devices", "app_devices")
                      else tuple(v) if f.name == "companions" else v)
    return Endpoint(**kw)


# ---- problems (problem) and events (status_event) ----

def problem_columns(p: Problem) -> Dict[str, Any]:
    """Every column, for the INSERT of a problem `track` has just opened (its notices and acknowledgement are still null); `id` only when
    the problem has one, else the row's default gives it one (`with_problem_ids` names it first, for a monitor that keeps its snapshot)."""
    out: Dict[str, Any] = {}
    for f in fields(Problem):
        v = getattr(p, f.name)
        if f.name == "id" and v is None:
            continue
        out[f.name] = _uuid(v) if f.name in PROBLEM_IDS else dict(v) if f.name == "data" else v
    return out


def problem_updates(p: Problem) -> Dict[str, Any]:
    """The UPDATE of a problem already stored (one `track` kept, cleared or closed): its id and what the rules change (PROBLEM_RULES), never
    the notices nor the acknowledgement, which others may have written since this snapshot was loaded. The shape of SQLAlchemy's bulk
    UPDATE by primary key: `session.execute(update(MonitorProblem), [problem_updates(p) for p in ...])`."""
    if p.id is None:
        raise ValueError(f"{p.kind} {p.subject} has no id: a problem track has just opened is inserted (problem_columns)")
    cols = problem_columns(p)
    return {k: cols[k] for k in ("id",) + PROBLEM_RULES}


def with_problem_ids(c: Cycle, new_id: Callable[[], str] = lambda: str(uuid.uuid4())) -> Cycle:
    """The cycle with an id for each problem `track` has just opened, the same in `tracked.opened` and in the next snapshot. Insert them with
    these ids: a monitor that keeps its snapshot to the next cycle then updates the row it inserted, rather than inserting it again (which
    the one-open-problem index refuses)."""
    ids = {(p.kind, p.subject): new_id() for p in c.tracked.opened if p.id is None}

    def named(p: Problem) -> Problem:
        return replace(p, id=ids[(p.kind, p.subject)]) if p.id is None and (p.kind, p.subject) in ids else p
    return replace(c, tracked=replace(c.tracked, opened=tuple(map(named, c.tracked.opened))),
                   snapshot=replace(c.snapshot, problems=tuple(map(named, c.snapshot.problems))))


def problem_from_row(row: Any) -> Problem:
    return Problem(**{f.name: (_str(_get(row, f.name)) if f.name in PROBLEM_IDS else dict(_get(row, f.name)) if f.name == "data"
                               else _get(row, f.name)) for f in fields(Problem)})


def event_columns(ev: Event) -> Dict[str, Any]:
    """A status_event row (its id is the table's own). The detail is cut to the column's length."""
    return {"at": ev.at, "tenant_id": _uuid(ev.tenant_id), "site_id": _uuid(ev.site_id), "subject_type": ev.subject_type,
            "subject_id": ev.subject_id, "from_state": ev.from_state, "to_state": ev.to_state,
            "detail": ev.detail[:DETAIL_MAX] if ev.detail is not None else None}


# ---- a whole instance ----

def load(instance_id: str, health_rules_state: Optional[Mapping[str, Any]], systems: Iterable[Any], endpoints: Iterable[Any],
         problems: Iterable[Any]) -> Snapshot:
    """The Snapshot the next cycle starts from: instance_health.rules_state (None when there is no row yet), the instance's system_status
    rows (`phone_system_id`, `rules_state`), its endpoint_status rows and its open problem rows. An endpoint removed from the document
    stays in endpoint_status as removed; a monitor that keeps running drops it from its snapshot the cycle after (rules._step_systems), so
    it is left out here. (Put back in the document in that very cycle, it then starts as new rather than from removed: the same state,
    without the removed-to-never_seen event.)"""
    health, gateways, sites = health_from_state(instance_id, health_rules_state)
    live_at: Dict[str, datetime] = {}
    failing: Dict[str, Tuple[datetime, Optional[str]]] = {}
    for row in systems:
        at, run = system_from_state(_get(row, "rules_state"))
        key = str(_get(row, "phone_system_id"))
        if at is not None:
            live_at[key] = at
        if run is not None:
            failing[key] = run
    eps = {e.id: e for e in map(endpoint_from_row, endpoints) if e.state != "removed"}
    return Snapshot(health, eps, live_at, gateways, sites, tuple(problem_from_row(p) for p in problems), failing)


def systems_of(snap: Snapshot) -> List[str]:
    """The phone systems whose system_status.rules_state the snapshot has something for."""
    return sorted(set(snap.live_at) | set(snap.live_failing))


# ---- the admins' expectations (endpoint_setting) ----

def expects_of(phone_system_id: str, rows: Iterable[Any]) -> Dict[str, str]:
    """rules.System.expects for one phone system: endpoint id -> auto | yes | no, from endpoint_setting rows (model instances or mappings),
    only those of this phone system. A row is keyed by phone system and endpoint id together; read by the endpoint id alone, a row written
    under another phone system (staff may write one for any id) could set this phone system's endpoint to "no", which closes its problems
    as not monitored."""
    return {str(_get(r, "endpoint_id")): str(_get(r, "expect")) for r in rows if str(_get(r, "phone_system_id")) == phone_system_id}
