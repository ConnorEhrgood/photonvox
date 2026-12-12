"""The customer dashboard's data (app/dashboard.py): GET /tenants/{id}/dashboard?site=<slug>. For anyone who may view the phone system; a
person limited to some sites sees only those (and the whole organization means their sites). Cached ten seconds per organization and site
choice, so a wall of open dashboards asks the engine once.

The monitoring pane's customer level (docs/STEP5-PLAN.md §3.12, WP6): the Phones card, the open problems and where the phone status comes
from are read from what the monitor stored (app/monitor/reads.py, app/monitor/pane.py), so the pane, the alerts and the PhotonConsole feed
agree (decision 10); "Right now" (calls in progress, lines in use) stays a read of the engine on the request, so no call is stored.
GET /tenants/{id}/problems is the same open problems alone, for the Dashboard nav item's badge: from the snapshot, never the engine."""
from __future__ import annotations

import threading
import time
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import dashboard
from app.db import get_db
from app.deps import Ctx, require
from app.document.model import PhoneSystem as Document
from app.engine import service, upstreams
from app.models import EmergencyLocation, PhoneSystem, PhoneSystemVersion
from app.monitor import pane, reads
from app.routes.phone_system import VIEW, _instance
from app.routes.platform import get_connect
from app.routes.tenants import visible_sites

router = APIRouter(prefix="/tenants/{tenant_id}")
CACHE_S = 10.0
_cache: Dict[Tuple[str, str, str], Tuple[float, Dict[str, Any]]] = {}
_lock = threading.Lock()
# The engine's answer per organization, whatever site is chosen, and one engine read per organization at a time (audit VOX-A-4): requests that
# arrive while it is read wait for it and share it, so open dashboards and varied site choices cannot hold the engine role's few connections.
_raw: Dict[str, Tuple[float, datetime, Any]] = {}
_flights: Dict[str, threading.Lock] = {}


def _gathered(key: str, fetch) -> Tuple[datetime, Any]:
    with _lock:
        flight = _flights.setdefault(key, threading.Lock())
    with flight:
        with _lock:
            hit = _raw.get(key)
            if hit and time.monotonic() - hit[0] < CACHE_S:
                return hit[1], hit[2]
        now = datetime.now(timezone.utc)
        raw = fetch(now)
        with _lock:
            _raw[key] = (time.monotonic(), now, raw)
        return now, raw


def _address(a: Dict[str, Any]) -> str:
    street = " ".join(x for x in (a.get("street"), a.get("unit")) if x)
    tail = " ".join(x for x in (a.get("state"), a.get("zip")) if x)
    return ", ".join(x for x in (street, a.get("city"), tail) if x)


@router.get("/dashboard")
def get_dashboard(site: Optional[str] = Query(None, max_length=80), ctx: Ctx = Depends(require(VIEW, sites=True)), db: Session = Depends(get_db),
                  connect: service.Connect = Depends(get_connect)) -> Dict[str, Any]:
    sites = [{"id": str(s.id), "slug": s.slug, "name": s.name, "timezone": s.timezone or "America/New_York"} for s in visible_sites(db, ctx, VIEW)]
    chosen: Optional[str] = None
    if site:
        chosen = next((s["id"] for s in sites if site in (s["slug"], s["id"])), None)
        if chosen is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, {"code": "no_site", "detail": "No such site."})
    ps = db.execute(select(PhoneSystem).where(PhoneSystem.tenant_id == ctx.tenant_id)).scalar_one_or_none()
    if ps is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, {"code": "no_phone_system", "detail": "This organization has no phone system yet."})
    if ps.published_version is None:
        return {"published": False, "sites": [{"id": s["id"], "slug": s["slug"], "name": s["name"]} for s in sites], "site": chosen}
    key = (str(ctx.tenant_id), chosen or "", ",".join(sorted(s["id"] for s in sites)))
    with _lock:
        hit = _cache.get(key)
        if hit and time.monotonic() - hit[0] < CACHE_S:
            return hit[1]
    v = db.execute(select(PhoneSystemVersion).where(PhoneSystemVersion.phone_system_id == ps.id,
                                                    PhoneSystemVersion.number == ps.published_version)).scalar_one()
    doc = Document.model_validate(v.document)
    instance = _instance(ps)
    carrier = {upstreams.gateway_uuid(str(instance.id), u["key"]) for u in instance.upstreams} | set((instance.own_gateways or {}).values())
    address = {}
    for loc in db.execute(select(EmergencyLocation).where(EmergencyLocation.tenant_id == ctx.tenant_id)).scalars():
        for sid, s in doc.sites.items():
            if str(loc.site_id) == sid and loc.key == s.emergency_location:
                address[sid] = _address(loc.address or {})
    def fetch(at: datetime) -> Any:
        eng, agent = connect(instance)
        try:
            return dashboard.gather(eng, agent, ps.domain_name, str(ps.domain_uuid), at)
        finally:
            eng.dispose()
    now, raw = _gathered(str(ctx.tenant_id), fetch)
    out = dashboard.compute(doc, sites, chosen, raw, now, address, carrier)
    out.update({"published": True, "phone_system": {"status": ps.status, "version": ps.published_version}})
    out.update(_monitored(db, ps, doc, [(s["id"], s["name"]) for s in sites if chosen in (None, s["id"])]))
    with _lock:
        _cache[key] = (time.monotonic(), out)
        for k in [k for k, (t, _v) in _cache.items() if time.monotonic() - t > 60]:
            del _cache[k]
    return out


def _monitored(db: Session, ps: PhoneSystem, doc: Document, sites: List[Tuple[str, str]]) -> Dict[str, Any]:
    """The Phones card, the open problems and the sources, from the monitor's snapshot of the person's sites (the chosen one, or all)."""
    st = reads.stored(db, ps)
    card = pane.phones(st, sites, reads.clock())
    meanwhile = pane.meanwhile(st.problems, {k: s.unreachable for k, s in doc.sites.items()},
                               {u.extension: u.voicemail for u in doc.users.values()})
    return {"phones": card, "problems": pane.troubles(st, sites, reads.people(p.acknowledged_by for p in st.problems), meanwhile),
            # GDMS is the second source from Step 4 (§3.6): until then it reads "not connected yet", never a failure
            "sources": {"engine": {"state": card["state"], "since": card["since"], "as_of": card["as_of"]},
                        "gdms": {"state": "not_connected", "as_of": None}}}


@router.get("/problems")
def get_problems(ctx: Ctx = Depends(require(VIEW, sites=True)), db: Session = Depends(get_db)) -> Dict[str, Any]:
    """The open problems at the person's sites (and those with no site: the engine's, the carrier's), the most urgent first, and how many
    are not yet back to normal: the Dashboard nav item's badge. From the monitor's snapshot: never the engine."""
    ps = db.execute(select(PhoneSystem).where(PhoneSystem.tenant_id == ctx.tenant_id)).scalar_one_or_none()
    if ps is None:
        return {"problems": [], "open": 0}
    st = reads.stored(db, ps)
    rows = pane.troubles(st, [(str(s.id), s.name) for s in visible_sites(db, ctx, VIEW)], reads.people(p.acknowledged_by for p in st.problems))
    return {"problems": rows, "open": sum(1 for r in rows if r["cleared_at"] is None)}
