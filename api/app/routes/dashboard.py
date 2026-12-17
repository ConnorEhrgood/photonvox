"""The customer dashboard's data (app/dashboard.py): GET /tenants/{id}/dashboard?site=<slug>. For anyone who may view the phone system; a
person limited to some sites sees only those (and the whole organization means their sites). Cached ten seconds per organization and site
choice, so a wall of open dashboards asks the engine once; what each person may do about a problem is added to the shared answer on each
request.

The monitoring pane's customer level (docs/STEP5-PLAN.md §3.12, WP6): the Phones card, the open problems and where the phone status comes
from are read from what the monitor stored (app/monitor/reads.py, app/monitor/pane.py), so the pane, the alerts and the PhotonConsole feed
agree (decision 10); "Right now" (calls in progress, lines in use) stays a read of the engine on the request, so no call is stored.
GET /tenants/{id}/dashboard/phones is the Phones card, the problems and the sources alone (a site home's status card), and
GET /tenants/{id}/problems the open problems alone (the Dashboard nav item's badge): both from the snapshot, never the engine."""
from __future__ import annotations

import threading
import time
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import dashboard
from app.db import get_db
from app.deps import Ctx, require
from app.document import calls
from app.document.model import PhoneSystem as Document
from app.engine import service, upstreams
from app.models import EmergencyLocation, PhoneSystem, PhoneSystemVersion
from app.monitor import pane, reads
from app.routes import alerts as alert_routes
from app.routes.phone_system import VIEW, _instance
from app.routes.phones import _connected as _gdms_connected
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


def _where(db: Session, ctx: Ctx, site: Optional[str]) -> Tuple[List[Dict[str, Any]], Optional[str], PhoneSystem]:
    """The sites the person may view, the one chosen (?site= by slug or id; 404 if it is not theirs) and the phone system (404 if none)."""
    sites = [{"id": str(s.id), "slug": s.slug, "name": s.name, "timezone": s.timezone or "America/New_York"} for s in visible_sites(db, ctx, VIEW)]
    chosen: Optional[str] = None
    if site:
        chosen = next((s["id"] for s in sites if site in (s["slug"], s["id"])), None)
        if chosen is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, {"code": "no_site", "detail": "No such site."})
    ps = db.execute(select(PhoneSystem).where(PhoneSystem.tenant_id == ctx.tenant_id)).scalar_one_or_none()
    if ps is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, {"code": "no_phone_system", "detail": "This organization has no phone system yet."})
    return sites, chosen, ps


def _published(db: Session, ps: PhoneSystem) -> Document:
    v = db.execute(select(PhoneSystemVersion).where(PhoneSystemVersion.phone_system_id == ps.id,
                                                    PhoneSystemVersion.number == ps.published_version)).scalar_one()
    return Document.model_validate(v.document)


@router.get("/dashboard")
def get_dashboard(site: Optional[str] = Query(None, max_length=80), ctx: Ctx = Depends(require(VIEW, sites=True)), db: Session = Depends(get_db),
                  connect: service.Connect = Depends(get_connect)) -> Dict[str, Any]:
    sites, chosen, ps = _where(db, ctx, site)
    if ps.published_version is None:
        return {"published": False, "sites": [{"id": s["id"], "slug": s["slug"], "name": s["name"]} for s in sites], "site": chosen}
    key = (str(ctx.tenant_id), chosen or "", ",".join(sorted(s["id"] for s in sites)))
    with _lock:
        hit = _cache.get(key)
        if hit and time.monotonic() - hit[0] < CACHE_S:
            return _personal(db, ctx, hit[1])
    doc = _published(db, ps)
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
    out = dashboard.compute(doc, sites, chosen, raw, now, address, carrier, alert_routes.trunk_told(ctx.tenant_id))
    out.update({"published": True, "phone_system": {"status": ps.status, "version": ps.published_version}})
    out.update(_monitored(db, ctx, ps, doc, [(s["id"], s["name"]) for s in sites if chosen in (None, s["id"])], actions=False))
    with _lock:
        _cache[key] = (time.monotonic(), out)
        for k in [k for k, (t, _v) in _cache.items() if time.monotonic() - t > 60]:
            del _cache[k]
    return _personal(db, ctx, out)


def _personal(db: Session, ctx: Ctx, out: Dict[str, Any]) -> Dict[str, Any]:
    """The cached answer with what this person may do about each problem: everyone who sees the same sites shares the answer, but not what
    they may do (a whole-organization admin may acknowledge the engine's problem, an admin limited to those same sites may not)."""
    return {**out, "problems": alert_routes.decorate(db, ctx, [dict(t) for t in out["problems"]])}


@router.get("/dashboard/phones")
def get_dashboard_phones(site: Optional[str] = Query(None, max_length=80), ctx: Ctx = Depends(require(VIEW, sites=True)),
                         db: Session = Depends(get_db)) -> Dict[str, Any]:
    """The Dashboard's Phones card, open problems and sources alone (a site home's status card), for the chosen site or all the person's:
    from the monitor's snapshot, never the engine, so a page that only shows the phones' state costs the engine nothing and never waits
    on it."""
    sites, chosen, ps = _where(db, ctx, site)
    if ps.published_version is None:
        return {"published": False, "site": chosen}
    tz = next((s["timezone"] for s in sites if s["id"] == chosen), sites[0]["timezone"] if sites else "America/New_York")
    return {"published": True, "site": chosen, "timezone": tz,
            **_monitored(db, ctx, ps, _published(db, ps), [(s["id"], s["name"]) for s in sites if chosen in (None, s["id"])])}


def _gdms() -> Dict[str, Any]:
    """GDMS is the second source from Step 4 (§3.6). The monitor does not read it yet (phone_verdict gets gdms=None), so it is "connected"
    once Photon's GDMS account is (each phone's GDMS status is on the Phones page), else "not connected yet": never a failure."""
    return {"state": "connected" if _gdms_connected() else "not_connected", "as_of": None}


def _monitored(db: Session, ctx: Ctx, ps: PhoneSystem, doc: Document, sites: List[Tuple[str, str]], actions: bool = True) -> Dict[str, Any]:
    """The Phones card, the open problems and the sources, from the monitor's snapshot of the person's sites (the chosen one, or all);
    `actions`: with what the person may do about each problem (the Dashboard's cached answer adds them on each request)."""
    st = reads.stored(db, ps)
    card = pane.phones(st, sites, reads.clock())
    ring = {u.extension: u.ring for u in doc.users.values()}
    # users whose calls ring the PhotonVox app, connected now (A1): what callers get while their desk phone is offline is the app
    apps = {e.extension: e.site_id for e in st.endpoints if e.kind == "user" and e.app_devices and ring.get(e.extension, "everywhere") != "desk"}
    meanwhile = pane.meanwhile(st.problems, {k: s.unreachable for k, s in doc.sites.items()},
                               {u.extension: u.voicemail for u in doc.users.values()}, apps, *calls.offline_by_extension(doc))
    troubles = pane.troubles(st, sites, reads.people(p.acknowledged_by for p in st.problems), meanwhile)
    return {"phones": card, "problems": alert_routes.decorate(db, ctx, troubles) if actions else troubles,
            "sources": {"engine": {"state": card["state"], "since": card["since"], "as_of": card["as_of"]}, "gdms": _gdms()}}


@router.get("/problems")
def get_problems(ctx: Ctx = Depends(require(VIEW, sites=True)), db: Session = Depends(get_db)) -> Dict[str, Any]:
    """The open problems at the person's sites (and those with no site: the engine's, the carrier's), the most urgent first, and how many
    are not yet back to normal: the Dashboard nav item's badge, asked on every page. The problems alone, as the person: never the engine,
    nor the phones' rows or the engine's state."""
    ps = db.execute(select(PhoneSystem).where(PhoneSystem.tenant_id == ctx.tenant_id)).scalar_one_or_none()
    if ps is None:
        return {"problems": [], "open": 0}
    st = reads.problems(db, ps)
    rows = pane.troubles(st, [(str(s.id), s.name) for s in visible_sites(db, ctx, VIEW)], reads.people(p.acknowledged_by for p in st.problems))
    return {"problems": alert_routes.decorate(db, ctx, rows), "open": sum(1 for r in rows if r["cleared_at"] is None)}
