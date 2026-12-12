"""Alerts in the pane (docs/STEP5-PLAN.md §3.7 and §3.12, WP7): an organization's alert settings, its recent alerts, and the two operator
controls that make "never cries wolf" workable (decision 13), each audited:

- GET/PUT /tenants/{id}/alert-settings: per site the confirm time for a site outage (1-15 minutes), the per-phone alert (off by default,
  5-1440 minutes, optionally in the site's open hours only); the organization's extra addresses (at most 5, the whole organization's
  admins only); "email me" (the person's own opt-out). A person limited to some sites sees and changes only theirs.
- GET /tenants/{id}/alerts: the problems of the last week at the person's sites with what was emailed of each (sent, held back and why,
  not sent and why, waiting), and the organization's recent emails (a person limited to some sites: only those to themselves): its
  contacts' email only, never Photon staff's; a partner's staff named "Partner support", someone whose access has gone never by name.
- POST/DELETE /tenants/{id}/problems/{pid}/acknowledge: an acknowledgement with a note ("ISP ticket 123"). It holds the problem's email to
  the organization's contacts (never Photon staff's, never 911's), and a problem of the same kind coming back within the hour after it
  closed is not announced to them again. Anyone who may acknowledge may take one over or withdraw it, as themselves (migration 0015's
  policy); the audit says which.
- POST /tenants/{id}/sites/{sid}/snooze: holds the site's alerts to its contacts until a time (at most a week; null ends it). Never Photon
  staff's, never 911.

The capability for all of it is ALERTS (decision for Connor, STEP5-PLAN §9 7e: `vox.phone_system.build` as proposed, or a new
`vox.alerts.manage`); reading needs VIEW. Settings and snoozes are written as the person (row-level security, 0016); the acknowledgement too
(0015's column-level grant). The outbox is read as the system where one email covered several organizations, and only its counts and
statuses leave this module then.
"""
from __future__ import annotations

import re
import uuid
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app import alerts, audit
from app.access import Grant
from app.config import settings
from app.db import SystemSession, get_db
from app.deps import Ctx, require
from app.models import Access, AlertMail, AlertSetting, MonitorProblem, Person, PhoneSystem, PhoneSystemVersion, Site, utcnow
from app.monitor.outbox import settings_of
from app.monitor.rules import EXTRA_EMAILS_MAX, PHONE_OFFLINE_RANGE, SITE_CONFIRM_MIN, SITE_CONFIRM_RANGE
from app.routes.phone_system import VIEW
from app.routes.tenants import PARTNER_LABEL, visible_sites

router = APIRouter(prefix="/tenants/{tenant_id}")
ALERTS = "vox.phone_system.build"      # STEP5-PLAN §9 7e, as proposed: change it here (and in the web's ALERTS) if Connor decides otherwise
RECENT = timedelta(days=7)
SNOOZABLE = frozenset({"site_offline", "phone_offline"})
FORMER = "Someone who no longer has access"
_ADDRESS = re.compile(r"^[^@\s,;<>\"'()\[\]\\:]{1,64}@[A-Za-z0-9](?:[A-Za-z0-9.-]{0,251}[A-Za-z0-9])?\.[A-Za-z]{2,}$")


def _who(ctx: Ctx) -> Dict[str, Any]:
    return {"actor_id": ctx.who.id, "actor_label": ctx.who.label, "actor_source": ctx.grant.source, "tenant_id": ctx.tenant_id}


def _iso(t: Optional[datetime]) -> Optional[str]:
    return t.strftime("%Y-%m-%dT%H:%M:%SZ") if t else None


def _row(db: Session, ctx: Ctx) -> Optional[AlertSetting]:
    return db.get(AlertSetting, ctx.tenant_id)


def _reach(ctx: Ctx, capability: str, site_id: Optional[uuid.UUID]) -> bool:
    """Whether the person holds the capability at this site; with no site (the engine, outside calls), for the whole organization."""
    return ctx.can(capability, site_id) if site_id is not None else ctx.can_everywhere(capability)


def _forget(tenant_id: uuid.UUID) -> None:
    """The Dashboard's answers are cached ten seconds: an acknowledgement or a snooze shows at the next look, not ten seconds later."""
    from app.routes import dashboard
    with dashboard._lock:
        for k in [k for k in dashboard._cache if k[0] == str(tenant_id)]:
            del dashboard._cache[k]


# ---- what the Problems list offers ----

def decorate(db: Session, ctx: Ctx, troubles: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """The Dashboard's problems (pane.troubles) with what this person may do about each (`actions`: acknowledge, withdraw, snooze; the web
    shows only these) and their site's snooze."""
    snoozed = {sid: s.snoozed_until for sid, s in _sites_of(_row(db, ctx)).items()}
    now = utcnow()
    for t in troubles:
        site = uuid.UUID(t["site"]) if t.get("site") else None
        until = snoozed.get(t["site"] or "")
        t["snoozed_until"] = _iso(until) if until is not None and until > now else None
        acts: List[str] = []
        if t["cleared_at"] is None and _reach(ctx, ALERTS, site):
            acts.append("withdraw" if t.get("acknowledged") else "acknowledge")
            if site is not None and t["kind"] in SNOOZABLE:
                acts.append("snooze")
        t["actions"] = acts
    return troubles


def _sites_of(row: Optional[AlertSetting]) -> Dict[str, alerts.SiteSetting]:
    return settings_of(row)[0]


# ---- settings ----

class SiteIn(BaseModel):
    confirm_min: int = Field(SITE_CONFIRM_MIN, ge=SITE_CONFIRM_RANGE[0], le=SITE_CONFIRM_RANGE[1])
    phone_offline_min: Optional[int] = Field(None, ge=PHONE_OFFLINE_RANGE[0], le=PHONE_OFFLINE_RANGE[1])
    open_hours_only: bool = False


class SettingsIn(BaseModel):
    sites: Dict[uuid.UUID, SiteIn] = Field(default_factory=dict)
    extra_emails: Optional[List[str]] = Field(None, max_length=EXTRA_EMAILS_MAX)
    mail_me: Optional[bool] = None

    @field_validator("extra_emails")
    @classmethod
    def _addresses(cls, v: Optional[List[str]]) -> Optional[List[str]]:
        """One plain address each (Postmark's `To` takes a list: nothing that could name a second recipient), each once."""
        if v is None:
            return v
        out: List[str] = []
        for a in (x.strip() for x in v):
            if len(a) > 320 or not _ADDRESS.match(a):
                raise ValueError(f"{a!r} is not one email address")
            if a.lower() not in {o.lower() for o in out}:
                out.append(a)
        return out


def _has_hours(doc: Optional[Dict[str, Any]], site_id: str) -> bool:
    return bool(doc and ((doc.get("sites") or {}).get(site_id) or {}).get("hours"))


def _published(db: Session, ctx: Ctx) -> Optional[Dict[str, Any]]:
    ps = db.execute(select(PhoneSystem).where(PhoneSystem.tenant_id == ctx.tenant_id)).scalar_one_or_none()
    if ps is None or ps.published_version is None:
        return None
    v = db.execute(select(PhoneSystemVersion).where(PhoneSystemVersion.phone_system_id == ps.id,
                                                    PhoneSystemVersion.number == ps.published_version)).scalar_one_or_none()
    return v.document if v is not None else None


def _who_is_told(db: Session, ctx: Ctx, row: Optional[AlertSetting]) -> Dict[str, Any]:
    """Who the organization's alerts with no site go to now (alerts.recipients), as counts: partner contacts' names are not the customer's
    to see (they read "Partner support")."""
    _sites, extra, optouts = settings_of(row)
    with SystemSession() as s:          # every member's grant: a site-limited person is told how many, not who
        members = [alerts.Member(str(p.id), p.name or "", p.email or "", bool(p.active), Grant.from_row(a)) for a, p in s.execute(
            select(Access, Person).join(Person, Person.id == Access.person_id).where(Access.tenant_id == ctx.tenant_id)).all()]
    source, people = alerts.recipients(members, None, extra, optouts, utcnow())
    return {"source": source, "people": sum(1 for r in people if r.person_id), "extra": sum(1 for r in people if not r.person_id)}


def _settings_json(db: Session, ctx: Ctx) -> Dict[str, Any]:
    row = _row(db, ctx)
    mine = _sites_of(row)
    doc = _published(db, ctx)
    sites = [{"id": str(s.id), "name": s.name, "timezone": s.timezone, "has_hours": _has_hours(doc, str(s.id)),
              "can_change": ctx.can(ALERTS, s.id), **mine.get(str(s.id), alerts.SiteSetting()).to_json()}
             for s in visible_sites(db, ctx, VIEW)]
    whole = ctx.can_everywhere(ALERTS)
    return {"mode": settings.monitor_alerts, "sites": sites, "staff_address_set": bool(settings.ops_alert_email),
            "extra_emails": [str(a) for a in (row.extra_emails if row is not None else [])] if ctx.can_everywhere(VIEW) else None,
            "can_change_extra": whole, "mail_me": str(ctx.who.id) not in [str(p) for p in (row.optouts if row is not None else [])],
            "who": _who_is_told(db, ctx, row),
            "ranges": {"confirm_min": list(SITE_CONFIRM_RANGE), "phone_offline_min": list(PHONE_OFFLINE_RANGE), "extra_emails": EXTRA_EMAILS_MAX,
                       "snooze_days": alerts.SNOOZE_MAX.days}}


@router.get("/alert-settings")
def get_settings(ctx: Ctx = Depends(require(VIEW, sites=True)), db: Session = Depends(get_db)) -> Dict[str, Any]:
    return _settings_json(db, ctx)


def _setting_row(db: Session, ctx: Ctx) -> AlertSetting:
    row = _row(db, ctx)
    if row is None:
        row = AlertSetting(tenant_id=ctx.tenant_id, sites={}, extra_emails=[], optouts=[], updated_by=ctx.who.id)
        db.add(row)
    row.updated_by, row.updated_at = ctx.who.id, utcnow()
    return row


@router.put("/alert-settings")
def put_settings(body: SettingsIn, ctx: Ctx = Depends(require(ALERTS, sites=True)), db: Session = Depends(get_db)) -> Dict[str, Any]:
    ours = {s.id for s in db.execute(select(Site).where(Site.tenant_id == ctx.tenant_id)).scalars()}
    for sid in body.sites:
        if sid not in ours:
            raise HTTPException(status.HTTP_404_NOT_FOUND, {"code": "no_site", "detail": "No such site."})
        if not ctx.can(ALERTS, sid):
            raise HTTPException(status.HTTP_403_FORBIDDEN, {"code": "not_your_site", "detail": "You may change alerts only at your own sites."})
    if body.extra_emails is not None and not ctx.can_everywhere(ALERTS):
        raise HTTPException(status.HTTP_403_FORBIDDEN, {"code": "whole_organization",
                            "detail": "Only the whole organization's admins may change the extra addresses."})
    row = _setting_row(db, ctx)
    sites = dict(row.sites or {})
    for sid, s in body.sites.items():
        before = alerts.SiteSetting.from_json(sites.get(str(sid)))
        sites[str(sid)] = alerts.SiteSetting(s.confirm_min, s.phone_offline_min, s.open_hours_only, before.snoozed_until).to_json()
    row.sites = sites
    if body.extra_emails is not None:
        row.extra_emails = body.extra_emails
    if body.mail_me is not None:
        out = [str(p) for p in row.optouts or [] if str(p) != str(ctx.who.id)]
        row.optouts = out if body.mail_me else out + [str(ctx.who.id)]
    audit.record(db, **_who(ctx), action="alerts.settings_changed", target_type="alert_setting", target_id=ctx.tenant_id,
                 sites={str(k): v.model_dump() for k, v in body.sites.items()},
                 extra_emails=len(body.extra_emails) if body.extra_emails is not None else None, mail_me=body.mail_me)
    db.commit()
    return _settings_json(db, ctx)


class SnoozeIn(BaseModel):
    until: Optional[datetime] = None


@router.post("/sites/{site_id}/snooze")
def snooze(site_id: uuid.UUID, body: SnoozeIn, ctx: Ctx = Depends(require(ALERTS, sites=True)), db: Session = Depends(get_db)) -> Dict[str, Any]:
    """Hold the site's alerts to its contacts until a time (at most a week from now), or end the snooze (`until` null). Photon staff's
    email and 911's are never held."""
    site = db.get(Site, site_id)
    if site is None or site.tenant_id != ctx.tenant_id or not ctx.can(VIEW, site_id):
        raise HTTPException(status.HTTP_404_NOT_FOUND, {"code": "no_site", "detail": "No such site."})
    if not ctx.can(ALERTS, site_id):
        raise HTTPException(status.HTTP_403_FORBIDDEN, {"code": "not_your_site", "detail": "You may snooze alerts only at your own sites."})
    now = utcnow()
    until = body.until
    if until is not None:
        if until.tzinfo is None:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, {"code": "bad_time", "detail": "Give the time with its offset."})
        if until <= now or until > now + alerts.SNOOZE_MAX:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, {"code": "bad_time",
                                "detail": f"A snooze ends in the future, at most {alerts.SNOOZE_MAX.days} days from now."})
    row = _setting_row(db, ctx)
    sites = dict(row.sites or {})
    before = alerts.SiteSetting.from_json(sites.get(str(site_id)))
    sites[str(site_id)] = alerts.SiteSetting(before.confirm_min, before.phone_offline_min, before.open_hours_only, until).to_json()
    row.sites = sites
    audit.record(db, **_who(ctx), action="alerts.snoozed" if until else "alerts.snooze_ended", target_type="site", target_id=site_id,
                 until=_iso(until))
    db.commit()
    _forget(ctx.tenant_id)
    return {"site": str(site_id), "snoozed_until": _iso(until)}


# ---- acknowledging a problem ----

class AcknowledgeIn(BaseModel):
    note: str = Field("", max_length=500)


def _problem(db: Session, ctx: Ctx, problem_id: uuid.UUID) -> MonitorProblem:
    """An open customer problem of this organization that the person can see (row-level security: their sites), and may act on."""
    p = db.get(MonitorProblem, problem_id)
    if p is None or p.tenant_id != ctx.tenant_id or p.audience != "customer" or p.closed_at is not None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, {"code": "no_problem", "detail": "There is no such open problem."})
    if p.site_id is not None and not ctx.can(VIEW, p.site_id):
        raise HTTPException(status.HTTP_404_NOT_FOUND, {"code": "no_problem", "detail": "There is no such open problem."})
    if not _reach(ctx, ALERTS, p.site_id):
        raise HTTPException(status.HTTP_403_FORBIDDEN, {"code": "not_your_site", "detail": "This problem is the whole organization's: only its "
                            "admins may acknowledge it." if p.site_id is None else "You may acknowledge problems only at your own sites."})
    return p


def _ack_json(p: MonitorProblem) -> Dict[str, Any]:
    return {"id": str(p.id), "acknowledged_at": _iso(p.acknowledged_at), "acknowledged_by": str(p.acknowledged_by) if p.acknowledged_by else None,
            "note": p.note}


@router.post("/problems/{problem_id}/acknowledge")
def acknowledge(problem_id: uuid.UUID, body: AcknowledgeIn, ctx: Ctx = Depends(require(ALERTS, sites=True)),
                db: Session = Depends(get_db)) -> Dict[str, Any]:
    p = _problem(db, ctx, problem_id)
    before = p.acknowledged_by
    note = alerts.clean(body.note, 500) or None
    db.execute(update(MonitorProblem).where(MonitorProblem.id == p.id).values(acknowledged_at=utcnow(), acknowledged_by=ctx.who.id, note=note))
    audit.record(db, **_who(ctx), action="problem.acknowledged", target_type="problem", target_id=p.id, kind=p.kind,
                 took_over=before is not None and before != ctx.who.id, again=before == ctx.who.id, note=note)
    db.commit()
    db.refresh(p)
    _forget(ctx.tenant_id)
    return _ack_json(p)


@router.delete("/problems/{problem_id}/acknowledge")
def withdraw(problem_id: uuid.UUID, ctx: Ctx = Depends(require(ALERTS, sites=True)), db: Session = Depends(get_db)) -> Dict[str, Any]:
    p = _problem(db, ctx, problem_id)
    if p.acknowledged_at is None:
        raise HTTPException(status.HTTP_409_CONFLICT, {"code": "not_acknowledged", "detail": "This problem is not acknowledged."})
    before = p.acknowledged_by
    db.execute(update(MonitorProblem).where(MonitorProblem.id == p.id).values(acknowledged_at=None, acknowledged_by=None, note=None))
    audit.record(db, **_who(ctx), action="problem.acknowledgement_withdrawn", target_type="problem", target_id=p.id, kind=p.kind,
                 theirs=before == ctx.who.id)
    db.commit()
    db.refresh(p)
    _forget(ctx.tenant_id)
    return _ack_json(p)


# ---- recent alerts ----

STATUS_RANK = {"sent": 0, "queued": 1, "failed": 2, "skipped": 3}


def _notices(ids: List[uuid.UUID], problems: Dict[uuid.UUID, MonitorProblem]) -> Dict[Tuple[uuid.UUID, str], Dict[str, Any]]:
    """(problem id, start | recovery) -> what was emailed of it to the organization's contacts: the best status (sent before queued before
    failed before not sent), its reason when not sent, and to how many addresses. Read as the system: one email can cover several
    organizations, and only these counts and statuses leave here."""
    out: Dict[Tuple[uuid.UUID, str], Dict[str, Any]] = {}
    if not ids:
        return out
    with SystemSession() as s:
        rows = s.execute(select(AlertMail).where(AlertMail.audience == "partner", AlertMail.problem_ids.overlap(ids))).scalars().all()
        for m in rows:
            for pid in m.problem_ids:
                p = problems.get(pid)
                if p is None:
                    continue
                event = "start" if p.notified_at == m.created_at else "recovery" if p.recovery_notified_at == m.created_at else None
                if event is None:
                    continue
                n = out.setdefault((pid, event), {"status": m.status, "reason": m.reason, "to": 0, "at": _iso(m.sent_at or m.created_at)})
                if STATUS_RANK[m.status] < STATUS_RANK[n["status"]]:
                    n.update(status=m.status, reason=m.reason, at=_iso(m.sent_at or m.created_at))
                n["to"] += m.status in ("sent", "queued") and bool(m.to_address)
    return out


@router.get("/alerts")
def recent(ctx: Ctx = Depends(require(VIEW, sites=True)), db: Session = Depends(get_db)) -> Dict[str, Any]:
    """The problems of the last week at the person's sites (and those with no site), newest first, with what was emailed of each to the
    organization's contacts; and the organization's recent emails (to the person alone when they are limited to some sites)."""
    now = utcnow()
    mine = {str(s.id): s.name for s in visible_sites(db, ctx, VIEW)}
    rows = [p for p in db.execute(select(MonitorProblem).where(MonitorProblem.tenant_id == ctx.tenant_id, MonitorProblem.audience == "customer",
                                                               MonitorProblem.opened_at >= now - RECENT)
                                  .order_by(MonitorProblem.opened_at.desc()).limit(100)).scalars()
            if p.site_id is None or str(p.site_id) in mine]
    notices = _notices([p.id for p in rows], {p.id: p for p in rows})

    def told(p: MonitorProblem, event: str, at: Optional[datetime]) -> Optional[Dict[str, Any]]:
        return notices.get((p.id, event)) or ({"status": "skipped", "reason": None, "to": 0, "at": _iso(at)} if at else None)
    problems = [{"id": str(p.id), "kind": p.kind, "words": p.words, "site": str(p.site_id) if p.site_id else None,
                 "site_name": mine.get(str(p.site_id)) if p.site_id else None, "since": _iso(p.since or p.opened_at),
                 "cleared_at": _iso(p.cleared_at), "closed_at": _iso(p.closed_at), "close_reason": p.close_reason,
                 "acknowledged": p.acknowledged_at is not None,
                 "start": told(p, "start", p.notified_at), "recovery": told(p, "recovery", p.recovery_notified_at)} for p in rows]
    # the organization's own email only: Photon staff's is staff's (alerts.mails records it with no organization; this keeps it so)
    q = select(AlertMail).where(AlertMail.tenant_id == ctx.tenant_id, AlertMail.audience == "partner", AlertMail.created_at >= now - RECENT)
    if not ctx.can_everywhere(VIEW):
        q = q.where(AlertMail.to_person_id == ctx.who.id)
    mails = db.execute(q.order_by(AlertMail.created_at.desc()).limit(50)).scalars().all()
    names = _names(db, ctx, {m.to_person_id for m in mails if m.to_person_id})
    return {"mode": settings.monitor_alerts, "problems": problems,
            "mails": [{"id": str(m.id), "event": m.event, "subject": m.subject, "status": m.status, "reason": m.reason,
                       "to": names.get(m.to_person_id, FORMER) if m.to_person_id else m.to_address or None,
                       "created_at": _iso(m.created_at), "sent_at": _iso(m.sent_at)} for m in mails]}


def _names(db: Session, ctx: Ctx, ids: set) -> Dict[uuid.UUID, str]:
    """Who an email went to, as the organization's people list says it: a partner's staff as "Partner support", and someone whose access
    has gone (the directory removes the row; it may have been a partner's) never by name or address."""
    if not ids:
        return {}
    with SystemSession() as s:
        rows = s.execute(select(Person, Access.source).outerjoin(Access, (Access.person_id == Person.id) & (Access.tenant_id == ctx.tenant_id))
                         .where(Person.id.in_(ids))).all()
    return {p.id: PARTNER_LABEL if source == "partner" else FORMER if source is None else (p.name or p.email or "someone") for p, source in rows}


def trunk_told(tenant_id: uuid.UUID) -> Optional[datetime]:
    """When Photon staff's email about the organization's open outside-calls problem (trunk_trouble) went out, if it did: the Dashboard's
    trunk card says "Photon was told at …" only then (STEP5-PLAN §3.7). Read as the system: staff's email is staff's."""
    with SystemSession() as s:
        open_ = s.execute(select(MonitorProblem.id).where(MonitorProblem.tenant_id == tenant_id, MonitorProblem.kind == "trunk_trouble",
                                                          MonitorProblem.closed_at.is_(None))).scalars().all()
        if not open_:
            return None
        return s.execute(select(func.min(AlertMail.sent_at)).where(AlertMail.audience == "staff", AlertMail.status == "sent",
                                                                  AlertMail.problem_ids.overlap(list(open_)))).scalar()
