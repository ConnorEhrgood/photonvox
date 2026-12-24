"""Phones (ARCHITECTURE §13, §14): what the scan screen needs for a site, adding a phone by its MAC and serial (scanned, typed or pasted) for
a user, a new user or nobody yet, its live card (added, online in GDMS, registered on the engine), removing it, and GDMS's push notices.

The decisions are app/phones/rules.py's; the GDMS steps run as the system (app/phones/enroll.py), first straight after the request (a
background task) and then by the worker until they are done. Every route answers only for the sites the person reaches with the capability
it asks (`vox.phone.enroll` to add or remove, `vox.phone_system.view` to look); another organization's phones read as "not found".
"""
from __future__ import annotations

import json
import re
import uuid
from datetime import timedelta
from typing import Any, Dict, List, Literal, Optional, Tuple

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app import audit
from app.compiler.compile import CompileError, compile_plan
from app.db import SystemSession, get_db
from app.deps import Ctx, Who, platform_admin, require
from app.document import importer, names
from app.document.model import Label, PhoneSystem as Document
from app.document.validate import RESERVED
from app.engine import service
from app.gdms import credentials
from app.gdms.client import colon
from app.gdms.errors import GdmsError
from app.models import (EmergencyLocation, Enrollment, GdmsConnection, PbxInstance, Phone, PhoneSystem, PhoneSystemVersion, Site, utcnow)
from app.phones import enroll, paging, retire, rules, yealink
from app.phones.provider import GRANDSTREAM, YEALINK
from app.routes.phone_system import not_held
from app.routes.platform import get_connect
from app.routes.tenants import visible_sites
from app.yealink import access, catalog

router = APIRouter(prefix="/tenants/{tenant_id}")
notify = APIRouter()
platform = APIRouter(prefix="/platform")
ENROLL, BUILD, VIEW = "vox.phone.enroll", "vox.phone_system.build", "vox.phone_system.view"
CONTROL = "vox.phone.control"      # changing what a phone is set to (re-provision, reset): a paging speaker's allow list is one such setting
EXT = re.compile(r"^[1-8][0-9]{1,4}$")


def get_client_factory() -> enroll.ClientFactory:  # overridden in tests
    return enroll.default_client


def _who(ctx: Ctx) -> Dict[str, Any]:
    return {"actor_id": ctx.who.id, "actor_label": ctx.who.label, "actor_source": ctx.grant.source, "tenant_id": ctx.tenant_id}


def _ps(db: Session, ctx: Ctx) -> Optional[PhoneSystem]:
    return db.execute(select(PhoneSystem).where(PhoneSystem.tenant_id == ctx.tenant_id)).scalar_one_or_none()


def _published(db: Session, ps: Optional[PhoneSystem]) -> Optional[Document]:
    if ps is None or ps.published_version is None:
        return None
    v = db.execute(select(PhoneSystemVersion).where(PhoneSystemVersion.phone_system_id == ps.id,
                                                    PhoneSystemVersion.number == ps.published_version)).scalar_one()
    return Document.model_validate(v.document)


def _connected() -> bool:
    with SystemSession() as s:       # the connection is the system's own (its secrets): only whether it exists is read here
        return s.execute(select(func.count()).select_from(GdmsConnection)).scalar() > 0


def _instance(ps: PhoneSystem) -> PbxInstance:
    with SystemSession() as s:
        i = s.get(PbxInstance, ps.instance_id)
        s.expunge(i)
        return i


class _Site:
    """One site's facts for the rules, gathered once per request. `vendor`: whose phone is to be added (what has to be connected for it differs)."""

    def __init__(self, db: Session, ctx: Ctx, site_id: uuid.UUID, vendor: str = GRANDSTREAM) -> None:
        reached = {s.id: s for s in visible_sites(db, ctx, ENROLL)}
        self.site = reached.get(site_id)
        self.ps = _ps(db, ctx)
        self.doc = _published(db, self.ps)
        self.taken_over = bool(self.ps is not None and self.ps.adoption is not None)
        self.address = ""
        validated = False
        if self.doc is not None and str(site_id) in self.doc.sites:
            key = self.doc.sites[str(site_id)].emergency_location
            loc = db.execute(select(EmergencyLocation).where(EmergencyLocation.site_id == site_id, EmergencyLocation.key == key,
                                                             EmergencyLocation.status == "validated")).scalar_one_or_none()
            validated = loc is not None
            self.address = _address(loc.address) if loc is not None else ""
        instance = _instance(self.ps) if self.ps is not None else None
        self.facts = rules.Facts(site_reached=self.site is not None and ctx.can(ENROLL, site_id), gdms=_connected() if vendor == GRANDSTREAM else access.on(),
                                 published=self.doc is not None, simulated=bool(instance is not None and instance.simulated),
                                 address_validated=validated)


def _address(a: Dict[str, Any]) -> str:
    """A validated emergency address as one line, for the sentence that tells the person where the phone must sit."""
    street = " ".join(x for x in (a.get("street"), a.get("unit")) if x)
    return ", ".join(x for x in (street, a.get("city"), " ".join(x for x in (a.get("state"), a.get("zip")) if x)) if x)


def _user_emergency(db: Session, f: _Site, user: Any) -> Tuple[str, str]:
    """The address a 911 call from this user's extension is registered at, and the user's own number when the call shows one: the site's validated address,
    or, for a user with a number of their own (an elevator, a second line: its address on file with the carrier is its own site's), the address of that
    number's site ("" when PhotonVox cannot tell: the number is not one the phone system holds, or its site has no validated address)."""
    own = getattr(user, "caller_id", None) or ""
    if not own:
        return f.address, ""
    n = f.doc.numbers.get(own) if f.doc is not None else None
    site = f.doc.sites.get(n.site) if n is not None else None
    loc = db.execute(select(EmergencyLocation).where(EmergencyLocation.site_id == uuid.UUID(n.site), EmergencyLocation.key == site.emergency_location,
                                                     EmergencyLocation.status == "validated")).scalar_one_or_none() if site is not None else None
    return (_address(loc.address) if loc is not None else ""), own


def _restriction(user: Any, models: List[str], address: str, own: str) -> str:
    """Why no second phone goes on this user ("" when one may): a safety line, or a 911 address that cannot be told."""
    if rules.is_safety(user.name, models):
        return "safety"
    return "address_unknown" if own and not address else ""


def _leaving(db: Session, ps: PhoneSystem, user_key: str) -> bool:
    """A removal with this user is queued or stopped: their extension may leave the phone system any moment, so no phone is added for them now."""
    return db.execute(select(Enrollment.id).join(Phone, Phone.id == Enrollment.phone_id)
                      .where(Phone.phone_system_id == ps.id, Phone.user_key == user_key, Phone.state != "removed", Enrollment.kind == "remove",
                             Enrollment.with_user.is_(True), Enrollment.state.in_(("queued", "failed")))).first() is not None


def _phone_leaving(db: Session, ps: PhoneSystem, user_key: str) -> bool:
    """A phone of this user is being removed now (its enrollment is still running): until the removal has finished its device stays in GDMS, holding the extension's account,
    and a new phone's account step would edit that account to the extension's new password, which GDMS pushes to the phone that is leaving."""
    return db.execute(select(Phone.id).where(Phone.phone_system_id == ps.id, Phone.user_key == user_key, Phone.state == "removing")).first() is not None


def _refuse(r: Optional[rules.Refusal]) -> None:
    if r:
        raise HTTPException(r[0], {"code": r[1], "detail": r[2]})


def _user_view(doc: Optional[Document], key: Optional[str]) -> Optional[Dict[str, str]]:
    u = doc.users.get(key) if (doc is not None and key) else None
    return {"key": key, "name": u.name, "extension": u.extension} if u else None


def _view(p: Phone, doc: Optional[Document], enrollment: Optional[Enrollment] = None, removable: Optional[Dict[str, Any]] = None,
          effects: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    g = p.gdms or {}
    out = {"id": str(p.id), "mac": colon(p.mac), "serial": p.serial, "model": p.model or g.get("model", ""), "site_id": str(p.site_id),
           "user": _user_view(doc, p.user_key) or ({"key": p.user_key, "name": "", "extension": p.extension or ""} if p.user_key else None),
           "state": p.state, "adopted": bool(p.adopted), "converted": p.converted_at is not None,
           "locked": rules.locked(bool(p.adopted), retire.safety_line(p, doc)),         # why the page offers no action: "safety", "adopted", or "" (see rules.locked)
           "created_user": bool(p.created_user),
           "user_removable": removable or {"ok": False, "reason": ""},
           "removal": effects,
           "steps": {"added": p.state in ("ready", "removing"), "online": g.get("status") == "online", "registered": bool(p.registered)},
           "gdms": {"status": g.get("status", "unknown"), "account_status": g.get("account_status", "unknown"), "firmware": g.get("firmware", "")},
           "error_code": p.error_code, "error": p.error, "created_at": p.created_at.isoformat() if p.created_at else None,
           "warnings": _warnings(p.mac, p.vendor)}
    if p.vendor == YEALINK:             # (a Grandstream phone's card is as it always was: a card that names no vendor is one)
        out["vendor"], out["steps"]["online"], out["yealink"] = YEALINK, p.online_at is not None, yealink_view(p)
    if enrollment is not None:
        out["enrollment"] = {"state": enrollment.state, "kind": enrollment.kind, "steps": list(enrollment.steps or []), "retrying": enrollment.error_code == "retrying",
                             "waiting_for_publish": enrollment.wait_version is not None and enrollment.state == "queued"
                             and not ({"published", "user_unpublished"} & set(enrollment.steps or [])),
                             "removal_stopped": enrollment.kind == "remove" and enrollment.state == "failed",
                             "result": (yealink if p.vendor == YEALINK else retire).words(enrollment.result or {}) if enrollment.kind == "remove" else {},
                             "progress": retire.progress(enrollment)}
    return out


def yealink_view(p: Phone) -> Dict[str, Any]:
    """What a Yealink phone's card says besides: when it last fetched its settings, and whether it would find them again after a factory reset."""
    v = p.provision or {}
    return {"last_at": v.get("last_at"), "firmware": v.get("firmware", ""), "redirect": v.get("rps", ""), "redirect_words": v.get("rps_words", ""),
            "note": catalog.redirect_problem(p.model, v.get("firmware", ""))}


def _warnings(mac: str, vendor: str = GRANDSTREAM) -> List[str]:
    if vendor == YEALINK:
        return [] if catalog.is_yealink(mac) else ["This MAC is not one of Yealink's. Check it against the label."]
    return [] if rules.is_grandstream(mac) else ["This MAC is not one of Grandstream's. Check it against the label."]


def _latest(db: Session, phone_id: uuid.UUID) -> Optional[Enrollment]:
    return db.execute(select(Enrollment).where(Enrollment.phone_id == phone_id).order_by(Enrollment.created_at.desc())).scalars().first()


def _run_now(enrollment_id: uuid.UUID, factory: enroll.ClientFactory, connect: service.Connect = service.connect) -> None:
    """After the response: the steps as far as they go now (the worker carries on with anything left)."""
    with SystemSession() as s:
        try:
            enroll.run_one(s, enrollment_id, factory, connect)
        except Exception:  # noqa: BLE001 - the worker retries; a background task must never raise into the server
            enroll.log.exception("enrollment %s: the first try failed", enrollment_id)


# ---- the scan screen ----

@router.get("/phones/setup")
def setup(site_id: Optional[uuid.UUID] = Query(None), vendor: Literal["grandstream", "yealink"] = Query(GRANDSTREAM),
          ctx: Ctx = Depends(require(ENROLL, sites=True)), db: Session = Depends(get_db)) -> Dict[str, Any]:
    """The sites this person may add phones at, each with whether phones can be added there now and, if not, why (the 911 rule is said
    here, before any scan); for the chosen site, its users and the next free extension. `vendor`: for phones of which make; `vendors` in the answer
    lists them when there is a choice (docs/YEALINK.md; without that setting there is none)."""
    sites = []
    for s in visible_sites(db, ctx, ENROLL):
        refused = rules.site_refusal(_Site(db, ctx, s.id, vendor).facts)
        sites.append({"id": str(s.id), "slug": s.slug, "name": s.name, "ready": refused is None,
                      "code": refused[1] if refused else "", "reason": refused[2] if refused else ""})
    out: Dict[str, Any] = {"sites": sites, "site": None, "users": [], "next_extension": None, "address": "", "taken_over": False}
    if access.on():
        out["vendors"] = [GRANDSTREAM, YEALINK]
    if site_id is not None and any(x["id"] == str(site_id) for x in sites):
        f = _Site(db, ctx, site_id, vendor)
        out["site"], out["address"], out["taken_over"] = str(site_id), f.address, f.taken_over
        if f.doc is not None:
            models: Dict[Optional[str], List[str]] = {}
            for p in db.execute(select(Phone).where(Phone.tenant_id == ctx.tenant_id, Phone.state != "removed")).scalars():
                models.setdefault(p.user_key, []).append(p.model or "")
            users = []
            for k, u in f.doc.users.items():
                if u.site == str(site_id):
                    address, own = _user_emergency(db, f, u)
                    users.append({"key": k, "name": u.name, "extension": u.extension, "has_phone": k in models, "address": address, "own_number": own,
                                  "restricted": _restriction(u, models.get(k, []), address, own) or ("leaving" if _leaving(db, f.ps, k) else "")})
            out["users"] = sorted(users, key=lambda u: u["name"].lower())
            out["next_extension"] = _next_extension(f.doc, _draft(f.ps))
    return out


def _draft(ps: Optional[PhoneSystem]) -> Document:
    return Document.model_validate(ps.draft if ps is not None and ps.draft else {"version": 1})


def _used(*docs: Document) -> set:
    return {x.extension for d in docs for part in (d.users, d.doors, d.pages) for x in part.values()}


def _next_extension(doc: Document, draft: Document) -> str:
    used = _used(doc, draft)
    return next(str(n) for n in range(100, 100000) if str(n) not in used and str(n) not in RESERVED)


# ---- phones ----

@router.get("/phones")
def list_phones(site: Optional[uuid.UUID] = Query(None), ctx: Ctx = Depends(require(VIEW, sites=True)),
                db: Session = Depends(get_db)) -> List[Dict[str, Any]]:
    sites = {s.id for s in visible_sites(db, ctx, VIEW)}
    if site is not None:
        sites &= {site}
    doc = _published(db, _ps(db, ctx))
    rows = db.execute(select(Phone).where(Phone.tenant_id == ctx.tenant_id, Phone.state != "removed", Phone.site_id.in_(sites or {uuid.UUID(int=0)}))
                      .order_by(Phone.created_at.desc())).scalars().all()
    ps = _ps(db, ctx)
    return [_view(p, doc, _latest(db, p.id), _removable(db, ctx, ps, doc, p), _effects(db, ps, doc, p)) for p in rows]


@router.get("/phones/removed")
def recently_removed(hours: int = Query(24, ge=1, le=168), ctx: Ctx = Depends(require(VIEW, sites=True)), db: Session = Depends(get_db)) -> List[Dict[str, Any]]:
    """The phones removed in the last `hours` (a day by default), newest first, each with what its removal came to (`enrollment.result`: the phone's memory and
    its password, in words). The Phones page keeps showing them, so the one instruction a removal can leave ("reset the phone by hand") does not depend on the
    page that asked for the removal still being open. Declared before `/phones/{phone_id}`, which would take "removed" for an id."""
    sites = {s.id for s in visible_sites(db, ctx, VIEW)}
    doc = _published(db, _ps(db, ctx))
    rows = db.execute(select(Phone).where(Phone.tenant_id == ctx.tenant_id, Phone.state == "removed", Phone.removed_at >= utcnow() - timedelta(hours=hours),
                                          Phone.site_id.in_(sites or {uuid.UUID(int=0)})).order_by(Phone.removed_at.desc()).limit(50)).scalars().all()
    return [_view(p, doc, _latest(db, p.id)) for p in rows]


def _removable(db: Session, ctx: Ctx, ps: Optional[PhoneSystem], doc: Optional[Document], p: Phone) -> Dict[str, Any]:
    """Whether Remove may take the user with this phone, and if not why (the card offers the second button only when it may)."""
    if ps is None or not p.created_user or p.state not in ("ready", "failed"):
        return {"ok": False, "reason": ""}
    refused = rules.removal_refusal(_removal(db, ctx, ps, doc, p, True))
    return {"ok": refused is None, "reason": refused[2] if refused else ""}


def _effects(db: Session, ps: Optional[PhoneSystem], doc: Optional[Document], p: Phone) -> Optional[Dict[str, Any]]:
    """What removing this phone (alone) will do to its memory and its password, said before it is asked for (the Remove dialog tells the person): `reset`
    (whether a factory reset is asked of GDMS) and `password` (rules.credential_plan, as the removal itself judges it: an account GDMS had before PhotonVox is
    `account_not_ours`), with `others` (the other phones on its extension) and `account` ("delete": the extension's GDMS account is deleted after the new password)."""
    if ps is None or p.state not in ("ready", "failed") or p.adopted or retire.safety_line(p, doc):
        return None
    return rules.removal_effects(retire.leaving(db, ps, p, False, doc), retire.account_origin(db, ps, p))


def _removal(db: Session, ctx: Ctx, ps: PhoneSystem, doc: Optional[Document], p: Phone, with_user: bool, finishing: bool = False) -> rules.Removal:
    others = db.execute(select(Phone.id).where(Phone.phone_system_id == ps.id, Phone.user_key == p.user_key, Phone.id != p.id,
                                               Phone.state != "removed")).first() is not None if p.user_key else False
    return rules.Removal(adopted_phone=bool(p.adopted), state=p.state, with_user=with_user, created_user=bool(p.created_user), other_phones=others,
                         original_extension=bool(p.extension and enroll.original_extension(ps, p.extension)),
                         user_in_document=bool(doc is not None and p.user_key in doc.users),
                         user_problem=enroll.user_removal_problem(db, ps, p, doc, _instance(ps)) if with_user and p.created_user else "",
                         can_build=finishing or ctx.can(BUILD, p.site_id), safety_line=retire.safety_line(p, doc))       # finishing: the user already left the phone system, nothing is published any more


def _phone(db: Session, ctx: Ctx, phone_id: uuid.UUID, capability: str) -> Phone:
    p = db.get(Phone, phone_id)
    if p is None or p.tenant_id != ctx.tenant_id or p.site_id not in {s.id for s in visible_sites(db, ctx, capability)} \
            or not ctx.can(capability, p.site_id):
        raise HTTPException(status.HTTP_404_NOT_FOUND, {"code": "no_phone", "detail": "There is no such phone."})
    return p


def _not_adopted(p: Phone) -> None:
    """An adopted phone (found in GDMS as it was) is only read: PhotonVox changes nothing on it, removal included."""
    if p.adopted:
        raise HTTPException(status.HTTP_409_CONFLICT, {"code": "adopted", "detail": rules.ADOPTED_SENTENCE})


@router.get("/phones/{phone_id}")
def get_phone(phone_id: uuid.UUID, ctx: Ctx = Depends(require(VIEW, sites=True)), db: Session = Depends(get_db)) -> Dict[str, Any]:
    p = _phone(db, ctx, phone_id, VIEW)
    ps, doc = _ps(db, ctx), _published(db, _ps(db, ctx))
    return _view(p, doc, _latest(db, p.id), _removable(db, ctx, ps, doc, p), _effects(db, ps, doc, p))


# ---- a paging speaker's allow list (docs/GDMS.md "Paging speakers"; the rules are app/phones/paging.py's) ----

class AllowEntry(BaseModel):
    model_config = ConfigDict(extra="forbid")
    number: str = Field(max_length=100)         # the real limits are paging.clean's, which say so in words; these only bound what is read
    name: Optional[str] = Field(None, max_length=500)


class PagingIn(BaseModel):
    """Only the list. There is no field for what the speaker does with a number that is not on it: that is always "block" (paging.BLOCK_THE_REST)."""
    model_config = ConfigDict(extra="forbid")
    allow: List[AllowEntry] = Field(max_length=1000)


def _speaker(db: Session, ctx: Ctx, phone_id: uuid.UUID, capability: str) -> Phone:
    p = _phone(db, ctx, phone_id, capability)
    db.refresh(p, with_for_update=True)     # one change to a speaker's list at a time: a second request waits for the first one's send
    return p


def _short(name: str) -> str:
    """A name as the allow list can hold it: a person's name may be longer than the speaker's list allows (paging.MAX_NAME), so the list is offered the part that fits."""
    return (name or "")[:paging.MAX_NAME].strip()


def _people(db: Session, ctx: Ctx, doc: Optional[Document]) -> Tuple[List[Dict[str, Any]], List[Dict[str, str]]]:
    """The people (users, published or only in the draft) at the sites this person reaches, to pick from by name, and the door stations' numbers to suggest."""
    reached = {str(s.id) for s in visible_sites(db, ctx, VIEW)}
    ps = _ps(db, ctx)
    draft = _draft(ps)
    people: Dict[str, Dict[str, Any]] = {}
    for source, docs in (("published", doc), ("draft", draft)):
        for key, u in (docs.users.items() if docs is not None else []):
            if u.site in reached:
                people.setdefault(u.extension, {"key": key, "name": _short(u.name), "extension": u.extension, "draft_only": source == "draft"})
    suggest = {d.extension: {"number": d.extension, "name": _short(d.name), "kind": "door"} for part in (doc, draft) if part is not None
               for d in part.doors.values() if d.site in reached}
    return sorted(people.values(), key=lambda x: (x["name"].lower(), x["extension"])), sorted(suggest.values(), key=lambda x: x["number"])


def _paging_view(db: Session, ctx: Ctx, p: Phone) -> Dict[str, Any]:
    model = p.model or (p.gdms or {}).get("model", "")
    refused = paging.refusal(model, p.state, _connected())
    doc = _published(db, _ps(db, ctx))
    people, suggest = _people(db, ctx, doc) if paging.supported(model) else ([], [])
    return {"phone_id": str(p.id), "mac": colon(p.mac), "model": model, "supported": paging.supported(model), "adopted": bool(p.adopted),
            "phone_state": p.state, "can_edit": ctx.can(CONTROL, p.site_id) and refused is None, "unavailable": ({"code": refused[1], "detail": refused[2]} if refused else None),
            "allow": [{"number": a["number"], "name": a.get("name", "")} for a in (p.paging_allow or [])], "max": paging.MAX_NUMBERS,
            "others": "block",          # what the speaker does with a number that is not on the list; always this, never set by the person
            "pushed_at": p.paging_pushed_at.isoformat() if p.paging_pushed_at else None, "state": p.paging_push_state, "detail": p.paging_push_detail,
            "people": people, "suggest": suggest}


def _send(db: Session, ctx: Ctx, p: Phone, factory: enroll.ClientFactory, action: str) -> Dict[str, Any]:
    """Send the speaker its whole saved list through GDMS, record how it went on the phone and in the audit, commit. A send that fails keeps the list."""
    model = p.model or (p.gdms or {}).get("model", "")
    code: Optional[int] = None
    try:
        with SystemSession() as s:
            loaded = credentials.load(s)
        if loaded is None:
            raise GdmsError(None, "not connected", transient=True)
        paging.push(factory(loaded[1]), p.mac, model, p.paging_allow)
        p.paging_pushed_at, p.paging_push_state, p.paging_push_detail = utcnow(), "pushed", ""
    except GdmsError as err:
        code = err.code
        p.paging_push_state, p.paging_push_detail = "failed", paging.SAVED_BUT.format(why=paging.words(err))[:300]
    except credentials.CredentialError:
        p.paging_push_state, p.paging_push_detail = "failed", paging.SAVED_BUT.format(why="PhotonVox cannot use its GDMS connection right now (contact Photon)")[:300]
    audit.record(db, **_who(ctx), action=action, target_type="phone", target_id=p.id, mac=p.mac, numbers=len(p.paging_allow or []), push=p.paging_push_state,
                 gdms_code=code)
    db.commit()
    return _paging_view(db, ctx, p)


@router.get("/phones/{phone_id}/paging")
def get_paging(phone_id: uuid.UUID, ctx: Ctx = Depends(require(VIEW, sites=True)), db: Session = Depends(get_db)) -> Dict[str, Any]:
    """A paging speaker's allow list, how the last send went, and who to pick from (users at the sites this person reaches, and the door stations).
    `supported` false for any other phone (its list is empty and nothing can be saved). `others` is always "block"."""
    return _paging_view(db, ctx, _phone(db, ctx, phone_id, VIEW))


@router.put("/phones/{phone_id}/paging")
def put_paging(phone_id: uuid.UUID, body: PagingIn, ctx: Ctx = Depends(require(CONTROL, sites=True)), db: Session = Depends(get_db),
               factory: enroll.ClientFactory = Depends(get_client_factory)) -> Dict[str, Any]:
    """Replace the speaker's allow list with this one and send it (P22313; P22209 = 0 every time: a number not on the list is blocked, never answered).
    An adopted phone IS allowed here, but only a paging speaker (GSC35*): the one setting PhotonVox pushes to a phone in a phone system it took over in place,
    because the speaker's list is what that organization's admins need to keep and no ordinary phone is touched (docs/GDMS.md "Paging speakers"). A send that
    fails keeps the list: the answer says so (`state` "failed", `detail`) and POST .../paging/push sends it again."""
    p = _speaker(db, ctx, phone_id, CONTROL)
    _refuse(paging.refusal(p.model or (p.gdms or {}).get("model", ""), p.state, _connected()))
    try:
        allow = paging.clean([e.model_dump() for e in body.allow])
    except paging.ListError as e:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, {"code": e.code, "detail": str(e), "index": e.index})
    p.paging_allow = allow
    db.flush()
    return _send(db, ctx, p, factory, "phone.paging_allow_set")


@router.post("/phones/{phone_id}/paging/push")
def push_paging(phone_id: uuid.UUID, ctx: Ctx = Depends(require(CONTROL, sites=True)), db: Session = Depends(get_db),
                factory: enroll.ClientFactory = Depends(get_client_factory)) -> Dict[str, Any]:
    """Send the saved list again (after a send that failed, or to make sure). Same refusals as PUT; the saved list is not changed."""
    p = _speaker(db, ctx, phone_id, CONTROL)
    _refuse(paging.refusal(p.model or (p.gdms or {}).get("model", ""), p.state, _connected()))
    return _send(db, ctx, p, factory, "phone.paging_pushed")


class Assign(BaseModel):
    kind: str = Field(pattern=r"^(user|new|none)$")
    user: Optional[str] = Field(None, max_length=40)
    name: Optional[Label] = None
    extension: Optional[str] = Field(None, max_length=5)


class EnrollIn(BaseModel):
    site_id: uuid.UUID
    mac: str = Field(max_length=40)
    serial: str = Field(max_length=40)
    assign: Assign
    # The person confirms the phone will be at the site's validated 911 address (the add screen shows it and asks): refused without it.
    location_confirmed: bool = False


HELD_NEW_USER = ("Photon is preparing maintenance on this phone system, so a new user can't go to the phones now. Nothing was saved. Add them on the Users "
                 "page: that is saved, and goes live after the maintenance. Then add their phone. A phone for someone who is already on the phones can "
                 "be added now.")


def _new_user(db: Session, ctx: Ctx, f: _Site, body: EnrollIn) -> Tuple[str, str, int]:
    """Add the new user to the published phone system and queue that version (and to the draft, so the builder shows them). Returns the
    user's key, extension and the version to wait for."""
    a = body.assign
    if not a.name:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, {"code": "no_name", "detail": "Give the new user a name."})
    if names.expands(a.name):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, {"code": "bad_name", "detail": names.SENTENCE.format(name=a.name)})
    not_held(db, ctx, f.ps, HELD_NEW_USER)
    draft = _draft(f.ps)
    if a.extension:
        if not EXT.fullmatch(a.extension) or a.extension in RESERVED:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, {"code": "bad_extension", "detail":
                                "An extension is 2 to 5 digits, not starting with 0 or 9, and not a service code."})
        if a.extension in _used(f.doc, draft):
            raise HTTPException(status.HTTP_409_CONFLICT, {"code": "extension_taken", "detail": f"Extension {a.extension} is taken."})
    ext = a.extension or _next_extension(f.doc, draft)
    key = importer._slug(a.name, set(f.doc.users) | set(draft.users))
    user = {"name": a.name, "site": str(body.site_id), "extension": ext}
    live = f.doc.model_dump(mode="json")
    new = Document.model_validate({**live, "users": {**live["users"], key: user}})
    # Who may: rules.enroll_refusal already required vox.phone_system.build at this site, and the change adds one user at this site and nothing
    # else (app/document/policy.py would ask no more of it).
    if service.busy(db, f.ps):
        raise HTTPException(status.HTTP_409_CONFLICT, {"code": "busy", "detail": "A change to the phone system is being published. Try again in a minute."})
    try:
        compile_plan(new, service.context(db, f.ps, _instance(f.ps)))
    except CompileError as e:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, {"code": "not_publishable", "detail": str(e)})
    v = service.queue(db, f.ps, new.model_dump(mode="json"), ctx.who.id, ctx.who.label, f"user {a.name} added with a phone")
    d = draft.model_dump(mode="json")
    f.ps.draft = {**d, "users": {**d["users"], key: user}}
    f.ps.draft_updated_at = utcnow()
    db.flush()
    audit.record(db, **_who(ctx), action="phone_system.user_added_for_phone", target_type="phone_system", target_id=f.ps.id, user=key,
                 extension=ext, version=v.number)
    return key, ext, v.number


@router.post("/phones", status_code=202)
def add_phone(body: EnrollIn, background: BackgroundTasks, ctx: Ctx = Depends(require(ENROLL, sites=True)), db: Session = Depends(get_db),
              factory: enroll.ClientFactory = Depends(get_client_factory), connect: service.Connect = Depends(get_connect)) -> Dict[str, Any]:
    mac, serial = rules.normalize_mac(body.mac), rules.normalize_serial(body.serial)
    if mac is None:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, {"code": "bad_mac", "detail": "That is not a MAC address (12 letters A–F and digits)."})
    if serial is None:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, {"code": "bad_serial", "detail": "That is not a serial number (letters and digits)."})
    f = _Site(db, ctx, body.site_id)
    phone, e = place(db, ctx, f, body, mac, serial)
    db.commit()
    if e.wait_version is None:
        background.add_task(_run_now, e.id, factory, connect)
    return _view(phone, f.doc, e)


def choice_of(db: Session, ctx: Ctx, f: _Site, site_id: uuid.UUID, a: Assign) -> Tuple[rules.Choice, str, str]:
    """Who the phone is for, as the rules judge it, with the address a 911 call from it is registered at and the person's own number when the call shows one."""
    u = f.doc.users.get(a.user) if (f.doc is not None and a.user) else None
    address, own, safety, leaving, pending, going = f.address, "", False, False, False, False
    if u is not None and f.ps is not None:
        address, own = _user_emergency(db, f, u)
        models = [m or "" for (m,) in db.execute(select(Phone.model).where(Phone.phone_system_id == f.ps.id, Phone.user_key == a.user, Phone.state != "removed")).all()]
        safety, leaving, going = rules.is_safety(u.name, models), _leaving(db, f.ps, a.user), _phone_leaving(db, f.ps, a.user)
        pending = a.user not in (f.ps.draft.get("users") or {})       # taken off the Users page, and not published yet: the next publish deletes their extension
    choice = rules.Choice(kind=a.kind, user_exists=u is not None, user_site_matches=u is not None and u.site == str(site_id),
                          can_build=ctx.can(BUILD, site_id), safety_user=safety, user_leaving=leaving, removal_pending=pending, address_unknown=bool(own) and not address,
                          phone_leaving=going)
    return choice, address, own


def mac_taken(mac: str) -> bool:
    with SystemSession() as s:          # a MAC is one live phone in all of PhotonVox, whichever organization holds it
        return s.execute(select(Phone.id).where(Phone.mac == mac, Phone.state != "removed")).first() is not None


def place(db: Session, ctx: Ctx, f: _Site, body: EnrollIn, mac: str, serial: str, vendor: str = GRANDSTREAM, model: str = "",
          provision: Optional[Dict[str, Any]] = None) -> Tuple[Phone, Enrollment]:
    """The phone and its enrollment, once every rule allows it (else its refusal is raised); the caller commits and starts it. The same for every make: a new
    make brings its own route, never its own rules."""
    a = body.assign
    choice, address, own = choice_of(db, ctx, f, body.site_id, a)
    _refuse(rules.enroll_refusal(f.facts, mac_taken(mac), choice, body.location_confirmed))
    key, ext, wait = (a.user, f.doc.users[a.user].extension, None) if a.kind == "user" else (None, None, None)
    if a.kind == "new":
        key, ext, wait = _new_user(db, ctx, f, body)
    phone = Phone(tenant_id=ctx.tenant_id, site_id=body.site_id, phone_system_id=f.ps.id, mac=mac, serial=serial, user_key=key, extension=ext, vendor=vendor,
                  model=model, provision=provision or {}, created_user=a.kind == "new", location_confirmed=True, created_by=ctx.who.id,
                  created_by_label=ctx.who.label[:320])
    db.add(phone)
    db.flush()
    e = Enrollment(tenant_id=ctx.tenant_id, phone_id=phone.id, kind="add", wait_version=wait)
    db.add(e)
    db.flush()
    audit.record(db, **_who(ctx), action="phone.add_requested", target_type="phone", target_id=phone.id, mac=mac, site=body.site_id, user=key,
                 new_user=a.kind == "new", location_confirmed=True, address=address, own_number=own or None, taken_over=f.taken_over,
                 **({} if vendor == GRANDSTREAM else {"vendor": vendor}))
    return phone, e


@router.post("/phones/{phone_id}/retry", status_code=202)
def retry(phone_id: uuid.UUID, background: BackgroundTasks, ctx: Ctx = Depends(require(ENROLL, sites=True)), db: Session = Depends(get_db),
          factory: enroll.ClientFactory = Depends(get_client_factory), connect: service.Connect = Depends(get_connect)) -> Dict[str, Any]:
    p = _phone(db, ctx, phone_id, ENROLL)
    _not_adopted(p)
    db.refresh(p, with_for_update=True)     # as in remove_phone: one request at a time moves the phone's state
    if p.state != "failed":
        raise HTTPException(status.HTTP_409_CONFLICT, {"code": "not_failed", "detail": "Only a phone that could not be added can be tried again."})
    last = _latest(db, p.id)
    p.state, p.error_code, p.error = "enrolling", "", ""
    e = Enrollment(tenant_id=ctx.tenant_id, phone_id=p.id, kind="add", wait_version=last.wait_version if last else None)
    db.add(e)
    db.flush()
    audit.record(db, **_who(ctx), action="phone.retry_requested", target_type="phone", target_id=p.id, mac=p.mac)
    db.commit()
    background.add_task(_run_now, e.id, factory, connect)
    return _view(p, _published(db, _ps(db, ctx)), e)


@router.delete("/phones/{phone_id}", status_code=202)
def remove_phone(phone_id: uuid.UUID, background: BackgroundTasks, with_user: bool = Query(False), ctx: Ctx = Depends(require(ENROLL, sites=True)),
                 db: Session = Depends(get_db), factory: enroll.ClientFactory = Depends(get_client_factory),
                 connect: service.Connect = Depends(get_connect)) -> Dict[str, Any]:
    """Factory reset the phone, delete it in GDMS and record it removed; its user and extension stay, and the password it held stops working. A phone PhotonVox
    enrolled is always asked to reset (while GDMS still has it) and its password always stops working AT ONCE: a new one when the extension stays and no other phone
    uses it, the extension's removal when the user goes too. The reset is then waited for (up to about 5 minutes, the task's own window; an unplugged phone too) and
    only then is the device deleted in GDMS, so the delete cannot orphan the task; the wait never blocks the removal for ever or fails it, and the result says what
    GDMS confirmed (`enrollment.progress` shows the wait on the card); an extension shared with
    another phone, or one that was there before PhotonVox, keeps its password and the result says so (docs/GDMS.md section 9). There is no option here to skip
    either: the operator's `gdms remove-phone --no-reset` is the only escape. With `with_user`, and only for a user this phone's own
    enrollment added (never one that was there before, never one another phone uses), the user goes too: the extension and its voicemail
    leave the engine through a publish, the GDMS account the enrollment made is deleted, the stored password and PIN are dropped (the number is
    free to use again). Every step is recorded and safe to run again: Remove again after a failure continues where it stopped, and a removal with the
    user that stopped after the user left the phone system is finished with the user by either button (no account or record is left behind). A box with
    voicemail messages is refused here, before anything is queued or deleted.
    The outcome is on the phone's enrollment (`enrollment.result` in the card, GET /phones/{id} after the phone is removed)."""
    p = _phone(db, ctx, phone_id, ENROLL)
    db.refresh(p, with_for_update=True)     # the phone's row is held until this request commits: a second press (or a double click) waits, then finds it 'removing' and is refused
    ps = _ps(db, ctx)
    doc = _published(db, ps)
    finishing = enroll.stopped_with_user(db, p)         # a removal with the user stopped after the user left: Remove (either button) finishes it, the user included
    with_user = with_user or finishing
    _refuse(rules.removal_refusal(_removal(db, ctx, ps, doc, p, with_user, finishing)))
    if with_user and not finishing and doc is not None and p.user_key in doc.users:
        left = enroll.voicemail_messages(db, ps, p.extension or "", connect, _instance(ps))       # at the request, as at the step: nothing is deleted when it will be refused
        if left:
            raise HTTPException(status.HTTP_409_CONFLICT, {"code": "voicemail_not_empty", "detail": f"The user's voicemail box holds {left} message(s), which the "
                                "phone system's adapter cannot remove. Have them played or deleted first, or remove the phone alone."})
    p.state = "removing"
    e = Enrollment(tenant_id=ctx.tenant_id, phone_id=p.id, kind="remove", with_user=with_user, requested_by=ctx.who.id, requested_by_label=ctx.who.label[:320])
    db.add(e)
    db.flush()
    audit.record(db, **_who(ctx), action="phone.remove_requested", target_type="phone", target_id=p.id, mac=p.mac, with_user=with_user)
    db.commit()
    background.add_task(_run_now, e.id, factory, connect)
    return _view(p, doc, e)


# ---- GDMS's push (a notice: the status is then read from GDMS) ----

MAX_NOTICE_BYTES = 256 * 1024


@notify.post("/integrations/gdms/v1/notify/{token}")
async def gdms_notice(token: str, request: Request) -> Dict[str, Any]:
    """GDMS's callback (docs/GDMS.md §5). GDMS does not sign it, so the address carries a secret token (kept hashed), and nothing in the body
    is believed: the MACs it names are only looked at sooner, through device/list. A wrong token is "not found"."""
    with SystemSession() as s:
        row = s.execute(select(GdmsConnection).where(GdmsConnection.name == "default")).scalar_one_or_none()
        if not credentials.notify_token_ok(row, token):
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Not found")
    raw = await request.body()
    if len(raw) > MAX_NOTICE_BYTES:
        raise HTTPException(status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, "Too large")
    try:
        body = json.loads(raw or b"{}")
    except ValueError:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Not JSON")
    messages = body.get("messages") if isinstance(body, dict) else None
    macs = []
    for m in (messages if isinstance(messages, list) else [])[:500]:
        mac = rules.normalize_mac(str(m.get("mac", ""))) if isinstance(m, dict) else None
        if mac:
            macs.append(mac)
    with SystemSession() as s:
        n = enroll.notice(s, macs)
    return {"ok": True, "phones": n}


# ---- Platform: the GDMS connection (Photon staff) ----

@platform.get("/gdms")
def gdms_status(who: Who = Depends(platform_admin)) -> Dict[str, Any]:
    """Whether GDMS is connected and answering; never a credential."""
    with SystemSession() as s:
        row = s.execute(select(GdmsConnection).where(GdmsConnection.name == "default")).scalar_one_or_none()
        phones = s.execute(select(func.count()).select_from(Phone).where(Phone.state != "removed")).scalar()
        if row is None:
            return {"connected": False, "phones": phones}
        return {"connected": True, "host": row.host, "org_id": row.org_id, "root_site_id": row.root_site_id, "push": bool(row.notify_token_hash),
                "last_ok_at": row.last_ok_at.isoformat() if row.last_ok_at else None, "last_error": row.last_error, "phones": phones}
