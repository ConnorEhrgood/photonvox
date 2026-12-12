"""PhotonConsole's connection to PhotonVox (docs/STEP5-PLAN.md §3.11, WP10; contract/console-feed/README.md): the organization's admins
make a token with scope `vox:read` (Settings → PhotonConsole connection; shown once, kept as a hash, revocable: app/tokens.py), and
PhotonConsole reads the organization's phone system with it, never writing anything:

    GET /integrations/console/v1/phone-systems?timezone=<IANA>      the monitoring feed (contract/console-feed/schema.json)

- **Served only from what the monitor stored** (app/monitor/feed.py builds it from the rows read here, as the system: the caller is a
  token, not a person). Answering never reads an engine: no route here takes `get_connect`, and tests hold `service.connect` and
  `connect_monitor` to refusing.
- **`timezone`** must be one of the organization's sites' timezones (400 otherwise); the default is its main site's: the timezone most of
  the published document's users and doors are in (`_main`). It sets the day and month windows.
- **Cached `CACHE_S` per organization and timezone, in this process; at most `PER_MINUTE` answers a minute per token** (429 after, cached
  ones included: the limit is the token's, not the engine's). The cache is read and written under a lock: the route runs in FastAPI's
  threadpool, and several organizations' polls land together. `Cache-Control: no-store` on the feed (200), its 400 and its 429 (the
  token's 401 and 403 come from app/tokens.py, and FastAPI's 422 for a `timezone` over 64 characters, without it).
- A `vox:entry` token is 403 here, and this route's `vox:read` token is 403 on PhotonEntry's (app/tokens.py); an organization the directory
  removed is 401. The token's first use each day is in the organization's audit log.
"""
from __future__ import annotations

import threading
import time
import uuid
from collections import Counter
from typing import Any, Dict, Optional, Tuple
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import tokens
from app.db import SystemSession
from app.document.model import PhoneSystem as Document
from app.models import (EndpointStatus, InstanceHealth, MonitorProblem, PbxInstance, PhoneSystem, PhoneSystemVersion, Site, SystemStatus,
                        Tenant)
from app.monitor import feed, reads, rules, store
from app.monitor.collector import gateway_ids, site_timezones
from app.throttle import Throttle

manage = APIRouter(prefix="/tenants/{tenant_id}/integrations")
router = APIRouter(prefix="/integrations/console/v1")
tokens.kind_routes(manage, tokens.CONSOLE)

CACHE_S = 15
PER_MINUTE = 30
NO_STORE = {"Cache-Control": "no-store"}
caller = tokens.token_caller(tokens.CONSOLE)
_cache: Dict[Tuple[uuid.UUID, str], Tuple[float, Dict[str, Any]]] = {}
_cache_lock = threading.Lock()
# Per token, in this process (one API process today; a shared limiter would be needed with several).
feed_throttle = Throttle(limit=PER_MINUTE, window_s=60)


def _zones(sites: Dict[str, Site]) -> Dict[str, None]:
    """Every timezone of the organization's active sites that the feed can name (a known IANA zone, in the schema's shape)."""
    out: Dict[str, None] = {}
    for s in sites.values():
        tz = s.timezone or "UTC"
        if s.status == "active" and feed.TIMEZONE.match(tz):
            try:
                ZoneInfo(tz)
            except (ZoneInfoNotFoundError, ValueError):
                continue
            out[tz] = None
    return out


def _main(doc: Optional[Document], sites: Dict[str, Site], zones: Dict[str, None]) -> str:
    """The default timezone, the main site's: the one most of the published document's users and doors are in; on a tie (or with none),
    the earlier in the monitor's own order (collector.site_timezones); UTC when no site has one the feed can name. Not simply the document's
    first site: it is stored as JSONB, which keeps an object's keys in its own order (by length, then bytes), so that would be whichever
    site id sorts first."""
    placed = (*doc.users.values(), *doc.doors.values()) if doc else ()
    phones = Counter(sites[x.site].timezone or "UTC" for x in placed if x.site in sites)
    return max((z for z in site_timezones(doc or Document(), sites) if z in zones), key=lambda z: phones[z], default="UTC")


def _system(s: Session, ps: PhoneSystem, doc: Optional[Document]) -> feed.System:
    """The phone system as the monitor stored it, and the published document's users, doors and site order."""
    row = s.get(SystemStatus, ps.id)
    eps = s.execute(select(EndpointStatus).where(EndpointStatus.phone_system_id == ps.id)).scalars().all()
    problems = s.execute(select(MonitorProblem).where(MonitorProblem.tenant_id == ps.tenant_id, MonitorProblem.closed_at.is_(None),
                                                      MonitorProblem.audience == "customer")).scalars().all()
    instance = s.get(PbxInstance, ps.instance_id)
    stored = reads.build(row, eps, problems, s.get(InstanceHealth, ps.instance_id))
    specs = rules.expected_endpoints(str(ps.id), str(ps.tenant_id), doc) if doc is not None else ()
    gateways = gateway_ids(instance) if instance is not None else {}
    routing = (instance.routing or {}) if instance is not None else {}
    routed = list(routing.get("national") or []) + [k for keys in routing.values() for k in keys or []]
    return feed.System(
        id=str(ps.id), status=ps.status, specs=specs, site_order=tuple(doc.sites) if doc is not None else (), stored=stored,
        good_at=store.system_from_state(row.rules_state)[0] if row is not None else None,
        registrations=row.registrations if row is not None else None, active_calls=row.active_calls if row is not None else None,
        trunk_channels=row.trunk_channels if row is not None else None, usage=(row.usage or {}) if row is not None else {},
        usage_at=row.usage_at if row is not None else None, usage_error=row.usage_error if row is not None else None,
        gateways=gateways, primary=next((k for k in routed if k in gateways), None))


def _cached(key: Tuple[uuid.UUID, str]) -> Optional[Dict[str, Any]]:
    with _cache_lock:
        hit = _cache.get(key)
    return hit[1] if hit and time.monotonic() - hit[0] < CACHE_S else None


def _keep(key: Tuple[uuid.UUID, str], body: Dict[str, Any]) -> None:
    """Keeps an answer, dropping those no longer fresh (another thread may be keeping its own: hence the lock)."""
    with _cache_lock:
        now = time.monotonic()
        for k in [k for k, (t, _b) in _cache.items() if now - t >= CACHE_S]:
            del _cache[k]
        _cache[key] = (now, body)


@router.get("/phone-systems")
def phone_systems(response: Response, tz: Optional[str] = Query(None, alias="timezone", max_length=64),
                  c: tokens.Caller = Depends(caller)) -> Dict[str, Any]:
    if not feed_throttle.allow(str(c.token_id)):
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, f"At most {PER_MINUTE} requests a minute; ask again in a minute.",
                            headers={**NO_STORE, "Retry-After": "30"})
    response.headers.update(NO_STORE)
    key = (c.tenant_id, tz or "")
    hit = _cached(key)
    if hit is not None:
        return hit
    with SystemSession() as s:
        tenant = s.get(Tenant, c.tenant_id)
        sites = {str(x.id): x for x in s.execute(select(Site).where(Site.tenant_id == c.tenant_id)).scalars()}
        ps = s.execute(select(PhoneSystem).where(PhoneSystem.tenant_id == c.tenant_id)).scalar_one_or_none()
        doc = None
        if ps is not None and ps.published_version is not None:
            v = s.execute(select(PhoneSystemVersion).where(PhoneSystemVersion.phone_system_id == ps.id,
                                                           PhoneSystemVersion.number == ps.published_version)).scalar_one()
            doc = Document.model_validate(v.document)
        zones = _zones(sites)
        main = _main(doc, sites, zones)
        if tz is not None and tz not in zones:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "timezone: one of the organization's sites' timezones "
                                f"({', '.join(sorted(zones)) or 'it has none'})", headers=NO_STORE)
        org = feed.Org(str(tenant.id), tenant.name, {k: x.name for k, x in sites.items()})
        body = feed.document(org, _system(s, ps, doc) if ps is not None else None, tz or main, reads.clock())
    _keep(key, body)
    return body
