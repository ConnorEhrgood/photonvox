from __future__ import annotations

import re
import uuid
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app import audit, crypto, emergency, retention
from app.carrier import service as carrier_service
from app.config import settings
from app.engine import service, upstreams
from app.db import SystemSession, get_db
from app.deps import Who, platform_admin, require_administrator
from app.document.model import E164
from app.netaddr import inside
from app.models import (AlertMail, CarrierRequest, EmergencyLocation, HeldNumber, InstanceHealth, MonitorProblem, MonitorState, PbxInstance,
                        PhoneSystem, SyncState, Tenant, utcnow)
from app.monitor import reads, watchdog
from app.monitor.classify import MonitorSettings

router = APIRouter(prefix="/platform")
_inside = inside           # the agent URL's rule (audit VOX-A-10), shared with the gateway client (app/netaddr.py)


@router.get("/organizations")
def organizations(who: Who = Depends(platform_admin), db: Session = Depends(get_db)) -> List[Dict[str, Any]]:
    """PhotonVox's view of every organization entitled to it: its name, plan, region and products. Not its phone system or people: to open a
    customer, staff need a grant there like anyone else (as partner "Photon"), and that is audited (suite §5). The same Platform tab also shows
    each organization's monitoring line (its phones, outside calls, open problems and last change, which can name a person: STEP5-PLAN §3.12,
    WP9) through GET /monitor/customers?all=true, and every organization it shows staff more of than their own grant there would is recorded
    in its audit log as `staff.viewed_monitor`."""
    return [{"id": str(t.id), "name": t.name, "status": t.status, "plan_key": t.plan_key, "home_region": t.home_region, "products": list(t.products or []),
             "partner_id": str(t.partner_id) if t.partner_id else None}
            for t in db.execute(select(Tenant).order_by(Tenant.name)).scalars()]


@router.get("/directory")
def directory_status(who: Who = Depends(platform_admin)) -> Dict[str, Any]:
    """How current our copy of the directory is. Read as the system: `sync_state` is the sync's own and the app role cannot see it."""
    with SystemSession() as s:
        st = s.get(SyncState, 1)
        if st is None:
            return {"cursor": 0, "last_pull_at": None, "last_ok_at": None, "last_error": None}
        return {"cursor": st.cursor, "last_pull_at": st.last_pull_at.isoformat() if st.last_pull_at else None,
                "last_ok_at": st.last_ok_at.isoformat() if st.last_ok_at else None, "last_error": st.last_error}


# ---- engines (instances) ----

class UpstreamIn(BaseModel):
    key: str = Field(pattern=r"^[a-z0-9][a-z0-9-]{0,39}$")
    proxy: str = Field(min_length=3, max_length=120)
    addresses: List[str] = Field(min_length=1)


class InstanceIn(BaseModel):
    name: str = Field(pattern=r"^[a-z0-9][a-z0-9-]{0,79}$")
    region: str = "us-east"
    role: str = Field("active", pattern=r"^(active|standby|draining)$")
    hostname: str = Field(min_length=1, max_length=120)
    database_url: str = Field(min_length=10)
    # No agent: an engine whose domains are only adopted (decision 32) until vox-agent is installed there.
    agent_url: Optional[str] = Field(None, pattern=r"^https?://[A-Za-z0-9.:\[\]-]+(:[0-9]+)?/?$")

    @field_validator("agent_url")
    @classmethod
    def _plain_http_only_inside(cls, url: Optional[str]) -> Optional[str]:
        """https://, or plain http:// only to a private, overlay or loopback address (audit VOX-A-10): the agent's secret is never sent (requests
        are signed), but its answers (door calls, registrations) would cross the internet in clear."""
        if url and url.startswith("http://") and not _inside(url[len("http://"):].rstrip("/").rpartition(":")[0] or url[len("http://"):]):
            raise ValueError("plain http:// is allowed only to a private, overlay or loopback address; use https://")
        return url
    agent_secret: Optional[str] = Field(None, min_length=32, max_length=200)
    upstreams: List[UpstreamIn]
    routing: Dict[str, List[str]]
    emergency_upstream: str
    # The engine's own gateways, hand-built (the live engine, decision 32): routing then names them by key, PhotonVox writes no upstream and
    # Apply refuses the instance. Key -> the existing gateway's id.
    own_gateways: Dict[str, uuid.UUID] = Field(default_factory=dict)
    # Its phones and calls are simulated (staging, for the demo organization only): set when it is registered, never changed after.
    simulated: bool = False


def _instance_json(i: PbxInstance) -> Dict[str, Any]:
    return {"id": str(i.id), "name": i.name, "region": i.region, "role": i.role, "hostname": i.hostname, "agent_kind": (i.agent or {}).get("kind"),
            "upstreams": i.upstreams, "own_gateways": i.own_gateways or {}, "simulated": bool(i.simulated), "routing": i.routing, "emergency_upstream": i.emergency_upstream, "versions": i.versions,
            "email": {k: v for k, v in (i.email or {}).items()}, "email_password_set": bool(i.email_password_sealed),
            "maintenance_until": i.maintenance_until.strftime("%Y-%m-%dT%H:%M:%SZ") if i.maintenance_until else None}


def _t(t: Optional[datetime]) -> Optional[str]:
    return t.strftime("%Y-%m-%dT%H:%M:%SZ") if t else None


def _carrier_keys(i: PbxInstance) -> Dict[str, str]:
    """The instance's carrier gateways: the engine's gateway id -> its key (PhotonVox's upstreams, or the engine's own gateways)."""
    keys = {upstreams.gateway_uuid(str(i.id), u["key"]): u["key"] for u in i.upstreams or []}
    keys.update({str(v): k for k, v in (i.own_gateways or {}).items()})
    return keys


def _gateways(i: PbxInstance, h: Optional[InstanceHealth], stock: Dict[str, int]) -> List[Dict[str, Any]]:
    """Each carrier gateway of the instance with what the monitor last read of it (the rules' `down` after two reads, and since when), and
    how many numbers Photon holds in stock from that carrier; then any other gateway the engine reported (no key, no stock)."""
    seen = {str(g.get("gateway")): g for g in (h.gateways if h is not None else []) if isinstance(g, dict)}
    keys = _carrier_keys(i)

    def row(gid: str, key: Optional[str]) -> Dict[str, Any]:
        g = seen.get(gid, {})
        return {"key": key, "gateway": gid, "profile": g.get("profile"), "state": g.get("state"), "status": g.get("status"),
                "down": g.get("down"), "since": g.get("since"), "stock": stock.get(key, 0) if key else None}
    return ([row(gid, k) for gid, k in sorted(keys.items(), key=lambda kv: kv[1])]
            + [row(gid, None) for gid in sorted(seen) if gid not in keys])


def _health(h: Optional[InstanceHealth], now: datetime) -> Optional[Dict[str, Any]]:
    """What the monitor last read of the engine (STEP5-PLAN §3.12's Platform row): its state and since, when it was read (`lag_s`: how long
    ago: the collector's lag for this engine), and what vox-agent's `status` said."""
    if h is None:
        return None
    return {"state": h.state, "since": _t(h.state_since), "collected_at": _t(h.collected_at), "lag_s": max(0, int((now - h.collected_at).total_seconds())),
            "agent_ok": h.agent_ok, "error": h.error, "agent_version": h.agent_version, "operations": h.operations, "freeswitch": h.freeswitch,
            "uptime_s": h.uptime_s, "registrations": h.registrations, "calls": h.calls, "profiles": h.profiles or []}


def _staff_problem(p: MonitorProblem) -> Dict[str, Any]:
    return {"id": str(p.id), "kind": p.kind, "severity": p.severity, "whose": p.whose, "words": p.words, "since": _t(p.since or p.opened_at),
            "cleared_at": _t(p.cleared_at), "told_at": _t(p.staff_notified_at)}


@router.get("/instances")
def instances(who: Who = Depends(platform_admin), db: Session = Depends(get_db)) -> List[Dict[str, Any]]:
    """Every engine with its health as the monitor last read it (STEP5-PLAN §3.12, WP9), how the monitor reads it (its settings and whether
    it has a login of its own), its carrier gateways' state with the number stock of each carrier, its phone systems, and Photon staff's
    open problems on it (an engine broken or restarted, an upstream down, PhotonVox unable to see it). Read as the person: all of it is staff's
    (row-level security: privileged only)."""
    now = reads.clock()
    rows = db.execute(select(PbxInstance).order_by(PbxInstance.name)).scalars().all()
    ids = [i.id for i in rows]
    health = {h.instance_id: h for h in db.execute(select(InstanceHealth).where(InstanceHealth.instance_id.in_(ids))).scalars()} if ids else {}
    problems: Dict[uuid.UUID, List[MonitorProblem]] = {}
    for p in db.execute(select(MonitorProblem).where(MonitorProblem.instance_id.in_(ids), MonitorProblem.audience == "staff",
                                                     MonitorProblem.closed_at.is_(None))
                        .order_by(MonitorProblem.opened_at, MonitorProblem.subject)).scalars() if ids else ():
        problems.setdefault(p.instance_id, []).append(p)
    systems: Dict[uuid.UUID, List[int]] = {}
    for iid, published in db.execute(select(PhoneSystem.instance_id, PhoneSystem.published_version)).all():
        systems.setdefault(iid, []).append(published)
    stock = _stock(db)
    out = []
    for i in rows:
        mine = systems.get(i.id, [])
        out.append({**_instance_json(i), "health": _health(health.get(i.id), now),
                    "monitor": {**MonitorSettings.from_json(i.monitor).to_json(), "own_login": bool(i.monitor_database_url_sealed)},
                    "gateways": _gateways(i, health.get(i.id), stock),
                    "phone_systems": {"total": len(mine), "published": sum(1 for v in mine if v is not None)},
                    "problems": [_staff_problem(p) for p in problems.get(i.id, [])]})
    return out


def _stock(db: Session) -> Dict[str, int]:
    """Photon's number stock (assigned to no organization), by carrier."""
    return {c: n for c, n in db.execute(select(HeldNumber.carrier, func.count()).where(HeldNumber.tenant_id.is_(None))
                                        .group_by(HeldNumber.carrier)).all()}


FAILED_WINDOW = timedelta(days=1)
FRAUD_BREAKER = "Planned for Step 2: a daily spend limit per organization that stops outside calls (never 911)."


@router.get("/monitor")
def monitor_health(who: Who = Depends(platform_admin), db: Session = Depends(get_db)) -> Dict[str, Any]:
    """The monitor's own health (decision 9): when it last completed a pass (`running` while that is fresher than the worker's watchdog
    allows, `stopped` after, `never` with no pass yet); the alerts' mode; the alert emails that failed in the last day, with why (§3.7
    Sending, step 4: shown on Platform as well as in the staff daily summary); Photon's number stock; and the fraud breaker, not built."""
    now = reads.clock()
    with SystemSession() as s:          # monitor_state is the system's alone (0015: no grant to the API's role)
        st = s.get(MonitorState, 1)
        last, usage, host = (st.last_cycle_at, st.last_usage_at, st.host) if st is not None else (None, None, "")
    failed = db.execute(select(AlertMail, Tenant.name).outerjoin(Tenant, Tenant.id == AlertMail.tenant_id)
                        .where(AlertMail.status == "failed", AlertMail.created_at >= now - FAILED_WINDOW)
                        .order_by(AlertMail.created_at.desc())).all()
    stock = _stock(db)
    return {
        "monitor": {"state": "never" if last is None else "stopped" if now - last >= watchdog.STALE_AFTER else "running",
                    "last_cycle_at": _t(last), "last_usage_at": _t(usage), "host": host,
                    "lag_s": max(0, int((now - last).total_seconds())) if last else None, "stale_after_s": int(watchdog.STALE_AFTER.total_seconds())},
        "alerts": {"mode": settings.monitor_alerts, "ops_email": bool(settings.ops_alert_email)},
        "failed_mails": [{"id": str(m.id), "created_at": _t(m.created_at), "audience": m.audience, "event": m.event,
                          "organization": name if m.tenant_id else None, "to": m.to_address, "subject": m.subject, "reason": m.reason,
                          "tries": m.tries, "exempt": m.exempt} for m, name in failed],
        "stock": {"total": sum(stock.values()), "by_carrier": dict(sorted(stock.items()))},
        "fraud_breaker": {"state": "not_built", "words": FRAUD_BREAKER},
    }


@router.get("/retention")
def records(who: Who = Depends(platform_admin)) -> Dict[str, Any]:
    """How long records of 911 and alert email are kept, and what is past it (app/retention.py; read only). As the system: they are of every organization."""
    with SystemSession() as s:
        return {"kinds": retention.overview(s, utcnow())}


@router.post("/instances", status_code=201)
def add_instance(body: InstanceIn, who: Who = Depends(platform_admin), db: Session = Depends(get_db)) -> Dict[str, Any]:
    """Register an engine. Its database login and its vox-agent secret are sealed at once and never shown again."""
    if bool(body.agent_url) != bool(body.agent_secret):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, {"code": "bad_agent", "detail": "An agent needs both its address and its secret."})
    if body.own_gateways and body.upstreams:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, {"code": "bad_routing", "detail": "An instance's upstreams are either PhotonVox's or its own, not both."})
    keys = {u.key for u in body.upstreams} | set(body.own_gateways)
    if body.emergency_upstream not in keys or not body.routing.get("national") or any(k not in keys for ks in body.routing.values() for k in ks):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, {"code": "bad_routing", "detail": "Routing and 911 must name upstreams of this instance, with one for national calls."})
    i = PbxInstance(name=body.name, region=body.region, role=body.role, hostname=body.hostname, database_url_sealed=crypto.seal(body.database_url),
                    agent={"kind": "http", "url": body.agent_url} if body.agent_url else {"kind": "none"},
                    agent_secret_sealed=crypto.seal(body.agent_secret) if body.agent_secret else "",
                    upstreams=[u.model_dump() for u in body.upstreams], routing=body.routing, emergency_upstream=body.emergency_upstream,
                    own_gateways={k: str(v) for k, v in body.own_gateways.items()}, simulated=body.simulated)
    db.add(i)
    db.flush()
    audit.record(db, actor_id=who.id, actor_label=who.label, actor_source="platform", action="instance.added", target_type="pbx_instance", target_id=i.id,
                 name=i.name)
    db.commit()
    return _instance_json(i)


# ---- the emergency address queue (R1: validated by hand) and requests to carriers (decision 31) ----

@router.get("/emergency-locations")
def pending_locations(who: Who = Depends(platform_admin), db: Session = Depends(get_db)) -> List[Dict[str, Any]]:
    rows = db.execute(select(EmergencyLocation, Tenant.name).join(Tenant, Tenant.id == EmergencyLocation.tenant_id)
                      .where(EmergencyLocation.status == "pending").order_by(EmergencyLocation.created_at)).all()
    return [{"id": str(loc.id), "organization": name, "site_id": str(loc.site_id), "key": loc.key, "address": loc.address} for loc, name in rows]


class Verdict(BaseModel):
    ok: bool
    note: str = Field("", max_length=1000)
    reference: str = Field("", max_length=200)


@router.post("/emergency-locations/{location_id}/validate")
def validate_location(location_id: uuid.UUID, body: Verdict, who: Who = Depends(platform_admin)) -> Dict[str, Any]:
    """Staff's answer on an address. As the system, like every staff change to a customer's records: the audit entry names the organization,
    which staff are not members of, and must commit with the change."""
    with SystemSession() as s:
        loc = s.get(EmergencyLocation, location_id)
        if loc is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Not found")
        if loc.status != "pending":
            # A verdict is given once (audit VOX-A-7): a validated address that a live version or a carrier request relies on is not withdrawn
            # here, and a rejected one is corrected by the customer entering it again (a new pending address under the same key).
            raise HTTPException(status.HTTP_409_CONFLICT, {"code": "decided", "detail": f"This address was already {loc.status}."})
        loc.status, loc.note, loc.validated_by_label, loc.validated_at = ("validated" if body.ok else "rejected"), body.note, who.label, utcnow()
        audit.record(s, actor_id=who.id, actor_label=who.label, actor_source="platform", action="emergency_location.validated" if body.ok else
                     "emergency_location.rejected", tenant_id=loc.tenant_id, target_type="emergency_location", target_id=loc.id)
        s.commit()
        return {"id": str(loc.id), "status": loc.status}


@router.get("/carrier-requests")
def carrier_requests(who: Who = Depends(platform_admin), db: Session = Depends(get_db)) -> List[Dict[str, Any]]:
    rows = db.execute(select(CarrierRequest, Tenant.name).join(Tenant, Tenant.id == CarrierRequest.tenant_id)
                      .where(CarrierRequest.status.in_(("open", "sent"))).order_by(CarrierRequest.created_at)).all()
    return [{"id": str(r.id), "organization": name, "carrier": r.carrier, "method": r.method, "status": r.status, "items": r.items,
             "reference": r.reference, "created_at": r.created_at.isoformat(), "sent_at": r.sent_at.isoformat() if r.sent_at else None,
             "email": emergency.compose(r, name)} for r, name in rows]


def _request(db: Session, request_id: uuid.UUID, statuses: tuple) -> CarrierRequest:
    req = db.get(CarrierRequest, request_id)
    if req is None or req.status not in statuses:
        raise HTTPException(status.HTTP_404_NOT_FOUND, {"code": "no_request", "detail": "There is no such request waiting."})
    return req


@router.post("/carrier-requests/{request_id}/sent")
def request_sent(request_id: uuid.UUID, body: Verdict, who: Who = Depends(platform_admin)) -> Dict[str, Any]:
    """Staff sent it themselves (the carrier's portal or by hand): the ticket number or a note goes in `reference`."""
    with SystemSession() as s:     # the numbers' state is the system's to change (the app role only reads it)
        req = _request(s, request_id, ("open",))
        emergency.mark_sent(s, req, body.reference or "sent by hand", method="ticket" if body.reference else None)
        audit.record(s, actor_id=who.id, actor_label=who.label, actor_source="platform", action="carrier_request.sent", tenant_id=req.tenant_id,
                     target_type="carrier_request", target_id=req.id, reference=body.reference)
        s.commit()
        return {"id": str(req.id), "status": req.status}


@router.post("/carrier-requests/{request_id}/close")
def request_closed(request_id: uuid.UUID, body: Verdict, who: Who = Depends(platform_admin)) -> Dict[str, Any]:
    """The carrier's answer: confirmed (`ok`) or rejected, with a note."""
    with SystemSession() as s:
        req = _request(s, request_id, ("open", "sent"))
        emergency.close(s, req, body.ok, who.label, body.note)
        audit.record(s, actor_id=who.id, actor_label=who.label, actor_source="platform", action="carrier_request.confirmed" if body.ok else
                     "carrier_request.rejected", tenant_id=req.tenant_id, target_type="carrier_request", target_id=req.id)
        s.commit()
        return {"id": str(req.id), "status": req.status}


class EmailIn(BaseModel):
    host: str = Field(min_length=3, max_length=200)
    port: int = Field(587, ge=1, le=65535)
    secure: str = Field("tls", pattern=r"^(tls|ssl|none)$")
    username: str = Field("", max_length=200)
    password: str = Field("", max_length=500)
    from_: str = Field(alias="from", pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
    from_name: str = Field("", max_length=100)


def get_connect() -> service.Connect:  # overridden in tests
    return service.connect


def get_page_connect() -> service.PageConnect:  # overridden in tests
    """An engine as a page may read it: the monitor's way (read only, short limits, one connection), never a publish's 310 seconds."""
    return service.connect_monitor


@router.put("/instances/{instance_id}/email")
def set_email(instance_id: uuid.UUID, body: EmailIn, who: Who = Depends(platform_admin), db: Session = Depends(get_db)) -> Dict[str, Any]:
    """The instance's outgoing mail (voicemail to email). The password (a Postmark server token) is sealed; leaving it empty keeps the one set."""
    i = db.get(PbxInstance, instance_id)
    if i is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not found")
    i.email = {"host": body.host, "port": body.port, "secure": body.secure, "username": body.username, "from": body.from_, "from_name": body.from_name}
    if body.password:
        i.email_password_sealed = crypto.seal(body.password)
    audit.record(db, actor_id=who.id, actor_label=who.label, actor_source="platform", action="instance.email_set", target_type="pbx_instance",
                 target_id=i.id, host=body.host)
    db.commit()
    return _instance_json(i)


class MaintenanceIn(BaseModel):
    until: Optional[datetime] = None


MAINTENANCE_MAX = timedelta(days=2)


@router.put("/instances/{instance_id}/maintenance")
def set_maintenance(instance_id: uuid.UUID, body: MaintenanceIn, who: Who = Depends(platform_admin), db: Session = Depends(get_db)) -> Dict[str, Any]:
    """A maintenance window on an engine (STEP5-PLAN decision 13): until then, its problems' email to partners is held (staff's never, 911's
    never). At most two days ahead; `until` null ends it. Audited."""
    i = db.get(PbxInstance, instance_id)
    if i is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not found")
    now = utcnow()
    if body.until is not None and (body.until.tzinfo is None or body.until <= now or body.until > now + MAINTENANCE_MAX):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, {"code": "bad_time",
                            "detail": "A maintenance window ends in the future, at most two days from now, with its offset."})
    i.maintenance_until = body.until
    audit.record(db, actor_id=who.id, actor_label=who.label, actor_source="platform", action="instance.maintenance_set" if body.until else
                 "instance.maintenance_ended", target_type="pbx_instance", target_id=i.id, until=body.until.isoformat() if body.until else None)
    db.commit()
    return _instance_json(i)


@router.post("/instances/{instance_id}/apply")
def apply_instance(instance_id: uuid.UUID, who: Who = Depends(platform_admin), db: Session = Depends(get_db),
                   connect: service.Connect = Depends(get_connect)) -> Dict[str, Any]:
    """Put the instance's upstreams and outgoing mail on its engine now."""
    i = db.get(PbxInstance, instance_id)
    if i is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not found")
    if not i.upstreams:
        raise HTTPException(status.HTTP_409_CONFLICT, {"code": "hand_built", "detail": "This instance's upstreams are its own (hand-built): PhotonVox applies nothing to it."})
    try:
        out = service.apply_instance(i, connect)
    except Exception as e:  # noqa: BLE001 - the engine or its agent failed: say so, in a sentence
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, {"code": "engine_failed", "detail": f"The engine did not take it: {type(e).__name__}."})
    audit.record(db, actor_id=who.id, actor_label=who.label, actor_source="platform", action="instance.applied", target_type="pbx_instance",
                 target_id=i.id, **out)
    db.commit()
    return out


class AdoptIn(BaseModel):
    tenant_id: uuid.UUID
    site_id: uuid.UUID
    domain: str = Field(min_length=1, max_length=200, pattern=r"^[a-z0-9.-]+$")


@router.post("/instances/{instance_id}/adopt", status_code=201)
def adopt_domain(instance_id: uuid.UUID, body: AdoptIn, who: Who = Depends(platform_admin), connect: service.Connect = Depends(get_connect)) -> Dict[str, Any]:
    """Take a hand-built domain over in place (decision 32, ARCHITECTURE §17): read it, import it, prove its first publish changes nothing, and
    keep it as the organization's phone system (its draft is the imported document; its numbers are assigned to it). Nothing is written to the
    engine. Refused, with the reason, when the proof fails. The report lists everything that could not be expressed."""
    from app.engine import takeover
    with SystemSession() as s:          # as the system, like assigning numbers: only staff take a domain over
        i = s.get(PbxInstance, instance_id)
        if i is None or s.get(Tenant, body.tenant_id) is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Not found")
        eng, _agent = connect(i)
        try:
            with eng.connect() as conn:
                out = takeover.adopt(s, i, body.tenant_id, body.site_id, body.domain, conn)
        except takeover.TakeoverError as e:
            s.rollback()
            raise HTTPException(status.HTTP_409_CONFLICT, {"code": "not_adopted", "detail": str(e)})
        finally:
            eng.dispose()
        audit.record(s, actor_id=who.id, actor_label=who.label, actor_source="platform", action="phone_system.adopted", tenant_id=body.tenant_id,
                     target_type="phone_system", target_id=out["phone_system_id"], instance=str(i.id), objects=out["objects"], extras=out["extras"])
        s.commit()
        return out


# ---- held numbers (security review C2): Photon's stock, and which organization each is assigned to ----

class NumberIn(BaseModel):
    tenant_id: Optional[uuid.UUID] = None      # None: Photon's stock
    # None: keep what the number has (a new number is HTC's, with no note). The Number stock page sends only the organization, so a Telnyx
    # number assigned there must not turn into an HTC one.
    carrier: Optional[str] = Field(None, pattern=r"^[a-z0-9-]{1,40}$")
    note: Optional[str] = Field(None, max_length=200)


@router.get("/numbers")
def held_numbers(who: Who = Depends(platform_admin), db: Session = Depends(get_db)) -> List[Dict[str, Any]]:
    return carrier_service.held_rows(db)


@router.put("/numbers/{number}")
def put_number(number: str, body: NumberIn, who: Who = Depends(platform_admin)) -> Dict[str, Any]:
    """Add a number to Photon's stock, or assign it to an organization (or back to the stock). As the system: only staff assign numbers.
    A Telnyx number is added by ordering it (POST /platform/numbers/order), and its carrier never changes."""
    if not re.fullmatch(E164, number):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, {"code": "bad_number", "detail": "A North American number in +1 form."})
    with SystemSession() as s:
        if body.tenant_id is not None and s.get(Tenant, body.tenant_id) is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, {"code": "no_organization", "detail": "There is no such organization."})
        n = s.get(HeldNumber, number)
        if n is None:
            if body.carrier == carrier_service.PROVIDER:
                raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, {"code": "carrier_by_order", "detail": "Telnyx numbers are added by ordering them."})
            n = HeldNumber(number=number, carrier=body.carrier or "htc", note="")
        elif body.carrier is not None and body.carrier != n.carrier:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, {"code": "carrier_fixed", "detail": "A number's carrier does not change."})
        before = n.tenant_id
        if n.state == "porting" and before != body.tenant_id:
            # its transfer brings it to this organization, and to no other (docs/PORTING.md)
            raise HTTPException(status.HTTP_409_CONFLICT, {"code": "number_porting", "detail": carrier_service.ON_ITS_WAY})
        if before is not None and before != body.tenant_id and _in_use(s, before, number):
            # (audit VOX-A-10) moved away while its organization still uses it, that organization's next publish would fail
            raise HTTPException(status.HTTP_409_CONFLICT, {"code": "in_use", "detail": "Its organization's phone system still uses this number "
                                "(published or in the draft): take it out there first."})
        if n.carrier == carrier_service.PROVIDER and n.e911_status != "none" and before != body.tenant_id:
            # otherwise the number would keep a former organization's 911 address
            raise HTTPException(status.HTTP_409_CONFLICT, {"code": "e911_registered", "detail": "Remove its 911 registration first."})
        n.tenant_id = body.tenant_id
        if body.note is not None:
            n.note = body.note
        s.add(n)
        audit.record(s, actor_id=who.id, actor_label=who.label, actor_source="platform", action="number.assigned", tenant_id=body.tenant_id or before,
                     target_type="number", target_id=number, before=str(before) if before else None, after=str(body.tenant_id) if body.tenant_id else None)
        s.commit()
        return {"number": number, "tenant_id": str(n.tenant_id) if n.tenant_id else None}


def _in_use(s: Session, tenant_id: uuid.UUID, number: str) -> bool:
    """Whether the organization's draft or published version names the number."""
    return carrier_service.in_use(s, tenant_id, number)


@router.delete("/numbers/{number}", status_code=204)
def release_number(number: str, confirm: Optional[str] = Query(None, max_length=20), who: Who = Depends(platform_admin)) -> None:
    """Give a number back to the carrier: only once it is assigned to no organization. HTC's: the record only (Hickory is told by hand). A
    Telnyx number is released at Telnyx first (irreversible, with whatever 911 registration it still has; the one-time cost is not refunded): only by a
    platform administrator, and only with `?confirm=<the number>`."""
    with SystemSession() as s:
        n = s.get(HeldNumber, number)
        if n is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Not found")
        if n.carrier == carrier_service.PROVIDER:
            require_administrator(who)
            carrier_service.release_number(s, carrier_service.Actor(who.id, who.label), number, confirm)
            return
        if n.tenant_id is not None:
            raise HTTPException(status.HTTP_409_CONFLICT, {"code": "assigned", "detail": "Unassign it from its organization first."})
        s.delete(n)
        audit.record(s, actor_id=who.id, actor_label=who.label, actor_source="platform", action="number.released", target_type="number", target_id=number)
        s.commit()
