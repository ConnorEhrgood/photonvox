"""The buttons on desk phones (docs/PHONE-BUTTONS.md): the layouts, who may change which, what each phone would get, and putting it there. Off unless PHONE_BUTTONS names the
organization: then every route here is a 404.

Who may: the layout for everybody, a phone model's and the organization's two choices belong to people who build in the whole organization; a site's and a person's to people who
build at that site; putting buttons on a phone to people who control phones at the phone's site. A person changes the buttons of their own line only while the organization allows
it. What is refused and why is app/buttons/rules.py's and service.py's; nothing here talks to a phone.
"""
from __future__ import annotations

import uuid
from typing import Any, Dict, FrozenSet, List, Optional, Set, Tuple

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, status
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import audit
from app.buttons import model, rules, service, shapes
from app.config import settings
from app.db import SystemSession, get_db
from app.deps import Ctx, Who, current_person, require
from app.gdms.client import colon
from app.models import ButtonLayout, ButtonSetting, Phone, PhoneButtons, PhoneSystem, PhoneUserLink, utcnow
from app.phones import enroll
from app.phones.provider import GRANDSTREAM, YEALINK
from app.routes.phones import CONTROL, _connected, _who, get_client_factory
from app.routes.tenants import visible_sites
from app.yealink import access

VIEW, BUILD, SELF = "vox.phone_system.view", "vox.phone_system.build", "vox.self.manage"
MAX_PHONES = 500


def switched_on(tenant_id: uuid.UUID, _who: Who = Depends(current_person)) -> None:
    """(after the sign-in, so that nobody else can ask which organizations have it)"""
    if not settings.phone_buttons_for(tenant_id):
        raise HTTPException(status.HTTP_404_NOT_FOUND, {"code": "off", "detail": "Changing phone buttons is not switched on here."})


router = APIRouter(prefix="/tenants/{tenant_id}", dependencies=[Depends(switched_on)])


def _refused(e: service.Refused) -> HTTPException:
    return HTTPException(e.status, {"code": e.code, "detail": str(e)})


def _system(db: Session, tenant_id: uuid.UUID) -> service.System:
    ps = db.execute(select(PhoneSystem).where(PhoneSystem.tenant_id == tenant_id)).scalar_one_or_none()
    if ps is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, {"code": "no_phone_system", "detail": "This organization has no phone system yet."})
    return service.load(db, ps)


def _site_of(sys: service.System, user_key: str) -> Optional[str]:
    for doc in (sys.published, sys.draft):
        if doc is not None and user_key in doc.users:
            return doc.users[user_key].site
    return None


def _sites(db: Session, ctx: Ctx, capability: str) -> Set[str]:
    return {str(s.id) for s in visible_sites(db, ctx, capability)}


def _reach(sys: service.System, sites: Set[str]) -> FrozenSet[str]:
    """The people and paging groups at these sites."""
    return frozenset(k for doc in (sys.published, sys.draft) if doc is not None for part in (doc.users, doc.pages) for k, x in part.items() if x.site in sites)


# ---- what the page is told ----

def _people(sys: service.System, sites: Set[str]) -> List[Dict[str, Any]]:
    out = []
    for key, p in sys.directory(_reach(sys, sites)).people.items():
        site = _site_of(sys, key)
        if site in sites:
            own = sys.layouts.get(("person", key))
            out.append({"key": key, "name": p.name, "extension": p.extension, "site_id": site, "live": p.live, "private": key in sys.private, "own": len(own.buttons) if own else 0,
                        "refused": rules.not_an_extension(p.name, p.extension) if rules.service(p.extension) else ""})
    return sorted(out, key=lambda x: (x["name"].lower(), x["extension"]))


def _groups(sys: service.System, sites: Set[str]) -> List[Dict[str, Any]]:
    out = [{"key": k, "name": g.name, "extension": g.extension, "live": live} for doc, live in ((sys.draft, False), (sys.published, True)) if doc is not None
           for k, g in doc.pages.items() if g.site in sites]
    return sorted({g["key"]: g for g in out}.values(), key=lambda g: g["name"].lower())


def _named_elsewhere(sys: service.System, shown: List[ButtonLayout], known: Set[str]) -> Dict[str, Dict[str, str]]:
    """Who the shown layouts name beyond the people the person can choose from: somebody at a site they don't look after, or somebody who left. A phone of theirs
    shows this name anyway; it is only for the page to say what a button does."""
    who = sys.directory()
    out: Dict[str, Dict[str, str]] = {}
    for row in shown:
        for b in row.buttons.values():
            key = b.get("person") or b.get("group")
            found = (who.groups if b.get("group") else who.people).get(key) if key else None
            if key and key not in known:
                out[key] = {"name": found.name, "extension": found.extension} if found is not None else {"name": "", "extension": ""}
    return out


def _layout(row: Optional[ButtonLayout]) -> Dict[str, Any]:
    return {"number": row.number if row else 0, "buttons": row.buttons if row else {}, "at": row.created_at.isoformat() if row else None, "by": row.created_by_label if row else ""}


def _can(sys: service.System) -> Dict[str, Any]:
    """What a button can do on this phone system, for the page's choices."""
    engine = service.engine()
    return {"pickup": engine.pickup, "intercom": engine.intercom, "taken_over": sys.ps.adoption is not None, "parks": model.PARK_SLOTS, "label": model.MAX_LABEL}


def _shapes(used: List[str]) -> List[Dict[str, Any]]:
    """The phone models PhotonVox knows, the one with the most phones here first (`used`: a model for each phone)."""
    return [{**s.view(), "used": s.model in used} for s in sorted(shapes.MODELS.values(), key=lambda s: (-used.count(s.model), s.model))
            if s.vendor == GRANDSTREAM or access.on() or s.model in used]


def _phones(db: Session, tenant_id: uuid.UUID, sites: Set[str]) -> List[Phone]:
    return list(db.execute(select(Phone).where(Phone.tenant_id == tenant_id, Phone.state != "removed", Phone.site_id.in_({uuid.UUID(s) for s in sites} or {uuid.UUID(int=0)}))
                           .order_by(Phone.created_at)).scalars())


@router.get("/buttons")
def overview(ctx: Ctx = Depends(require(VIEW, sites=True)), db: Session = Depends(get_db)) -> Dict[str, Any]:
    """Everything the page needs but the phones' states: the layouts for everybody, the sites and the models, who to choose from, and what this person may change."""
    sys = _system(db, ctx.tenant_id)
    sites = visible_sites(db, ctx, VIEW)
    ids = {str(s.id) for s in sites}
    build = _sites(db, ctx, BUILD)
    shown = [r for (scope, ref), r in sys.layouts.items() if scope in ("org", "model") or (scope == "site" and ref in ids)]
    people, groups = _people(sys, ids), _groups(sys, ids)
    used = [shapes.clean(service.model_of(p)) for p in _phones(db, ctx.tenant_id, ids)]
    return {
        "layouts": [{"scope": r.scope, "ref": r.ref, **_layout(r)} for r in shown],
        "sites": [{"id": str(s.id), "name": s.name, "can_edit": str(s.id) in build} for s in sites],
        "people": people, "groups": groups, "elsewhere": _named_elsewhere(sys, shown, {x["key"] for x in people + groups}),
        "shapes": _shapes(used), "can": _can(sys), "can_edit_all": ctx.can_everywhere(BUILD), "own_buttons": sys.own_buttons,
    }


# ---- layouts ----

class LayoutIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    base: int = Field(ge=0)                                 # the version the person started from; 0 when there was none
    buttons: Dict[str, Dict[str, Any]] = Field(max_length=1000)


class RestoreIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    base: int = Field(ge=0)
    number: int = Field(ge=1)


def _scope(db: Session, ctx: Ctx, sys: service.System, scope: str, ref: str, change: bool) -> str:
    """The layout's `ref` as it is stored, for one this person may see (`change`: may change). 404 for one that is not theirs or not there."""
    no = HTTPException(status.HTTP_404_NOT_FOUND, {"code": "no_layout", "detail": "There are no such buttons."})
    if scope in ("org", "model"):
        ref = shapes.clean(ref) if scope == "model" else ""
        if scope == "model" and ref not in shapes.MODELS:
            raise no
        if change and not ctx.can_everywhere(BUILD):
            raise HTTPException(status.HTTP_403_FORBIDDEN, {"code": "whole_organization", "detail": "Only somebody who looks after the whole organization can change these buttons."})
        return ref
    site = ref if scope == "site" else _site_of(sys, ref) if scope == "person" else None
    if site is None or site not in _sites(db, ctx, BUILD if change else VIEW):
        raise no
    return ref


def _read(buttons: Dict[str, Dict[str, Any]]) -> model.Layout:
    """A submitted layout. What isn't even one is a 422 that names the button, never what was sent."""
    try:
        return model.parse(buttons)
    except ValidationError as e:
        wrong = {(str(x["loc"][0])[:20], x["loc"][-1] == "label") for x in e.errors() if x["loc"]}
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, {"code": "buttons", "detail": model.NOT_A_LABEL if wrong and all(label for _p, label in wrong) else "Some buttons are not complete.",
                            "problems": [(rules.Problem(p, "label", "bad_label", model.NOT_A_LABEL) if label else rules.Problem(p, "", "incomplete", "This button is not complete.")).view() for p, label in sorted(wrong)]})


def _check(sys: service.System, scope: str, ref: str, layout: model.Layout, before: model.Layout, reach: Optional[FrozenSet[str]]) -> model.Layout:
    layout, problems = rules.check(layout, scope, before, sys.directory(reach), service.engine(), shapes.MODELS.get(ref) if scope == "model" else None)
    if problems:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, {"code": "buttons", "detail": problems[0].message, "problems": [p.view() for p in problems]})
    return layout


def _save(db: Session, ctx: Ctx, sys: service.System, scope: str, ref: str, base: int, layout: model.Layout, note: str = "") -> ButtonLayout:
    try:
        row = service.save(db, sys, scope, ref, base, layout, _who(ctx), note)
    except service.Refused as e:
        raise _refused(e)
    if row.number != base:
        audit.record(db, **_who(ctx), action="buttons.saved", target_type="button_layout", target_id=row.id, scope=scope, ref=ref, number=row.number, buttons=len(row.buttons), note=note)
    return row


@router.get("/buttons/layouts/{scope}")
def get_layout(scope: str, ref: str = Query("", max_length=60), ctx: Ctx = Depends(require(VIEW, sites=True)), db: Session = Depends(get_db)) -> Dict[str, Any]:
    """One layout as it is now, and its earlier versions (the newest 50), newest first, each with who saved it and when."""
    sys = _system(db, ctx.tenant_id)
    ref = _scope(db, ctx, sys, scope, ref, False)
    rows = service.versions(db, sys.ps, scope, ref)
    people = _people(sys, _sites(db, ctx, VIEW))
    known = {p["key"] for p in people} | {g["key"] for g in _groups(sys, _sites(db, ctx, VIEW))}
    return {"scope": scope, "ref": ref, **_layout(rows[0] if rows else None), "elsewhere": _named_elsewhere(sys, rows, known),
            "versions": [{**_layout(r), "note": r.note} for r in rows]}


@router.put("/buttons/layouts/{scope}")
def put_layout(scope: str, body: LayoutIn, ref: str = Query("", max_length=60), ctx: Ctx = Depends(require(BUILD, sites=True)), db: Session = Depends(get_db)) -> Dict[str, Any]:
    """Save one layout: a new version. No phone changes by it. A button this person didn't touch stays, also one that names somebody they can't choose themselves."""
    sys = _system(db, ctx.tenant_id)
    ref = _scope(db, ctx, sys, scope, ref, True)
    layout = _check(sys, scope, ref, _read(body.buttons), sys.layout(scope, ref), _reach(sys, _sites(db, ctx, VIEW)))
    row = _save(db, ctx, sys, scope, ref, body.base, layout)
    db.commit()
    return {"scope": scope, "ref": ref, **_layout(row)}


@router.post("/buttons/layouts/{scope}/restore")
def restore(scope: str, body: RestoreIn, ref: str = Query("", max_length=60), ctx: Ctx = Depends(require(BUILD, sites=True)), db: Session = Depends(get_db)) -> Dict[str, Any]:
    """An earlier version again, as the newest one."""
    sys = _system(db, ctx.tenant_id)
    ref = _scope(db, ctx, sys, scope, ref, True)
    old = db.execute(select(ButtonLayout).where(ButtonLayout.phone_system_id == sys.ps.id, ButtonLayout.scope == scope, ButtonLayout.ref == ref,
                                                ButtonLayout.number == body.number)).scalar_one_or_none()
    if old is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, {"code": "no_version", "detail": "There is no such version."})
    before = model.parse(old.buttons)
    row = _save(db, ctx, sys, scope, ref, body.base, _check(sys, scope, ref, before, before, None), f"Version {old.number} again")
    db.commit()
    return {"scope": scope, "ref": ref, **_layout(row)}


class CopyIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    person: str = Field(max_length=40)
    to: List[str] = Field(min_length=1, max_length=MAX_PHONES)


@router.post("/buttons/copy")
def copy(body: CopyIn, ctx: Ctx = Depends(require(BUILD, sites=True)), db: Session = Depends(get_db)) -> Dict[str, Any]:
    """One person's own buttons for other people too, in place of what those had of their own: all of them or none. What a person has from the layouts above stays theirs."""
    sys = _system(db, ctx.tenant_id)
    source = sys.layout("person", _scope(db, ctx, sys, "person", body.person, False))
    reach = _reach(sys, _sites(db, ctx, VIEW))
    name = sys.directory().people[body.person].name
    copied = 0
    for key in dict.fromkeys(body.to):
        if key == body.person:
            continue
        ref = _scope(db, ctx, sys, "person", key, True)
        layout = _check(sys, "person", ref, source, sys.layout("person", ref), reach)
        row = sys.layouts.get(("person", ref))
        copied += _save(db, ctx, sys, "person", ref, row.number if row else 0, layout, f"Copied from {name}") is not row
    db.commit()
    return {"copied": copied}


class ChoicesIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    own_buttons: Optional[bool] = None
    private_people: Optional[List[str]] = Field(None, max_length=2000)


@router.put("/buttons/choices")
def put_choices(body: ChoicesIn, ctx: Ctx = Depends(require(BUILD)), db: Session = Depends(get_db)) -> Dict[str, Any]:
    """Whether people may change their own buttons, and who nobody may watch. Either is left as it is when it isn't sent."""
    sys = _system(db, ctx.tenant_id)
    row = db.get(ButtonSetting, sys.ps.id)
    if row is None:
        row = ButtonSetting(phone_system_id=sys.ps.id, tenant_id=ctx.tenant_id, own_buttons=False, private_people=[])
        db.add(row)
    if body.own_buttons is not None:
        row.own_buttons = body.own_buttons
    if body.private_people is not None:
        people = sys.directory().people
        if any(k not in people and k not in sys.private for k in body.private_people):
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, {"code": "unknown", "detail": "There is no such person here."})
        row.private_people = sorted(k for k in set(body.private_people) if k in people)
    row.updated_at = utcnow()
    audit.record(db, **_who(ctx), action="buttons.choices", target_type="phone_system", target_id=sys.ps.id, own_buttons=row.own_buttons, private_people=len(row.private_people))
    db.commit()
    return {"own_buttons": row.own_buttons, "private_people": row.private_people}


# ---- phones ----

NOT_CONNECTED = {GRANDSTREAM: "PhotonVox isn't connected to Grandstream's device management yet. Ask Photon.", YEALINK: "Yealink phones are not switched on here yet. Ask Photon."}


def _reachable() -> FrozenSet[str]:
    """The makes whose phones can get anything now."""
    return frozenset(v for v, yes in ((GRANDSTREAM, _connected()), (YEALINK, access.on())) if yes)


def _phone_view(sys: service.System, who: rules.Directory, p: Phone, row: Optional[PhoneButtons], connected: FrozenSet[str], keys: bool = False) -> Dict[str, Any]:
    """One phone: whose it is, what it would get, and how it stands. `refused`: why nothing can be put on it now. `offer`: there is something to put on it."""
    user = who.people.get(p.user_key or "")
    out: Dict[str, Any] = {"id": str(p.id), "mac": colon(p.mac), "model": service.model_of(p), "site_id": str(p.site_id), "vendor": p.vendor, "online": (p.gdms or {}).get("status") == "online" if p.vendor == GRANDSTREAM else bool(p.registered),
                           "user": {"key": p.user_key, "name": user.name, "extension": user.extension} if user is not None else None}
    no = service.refusal(p, sys)
    if no is None and p.vendor not in connected:
        no = ("not_connected", NOT_CONNECTED[p.vendor])
    plan = service.plan(p, sys, who) if no is None or no[0] == "not_connected" else None
    digest = plan.digest if plan is not None else ""
    out.update({"refused": {"code": no[0], "detail": no[1]} if no is not None else None, "digest": digest, **service.state_view(row, digest),
                "offer": plan is not None and (plan.result.any or (row is not None and row.on_phone is not None)), "problems": [x.view() for x in plan.result.problems] if plan else []})
    if keys:
        out["keys"] = [{**k.stored(), "place": k.place} for k in plan.result.keys] if plan else []
        out["shape"] = plan.shape.view() if plan else None
    return out


def _states(db: Session, phones: List[Phone]) -> Dict[uuid.UUID, PhoneButtons]:
    return {r.phone_id: r for r in db.execute(select(PhoneButtons).where(PhoneButtons.phone_id.in_([p.id for p in phones] or [uuid.UUID(int=0)]))).scalars()}


@router.get("/buttons/phones")
def list_phones(ctx: Ctx = Depends(require(VIEW, sites=True)), db: Session = Depends(get_db)) -> List[Dict[str, Any]]:
    """The phones at the sites this person looks after, each with how its buttons stand and whether they may put buttons on it."""
    sys = _system(db, ctx.tenant_id)
    phones = _phones(db, ctx.tenant_id, _sites(db, ctx, VIEW))
    rows, who, connected = _states(db, phones), sys.directory(), _reachable()
    return [{**_phone_view(sys, who, p, rows.get(p.id), connected), "can_put": ctx.can(CONTROL, p.site_id)} for p in phones]


def _phone(db: Session, ctx: Ctx, phone_id: uuid.UUID, capability: str, lock: bool = False) -> Phone:
    p = db.get(Phone, phone_id, with_for_update=lock, populate_existing=lock)
    if p is None or p.tenant_id != ctx.tenant_id or p.state == "removed" or str(p.site_id) not in _sites(db, ctx, capability):
        raise HTTPException(status.HTTP_404_NOT_FOUND, {"code": "no_phone", "detail": "There is no such phone."})
    return p


@router.get("/buttons/phones/{phone_id}")
def get_phone(phone_id: uuid.UUID, ctx: Ctx = Depends(require(VIEW, sites=True)), db: Session = Depends(get_db)) -> Dict[str, Any]:
    """One phone, with every key it would get: the preview before anything is put on it."""
    p = _phone(db, ctx, phone_id, VIEW)
    sys = _system(db, ctx.tenant_id)
    return {**_phone_view(sys, sys.directory(), p, _states(db, [p]).get(p.id), _reachable(), keys=True), "can_put": ctx.can(CONTROL, p.site_id)}


class PutOn(BaseModel):
    """One phone in "Put on the phones". `digest`: what the person was shown for it. `replace`: they confirmed, for this phone, that what is on it now may go."""
    model_config = ConfigDict(extra="forbid")
    id: uuid.UUID
    digest: str = Field(max_length=64)
    replace: bool = False


class PutOnIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    phones: List[PutOn] = Field(min_length=1, max_length=MAX_PHONES)


def _run_now(ids: List[uuid.UUID], factory: enroll.ClientFactory) -> None:
    """After the response: as far as they go now (the worker carries on)."""
    with SystemSession() as s:
        for phone_id in ids:
            try:
                service.run_one(s, phone_id, factory)
            except Exception:  # noqa: BLE001 - the worker tries again; a background task must never raise into the server
                service.log.exception("buttons of phone %s: the first try failed", phone_id)
                s.rollback()


def _approve(db: Session, ctx: Ctx, sys: service.System, p: Phone, asked: PutOn) -> PhoneButtons:
    """service.Refused when it can't be."""
    no = service.refusal(p, sys)
    if no is None and p.vendor not in _reachable():
        no = ("not_connected", NOT_CONNECTED[p.vendor])
    if no is not None:
        raise service.Refused(409, *no)
    plan = service.plan(p, sys, sys.directory())
    why = service.unwritable(p, plan.result.keys)
    if why:
        raise service.Refused(409, "unwritable", why)
    row = service.approve(db, p, plan, asked.digest, asked.replace, _who(ctx))
    audit.record(db, **_who(ctx), action="buttons.put_on", target_type="phone", target_id=p.id, mac=p.mac, buttons=sum(k["kind"] != "none" for k in row.keys),
                 replaced_unknown=row.replaced_unknown)
    return row


@router.post("/buttons/phones", status_code=202)
def put_on(body: PutOnIn, background: BackgroundTasks, ctx: Ctx = Depends(require(CONTROL, sites=True)), db: Session = Depends(get_db),
           factory: enroll.ClientFactory = Depends(get_client_factory)) -> Dict[str, Any]:
    """Put the buttons on these phones: each phone is its own yes, and one that is refused holds up no other. The answer says for each whether it is on its way."""
    sys = _system(db, ctx.tenant_id)
    out: List[Dict[str, Any]] = []
    going: List[uuid.UUID] = []
    for asked in {a.id: a for a in body.phones}.values():
        try:
            p = _phone(db, ctx, asked.id, CONTROL, lock=True)
            row = _approve(db, ctx, sys, p, asked)
            db.commit()
            going.append(p.id)
            out.append({"id": str(p.id), "ok": True, "code": "", "detail": service.state_view(row, row.digest)["words"]})
        except service.Refused as e:
            db.rollback()
            out.append({"id": str(asked.id), "ok": False, "code": e.code, "detail": str(e)})
        except HTTPException as e:
            db.rollback()
            out.append({"id": str(asked.id), "ok": False, **e.detail})           # type: ignore[arg-type]
    background.add_task(_run_now, going[:service.AT_ONCE], factory)
    return {"phones": out}


@router.post("/buttons/phones/{phone_id}/take-back")
def take_back(phone_id: uuid.UUID, ctx: Ctx = Depends(require(CONTROL, sites=True)), db: Session = Depends(get_db)) -> Dict[str, Any]:
    """Take back buttons that are still waiting to be sent."""
    p = _phone(db, ctx, phone_id, CONTROL)
    try:
        row = service.stop(db, p)
    except service.Refused as e:
        raise _refused(e)
    audit.record(db, **_who(ctx), action="buttons.taken_back", target_type="phone", target_id=p.id, mac=p.mac)
    db.commit()
    sys = _system(db, ctx.tenant_id)
    return {**_phone_view(sys, sys.directory(), p, row, _reachable()), "can_put": True}


# ---- a person's own buttons ----

def _own(ctx: Ctx, db: Session) -> List[str]:
    """The users this person is, in this organization (an admin linked them): read under their own row-level security."""
    return list(db.execute(select(PhoneUserLink.user_key).where(PhoneUserLink.tenant_id == ctx.tenant_id, PhoneUserLink.person_id == ctx.who.id).order_by(PhoneUserLink.user_key)).scalars())


def _own_line(ctx: Ctx, db: Session, s: Session, user_key: str) -> Tuple[service.System, Set[str]]:
    """The phone system and the sites this person reaches, for a change to their own line. 404 when it isn't theirs, 403 while the organization doesn't allow it. `s`: the system's session: the
    layouts are the admins' in row-level security, so what a person may do with their own is decided here."""
    sites = _sites(db, ctx, SELF)
    sys = _system(s, ctx.tenant_id)
    if ctx.grant.source != "direct" or user_key not in _own(ctx, db) or _site_of(sys, user_key) not in sites:
        raise HTTPException(status.HTTP_404_NOT_FOUND, {"code": "no_line", "detail": "That isn't your phone."})
    if not sys.own_buttons:
        raise HTTPException(status.HTTP_403_FORBIDDEN, {"code": "not_allowed", "detail": "Your admin looks after the buttons on your phone. Ask them."})
    return sys, sites


@router.get("/me/buttons")
def my_buttons(ctx: Ctx = Depends(require(SELF, sites=True)), db: Session = Depends(get_db)) -> Dict[str, Any]:
    """The buttons of the phones on this person's own lines, to change them where the organization allows it. `allowed` false: nothing more is told. Never who else changed something: that is the admins' to
    see."""
    sites = _sites(db, ctx, SELF)
    keys = _own(ctx, db) if ctx.grant.source == "direct" else []
    with SystemSession() as s:
        sys = _system(s, ctx.tenant_id) if keys else None
        mine = [k for k in keys if sys is not None and _site_of(sys, k) in sites]
        if sys is None or not sys.own_buttons or not mine:
            return {"allowed": False, "lines": []}
        people, groups = _people(sys, sites), _groups(sys, sites)
        known = {x["key"] for x in people + groups}
        who, connected = sys.directory(), _reachable()
        lines = []
        for key in mine:
            site = _site_of(sys, key)
            phones = [p for p in _phones(s, ctx.tenant_id, {site} if site else set()) if p.user_key == key]
            rows = _states(s, phones)
            above = [r for (scope, ref), r in sys.layouts.items() if scope == "org" or (scope == "site" and ref == site) or scope == "model"]
            own = sys.layouts.get(("person", key))
            lines.append({"person": key, "name": who.people[key].name, "extension": who.people[key].extension, "site_id": site, **_layout(own), "by": "",
                          "above": [{"scope": r.scope, "ref": r.ref, **_layout(r), "by": ""} for r in above], "elsewhere": _named_elsewhere(sys, above + ([own] if own else []), known),
                          "phones": [{**_phone_view(sys, who, p, rows.get(p.id), connected), "by": "", "can_put": True} for p in phones]})
        return {"allowed": True, "lines": lines, "people": [{k: v for k, v in p.items() if k != "own"} for p in people], "groups": groups,
                "shapes": _shapes([shapes.clean(x["model"]) for line in lines for x in line["phones"]]), "can": _can(sys)}


@router.put("/me/buttons/{user_key}")
def put_my_buttons(user_key: str, body: LayoutIn, ctx: Ctx = Depends(require(SELF, sites=True)), db: Session = Depends(get_db)) -> Dict[str, Any]:
    """Save this person's own buttons. They may choose the people and paging groups at the sites they reach."""
    with SystemSession() as s:
        sys, sites = _own_line(ctx, db, s, user_key)
        layout = _check(sys, "person", user_key, _read(body.buttons), sys.layout("person", user_key), _reach(sys, sites))
        row = _save(s, ctx, sys, "person", user_key, body.base, layout)
        s.commit()
        return {"scope": "person", "ref": user_key, **_layout(row)}


@router.post("/me/buttons/{user_key}/phones", status_code=202)
def put_mine_on(user_key: str, body: PutOnIn, background: BackgroundTasks, ctx: Ctx = Depends(require(SELF, sites=True)), db: Session = Depends(get_db),
                factory: enroll.ClientFactory = Depends(get_client_factory)) -> Dict[str, Any]:
    """Put them on this person's own phones."""
    out: List[Dict[str, Any]] = []
    going: List[uuid.UUID] = []
    with SystemSession() as s:
        sys, _sites_ = _own_line(ctx, db, s, user_key)
        for asked in {a.id: a for a in body.phones}.values():
            p = s.get(Phone, asked.id, with_for_update=True)
            if p is None or p.phone_system_id != sys.ps.id or p.user_key != user_key or p.state == "removed":
                s.rollback()
                raise HTTPException(status.HTTP_404_NOT_FOUND, {"code": "no_phone", "detail": "There is no such phone."})
            try:
                row = _approve(s, ctx, sys, p, asked)
                s.commit()
                going.append(p.id)
                out.append({"id": str(p.id), "ok": True, "code": "", "detail": service.state_view(row, row.digest)["words"]})
            except service.Refused as e:
                s.rollback()
                out.append({"id": str(asked.id), "ok": False, "code": e.code, "detail": str(e)})
    background.add_task(_run_now, going[:service.AT_ONCE], factory)
    return {"phones": out}
