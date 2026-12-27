"""An organization's phone system: the draft the integrator builds, publishing it (queued for the worker, which writes it and runs the check),
versions and undo, templates and bulk import, and the sites' emergency addresses with their numbers' state at the carrier (ARCHITECTURE §3,
§8, §11a). One phone system per organization (decision 4)."""
from __future__ import annotations

import re
import secrets
import string
import uuid
from typing import Any, Dict, FrozenSet, List, Mapping, Optional

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import audit, ways911
from app.carrier import carrier, of_gateway, service as carrier_service
from app.compiler.compile import CompileError, backup_problems, compile_plan, porting_problems, unconfirmed_911_problems
from app.config import settings
from app.db import SystemSession, get_db
from app.deps import Ctx, load_ctx, require
from app.document import calls, clone as cloning, importer, names, policy, templates
from app.document.model import PhoneSystem as Document, keep_box_numbers
from app.document.validate import emergency_lines, notes, problems
from app.emergency import not_checked, second_ways
from app.engine import service
from app.models import (CarrierRequest, EmergencyLocation, EmergencyNumber, HeldNumber, PbxInstance, Phone, PhoneSystem, PhoneSystemVersion, Tenant, utcnow)
from app.phones import enroll, rules
from app.routes.platform import get_connect
from app.routes.tenants import visible_sites

router = APIRouter(prefix="/tenants/{tenant_id}")
VIEW, BUILD, EMERGENCY = "vox.phone_system.view", "vox.phone_system.build", "vox.site.emergency"


def _ps(db: Session, ctx: Ctx) -> PhoneSystem:
    ps = db.execute(select(PhoneSystem).where(PhoneSystem.tenant_id == ctx.tenant_id)).scalar_one_or_none()
    if ps is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, {"code": "no_phone_system", "detail": "This organization has no phone system yet."})
    return ps


def _instance(ps: PhoneSystem) -> PbxInstance:
    """The phone system's engine, read as the system: instances are Photon staff's, but compiling a draft needs its upstreams' names."""
    with SystemSession() as s:
        i = s.get(PbxInstance, ps.instance_id)
        s.expunge(i)
        return i


def _who(ctx: Ctx) -> Dict[str, Any]:
    return {"actor_id": ctx.who.id, "actor_label": ctx.who.label, "actor_source": ctx.grant.source, "tenant_id": ctx.tenant_id}


def _problems(db: Session, ps: PhoneSystem, doc: Document) -> List[Dict[str, str]]:
    ctx = service.context(db, ps, _instance(ps))
    found = problems(doc, ctx.validated_locations, ctx.assigned_numbers, adopted=ctx.adopted, apps=ctx.apps) + porting_problems(doc, ctx) + unconfirmed_911_problems(doc, ctx)
    found += backup_problems(doc, ctx) if not any(p.code == "unknown_site" for p in found) else []
    return [{"path": p.path, "code": p.code, "message": p.message} for p in found]


UUIDS = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")


def _shown(x: Optional[str]) -> Optional[str]:
    """A test call's finding without the engine's gateway ids (security review L4)."""
    return UUIDS.sub("…", x) if x else x


def _version(v: PhoneSystemVersion) -> Dict[str, Any]:
    results = (v.check or {}).get("results", [])
    return {"number": v.number, "state": v.state, "note": v.note, "error": v.error, "created_by": v.created_by_label,
            "created_at": v.created_at.isoformat(), "published_at": v.published_at.isoformat() if v.published_at else None,
            "checks": {"passed": sum(1 for r in results if r["ok"]), "total": len(results),
                       "failed": [{"kind": r["kind"], "number": r["number"], "expected": [_shown(x) for x in r["expect"]], "got": _shown(r["got"])}
                                  for r in results if not r["ok"]]}}


def _as_published(raw: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """A document as it is compared with another: validated (so defaults are filled in the same way on both sides) and without `protections`, which
    is Photon staff's and never a customer's change."""
    return {k: v for k, v in Document.model_validate(raw or {"version": 1}).model_dump(mode="json").items() if k != "protections"}


def _unpublished(db: Session, ps: PhoneSystem) -> Dict[str, Any]:
    """What the draft holds that is not on the phones yet, against the version running now: whether anything differs, which users were added or
    changed (`added`: the new ones among them), which were taken out (still on the phones until the next publish), and `other`: which other parts of the
    document differ (a publish sends the whole draft, so the Users page says so). A version being published does not count until it is running."""
    live = _live(db, ps)
    now, then = _as_published(service.numbered(db, ps, ps.draft)), _as_published(live.document if live else None)
    before = then["users"]
    edge = set(now["users"]) ^ set(before)          # added or removed: their place in a ring group or paging group is their own change, not another one

    def parts(d: Dict[str, Any]) -> Dict[str, Any]:
        out = {k: v for k, v in d.items() if k not in ("users", "version")}
        # The sites' call settings are a part of their own (the page says "the unanswered-call settings of sites"), so a change to one is not "changes to site settings".
        out["sites"] = {k: {f: x for f, x in v.items() if f != "call_rules"} for k, v in d["sites"].items()}
        out["site_call_rules"] = {k: v.get("call_rules") for k, v in d["sites"].items()}
        for part in ("groups", "pages"):
            out[part] = {k: {**v, "members": [m for m in v["members"] if m not in edge]} for k, v in d[part].items()}
        return out
    mine, theirs = parts(now), parts(then)
    return {"changed": now != then,
            # What else the next publish sends, besides users: the parts of the document (menus, numbers, hours...) that differ from the live version.
            "other": sorted(k for k in mine if mine[k] != theirs.get(k)),
            "users": [k for k, u in now["users"].items() if before.get(k) != u],
            "added": [k for k in now["users"] if k not in before],
            "removed": [{"key": k, "name": u["name"], "extension": u["extension"]} for k, u in before.items() if k not in now["users"]]}


def _summary(db: Session, ps: PhoneSystem) -> Dict[str, Any]:
    draft = service.numbered(db, ps, ps.draft)          # the boxes' numbers as the engine holds them, for a draft saved before they were stored
    doc = Document.model_validate(draft)
    drift = ps.drift or {}
    instance = _instance(ps)
    return {"id": str(ps.id), "status": ps.status, "domain": ps.domain_name, "instance": instance.name,
            # Taken over in place (decision 32): some choices are not offered there yet (where calls ring: docs/A1-PLAN.md D11).
            "adopted": ps.adoption is not None,
            # The engine serves the PhotonVox app (it has a gateway): only then is where calls ring a choice (D10; A1 lands dormant, §1).
            "apps": service.serves_apps(instance),
            # Staff hold this organization's changes until a maintenance: the sentence to show, and nothing can be published meanwhile. Null: not held.
            "held": service.HELD if service.held(ps) else None,
            # A spreadsheet can be read into the draft (docs/MOVE-OVER.md): the Overview offers it only then.
            "move_over": settings.move_over_import and ps.adoption is None,
            "published_version": ps.published_version, "draft": draft, "draft_updated_at": ps.draft_updated_at.isoformat(),
            "unpublished": _unpublished(db, ps),
            "problems": _problems(db, ps, doc),
            # What is worth knowing and does not stop publishing (decision 5): an existing target that sends callers to a voicemail box that is switched off.
            "notes": [{"path": n.path, "code": n.code, "message": n.message} for n in notes(doc)],
            "drift": {"checked_at": drift.get("checked_at"), "changed": len(drift.get("changed", [])), "missing": len(drift.get("missing", [])),
                      "extra": drift.get("extra", [])}}


@router.get("/phone-system")
def get_phone_system(ctx: Ctx = Depends(require(VIEW, sites=True)), db: Session = Depends(get_db)) -> Dict[str, Any]:
    return _summary(db, _ps(db, ctx))


@router.post("/phone-system", status_code=201)
def create_phone_system(ctx: Ctx = Depends(require(BUILD)), db: Session = Depends(get_db)) -> Dict[str, Any]:
    """Start the organization's phone system, empty, on an active engine in its home region (placement is PhotonVox's, never the integrator's)."""
    if db.execute(select(PhoneSystem).where(PhoneSystem.tenant_id == ctx.tenant_id)).scalar_one_or_none():
        raise HTTPException(status.HTTP_409_CONFLICT, {"code": "exists", "detail": "This organization already has a phone system."})
    tenant = db.get(Tenant, ctx.tenant_id)
    with SystemSession() as s:        # instances are Photon's: the integrator may not read them, only be placed on one
        # The demo organization goes on a simulated engine, and nobody else does (docs/DEMO.md).
        rows = s.execute(select(PbxInstance).where(PbxInstance.role == "active", PbxInstance.simulated == bool(tenant.demo))
                         .order_by(PbxInstance.created_at)).scalars().all()
        chosen = next((i for i in rows if i.region == tenant.home_region), rows[0] if rows else None)
        instance_id = chosen.id if chosen else None
    if instance_id is None:
        raise HTTPException(status.HTTP_409_CONFLICT, {"code": "no_instance", "detail": "No engine is available yet. Photon staff have been told."})
    name = "".join(secrets.choice(string.ascii_lowercase + string.digits) for _ in range(6)) + ".sip.photoninfra.xyz"
    ps = PhoneSystem(tenant_id=ctx.tenant_id, instance_id=instance_id, domain_name=name, domain_uuid=uuid.uuid4(), draft={"version": 1})
    db.add(ps)
    audit.record(db, **_who(ctx), action="phone_system.created", target_type="phone_system", target_id=ps.id, domain=name)
    db.commit()
    return _summary(db, ps)


class DraftIn(BaseModel):
    document: Dict[str, Any]
    # The draft's `draft_updated_at` as the page loaded it: when it is sent and the draft has changed since (another admin, another tab, a removal), the save is
    # refused instead of putting the page's older copy over the newer one. Absent: saved as it always was.
    based_on: Optional[str] = None


def _to_change(db: Session, ctx: Ctx, based_on: Optional[str] = None, detail: str = "Nothing was saved: the page now shows their version. Make your change again.") -> PhoneSystem:
    """The phone system for a request that changes its draft, held until the request is over: a second one at the same moment waits and then reads what
    the first one saved, so neither is lost. `based_on`: the draft as the page loaded it; it has changed since, so nothing is saved over it."""
    ps = service.lock(db, _ps(db, ctx))
    if based_on is not None and based_on != ps.draft_updated_at.isoformat():
        raise HTTPException(status.HTTP_409_CONFLICT, {"code": "draft_changed", "detail": f"The phone system was changed by someone else since this page loaded. {detail}"})
    return ps


def _allowed(ctx: Ctx, old_raw: Dict[str, Any], new: Document, undo: bool = False) -> None:
    """Refuse a change this person may not make (app/document/policy.py: owners open up calling; site-limited people stay in their sites).
    The sites are those where the person may build: a site-limited admin who is a whole-organization user builds only at their sites.
    And refuse a new name the engine would read as a command (app/document/names.py), except on an undo: an old version must always go back, and
    what it holds reaches the engine harmless."""
    reach = ctx.reach(BUILD)
    old = Document.model_validate(old_raw or {"version": 1})
    reason = policy.refusal(old, new, ctx.can, reach.reach_all, {str(s) for s in reach.reach_sites})
    if reason:
        raise HTTPException(status.HTTP_403_FORBIDDEN, {"code": "not_allowed_change", "detail": reason})
    bad_name = "" if undo else names.refusal(old, new)
    if bad_name:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, {"code": "bad_name", "detail": bad_name})


def _kept(doc: Document, *, stored: Optional[Dict[str, Any]]) -> Document:
    """The document with what is Photon staff's as stored, never a customer route's, whatever the document sent says or leaves out: `protections` (audit
    VOX-A-1: `manage protect-apply`, `manage republish`), and the second ways out for 911 (app/routes/backup911.py; policy.keep_backups).
    `stored`: the whole stored document, by its name, so nobody hands over its `protections` alone as before 2026-12-23."""
    value = _stored(stored)
    doc = doc if doc.protections == value else doc.model_copy(update={"protections": value})
    return policy.keep_backups(doc, Document.model_validate(stored or {"version": 1}))


def _stored(raw: Optional[Dict[str, Any]]) -> Optional[bool]:
    return (raw or {}).get("protections")


def _document(raw: Dict[str, Any]) -> Document:
    try:
        return Document.model_validate(raw)
    except ValidationError as e:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, {"code": "invalid_document", "detail": "The phone system has fields that are not valid.",
                            "errors": [{"path": ".".join(str(x) for x in err["loc"]), "message": err["msg"]} for err in e.errors()]})


@router.put("/phone-system/draft")
def save_draft(body: DraftIn, ctx: Ctx = Depends(require(BUILD, sites=True)), db: Session = Depends(get_db)) -> Dict[str, Any]:
    """Save the draft. Problems (an unvalidated address, a dangling reference) do not stop saving; they stop publishing."""
    ps = _to_change(db, ctx, body.based_on)
    served = service.numbered(db, ps, ps.draft)          # what the page was shown: its boxes' numbers are kept where it sends none back
    doc = _kept(_document(keep_box_numbers(body.document, served)), stored=ps.draft)
    _allowed(ctx, served, doc)
    ps.draft, ps.draft_updated_at = doc.model_dump(mode="json", exclude_defaults=False), utcnow()
    audit.record(db, **_who(ctx), action="phone_system.draft_saved", target_type="phone_system", target_id=ps.id)
    db.commit()
    return _summary(db, ps)


# ---- call handling (docs/CALL-HANDLING-PLAN.md): the organization's default, and every person's resolved settings ----

def _engine_ring(ps: PhoneSystem, extension: str) -> Optional[int]:
    """The ring time the engine has on an extension of a phone system taken over in place, when it is not FusionPBX's 30 (the Elevator's 120): what the
    first publish leaves as it is until someone sets it. None: not adopted, or the default."""
    a = ps.adoption or {}
    row = (a.get("rows") or {}).get(f"v_extensions:{(a.get('ids') or {}).get('extension:' + extension)}") or {}
    try:
        n = int(float(row.get("call_timeout")))
    except (TypeError, ValueError):
        return None
    return n if n != calls.BUILT_IN_RING else None


def _view_of(doc: Document, uid: str, ps: PhoneSystem, built_ins: Dict[str, int]) -> Dict[str, Any]:
    """One person's resolved call settings, as the web app shows them (the engine's own ring time, when it is not 30, for a phone system taken over in place)."""
    u = doc.users[uid]
    engine = _engine_ring(ps, u.extension)
    own = u.call_rules.model_dump(mode="json", exclude_none=True) if u.call_rules is not None else None
    view = calls.document_view(doc, uid, built_ins[uid], built_ins)
    # "Not set here": only while nothing sets a ring time for this person (their own, their site's or the organization's); else the next publish writes that one.
    return {"name": u.name, "extension": u.extension, "site": u.site, "voicemail": u.voicemail, "own": own,
            "engine_ring_seconds": engine if (engine and view["ring_source"] is None) else None, **view}


def _hand_set(ps: PhoneSystem, extension: str, plan: Mapping[str, Any]) -> List[str]:
    """What the engine holds on an extension of a phone system taken over in place (as it was on the day) for the settings this plan would write over: a ring time
    that is not the standard 30, and a forward for unanswered or busy calls that someone set by hand in FusionPBX. In words; empty when nothing would be replaced."""
    a = ps.adoption or {}
    row = (a.get("rows") or {}).get(f"v_extensions:{(a.get('ids') or {}).get('extension:' + extension)}") or {}
    out: List[str] = []
    engine = _engine_ring(ps, extension)
    if "ring_seconds" in plan and engine is not None and engine != plan["ring_seconds"]:
        out.append(f"rings {engine} seconds")
    for kind, words, on, to in (("no_answer", "unanswered calls go to", "forward_no_answer_enabled", "forward_no_answer_destination"),
                                ("busy", "calls to a busy line go to", "forward_busy_enabled", "forward_busy_destination")):
        if kind in plan and str(row.get(on)).lower() in ("true", "t", "1") and row.get(to):
            out.append(f"{words} {row[to]}")
    return out


def _seen(ctx: Ctx, doc: Document, layer: Dict[str, Any]) -> Dict[str, Any]:
    """A default's view as this person may see it: the people and sites at sites they may not see are left out (their names are in the keys)."""
    mine = lambda uid: ctx.can(VIEW, uuid.UUID(doc.users[uid].site))       # noqa: E731
    return {**layer, **{k: [u for u in layer[k] if mine(u)] for k in ("follow", "own", "keep")}, "sites": [k for k in layer["sites"] if ctx.can(VIEW, uuid.UUID(k))]}


def _built_ins(ps: PhoneSystem, doc: Document) -> Dict[str, int]:
    return {k: _engine_ring(ps, x.extension) or calls.BUILT_IN_RING for k, x in doc.users.items()}       # what each phone rings when nothing sets it


@router.get("/phone-system/call-rules")
def get_call_rules(ctx: Ctx = Depends(require(VIEW, sites=True)), db: Session = Depends(get_db)) -> Dict[str, Any]:
    """The draft's call settings as the web app shows them: the organization's default, each site's, and for each person (at the sites this person sees)
    their own settings, what they resolve to and where each comes from, the sentence, the ring time the engine already has (a phone system taken over in
    place: "not set here"), and what the next publish would change from the version running now."""
    ps = _ps(db, ctx)
    doc = _document(service.numbered(db, ps, ps.draft))
    live = _live(db, ps)
    before = _document(live.document) if live else None
    reach = ctx.reach(BUILD)

    def own(r: Any) -> Optional[Dict[str, Any]]:
        return r.model_dump(mode="json", exclude_none=True) if r is not None else None
    users: Dict[str, Any] = {}
    changes: List[Dict[str, Any]] = []
    built_ins = _built_ins(ps, doc)
    for uid, u in sorted(doc.users.items()):
        if not ctx.can(VIEW, uuid.UUID(u.site)):
            continue
        users[uid] = _view_of(doc, uid, ps, built_ins)
        if before is not None and uid in before.users and calls.plan_calls(before, uid) != calls.plan_calls(doc, uid):
            changes.append({"user": uid, "name": u.name, "extension": u.extension, "before": calls.sentence(before, uid, built_ins[uid], built_ins)["text"],
                            "after": users[uid]["sentence"]["text"], "set_by_hand": _hand_set(ps, u.extension, calls.plan_calls(doc, uid))})
    sites = {k: s for k, s in sorted(doc.sites.items()) if ctx.can(VIEW, uuid.UUID(k))}
    return {"organization": own(doc.call_rules), "can_edit_organization": reach.reach_all, "organization_view": _seen(ctx, doc, calls.layer_view(doc)),
            "sites": {k: own(s.call_rules) for k, s in sites.items()}, "site_views": {k: _seen(ctx, doc, calls.layer_view(doc, k)) for k in sites},
            "users": users, "changes": changes}


class PreviewIn(BaseModel):
    scope: str = Field(pattern="^(user|site|organization)$")
    key: Optional[str] = None                          # the user's or the site's key (not for the organization)
    call_rules: Optional[Dict[str, Any]] = None        # the settings as the form holds them now (null: none)
    voicemail: Optional[bool] = None                   # a user's voicemail switch as the form holds it (absent: as saved)


def _new_problems(db: Session, ps: PhoneSystem, before: Document, after: Document) -> Dict[str, List[Dict[str, str]]]:
    """What this change would add: the problems (they stop publishing) and notes (they do not) the draft would have that it does not have now."""
    ctx = service.context(db, ps, _instance(ps))
    def found(d: Document) -> set:
        return {(p.path, p.code, p.message) for p in [*problems(d, ctx.validated_locations, ctx.assigned_numbers, adopted=ctx.adopted, apps=ctx.apps), *porting_problems(d, ctx)]}
    def noted(d: Document) -> set:
        return {(p.path, p.code, p.message) for p in notes(d)}
    new = lambda a, b: [{"path": p, "code": c, "message": m} for p, c, m in sorted(a - b)]
    return {"problems": new(found(after), found(before)), "notes": new(noted(after), noted(before))}


@router.post("/phone-system/call-rules/preview")
def preview_call_rules(body: PreviewIn, ctx: Ctx = Depends(require(BUILD, sites=True)), db: Session = Depends(get_db)) -> Dict[str, Any]:
    """What a call setting would do, before it is saved: the same resolution the phones are built from, run over the draft with these settings put in
    (nothing is saved). For a person: their resolved settings and sentence; for a site or the organization: its default's sentence and who follows it.
    `problems` are what this change would add and `notes` what it would say (a shared mailbox nobody is emailed about); a setting that would be refused
    when saved or published shows here first, in words. A voicemail switch the form holds is put in too."""
    ps = _ps(db, ctx)
    before = _document(service.numbered(db, ps, ps.draft))
    raw = before.model_dump(mode="json", exclude_defaults=False)
    if body.scope == "organization":
        raw["call_rules"] = body.call_rules
    elif body.scope == "site":
        if body.key not in raw["sites"] or not ctx.can(BUILD, uuid.UUID(body.key)):
            raise HTTPException(status.HTTP_404_NOT_FOUND, {"code": "no_such_site", "detail": "This phone system has no such site."})
        raw["sites"][body.key]["call_rules"] = body.call_rules
    else:
        if body.key not in raw["users"] or not ctx.can(BUILD, uuid.UUID(raw["users"][body.key]["site"])):
            raise HTTPException(status.HTTP_404_NOT_FOUND, {"code": "no_such_user", "detail": "This phone system has no such user."})
        raw["users"][body.key]["call_rules"] = body.call_rules
        if body.voicemail is not None:
            raw["users"][body.key]["voicemail"] = body.voicemail
    after = _document(raw)
    out: Dict[str, Any] = _new_problems(db, ps, before, after)
    if body.scope == "user":
        out["view"] = _view_of(after, str(body.key), ps, _built_ins(ps, after))
    else:
        out["layer"] = _seen(ctx, after, calls.layer_view(after, body.key if body.scope == "site" else None))
        # On a phone system taken over in place: the phones whose hand-set ring time or forward this default would write over, so the page asks first.
        out["replaces"] = [{"user": uid, "name": u.name, "extension": u.extension, "was": ", ".join(hand)}
                           for uid, u in sorted(after.users.items())
                           if ctx.can(VIEW, uuid.UUID(u.site)) and calls.plan_calls(before, uid) != (plan := calls.plan_calls(after, uid))
                           and (hand := _hand_set(ps, u.extension, plan))]
    return out


class OrganizationCallRulesIn(BaseModel):
    call_rules: Optional[Dict[str, Any]] = None       # null: no default (everyone as they were)
    based_on: Optional[str] = None                    # the draft's draft_updated_at as the page loaded it, as for the draft save


@router.put("/phone-system/call-rules")
def save_organization_call_rules(body: OrganizationCallRulesIn, ctx: Ctx = Depends(require(BUILD, sites=True)), db: Session = Depends(get_db)) -> Dict[str, Any]:
    """Save the organization's default for unanswered calls into the draft (owners and admins of the whole organization: it is organization-wide, as
    hours, menus and groups are). A person's own settings ride on the draft save (their `call_rules`). Saved, not published."""
    ps = _to_change(db, ctx, body.based_on)
    served = service.numbered(db, ps, ps.draft)
    doc = _kept(_document({**served, "call_rules": body.call_rules}), stored=ps.draft)
    _allowed(ctx, served, doc)
    ps.draft, ps.draft_updated_at = doc.model_dump(mode="json", exclude_defaults=False), utcnow()
    audit.record(db, **_who(ctx), action="phone_system.call_rules_saved", target_type="phone_system", target_id=ps.id)
    db.commit()
    return _summary(db, ps)


class PublishIn(BaseModel):
    # The draft's `draft_updated_at` as the page last saw it: when it is sent and the draft has changed since, nothing is queued (409 `draft_changed`). The Users page
    # saves a user and publishes in one go, and a change someone else saved between the two must not go to the phones unseen. Absent: publishes the draft as it is.
    based_on: Optional[str] = None


@router.post("/phone-system/publish", status_code=202)
def publish_draft(body: Optional[PublishIn] = None, ctx: Ctx = Depends(require(BUILD, sites=True)), db: Session = Depends(get_db),
                  connect: service.Connect = Depends(get_connect)) -> Dict[str, Any]:
    """Queue the draft for publishing. Refused while it has problems or another version is still being published."""
    ps = _ps(db, ctx)
    if body is not None and body.based_on is not None and body.based_on != ps.draft_updated_at.isoformat():
        raise HTTPException(status.HTTP_409_CONFLICT, {"code": "draft_changed", "detail": "The phone system was changed by someone else a moment ago. "
                            "Nothing was published: look at what is waiting, then publish again."})
    not_held(db, ctx, ps)
    return _queue(db, ctx, ps, ps.draft, "", connect)


def _free(db: Session, ps: PhoneSystem) -> None:
    busy = service.busy(db, ps)
    if busy:
        raise HTTPException(status.HTTP_409_CONFLICT, {"code": "busy", "detail": f"Version {busy.number} is still being published."})


HELD_RESTORE = ("Photon is preparing maintenance on this phone system, so an earlier version can't go to the phones now. Nothing was changed. If it can't "
                "wait, contact Photon.")


def not_held(db: Session, ctx: Ctx, ps: PhoneSystem, sentence: str = service.HELD) -> None:
    """Refused while staff hold this organization's changes, in words, and recorded: staff read that somebody is waiting (monitor/outbox.py)."""
    if service.held(ps):
        audit.record(db, **_who(ctx), action="phone_system.publish_held", target_type="phone_system", target_id=ps.id)
        db.commit()
        raise HTTPException(status.HTTP_409_CONFLICT, {"code": "held", "detail": sentence})


def _queue(db: Session, ctx: Ctx, ps: PhoneSystem, document: Dict[str, Any], note: str, connect: service.Connect) -> Dict[str, Any]:
    _free(db, ps)
    doc = _document(document)
    _within_sites(db, ctx, ps, doc)
    try:
        plan = compile_plan(doc, service.context(db, ps, _instance(ps)))
    except CompileError as e:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, {"code": "not_publishable", "detail": str(e),
                            "problems": [{"path": p.path, "code": p.code, "message": p.message} for p in e.problems]})
    db.commit()                 # (only reads so far) no database connection is held while a new greeting is spoken, which can take a while
    if not service.speak(plan):
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, {"code": "speech_unavailable", "detail": f"Not published: {service.NOT_SPOKEN}."})
    _free(db, ps)               # asked again: another publish may have been queued meanwhile
    # A user the document drops is deleted from the phones with their voicemail box: not under a phone, not over messages (the worker asks again).
    refused = service.dropped_refusal(db, ps, doc, connect, _instance(ps))
    if refused:
        raise HTTPException(refused[0], {"code": refused[1], "detail": refused[2]})
    v = service.queue(db, ps, document, ctx.who.id, ctx.who.label, note)
    db.flush()
    audit.record(db, **_who(ctx), action="phone_system.publish_requested", target_type="phone_system", target_id=ps.id, version=v.number, note=note)
    db.commit()
    return _version(v)


def _live(db: Session, ps: PhoneSystem) -> Optional[PhoneSystemVersion]:
    if ps.published_version is None:
        return None
    return db.execute(select(PhoneSystemVersion).where(PhoneSystemVersion.phone_system_id == ps.id,
                                                       PhoneSystemVersion.number == ps.published_version)).scalar_one_or_none()


def _within_sites(db: Session, ctx: Ctx, ps: PhoneSystem, doc: Document) -> None:
    """A person who may build only at some sites publishes only changes to those sites (audit VOX-A-5): what the version would change against
    the live one, by the same test as a draft save (a draft may hold another admin's saved changes to other sites, or organization-wide ones)."""
    reach = ctx.reach(BUILD)
    if reach.reach_all:
        return
    live = _live(db, ps)
    touched = policy.touched_sites(Document.model_validate(live.document if live else {"version": 1}), doc)
    if "*" in touched or not touched <= {str(s) for s in reach.reach_sites}:
        raise HTTPException(status.HTTP_403_FORBIDDEN, {"code": "not_allowed_change", "detail":
                            "Your access is limited to some sites: this would publish changes to other sites or to the whole organization. "
                            "Ask an admin of the whole organization to publish it."})


@router.get("/phone-system/versions")
def versions(ctx: Ctx = Depends(require(VIEW, sites=True)), db: Session = Depends(get_db)) -> List[Dict[str, Any]]:
    ps = _ps(db, ctx)
    rows = db.execute(select(PhoneSystemVersion).where(PhoneSystemVersion.phone_system_id == ps.id).order_by(PhoneSystemVersion.number.desc())).scalars()
    return [_version(v) for v in rows]


@router.post("/phone-system/versions/{number}/restore", status_code=202)
def restore(number: int, ctx: Ctx = Depends(require(BUILD, sites=True)), db: Session = Depends(get_db), connect: service.Connect = Depends(get_connect)) -> Dict[str, Any]:
    """Undo: publish an earlier version's document again, as a new version. The draft becomes that document too, so the builder shows it."""
    ps = _ps(db, ctx)
    old = db.execute(select(PhoneSystemVersion).where(PhoneSystemVersion.phone_system_id == ps.id, PhoneSystemVersion.number == number)).scalar_one_or_none()
    if old is None or old.state not in ("ready", "superseded"):
        raise HTTPException(status.HTTP_404_NOT_FOUND, {"code": "no_version", "detail": f"There is no published version {number}."})
    not_held(db, ctx, ps, HELD_RESTORE)
    # The undo brings back the earlier version's phone system, never what is Photon staff's: its protections (VOX-A-1) and 911's second ways out stay as the
    # live version has them.
    live = _live(db, ps)
    document = {**old.document, "protections": _stored(live.document if live else ps.draft)}
    before = _document(document)
    kept = policy.keep_backups(before, _document(live.document if live else ps.draft))
    if kept is not before:
        document = kept.model_dump(mode="json")
    _allowed(ctx, policy.keep_backups(_document({**(ps.draft or {"version": 1}), "protections": document["protections"]}), kept).model_dump(mode="json"), kept,
             undo=True)
    out = _queue(db, ctx, ps, document, f"restored from version {number}", connect)
    draft = policy.keep_backups(kept, _document(ps.draft or {"version": 1}))          # (one staff set and nobody published yet stays in the draft)
    ps.draft, ps.draft_updated_at = document if draft == kept else draft.model_dump(mode="json"), utcnow()
    db.commit()
    return out


# ---- taking one user out of the draft ----

def _user_of(ctx: Ctx, ps: PhoneSystem, key: str) -> Any:
    """The draft's user, if this person may build at their site; otherwise the same "no such user" as a user that is not there."""
    doc = _document(ps.draft)
    user = doc.users.get(key)
    if user is None or not ctx.can(BUILD, uuid.UUID(user.site)):
        raise HTTPException(status.HTTP_404_NOT_FOUND, {"code": "no_user", "detail": "There is no such user."})
    return user


def _published_user(db: Session, ps: PhoneSystem, key: str) -> bool:
    live = _live(db, ps)
    return live is not None and key in (live.document.get("users") or {})


def _without(db: Session, ps: PhoneSystem, key: str) -> Dict[str, Any]:
    """The draft with this user out of it. A user who was never published is only in the draft, so their ring group memberships (put there when they were added)
    go with them; a published user stays named by every group, menu, number, door and paging group that names them, and that stops the removal."""
    draft = service.numbered(db, ps, ps.draft)          # its boxes keep the numbers the engine holds: a saved draft never renumbers one
    out = {**draft, "users": {k: v for k, v in draft["users"].items() if k != key}}
    if not _published_user(db, ps, key) and draft.get("groups"):
        out["groups"] = {g: {**v, "members": [m for m in v.get("members", []) if m != key]} for g, v in draft["groups"].items()}
    return out


def _removal(db: Session, ps: PhoneSystem, key: str, user: Any, connect: service.Connect) -> rules.UserRemoval:
    """What the rules need to know about taking this user out of the draft (rules.user_removal_refusal): where the draft would still name them
    (the compiler's own check of the draft without them, minus what it already found), their phones, and (for a user already published) their voicemail box."""
    now = {(p["path"], p["code"]) for p in _problems(db, ps, _document(ps.draft))}
    found = [p for p in _problems(db, ps, _document(_without(db, ps, key))) if p["code"] in ("unknown_user", "unknown_voicemail") and (p["path"], p["code"]) not in now]
    models = [m or "" for (m,) in db.execute(select(Phone.model).where(Phone.phone_system_id == ps.id, Phone.user_key == key, Phone.state != "removed")).all()]
    published = _published_user(db, ps, key)
    messages = enroll.voicemail_messages(db, ps, user.extension, connect, _instance(ps)) if published else None
    return rules.UserRemoval(original_extension=enroll.original_extension(ps, user.extension), safety_user=rules.is_safety(user.name, models),
                             has_phone=bool(models), used_by=tuple(dict.fromkeys(rules.where_used(p["path"]) for p in found)), voicemail_messages=messages)


def _removed(ctx: Ctx, ps: PhoneSystem, key: str, db: Session) -> Document:
    """The document without the user, as this person may save it (a ring group's members are the whole organization's, not a site's)."""
    doc = _kept(_document(_without(db, ps, key)), stored=ps.draft)
    _allowed(ctx, ps.draft, doc)
    return doc


HAND_BUILT_NOTE = ("This extension was set up by hand before PhotonVox managed the phone system. PhotonVox cannot see what else was set up by hand on the engine (a dial plan "
                   "that sends calls to this extension, for example), so ask whoever set it up if you are not sure.")


@router.get("/phone-system/users/{key}/removal")
def user_removal(key: str, ctx: Ctx = Depends(require(BUILD, sites=True)), db: Session = Depends(get_db),
                 connect: service.Connect = Depends(get_connect)) -> Dict[str, Any]:
    """Whether this user may be removed now and, if not, why (the Remove dialog asks before it offers the button). Changes nothing."""
    ps = _ps(db, ctx)
    user = _user_of(ctx, ps, key)
    refused = rules.user_removal_refusal(_removal(db, ps, key, user, connect))
    if refused is None:
        try:
            _removed(ctx, ps, key, db)
        except HTTPException as e:
            refused = (e.status_code, e.detail["code"], e.detail["detail"])
    # A hand-built extension PhotonVox has taken over (the operator's conversion) may go, but PhotonVox cannot read the hand-built rows of the engine it does not manage
    # (a dial plan that names the extension, say): the dialog says so before the button.
    return {"ok": refused is None, "code": refused[1] if refused else "", "reason": refused[2] if refused else "",
            **({"note": HAND_BUILT_NOTE} if refused is None and enroll.hand_built(ps, user.extension) else {})}


@router.delete("/phone-system/users/{key}")
def remove_user(key: str, ctx: Ctx = Depends(require(BUILD, sites=True)), db: Session = Depends(get_db),
                connect: service.Connect = Depends(get_connect)) -> Dict[str, Any]:
    """Take a user out of the draft. Nothing reaches the phones until the next publish, which deletes their extension and voicemail box (and asks again
    whether a phone or messages hold them). Refused (409, with the sentence) for an extension that was there before PhotonVox, a safety line, a user with a
    phone, a user the draft still names (a menu, a number, a door or paging group, or a ring group for a user who was already published) and a published
    user whose voicemail box holds messages: the same care a phone's removal with its user takes. A user who was never published is taken out of their ring
    groups with it (they are only in the draft)."""
    ps = _ps(db, ctx)
    user = _user_of(ctx, ps, key)
    refused = rules.user_removal_refusal(_removal(db, ps, key, user, connect))
    if refused:
        raise HTTPException(refused[0], {"code": refused[1], "detail": refused[2]})
    doc = _removed(ctx, ps, key, db)
    ps.draft, ps.draft_updated_at = doc.model_dump(mode="json"), utcnow()
    audit.record(db, **_who(ctx), action="phone_system.user_removed", target_type="phone_system", target_id=ps.id, user=key, extension=user.extension)
    db.commit()
    return _summary(db, ps)


# ---- templates and bulk import ----

def _on_their_way(db: Session, ctx: Ctx) -> FrozenSet[str]:
    """The organization's numbers that are still with the old provider (docs/PORTING.md): nothing may show them yet."""
    return frozenset(db.execute(select(HeldNumber.number).where(HeldNumber.tenant_id == ctx.tenant_id, HeldNumber.state == "porting")).scalars())


@router.get("/phone-system/templates")
def list_templates(ctx: Ctx = Depends(require(VIEW, sites=True))) -> List[Dict[str, str]]:
    return templates.catalog()


def _whole(rows: List[Dict[str, Any]], strict: bool) -> None:
    """`strict`: all the rows or none. The web app's people table shows each row's errors beside its fields and saves nothing until they are right; without it
    (an older page) the rows with problems are left out."""
    if strict and any(r["problems"] for r in rows):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, {"code": "rows_need_attention", "detail": "Some rows need attention. Nothing was saved.", "rows": rows})


class TemplateIn(BaseModel):
    template: str
    site_id: str
    location: str = Field(min_length=1, max_length=40)
    main_number: str
    users: str = ""             # the people as rows (importer.py), optional
    strict: bool = False        # a row with a problem refuses the whole template (`_whole`)
    based_on: Optional[str] = None      # the draft's draft_updated_at as the page loaded it: a template never replaces a draft the person has not seen


@router.post("/phone-system/draft/template")
def apply_template(body: TemplateIn, ctx: Ctx = Depends(require(BUILD, sites=True)), db: Session = Depends(get_db)) -> Dict[str, Any]:
    """Replace the draft with a template built from the answers (and the users' rows). Only rows without problems are taken; the rest come back (`strict`: none is
    taken while one has a problem). Never on a phone system taken over in place: its draft is the hand-built system PhotonVox manages (Hickory's), and a template
    would replace it with a fresh one (a publish would then be stopped only where a phone or voicemail holds a user)."""
    ps = _to_change(db, ctx, body.based_on, "Nothing was saved. To put this in place of what is there now, press the button again.")
    if ps.adoption is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, {"code": "adopted", "detail": "This phone system was built by hand before PhotonVox managed it, and "
                            "starting again from a template would replace everything set up so far, so it is not offered here. Ask Photon."})
    if body.template not in templates.TEMPLATES:
        raise HTTPException(status.HTTP_404_NOT_FOUND, {"code": "no_template", "detail": "There is no such template."})
    sites = {str(s.id): s.name for s in visible_sites(db, ctx, BUILD)}
    if body.site_id not in sites:
        raise HTTPException(status.HTTP_404_NOT_FOUND, {"code": "no_site", "detail": "There is no such site."})
    number = importer._number(body.main_number)
    rows = importer.preview(body.users, {"users": {}, "numbers": {number: {}}}, body.site_id, sites, _on_their_way(db, ctx))
    _whole(rows, body.strict)
    users = {r["id"]: r["user"] for r in rows if not r["problems"]}
    if not users:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, {"code": "no_users", "detail": "Add at least one person.", "rows": rows})
    doc = _kept(_document(service.numbered(db, ps, templates.build(body.template, body.site_id, body.location, number, users))), stored=ps.draft)
    _allowed(ctx, ps.draft, doc)
    ps.draft, ps.draft_updated_at = doc.model_dump(mode="json"), utcnow()
    audit.record(db, **_who(ctx), action="phone_system.template_applied", target_type="phone_system", target_id=ps.id, template=body.template,
                 users=len(users))
    db.commit()
    return {**_summary(db, ps), "rows": rows}


class CloneIn(BaseModel):
    from_tenant_id: uuid.UUID


@router.post("/phone-system/draft/clone")
def clone_draft(body: CloneIn, ctx: Ctx = Depends(require(BUILD, sites=True)), db: Session = Depends(get_db)) -> Dict[str, Any]:
    """Copy another customer's call flows, hours, calling policy and features into this draft (the integrator must see both)."""
    ps = _to_change(db, ctx)
    other = load_ctx(db, ctx.who, body.from_tenant_id)
    source = db.execute(select(PhoneSystem).where(PhoneSystem.tenant_id == body.from_tenant_id)).scalar_one_or_none() if other else None
    if other is None or not other.can(VIEW) or source is None or body.from_tenant_id == ctx.tenant_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, {"code": "no_source", "detail": "There is no such phone system to copy from."})
    doc = _kept(_document(service.numbered(db, ps, cloning.clone(source.draft, ps.draft))), stored=ps.draft)
    _allowed(ctx, ps.draft, doc)
    ps.draft, ps.draft_updated_at = doc.model_dump(mode="json"), utcnow()
    audit.record(db, **_who(ctx), action="phone_system.cloned", target_type="phone_system", target_id=ps.id, source=str(body.from_tenant_id))
    db.commit()
    return _summary(db, ps)


class ImportIn(BaseModel):
    text: str = Field(max_length=200_000)
    site_id: str
    group: Optional[str] = None
    apply: bool = False
    strict: bool = False        # with `apply`: a row with a problem refuses them all (`_whole`)


@router.post("/phone-system/import")
def import_users(body: ImportIn, ctx: Ctx = Depends(require(BUILD, sites=True)), db: Session = Depends(get_db)) -> Dict[str, Any]:
    """Bulk import into the draft: with `apply` false, the review (each row with its problems); with `apply` true, the rows without problems
    are added (and to `group`, if named), or none while one has a problem (`strict`)."""
    ps = _to_change(db, ctx) if body.apply else _ps(db, ctx)
    sites = {str(s.id): s.name for s in visible_sites(db, ctx, BUILD)}
    if body.site_id not in sites:
        raise HTTPException(status.HTTP_404_NOT_FOUND, {"code": "no_site", "detail": "There is no such site."})
    rows = importer.preview(body.text, ps.draft, body.site_id, sites, _on_their_way(db, ctx))
    out: Dict[str, Any] = {"rows": rows, "ready": sum(1 for r in rows if not r["problems"])}
    if body.apply:
        _whole(rows, body.strict)
        full = importer.no_room(ps.draft, rows, body.group)
        if full:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, {"code": "no_room", "detail": full})
        doc = _kept(_document(importer.apply(service.numbered(db, ps, ps.draft), rows, body.group)), stored=ps.draft)
        _allowed(ctx, ps.draft, doc)
        ps.draft, ps.draft_updated_at = doc.model_dump(mode="json"), utcnow()
        audit.record(db, **_who(ctx), action="phone_system.users_imported", target_type="phone_system", target_id=ps.id, users=out["ready"])
        db.commit()
        out["phone_system"] = _summary(db, ps)
    return out


# ---- emergency addresses and numbers' state with the carrier ----

TEXT = r"^[^\x00-\x1f\x7f<>]*$"      # no line breaks or control characters: these reach the carrier's 911 email (review M2)


class LocationIn(BaseModel):
    key: str = Field(pattern=r"^[a-z0-9][a-z0-9_-]{0,39}$")
    street: str = Field(min_length=3, max_length=200, pattern=TEXT)
    unit: str = Field("", max_length=60, pattern=TEXT)
    city: str = Field(min_length=2, max_length=100, pattern=TEXT)
    state: str = Field(pattern=r"^[A-Z]{2}$")
    zip: str = Field(pattern=r"^[0-9]{5}(-[0-9]{4})?$")


@router.post("/sites/{site_id}/emergency-locations", status_code=201)
def add_location(site_id: uuid.UUID, body: LocationIn, ctx: Ctx = Depends(require(EMERGENCY, sites=True)), db: Session = Depends(get_db)) -> Dict[str, Any]:
    """An emergency address for a site, pending until Photon staff validate it (the R1 staff queue, ARCHITECTURE §11)."""
    if not ctx.can(EMERGENCY, site_id) or str(site_id) not in {str(s.id) for s in visible_sites(db, ctx)}:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not found")
    address = body.model_dump(include={"street", "unit", "city", "state", "zip"})
    loc = db.execute(select(EmergencyLocation).where(EmergencyLocation.site_id == site_id, EmergencyLocation.key == body.key)).scalar_one_or_none()
    if loc is not None and loc.status == "validated":
        # (audit VOX-A-7) A validated address is what the carrier is told and what live versions use: changed only with Photon staff.
        raise HTTPException(status.HTTP_409_CONFLICT, {"code": "validated", "detail": "This site already has a validated address under that "
                            "name. Use another name for a new address, or ask Photon to change this one."})
    if loc is not None:
        # A corrected address (after a rejection, or before staff looked) goes back to the staff queue in place of the old one. As the system:
        # the app role may only add addresses; the audit entry commits with the change.
        with SystemSession() as sys_db:
            row = sys_db.get(EmergencyLocation, loc.id)
            before, row.address, row.status, row.note = row.address, address, "pending", ""
            row.validated_by_label, row.validated_at = "", None
            sys_db.flush()
            audit.record(sys_db, **_who(ctx), action="emergency_location.replaced", target_type="site", target_id=site_id, key=body.key,
                         before=before)
            sys_db.commit()
            return _location(row)
    loc = EmergencyLocation(tenant_id=ctx.tenant_id, site_id=site_id, key=body.key, address=address)
    db.add(loc)
    db.flush()
    audit.record(db, **_who(ctx), action="emergency_location.added", target_type="site", target_id=site_id, key=body.key)
    db.commit()
    return _location(loc)


def _location(loc: EmergencyLocation) -> Dict[str, Any]:
    return {"id": str(loc.id), "site_id": str(loc.site_id), "key": loc.key, "address": loc.address, "status": loc.status, "note": loc.note}


@router.get("/emergency")
def emergency(ctx: Ctx = Depends(require(VIEW, sites=True)), db: Session = Depends(get_db)) -> Dict[str, Any]:
    """Sites' emergency addresses, each number's 911 registration with the carrier, and the requests in flight (decision 31); and the numbers
    PhotonVox does not compare with the carrier (`not_checked`; none are named for the demo organization, whose numbers are fictional). A
    person who views only some sites sees those sites' addresses, numbers and request lines (audit VOX-A-5)."""
    locs = db.execute(select(EmergencyLocation).where(EmergencyLocation.tenant_id == ctx.tenant_id).order_by(EmergencyLocation.created_at)).scalars().all()
    nums = db.execute(select(EmergencyNumber).where(EmergencyNumber.tenant_id == ctx.tenant_id).order_by(EmergencyNumber.number)).scalars().all()
    reqs = db.execute(select(CarrierRequest).where(CarrierRequest.tenant_id == ctx.tenant_id).order_by(CarrierRequest.created_at.desc()).limit(20)).scalars().all()
    tenant = db.get(Tenant, ctx.tenant_id)
    unchecked = [] if tenant is None or tenant.demo else not_checked(db, ctx.tenant_id)
    # Not a number that is still with the old provider (docs/PORTING.md): no 911 call shows it, and "unconfirmed" would only worry somebody about their 911.
    moving = _on_their_way(db, ctx)
    nums, unchecked = [n for n in nums if n.number not in moving], [n for n in unchecked if n["number"] not in moving]
    if not ctx.reach(VIEW).reach_all:
        sites = {s.id for s in visible_sites(db, ctx, VIEW)}
        unchecked = [n for n in unchecked if uuid.UUID(n["site_id"]) in sites]
        locs = [x for x in locs if x.site_id in sites]
        mine = {x.id for x in locs}
        nums = [n for n in nums if (n.location_id or n.confirmed_location_id) in mine]
        numbers = {n.number for n in nums}
        reqs = [r for r in ({**_request(r), "items": [i for i in r.items if i["number"] in numbers]} for r in reqs) if r["items"]]
    else:
        reqs = [_request(r) for r in reqs]
    ways = _ways(db, ctx)
    return {"locations": [_location(x) for x in locs],
            "numbers": [{"number": n.number, "status": n.status, "location_id": str(n.location_id) if n.location_id else None,
                         "confirmed_at": n.confirmed_at.isoformat() if n.confirmed_at else None} for n in nums],
            "not_checked": unchecked, "requests": reqs, **({"ways": ways} if ways else {})}


def _ways(db: Session, ctx: Ctx) -> List[Dict[str, Any]]:
    """How 911 leaves the phones now, line by line at the person's sites, once some line has a second way out (docs/911-SECOND-WAY-OUT.md): the carriers in
    the order they are tried, and the number each shows. Of the published version, not the draft: what a call would do."""
    ps = db.execute(select(PhoneSystem).where(PhoneSystem.tenant_id == ctx.tenant_id)).scalar_one_or_none()
    live = _live(db, ps) if ps is not None else None
    if live is None or not second_ways(live.document):
        return []                           # nobody has one: the 911 page is what it was, and reads no more than it did
    doc = Document.model_validate(live.document)
    seconds = ways911.seconds(doc)
    sites = {str(s.id) for s in visible_sites(db, ctx, VIEW)}
    first = of_gateway((live.carrier or {}).get("emergency_gateway") or _instance(ps).emergency_upstream).label
    out = []
    for ln in emergency_lines(doc):
        if ln.site in sites:
            b = seconds.get(ln.number)
            ways = [{"carrier": first, "number": ln.number}, *([{"carrier": carrier(b.carrier).label, "number": b.number}] if b else [])]
            out.append({"site_id": ln.site, "name": ln.name, "ways": ways[::-1] if b and b.leads else ways, "after_s": settings.emergency_backup_after_s})
    return out


def _request(r: CarrierRequest) -> Dict[str, Any]:
    return {"id": str(r.id), "status": r.status, "items": r.items, "reference": r.reference, "sent_at": r.sent_at.isoformat() if r.sent_at else None}


@router.get("/numbers")
def assigned_numbers(ctx: Ctx = Depends(require(VIEW, sites=True)), db: Session = Depends(get_db)) -> List[Dict[str, Any]]:
    """The numbers Photon has assigned to this organization: the only ones its phone system may use (review C2). Each with its carrier's name and,
    for a Telnyx number, where its 911 stands in plain words (never a carrier id or a price)."""
    return carrier_service.customer_rows(db, ctx.tenant_id)
