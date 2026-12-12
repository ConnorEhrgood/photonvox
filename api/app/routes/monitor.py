"""The all-customers level of the monitoring pane (docs/STEP5-PLAN.md §3.12, WP9): GET /monitor/customers.

- **An integrator** (and anyone with access to more than one organization) gets one line per organization where they may view the phone
  system (`vox.phone_system.view`), for the sites they may view it at: a partner's technician sees every customer of the partner they hold a
  grant in, a person limited to some sites hears only of theirs, a plain user gets no line, and an organization they hold no live grant in
  (another partner's, one the directory removed, a grant that expired) is never there. The Customers list (web/src/pages/Customers.tsx).
- **Photon staff** ask `?all=true` for every organization (Platform's Organizations tab): each line covers the whole organization and carries
  the staff-only fields (app/monitor/customers.py). Every organization in it where their own grant would not show them the whole line (no
  grant, a plain user's, one limited to some sites) is recorded in its audit log as `staff.viewed_monitor`, on every request, as /v1/summary
  records a staff read of one organization. Anyone else asking for it: 403.

What a line says is app/monitor/customers.py's (pure, CRITICAL). The rows are read **as the person** (row-level security is the second line
behind the reach worked out here: their organizations, their sites, customer problems only); the engine's state (instance_health, staff's),
the sites' names and the organizations' are read as the system, and only what a line needs of them leaves this module. Never the engine:
an answer built from the snapshot never reads it. Cached 30 seconds per person, question and reach (a grant ended or narrowed takes effect
at once; the audit is not cached: it is recorded before).
"""
from __future__ import annotations

import threading
import time
import uuid
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import bindparam, func, or_, select, true
from sqlalchemy.dialects.postgresql import ARRAY, UUID as PG_UUID
from sqlalchemy.orm import Session, aliased

from app import audit
from app.db import SystemSession, get_db
from app.deps import Who, current_person
from app.models import InstanceHealth, PbxInstance, StatusEvent, SystemStatus, Tenant
from app.monitor import customers, reads
from app.monitor.pane import Stored
from app.routes import summary
from app.routes.me import scope_json

router = APIRouter(prefix="/monitor")
CACHE_S = 30
_cache: Dict[Tuple[Any, ...], Tuple[float, Dict[str, Any]]] = {}
_cache_lock = threading.Lock()  # the route runs in FastAPI's threadpool: answers are kept and dropped under it (tests/unit/test_route_caches.py)
ALL = summary.ALL
CHANGE_SUBJECTS = ("endpoint", "site")       # an engine's or a gateway's change has no organization: staff's, never in a line
UUIDS = ARRAY(PG_UUID(as_uuid=True))


def _cached(key: Tuple[Any, ...], build) -> Dict[str, Any]:
    with _cache_lock:
        hit = _cache.get(key)
    if hit and time.monotonic() - hit[0] < CACHE_S:
        return hit[1]
    value = build()                     # outside the lock: one slow answer never holds up another person's
    now = time.monotonic()
    with _cache_lock:
        for k in [k for k, (t, _v) in _cache.items() if now - t > 2 * CACHE_S]:      # entries no longer fresh are dropped
            del _cache[k]
        _cache[key] = (now, value)
    return value


def _key(who: Who, all_: bool, reach: Dict[uuid.UUID, str], grants: Dict[uuid.UUID, Any]) -> Tuple[Any, ...]:
    """The person, the question and what they may see now (each organization, the sites the line covers, their own grant there): an answer
    cached before a grant ended or narrowed is never given after it."""
    return (str(who.id), all_, tuple(sorted(
        (str(t), r, *((g.role, g.source, summary._reach(g)) if (g := grants.get(t)) is not None else ())) for t, r in reach.items())))


def _changes(db: Session, where: Dict[uuid.UUID, Optional[List[uuid.UUID]]]) -> Dict[uuid.UUID, customers.Change]:
    """Each organization's latest change of a phone or a site at these sites (None: every site), read as the person, in one statement: a
    LATERAL read per organization, each an index read (ix_status_event_tenant_id). A site belongs to one organization, so the sites of every
    organization the person sees only in part are one list. A site's change made in the same read as its phones' is the one said: it sums
    them up ("Main office: Lost its connection")."""
    whole = [t for t, s in where.items() if s is None]
    some = [x for s in where.values() if s is not None for x in s]
    want = func.unnest(bindparam("organizations", list(where), type_=UUIDS)).table_valued("tid").render_derived()
    latest = (select(StatusEvent)
              .where(StatusEvent.tenant_id == want.c.tid, StatusEvent.subject_type.in_(CHANGE_SUBJECTS),
                     or_(StatusEvent.tenant_id.in_(whole), StatusEvent.site_id.in_(some)))
              .order_by(StatusEvent.at.desc(), (StatusEvent.subject_type == "site").desc(), StatusEvent.id.desc()).limit(1).lateral())
    ev = aliased(StatusEvent, latest)
    return {e.tenant_id: customers.Change(e.at, e.subject_type, e.subject_id, e.to_state, e.detail)
            for e in db.execute(select(ev).select_from(want).join(latest, true())).scalars()}


def _orgs(db: Session, reach: Dict[uuid.UUID, str], grants: Dict[uuid.UUID, Any], staff: bool) -> List[customers.Org]:
    ids = list(reach)
    if not ids:
        return []
    now = reads.clock()
    with SystemSession() as s:
        tenants = {t.id: t for t in s.execute(select(Tenant).where(Tenant.id.in_(ids))).scalars()}
        sites = summary._sites(s, ids)
        found = reads.stored_many(db, ids, system=s)
        # the engines' names and when the monitor last read each (a stopped monitor leaves the state it last judged: its age says so)
        engines = {i: (name, at) for i, name, at in s.execute(select(PbxInstance.id, PbxInstance.name, InstanceHealth.collected_at)
                                                                .outerjoin(InstanceHealth, InstanceHealth.instance_id == PbxInstance.id))} if staff else {}
    carrier = ({r.phone_system_id: r.carrier for r in db.execute(select(SystemStatus).where(
        SystemStatus.phone_system_id.in_([ps.id for ps, _st in found.values()]))).scalars()} if staff and found else {})
    keep = {t: tuple(x for x in sites[t] if reach[t] == ALL or x[0] in reach[t].split(",")) for t in ids}
    changes = _changes(db, {t: None if reach[t] == ALL else [uuid.UUID(x[0]) for x in keep[t]] for t in ids})
    out = []
    for t in ids:
        tenant = tenants[t]
        ps, st = found.get(t, (None, Stored()))
        state, words, published = summary._line(ps)
        grant = grants.get(t)
        out.append(customers.Org(
            id=str(t), name=tenant.name, status=tenant.status, slug=tenant.slug, demo=bool(tenant.demo),
            access={"role": grant.role, "source": grant.source, "scope": scope_json(grant)} if grant is not None else None,
            sites=keep[t], base=(state, words), published=published,
            phone_system={"status": ps.status, "version": ps.published_version} if ps is not None else None, stored=st,
            change=changes.get(t),
            instance=_instance(ps.instance_id, engines, st, now) if staff and ps else None,
            carrier=carrier.get(ps.id) if staff and ps else None))
    return out


def _instance(iid: uuid.UUID, engines: Dict[uuid.UUID, Tuple[str, Optional[datetime]]], st: Stored, now: datetime) -> Dict[str, Any]:
    """The engine a phone system runs on, for staff: its state as the monitor last judged it and `lag_s`, how long ago it read the engine
    (null: never), as /platform/instances says it; the web says "not read for N minutes" once that is older than the watchdog's 5 minutes."""
    name, at = engines.get(iid, ("", None))
    return {"id": str(iid), "name": name, "state": st.instance, "lag_s": max(0, int((now - at).total_seconds())) if at else None}


@router.get("/customers")
def get_customers(all: bool = Query(False), who: Who = Depends(current_person), db: Session = Depends(get_db)) -> Dict[str, Any]:  # noqa: A002
    grants = summary._reachable(db, who)
    if all:
        if not who.is_staff:
            raise HTTPException(status.HTTP_403_FORBIDDEN, {"code": "staff_only", "detail": "Every organization's line is for Photon staff."})
        ids = list(db.execute(select(Tenant.id).where(Tenant.status != "removed")).scalars())
        reach = {t: ALL for t in ids}
        # No grant there, or one that would not show them the whole line (a plain user's, one limited to some sites): a staff view
        unseen = [t for t in ids if t not in grants or summary._reach(grants[t]) != ALL]
        if unseen:
            # Photon staff reading more of an organization than their own grant shows them: recorded in each one's audit log, as every staff
            # view of a customer is
            with SystemSession() as s:
                for t in unseen:
                    audit.record(s, actor_id=who.id, actor_label=who.label, actor_source="platform", action="staff.viewed_monitor",
                                 tenant_id=t, target_type="organization", target_id=t)
                s.commit()
    else:
        reach = {t: r for t, r in ((t, summary._reach(g)) for t, g in grants.items()) if r is not None}
    return _cached(_key(who, all, reach, grants), lambda: customers.answer(_orgs(db, reach, grants, all), reads.clock(), staff=all))
