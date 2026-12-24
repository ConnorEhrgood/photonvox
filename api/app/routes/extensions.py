"""The extension and phone level of the monitoring pane (docs/STEP5-PLAN.md §3.12, WP8), for anyone who may view the phone system, each
route kept to the sites where the person holds its capability (another organization's extensions, and one at another site, read as "not
found"):

- GET /tenants/{id}/phones/ext?site=: every extension at the person's sites (or the chosen one), the worst first, each with its verdict
  and its two sources: the phone system (registered, and the devices it lists: desk phones, door stations, softphones and the PhotonVox
  app side by side) and Grandstream (Step 4's phones on the extension, with GDMS's status; "Not connected yet" until Photon's GDMS account
  is). Step 4's own list, GET /tenants/{id}/phones (the phones added through GDMS, per MAC, with their progress), stays beside it: the
  plan's `GET /tenants/{id}/phones?site=` is that route, so the extensions are listed at /phones/ext, as the web's page addresses are.
- GET /tenants/{id}/phones/ext/{extension}: one extension: its verdict, devices (class, model, firmware, profile, ping, expiry), Step 4's
  phones on it, its last 50 state changes, its open problems (and its site's outage) with what the person may do about each, the
  expectation, where calls go while it is offline, and `actions` (app/monitor/phone_level.py, rules.actions_for).
- POST /tenants/{id}/phones/ext/{extension}/check: Check now: one `live` read of the phone system through its vox-agent (the monitor's
  bounded client: 10 s at most), throttled to CHECKS_PER_MINUTE per organization. It answers what the engine says of the extension and
  changes nothing stored; the pane follows at the monitor's next read.
- PUT /tenants/{id}/phones/ext/{extension}/expect: auto, yes (expected: monitored before a phone connects) or no (not monitored), written as
  the person to endpoint_setting under the phone system and the endpoint together (migration 0015's policy: only an endpoint the monitor
  has listed at one of their sites), and audited. The monitor reads it at its next round. Needs `vox.phone_system.build` at the
  extension's site.

Every answer but Check now is built from what the monitor stored and Step 4's phone records, read as the person (row-level security
behind the sites kept here), never from the engine; the engine's state (instance_health) is read as the system by app/monitor/reads.py.
"""
from __future__ import annotations

import uuid
from collections.abc import Mapping
from dataclasses import replace
from datetime import datetime
from typing import Any, Callable, ContextManager, Dict, List, Literal, Optional, Set, Tuple

from fastapi import APIRouter, Depends, HTTPException, Path, Query, status
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import audit
from app.db import get_db
from app.deps import Ctx, require
from app.document import calls
from app.document.model import PhoneSystem as Document
from app.engine import service
from app.engine.agent import ReadAgent
from app.gdms.client import colon
from app.models import EndpointSetting, EndpointStatus, PbxInstance, Phone, PhoneSystem, Site, StatusEvent, utcnow
from app.monitor import pane, phone_level, reads, rules, store
from app.monitor.classify import MonitorSettings
from app.monitor.collector import error_name
from app.routes import alerts as alert_routes
from app.routes.dashboard import _gdms, _published, _where
from app.routes.phone_system import VIEW, _instance
from app.routes.phones import _connected as _gdms_connected
from app.routes.tenants import visible_sites
from app.throttle import Throttle

router = APIRouter(prefix="/tenants/{tenant_id}")
BUILD = "vox.phone_system.build"
EXTENSION = Path(pattern=r"^[0-9]{1,10}$")
# Check now: per organization, in this process (one API process today; a shared limiter would be needed with several).
check_throttle = Throttle(limit=phone_level.CHECKS_PER_MINUTE, window_s=60)
TOO_MANY = (f"Phones here were checked {phone_level.CHECKS_PER_MINUTE} times in the last minute. Try again in a minute; the page also "
            "updates by itself.")


def get_check() -> Callable[[PbxInstance], ContextManager[Tuple[Any, ReadAgent]]]:  # overridden in tests
    """The engine as Check now reads it: the monitor's bounded client (service.connect_monitor), of which only the agent is used."""
    return service.connect_monitor


def _who(ctx: Ctx) -> Dict[str, Any]:
    return {"actor_id": ctx.who.id, "actor_label": ctx.who.label, "actor_source": ctx.grant.source, "tenant_id": ctx.tenant_id}


def _level(db: Session, ps: PhoneSystem) -> phone_level.Level:
    """The phone system as the monitor stored it (endpoints and problems as the person), whether Photon's GDMS account is connected, and
    which of the instance's profiles ping (read as the system: instances are Photon staff's; only the profile names leave here)."""
    st = reads.stored(db, ps)
    return phone_level.Level.of(st, reads.clock(), _gdms_connected(), MonitorSettings.from_json(_instance(ps).monitor).pinging_profiles)


def _desk_phones(db: Session, ps: PhoneSystem, sites: Set[str]) -> List[phone_level.DeskPhone]:
    """Step 4's phones of this phone system at these sites, as the person reads them, oldest first; never their address."""
    rows = db.execute(select(Phone).where(Phone.tenant_id == ps.tenant_id, Phone.phone_system_id == ps.id, Phone.state != "removed")
                      .order_by(Phone.created_at)).scalars()
    return [phone_level.DeskPhone(str(p.id), p.user_key, str(p.site_id), colon(p.mac), p.model or (p.gdms or {}).get("model") or "", p.state,
                                  (p.gdms or {}).get("status") or "unknown", (p.gdms or p.provision or {}).get("firmware") or "", p.gdms_checked_at,
                                  bool(p.adopted), p.error or "", p.vendor, _seen(p)) for p in rows if str(p.site_id) in sites]


def _seen(p: Phone) -> Optional[datetime]:
    """When a Yealink phone last fetched its settings (app/yealink/deliver.py)."""
    at = (p.provision or {}).get("last_at")
    return datetime.fromisoformat(at) if at else None


def _settings(db: Session, ps: PhoneSystem) -> Dict[str, EndpointSetting]:
    """The expectations of this phone system's endpoints the person may read (0015: only at their sites), by endpoint id. Read by the phone
    system and the endpoint together, never the endpoint alone (app/monitor/store.py expects_of)."""
    rows = db.execute(select(EndpointSetting).where(EndpointSetting.phone_system_id == ps.id)).scalars()
    return {str(r.endpoint_id): r for r in rows}


def _sources(lv: phone_level.Level) -> Dict[str, Any]:
    v = lv.view
    return {"engine": {"state": v.state, "since": phone_level._iso(v.since), "as_of": phone_level._iso(lv.st.live_at)}, "gdms": _gdms()}


def _extension(db: Session, ctx: Ctx, extension: str, capability: str) -> Tuple[PhoneSystem, Document, rules.EndpointSpec, Site]:
    """The published phone system and the extension (a user's or a door station's) at a site where the person holds `capability`;
    "not found" otherwise, whether it is at another of the organization's sites or nowhere."""
    ps = db.execute(select(PhoneSystem).where(PhoneSystem.tenant_id == ctx.tenant_id)).scalar_one_or_none()
    if ps is None or ps.published_version is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, {"code": "not_published", "detail": "The phone system is not running yet."})
    doc = _published(db, ps)
    sites = {str(s.id): s for s in visible_sites(db, ctx, capability)}
    spec = next((s for s in rules.expected_endpoints(str(ps.id), str(ps.tenant_id), doc) if s.extension == extension and s.site_id in sites),
                None)
    if spec is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, {"code": "no_extension", "detail": f"There is no extension {extension} at your sites."})
    return ps, doc, spec, sites[spec.site_id]


# ---- the Phones page ----

@router.get("/phones/ext")
def list_extensions(site: Optional[str] = Query(None, max_length=80), ctx: Ctx = Depends(require(VIEW, sites=True)),
                    db: Session = Depends(get_db)) -> Dict[str, Any]:
    sites, chosen, ps = _where(db, ctx, site)
    slim = [{"id": s["id"], "slug": s["slug"], "name": s["name"]} for s in sites]
    if ps.published_version is None:
        return {"published": False, "site": chosen, "sites": slim}
    doc = _published(db, ps)
    names = [(s["id"], s["name"]) for s in sites if chosen in (None, s["id"])]
    tz = next((s["timezone"] for s in sites if s["id"] == chosen), sites[0]["timezone"] if sites else "America/New_York")
    lv = _level(db, ps)
    expects = {k: r.expect for k, r in _settings(db, ps).items()}
    rows = phone_level.rows(lv, rules.expected_endpoints(str(ps.id), str(ps.tenant_id), doc), _desk_phones(db, ps, {s["id"] for s in sites}),
                            expects, dict(names))
    return {"published": True, "site": chosen, "sites": slim, "timezone": tz, "summary": phone_level.summary(pane.phones(lv.st, names, lv.now)),
            "sources": _sources(lv), "rows": rows}


# ---- one extension ----

@router.get("/phones/ext/{extension}")
def get_extension(extension: str = EXTENSION, ctx: Ctx = Depends(require(VIEW, sites=True)), db: Session = Depends(get_db)) -> Dict[str, Any]:
    ps, doc, spec, site = _extension(db, ctx, extension, VIEW)
    lv = _level(db, ps)
    e = lv.endpoint(spec)
    setting = _settings(db, ps).get(spec.id)
    who = reads.people([str(setting.set_by)] if setting is not None and setting.set_by else [])
    expect = phone_level.Expectation(setting.expect, who.get(str(setting.set_by)), setting.set_at) if setting is not None \
        else phone_level.Expectation()
    # its problems (its own, and its site's outage) as the Dashboard says them, with what this person may do about each
    own = replace(lv.st, problems=phone_level.mine(lv.st, spec))
    user = doc.users.get(spec.doc_key) if spec.kind == "user" else None
    unreachable = doc.sites[spec.site_id].unreachable if spec.site_id in doc.sites else "voicemail"
    ring = {u.extension: u.ring for u in doc.users.values()}
    apps = {x.extension: x.site_id for x in lv.st.endpoints if x.kind == "user" and x.app_devices and ring.get(x.extension, "everywhere") != "desk"}
    meanwhile = pane.meanwhile(own.problems, {k: s.unreachable for k, s in doc.sites.items()},
                               {u.extension: u.voicemail for u in doc.users.values()}, apps, *calls.offline_by_extension(doc))
    troubles = alert_routes.decorate(db, ctx, pane.troubles(own, [(spec.site_id, site.name)],
                                                            reads.people(p.acknowledged_by for p in own.problems), meanwhile))
    caps = phone_level.capabilities_at(lambda c: ctx.can(c, site.id))
    out = phone_level.detail(lv, spec, phone_level.phones_for(spec, _desk_phones(db, ps, {spec.site_id})), expect, caps,
                             any(t["cleared_at"] is None for t in troubles))
    events = db.execute(select(StatusEvent).where(StatusEvent.subject_type == "endpoint", StatusEvent.subject_id == spec.id)
                        .order_by(StatusEvent.at.desc(), StatusEvent.id.desc()).limit(phone_level.EVENTS_MAX)).scalars()
    out.update({"published": True, "site": {"id": str(site.id), "slug": site.slug, "name": site.name, "timezone": site.timezone or "America/New_York"},
                "problems": troubles, "events": [phone_level.event_json(ev.at, ev.from_state, ev.to_state, ev.detail) for ev in events],
                "offline_calls": phone_level.offline_calls(spec.kind, unreachable, user.voicemail if user else False, user.ring if user else "desk", e,
                                                      calls.offline_words(doc, spec.doc_key) if user else None),
                "sources": _sources(lv)})
    return out


@router.post("/phones/ext/{extension}/check")
def check_now(extension: str = EXTENSION, ctx: Ctx = Depends(require(VIEW, sites=True)), db: Session = Depends(get_db),
              connect: Callable[[PbxInstance], ContextManager[Tuple[Any, ReadAgent]]] = Depends(get_check)) -> Dict[str, Any]:
    ps, doc, spec, _site = _extension(db, ctx, extension, VIEW)
    if not check_throttle.allow(str(ctx.tenant_id)):
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, {"code": "too_many_checks", "detail": TOO_MANY})
    instance = _instance(ps)
    settings = MonitorSettings.from_json(instance.monitor)
    doors = {d.extension for d in doc.doors.values()}
    domain = ps.domain_name
    db.rollback()                 # nothing is written: no transaction stays open while the agent is asked
    now = reads.clock()
    try:
        with connect(instance) as (_engine, agent):          # the engine's database is never connected to: only its agent is asked
            answer = agent.live(domain)
    except Exception as e:  # noqa: BLE001 - every failure is a check that failed, said in a sentence
        return phone_level.check_failed(error_name(e), now)
    if not isinstance(answer, Mapping):
        return phone_level.check_failed("AgentError 200", now)
    return phone_level.check(answer, spec, doors, settings, now)


class ExpectIn(BaseModel):
    expect: Literal["auto", "yes", "no"]


@router.put("/phones/ext/{extension}/expect")
def set_expect(body: ExpectIn, extension: str = EXTENSION, ctx: Ctx = Depends(require(BUILD, sites=True)),
               db: Session = Depends(get_db)) -> Dict[str, Any]:
    ps, _doc, spec, _site = _extension(db, ctx, extension, BUILD)
    eid = uuid.UUID(spec.id)
    listed = db.execute(select(EndpointStatus).where(EndpointStatus.phone_system_id == ps.id, EndpointStatus.id == eid)).scalar_one_or_none()
    if listed is None:
        raise HTTPException(status.HTTP_409_CONFLICT, {"code": "not_listed_yet", "detail": "PhotonVox has not read this extension yet. "
                            "Try again in a minute."})
    row = _settings(db, ps).get(spec.id)
    before = row.expect if row is not None else "auto"
    now = utcnow()
    if row is None:
        db.add(EndpointSetting(phone_system_id=ps.id, endpoint_id=eid, tenant_id=ps.tenant_id, expect=body.expect, set_by=ctx.who.id, set_at=now))
    else:
        row.expect, row.set_by, row.set_at = body.expect, ctx.who.id, now
    db.flush()
    audit.record(db, **_who(ctx), action="endpoint.expect_set", target_type="endpoint", target_id=eid, extension=spec.extension,
                 kind=spec.kind, before=before, after=body.expect)
    db.commit()
    return {"expect": phone_level.expectation_json(phone_level.Expectation(body.expect, ctx.who.label, now), store.endpoint_from_row(listed)),
            "applies": "at the monitor's next read, within a minute"}
