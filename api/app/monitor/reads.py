"""What the monitor stored, read for the pane's routes (docs/STEP5-PLAN.md §3.12, WP6): the Dashboard (routes/dashboard.py), its nav badge
(GET /tenants/{id}/problems) and the suite's home line (routes/summary.py). Never the engine: an answer built from these never reads it.

Two ways in:
- `stored(db, ps)`: as the person (row-level security: their organization's rows, and on rows with a site only their sites; staff rows
  never), except the engine's own state, which is Photon staff's (instance_health): it is read as the system, and only the instance's state,
  since when, the states the rules gave this phone system's sites and when FreeSWITCH last restarted (§3.1's restart sentence) leave it.
- `problems(db, ps)`: the open customer problems alone, as the person (the Dashboard nav item's badge).
- `stored_many(session, tenant ids)`: as the system, for /v1/summary, which has checked the person's access and keeps to their sites itself
  (app/monitor/pane.py `org_line`). Only customer problems are read.

`clock()` is the pane's "now": tests set it to the monitor's fake clock.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any, Dict, Iterable, List, Mapping, Optional, Tuple

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import SystemSession
from app.models import EndpointStatus, InstanceHealth, MonitorProblem, Person, PhoneSystem, SystemStatus
from app.monitor import store
from app.monitor.pane import Stored


def clock() -> datetime:
    return datetime.now(timezone.utc)


def _health(row: Optional[InstanceHealth], site_ids: Iterable[str]
            ) -> Tuple[str, Optional[datetime], Dict[str, str], Optional[datetime]]:
    if row is None:
        return "unknown", None, {}, None
    h, _g, sites = store.health_from_state(str(row.instance_id), row.rules_state)
    keep = set(site_ids)
    return row.state, row.state_since, {k: v for k, v in sites.items() if k in keep}, h.restarted_at


def build(system: Optional[SystemStatus], endpoints: Iterable[Any], problems: Iterable[Any], health: Optional[InstanceHealth]) -> Stored:
    """One phone system's Stored from its rows (any of them missing: the monitor has not written it yet)."""
    eps = tuple(store.endpoint_from_row(e) for e in endpoints)
    state, since, sites, restarted = _health(health, {e.site_id for e in eps})
    failing = store.system_from_state(system.rules_state)[1] if system is not None else None
    return Stored(endpoints=eps, live_at=system.live_at if system is not None else None, live_ok=bool(system and system.live_ok),
                  failing_since=failing[0] if failing else None, instance=state, instance_since=since, sites=sites,
                  problems=tuple(store.problem_from_row(p) for p in problems if p.audience == "customer"), restarted_at=restarted)


def _open_problems(tenant_ids: List[uuid.UUID]):
    return (select(MonitorProblem).where(MonitorProblem.tenant_id.in_(tenant_ids), MonitorProblem.closed_at.is_(None),
                                         MonitorProblem.audience == "customer"))


def stored(db: Session, ps: PhoneSystem) -> Stored:
    """One phone system as the person sees it (`db` is their session)."""
    system = db.get(SystemStatus, ps.id)
    eps = db.execute(select(EndpointStatus).where(EndpointStatus.phone_system_id == ps.id)).scalars().all()
    problems = db.execute(_open_problems([ps.tenant_id])).scalars().all()
    with SystemSession() as s:          # the engine's state is staff's: only what this phone system's pane needs leaves this function
        health = s.get(InstanceHealth, ps.instance_id)
        return build(system, eps, problems, health)


def problems(db: Session, ps: PhoneSystem) -> Stored:
    """The open customer problems alone, as the person sees them (the nav badge, asked on every page): no endpoints, no engine state."""
    rows = db.execute(_open_problems([ps.tenant_id])).scalars().all()
    return Stored(problems=tuple(store.problem_from_row(p) for p in rows))


def stored_many(s: Session, tenant_ids: List[uuid.UUID], system: Optional[Session] = None) -> Dict[uuid.UUID, Tuple[PhoneSystem, Stored]]:
    """Each organization's phone system and what the monitor stored for it, in a few queries: all as `s` (the system, for /v1/summary), or,
    with `system`, the rows as `s` (the person: row-level security is the second line) and the engine's state alone as `system`
    (instance_health is staff's: only what `build` keeps of it leaves this function)."""
    if not tenant_ids:
        return {}
    systems = s.execute(select(PhoneSystem).where(PhoneSystem.tenant_id.in_(tenant_ids))).scalars().all()
    ids = [p.id for p in systems]
    status = {r.phone_system_id: r for r in s.execute(select(SystemStatus).where(SystemStatus.phone_system_id.in_(ids))).scalars()} if ids else {}
    eps: Dict[uuid.UUID, List[EndpointStatus]] = {}
    for e in s.execute(select(EndpointStatus).where(EndpointStatus.phone_system_id.in_(ids))).scalars() if ids else ():
        eps.setdefault(e.phone_system_id, []).append(e)
    problems: Dict[uuid.UUID, List[MonitorProblem]] = {}
    for p in s.execute(_open_problems(list(tenant_ids))).scalars():
        problems.setdefault(p.tenant_id, []).append(p)
    instances = {p.instance_id for p in systems}
    health = {h.instance_id: h for h in (system or s).execute(select(InstanceHealth).where(InstanceHealth.instance_id.in_(instances))).scalars()} \
        if instances else {}
    return {p.tenant_id: (p, build(status.get(p.id), eps.get(p.id, []), problems.get(p.tenant_id, []), health.get(p.instance_id)))
            for p in systems}


def people(ids: Iterable[Optional[str]]) -> Mapping[str, str]:
    """Who acknowledged a problem, by name (read as the system: the person acted in this organization)."""
    want = {uuid.UUID(i) for i in ids if i}
    if not want:
        return {}
    with SystemSession() as s:
        return {str(p.id): p.name or p.email or "someone" for p in s.execute(select(Person).where(Person.id.in_(want))).scalars()}
