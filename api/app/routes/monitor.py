"""The all-customers level of the monitoring pane (docs/STEP5-PLAN.md §3.12, WP9): GET /monitor/customers.

- **An integrator** (and anyone with access to more than one organization) gets one line per organization where they may view the phone
  system (`vox.phone_system.view`), for the sites they may view it at: a partner's technician sees every customer of the partner they hold a
  grant in, a person limited to some sites hears only of theirs, a plain user gets no line, and an organization they hold no live grant in
  (another partner's, one the directory removed, a grant that expired) is never there. The Customers list (web/src/pages/Customers.tsx).
- **Photon staff** ask `?all=true` for every organization (Platform's Organizations tab): each line covers the whole organization and carries
  the staff-only fields (app/monitor/customers.py). Every organization in it where they hold no grant is recorded in its audit log as
  `staff.viewed_monitor`, on every request, as /v1/summary records a staff read of one organization. Anyone else asking for it: 403.

What a line says is app/monitor/customers.py's (pure, CRITICAL). The rows are read **as the person** (row-level security is the second line
behind the reach worked out here: their organizations, their sites, customer problems only); the engine's state (instance_health, staff's),
the sites' names and the organizations' are read as the system, and only what a line needs of them leaves this module. Never the engine:
an answer built from the snapshot never reads it. Cached 30 seconds per person and question (the audit is not: it is recorded before).
"""
from __future__ import annotations

import time
import uuid
from typing import Any, Dict, List, Optional, Tuple

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import audit
from app.db import SystemSession, get_db
from app.deps import Who, current_person
from app.models import PbxInstance, StatusEvent, SystemStatus, Tenant
from app.monitor import customers, reads
from app.monitor.pane import Stored
from app.routes import summary
from app.routes.me import scope_json

router = APIRouter(prefix="/monitor")
CACHE_S = 30
_cache: Dict[Tuple[str, bool], Tuple[float, Dict[str, Any]]] = {}
ALL = summary.ALL
CHANGE_SUBJECTS = ("endpoint", "site")       # an engine's or a gateway's change has no organization: staff's, never in a line


def _cached(key: Tuple[str, bool], build) -> Dict[str, Any]:
    hit = _cache.get(key)
    if hit and time.monotonic() - hit[0] < CACHE_S:
        return hit[1]
    value = build()
    now = time.monotonic()
    for k in [k for k, (t, _v) in _cache.items() if now - t > 2 * CACHE_S]:      # entries no longer fresh are dropped
        del _cache[k]
    _cache[key] = (now, value)
    return value


def _change(db: Session, tenant_id: uuid.UUID, sites: Optional[List[uuid.UUID]]) -> Optional[customers.Change]:
    """The latest change of a phone or a site at these sites (None: every site), read as the person. A site's change made in the same read
    as its phones' is the one said: it sums them up ("Main office: Lost its connection")."""
    q = select(StatusEvent).where(StatusEvent.tenant_id == tenant_id, StatusEvent.subject_type.in_(CHANGE_SUBJECTS))
    if sites is not None:
        q = q.where(StatusEvent.site_id.in_(sites))
    ev = db.execute(q.order_by(StatusEvent.at.desc(), (StatusEvent.subject_type == "site").desc(), StatusEvent.id.desc())
                    .limit(1)).scalar_one_or_none()
    return customers.Change(ev.at, ev.subject_type, ev.subject_id, ev.to_state, ev.detail) if ev is not None else None


def _orgs(db: Session, reach: Dict[uuid.UUID, str], grants: Dict[uuid.UUID, Any], staff: bool) -> List[customers.Org]:
    ids = list(reach)
    if not ids:
        return []
    with SystemSession() as s:
        tenants = {t.id: t for t in s.execute(select(Tenant).where(Tenant.id.in_(ids))).scalars()}
        sites = summary._sites(s, ids)
        found = reads.stored_many(db, ids, system=s)
        instances = {i.id: i.name for i in s.execute(select(PbxInstance)).scalars()} if staff else {}
    carrier = ({r.phone_system_id: r.carrier for r in db.execute(select(SystemStatus).where(
        SystemStatus.phone_system_id.in_([ps.id for ps, _st in found.values()]))).scalars()} if staff and found else {})
    out = []
    for t in ids:
        tenant = tenants[t]
        where = reach[t]
        keep = tuple(x for x in sites[t] if where == ALL or x[0] in where.split(","))
        ps, st = found.get(t, (None, Stored()))
        state, words, published = summary._line(ps)
        grant = grants.get(t)
        out.append(customers.Org(
            id=str(t), name=tenant.name, status=tenant.status, slug=tenant.slug, demo=bool(tenant.demo),
            access={"role": grant.role, "source": grant.source, "scope": scope_json(grant)} if grant is not None else None,
            sites=keep, base=(state, words), published=published,
            phone_system={"status": ps.status, "version": ps.published_version} if ps is not None else None, stored=st,
            change=_change(db, t, None if where == ALL else [uuid.UUID(x[0]) for x in keep]),
            instance={"id": str(ps.instance_id), "name": instances.get(ps.instance_id, ""), "state": st.instance} if staff and ps else None,
            carrier=carrier.get(ps.id) if staff and ps else None))
    return out


@router.get("/customers")
def get_customers(all: bool = Query(False), who: Who = Depends(current_person), db: Session = Depends(get_db)) -> Dict[str, Any]:  # noqa: A002
    grants = summary._reachable(db, who)
    if all:
        if not who.is_staff:
            raise HTTPException(status.HTTP_403_FORBIDDEN, {"code": "staff_only", "detail": "Every organization's line is for Photon staff."})
        ids = list(db.execute(select(Tenant.id).where(Tenant.status != "removed")).scalars())
        reach = {t: ALL for t in ids}
        unseen = [t for t in ids if t not in grants]
        if unseen:
            # Photon staff reading organizations they hold no grant in: recorded in each one's audit log, as every staff view of a customer is
            with SystemSession() as s:
                for t in unseen:
                    audit.record(s, actor_id=who.id, actor_label=who.label, actor_source="platform", action="staff.viewed_monitor",
                                 tenant_id=t, target_type="organization", target_id=t)
                s.commit()
    else:
        reach = {t: r for t, r in ((t, summary._reach(g)) for t, g in grants.items()) if r is not None}
    return _cached((str(who.id), all), lambda: customers.answer(_orgs(db, reach, grants, all), reads.clock(), staff=all))
