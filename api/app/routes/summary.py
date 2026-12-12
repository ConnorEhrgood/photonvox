"""GET /v1/summary: PhotonVox's one-line status for the suite's home dashboard (photonid docs/HOME-PLAN.md; the contract is photonid's
directory/contract/summary.schema.json, copied in tests/directory_contract). Called by the PhotonID account app with the person's own token, so a
token issued to that app is accepted here, and only here (app/deps.py).

What it says comes from what PhotonVox already keeps (never a call to an engine on the request): each phone system's state and published
version, and what the monitor stored of its phones and problems (docs/STEP5-PLAN.md §3.12, WP6; app/monitor/pane.py `org_line`). Once the
monitor has read a phone system the line counts its phones ("7 of 7 phones online") and names what is wrong ("Main office lost its
connection"), and `sites` has a line for each site with phones: down while its outage is open, attention while some of its phones are
offline. Before that, the line says "phones not monitored yet"; while the monitor's snapshot is stale, it says so instead of guessing.

Who sees what: a person who may view the phone system (vox.phone_system.view) gets the monitored line for the sites they may view it at (a
person limited to some sites hears only of theirs); anyone else with access to the organization gets the phone system's own state alone.
Cached 30 seconds per organization and site reach, and the line across organizations per person and what they may see now (each
organization and their reach there, as /monitor/customers keys its answer): a grant revoked, narrowed or lowered is the next answer's,
never up to 30 seconds later.
"""
from __future__ import annotations

import threading
import time
import uuid
from typing import Any, Dict, List, Optional, Tuple

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import access, audit
from app.access import Grant
from app.db import SystemSession, get_db
from app.deps import Who, current_person_any_app
from app.models import Access, PhoneSystem, Site, Tenant, utcnow
from app.monitor import pane, reads
from app.routes.phone_system import VIEW

router = APIRouter(prefix="/v1")
CACHE_S = 30
_cache: Dict[Tuple[str, ...], Tuple[float, Dict[str, Any]]] = {}
_cache_lock = threading.Lock()  # the route runs in FastAPI's threadpool: answers are kept and dropped under it (tests/unit/test_route_caches.py)
NOT_MONITORED = pane.NOT_MONITORED
ALL = "*"                       # a site reach: every site (a whole-organization viewer, or Photon staff)


def _line(ps: Optional[PhoneSystem]) -> Tuple[str, str, bool]:
    """(state, words, published) for one organization's phone system itself."""
    if ps is None:
        return "unknown", "No phone system yet", False
    if ps.status == "ready":
        return "ok", f"Phone system up to date (version {ps.published_version})", True
    if ps.status == "changed":
        return "attention", "Changes made outside PhotonVox were found", True
    if ps.status == "failed":
        return "attention", "The last change could not be published", True
    if ps.status == "publishing":
        return "ok", "A change is being published", True
    return "unknown", "Being set up", False


def _reachable(db: Session, who: Who) -> Dict[uuid.UUID, Grant]:
    now = utcnow()
    rows = db.execute(select(Access, Tenant).join(Tenant, Tenant.id == Access.tenant_id).where(Access.person_id == who.id)).all()
    grants = {t.id: Grant.from_row(a) for a, t in rows if t.status != "removed"}
    return {t: g for t, g in grants.items() if access.is_active(g, now)}


def _reach(grant: Optional[Grant]) -> Optional[str]:
    """Where the person may view the phone system: ALL, a sorted list of site ids joined by ",", or None (they may not view it).
    No grant at all is Photon staff reading an organization (checked by the caller)."""
    if grant is None:
        return ALL
    view = access.narrowed(grant, VIEW)
    if not access.allowed(view, VIEW, utcnow()):
        return None
    return ALL if view.reach_all else ",".join(sorted(str(s) for s in view.reach_sites))


def _sites(s: Session, tenant_ids: List[uuid.UUID]) -> Dict[uuid.UUID, List[Tuple[str, str]]]:
    out: Dict[uuid.UUID, List[Tuple[str, str]]] = {t: [] for t in tenant_ids}
    if tenant_ids:
        for site in s.execute(select(Site).where(Site.tenant_id.in_(tenant_ids), Site.status == "active").order_by(Site.name)).scalars():
            out[site.tenant_id].append((str(site.id), site.name))
    return out


def _org(ps: PhoneSystem, stored: pane.Stored, sites: List[Tuple[str, str]], reach: Optional[str]) -> pane.Line:
    st, words, published = _line(ps)
    keep = sites if reach == ALL or reach is None else [x for x in sites if x[0] in set(reach.split(","))]
    return pane.org_line((st, words), published, reach is not None, stored, keep, reads.clock())


def _across_key(who: Who, reachable: Dict[uuid.UUID, Grant]) -> Tuple[str, ...]:
    """The line across organizations: the person and what they may see now (each organization they reach and where they may view its
    phone system there), so an answer cached before a grant ended, narrowed or was lowered is never given after it."""
    return ("person", str(who.id), *sorted(f"{t}={_reach(g)}" for t, g in reachable.items()))


def _cached(key: Tuple[str, ...], build) -> Dict[str, Any]:
    with _cache_lock:
        hit = _cache.get(key)
    if hit and time.monotonic() - hit[0] < CACHE_S:
        return hit[1]
    value = build()                     # outside the lock: one slow answer never holds up another person's
    now = time.monotonic()
    with _cache_lock:
        for k in [k for k, (t, _v) in _cache.items() if now - t > 60]:      # entries no longer fresh are dropped (audit VOX-A-12)
            del _cache[k]
        _cache[key] = (now, value)
    return value


@router.get("/summary")
def summary(response: Response, organization: Optional[uuid.UUID] = Query(None), who: Who = Depends(current_person_any_app),
            db: Session = Depends(get_db)) -> Dict[str, Any]:
    response.headers["Cache-Control"] = f"private, max-age={CACHE_S}"
    reachable = _reachable(db, who)
    if organization is not None:
        if organization not in reachable and not who.is_staff:
            raise HTTPException(status.HTTP_403_FORBIDDEN, {"code": "no_access", "detail": "No access to this organization in PhotonVox."})
        if organization not in reachable:
            # Photon staff reading an organization they hold no grant in: recorded, as every staff view of a customer is (audit VOX-A-8).
            with SystemSession() as s:
                audit.record(s, actor_id=who.id, actor_label=who.label, actor_source="platform", action="staff.viewed_summary",
                             tenant_id=organization, target_type="organization", target_id=organization)
                s.commit()
        reach = _reach(reachable.get(organization))

        def one() -> Dict[str, Any]:
            with SystemSession() as s:      # the person's access was checked above; the line keeps to the sites they may view it at
                found = reads.stored_many(s, [organization]).get(organization)
                sites = _sites(s, [organization])[organization]
            if found is None:
                st, words, _p = _line(None)
                line = pane.Line(st, words)
            else:
                line = _org(found[0], found[1], sites, reach)
            return {"product": "vox", "organization_id": str(organization), "as_of": utcnow().isoformat(), "state": line.state,
                    "summary": line.summary, "sites": [{"site_id": sid, "state": s, "summary": w} for sid, s, w in line.sites]}
        return _cached(("org", str(organization), str(reach)), one)

    def across() -> Dict[str, Any]:
        with SystemSession() as s:
            # The demo organization is not counted across organizations (docs/DEMO.md): its own line above still answers.
            demos = set(s.execute(select(Tenant.id).where(Tenant.id.in_(list(reachable)), Tenant.demo.is_(True))).scalars()) if reachable else set()
            counted = [t for t in reachable if t not in demos]
            found = reads.stored_many(s, counted)
            sites = _sites(s, list(found))
        lines = [_org(ps, stored, sites[t], _reach(reachable[t])) for t, (ps, stored) in found.items()]
        st, line = pane.across(lines, len(found), len(counted))
        return {"product": "vox", "organization_id": None, "as_of": utcnow().isoformat(), "state": st, "summary": line, "sites": []}
    return _cached(_across_key(who, reachable), across)
