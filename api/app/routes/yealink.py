"""Yealink phones (docs/YEALINK.md): adding them, one or a list at a time; how a phone is told its address; and the files themselves.

- `POST /tenants/{id}/yealink/phones`: phones by MAC address, for a person each or for nobody yet. A list is all or nothing, and `check` only says what is
  wrong with each row: a customer's move, or a distributor's list of an order that isn't delivered yet.
- `PUT  .../phones/{phone_id}/user`: a phone that was entered for nobody gets its person.
- `POST .../phones/{phone_id}/address`: where the phone's files are, with the name and password: for typing them into the phone by hand (audited).
- `POST .../phones/{phone_id}/redirect`: enter it at Yealink's redirect service, once somebody confirms that it may be.
- `GET, POST, DELETE .../move`: one address for a whole site, for the previous provider to put into its phones, open for some days.
- `GET  /provision/yealink/v1/{token}/{name}`: the phones' own door (app/yealink/deliver.py). No sign-in: each phone's address, name and password are its own.
- `GET  /platform/yealink`: for Photon staff, whether Yealink's service is connected; never a credential.

A phone's card, its removal and "Try again" are every phone's (app/routes/phones.py), and so are the rules of who may add one where, the 911 address first of
all. With YEALINK_PHONES off every route here is "not found".
"""
from __future__ import annotations

import logging
import re
import uuid
from datetime import timedelta
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Request, Response, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app import audit, crypto
from app.db import SystemSession, get_db
from app.deps import Ctx, Who, platform_admin, require, tenant_ctx
from app.engine import service
from app.gdms.client import colon
from app.models import Phone, PhoneSystem, YealinkConnection, YealinkDevice, utcnow
from app.phones import enroll, rules, yealink
from app.phones.provider import YEALINK
from app.routes import phones as shared
from app.routes.phones import ENROLL, Assign, EnrollIn
from app.routes.platform import get_connect
from app.throttle import Throttle, client_key
from app.yealink import access, catalog, deliver

PHONES_MAX = 200                # in one list
SERIAL = re.compile(r"^[0-9A-Z]{8,24}$")          # Yealink's may be digits only (1106312113402006 in its own reference), unlike Grandstream's
SPACES = re.compile(r"[\s -]")
# What isn't here for a caller, per place: after so many a minute the answer says "too many". It guards nothing by itself (an address can't be found by trying, and
# MAC addresses at a move address are limited where they are looked up: deliver.guesses), and it never stands before a phone's own file: a whole building of
# phones is one caller.
unknown = Throttle(limit=60, window_s=60)
CONFIRM_REDIRECT = ("Confirm that these phones are new, or that their owner and the provider they come from agree to the move: Yealink takes a phone away from "
                    "the provider that has it when it is entered here.")


class WithoutTokens(logging.Filter):
    """The web server's access log names the address of every request, and a phone's address is half of what gets its files: only its first characters stay."""
    TOKEN = re.compile(re.escape(access.PATH) + r"/([A-Za-z0-9]{4})[^/\s?]*")

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.args, tuple):
            record.args = tuple(self.TOKEN.sub(access.PATH + r"/\1…", a) if isinstance(a, str) else a for a in record.args)
        return True


logging.getLogger("uvicorn.access").addFilter(WithoutTokens())


def switched_on(ctx: Ctx = Depends(tenant_ctx)) -> None:
    """After who is asking (401) and whether the organization is theirs (404), as on every route: a stranger learns nothing of the setting."""
    if not access.on():
        raise HTTPException(status.HTTP_404_NOT_FOUND, {"code": "yealink_off", "detail": yealink.OFF})


router = APIRouter(prefix="/tenants/{tenant_id}/yealink", dependencies=[Depends(switched_on)])
files = APIRouter()
platform = APIRouter(prefix="/platform")


def _bad(code: str, detail: str, http: int = status.HTTP_422_UNPROCESSABLE_ENTITY) -> HTTPException:
    return HTTPException(http, {"code": code, "detail": detail})


def _phone(db: Session, ctx: Ctx, phone_id: uuid.UUID) -> Phone:
    p = shared._phone(db, ctx, phone_id, ENROLL)
    if p.vendor != YEALINK:
        raise _bad("no_phone", "There is no such phone.", status.HTTP_404_NOT_FOUND)
    return p


# ---- adding ----

class PhoneIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    mac: str = Field(max_length=40)
    serial: str = Field("", max_length=40)
    model: str = Field("", max_length=40)
    # For whom: the extension of somebody at the site, or `assign`, which can also name a new person. Neither: nobody yet.
    extension: str = Field("", max_length=10)
    assign: Optional[Assign] = None


class PhonesIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    site_id: uuid.UUID
    phones: List[PhoneIn] = Field(min_length=1, max_length=PHONES_MAX)
    location_confirmed: bool = False    # as for every phone: it will be at the site's validated 911 address
    redirect_confirmed: bool = False    # new phones, or the owner and the previous provider agree: they may be entered at Yealink's redirect service
    # A phone that was removed at this site lately may come over from its old address by itself. Not for one that was lost, or whose address somebody else may know: that
    # person would be told the new one.
    follow_confirmed: bool = False
    check: bool = False                 # only say what is wrong


class Row:
    """One phone of the list, read: what it is, for whom, and the first reason it can't be added (None when it can)."""

    def __init__(self, given: PhoneIn) -> None:
        self.given = given
        self.mac = rules.normalize_mac(given.mac) or ""
        self.serial = SPACES.sub("", given.serial).upper()
        self.model = catalog.clean_model(given.model)
        self.assign, self.name, self.extension = given.assign or Assign(kind="none"), "", ""
        self.address = ""               # where a 911 call from it would send help: what the person confirms
        self.was_here = False           # removed at this site lately, and still looking at its old address
        self.refusal: Optional[rules.Refusal] = None

    def refuse(self, code: str, detail: str, http: int = 422) -> None:
        self.refusal = self.refusal or (http, code, detail)

    def json(self) -> Dict[str, Any]:
        _http, code, detail = self.refusal or (0, "", "")
        return {"mac": colon(self.mac) if self.mac else self.given.mac.strip(), "serial": self.serial, "model": self.model, "name": self.name, "extension": self.extension,
                "address": self.address, "was_here": self.was_here, "ok": not code, "code": code, "detail": detail, "warnings": shared._warnings(self.mac, YEALINK) if self.mac else []}


def _read(db: Session, ctx: Ctx, f: Any, body: PhonesIn) -> List[Row]:
    """Every row of the list judged by the same rules as one phone added alone, and by what only a list can get wrong."""
    people = {u.extension: k for k, u in f.doc.users.items()} if f.doc is not None else {}
    rows, seen = [Row(p) for p in body.phones], set()
    with SystemSession() as s:
        for r in rows:
            r.was_here = bool(r.mac) and deliver.was_here(s, ctx.tenant_id, body.site_id, r.mac, utcnow())
    for r in rows:
        if not r.mac:
            r.refuse("bad_mac", "That is not a MAC address (12 letters A–F and digits).")
            continue
        if r.serial and not SERIAL.fullmatch(r.serial):
            r.refuse("bad_serial", "That is not a serial number (letters and digits; Yealink's label also calls it S/N or Machine ID).")
        if catalog.is_dect(r.model):
            r.refuse("cordless", "This is a cordless base, which holds several people's handsets. PhotonVox can't set one up yet.")
        if r.mac in seen:
            r.refuse("twice", "This phone is in the list twice.")
        seen.add(r.mac)
        if r.given.extension.strip() and r.given.assign is None:
            key = people.get(r.given.extension.strip())
            if key is None:
                r.refuse("no_user", f"Nobody in the published phone system has extension {r.given.extension.strip()}.", 404)
                continue
            r.assign = Assign(kind="user", user=key)
        if r.assign.kind == "new" and len(rows) > 1:
            r.refuse("new_in_list", "Add new people on the Users page first. A list is for people who are on the phones already.")
        choice, address, own = shared.choice_of(db, ctx, f, body.site_id, r.assign)
        r.address = address
        user = f.doc.users.get(r.assign.user) if (f.doc is not None and r.assign.kind == "user" and r.assign.user) else None
        r.name, r.extension = (user.name, user.extension) if user is not None else (r.assign.name or "", r.assign.extension or "")
        refused = rules.enroll_refusal(f.facts, shared.mac_taken(r.mac), choice, body.location_confirmed or body.check)
        if refused is not None:
            r.refuse(refused[1], refused[2], refused[0])
        elif own and address != f.address and len(rows) > 1:       # what the person confirmed for the list is the site's address, not this one
            r.refuse("own_address", f"A 911 call from this person shows their own number, registered at {address}. Add this phone by itself.")
    return rows


def _run_all(enrollments: List[uuid.UUID], factory: Any, connect: service.Connect) -> None:
    for e in enrollments:
        shared._run_now(e, factory, connect)


@router.post("/phones", status_code=202)
def add_phones(body: PhonesIn, background: BackgroundTasks, ctx: Ctx = Depends(require(ENROLL, sites=True)), db: Session = Depends(get_db),
               connect: service.Connect = Depends(get_connect)) -> Dict[str, Any]:
    f = shared._Site(db, ctx, body.site_id, YEALINK)
    shared._refuse(rules.site_refusal(f.facts))
    rows = _read(db, ctx, f, body)
    out: Dict[str, Any] = {"ok": not any(r.refusal for r in rows), "rows": [r.json() for r in rows], "address": f.address, "phones": []}
    if body.check:
        return out
    if len(rows) == 1:                              # one phone alone is refused as every phone is, with the rule's own answer
        shared._refuse(rows[0].refusal)
    if not out["ok"]:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, {"code": "rows", "detail": "Nothing was added: some rows have to be put right first.", "rows": out["rows"]})
    placed = []
    for r in rows:
        one = EnrollIn(site_id=body.site_id, mac=r.mac, serial=r.serial, assign=r.assign, location_confirmed=body.location_confirmed)
        placed.append(shared.place(db, ctx, f, one, r.mac, r.serial, YEALINK, r.model,
                                   {"rps_ok": body.redirect_confirmed, "follows": r.was_here and body.follow_confirmed}))
    db.commit()
    background.add_task(_run_all, [e.id for _p, e in placed if e.wait_version is None], None, connect)
    return {**out, "phones": [shared._view(p, f.doc, e) for p, e in placed]}


class UserIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    user: str = Field(max_length=40)
    location_confirmed: bool = False


def _open_device(s: Session, p: Phone) -> YealinkDevice:
    """The phone's own address, while it has one: not before it is added, and not once its removal began (one that stopped halfway included)."""
    device = s.get(YealinkDevice, p.id)
    if device is None or device.closed_at is not None or p.state != "ready":
        raise _bad("no_address", "This phone has no address now: it is still being added, or its removal has begun.", status.HTTP_409_CONFLICT)
    return device


@router.put("/phones/{phone_id}/user")
def set_user(phone_id: uuid.UUID, body: UserIn, ctx: Ctx = Depends(require(ENROLL, sites=True)), db: Session = Depends(get_db),
             connect: service.Connect = Depends(get_connect)) -> Dict[str, Any]:
    """The person of a phone that has none yet. Its file holds their line from now on, so the phone has it the next time it looks for settings."""
    p = _phone(db, ctx, phone_id)
    db.refresh(p, with_for_update=True)
    if p.state != "ready" or p.user_key is not None:
        raise _bad("has_user", "Only a phone that is ready and has no user yet can be given one. To move a phone to somebody else, remove it and add it again.",
                   status.HTTP_409_CONFLICT)
    f = shared._Site(db, ctx, p.site_id, YEALINK)
    choice, address, own = shared.choice_of(db, ctx, f, p.site_id, Assign(kind="user", user=body.user))
    shared._refuse(rules.enroll_refusal(f.facts, False, choice, body.location_confirmed))
    extension = f.doc.users[body.user].extension
    with SystemSession() as s:
        _open_device(s, p)
        try:                                        # asked now, while somebody is looking: in the night the phone would only be told "later"
            yealink.password_of(s, s.get(PhoneSystem, p.phone_system_id), extension, connect)
        except enroll.StepFailed as err:
            raise _bad(err.code, err.message, status.HTTP_409_CONFLICT) from None
    p.user_key, p.extension, p.status_due_at = body.user, extension, utcnow()
    audit.record(db, **shared._who(ctx), action="phone.user_set", target_type="phone", target_id=p.id, mac=p.mac, user=body.user, location_confirmed=True,
                 address=address, own_number=own or None)
    db.commit()
    return shared._view(p, f.doc, shared._latest(db, p.id))


# ---- how a phone is told its address ----

@router.post("/phones/{phone_id}/address")
def show_address(phone_id: uuid.UUID, ctx: Ctx = Depends(require(ENROLL, sites=True)), db: Session = Depends(get_db)) -> Dict[str, Any]:
    """What to type into the phone's own settings page. Whoever has these three can read the phone's file, which holds its line's password: so each look is in
    the audit log, and a removal ends them."""
    p = _phone(db, ctx, phone_id)
    with SystemSession() as s:
        device = _open_device(s, p)
        home, admin = access.home(device), crypto.unseal(device.admin_password_sealed)
    audit.record(db, **shared._who(ctx), action="phone.address_shown", target_type="phone", target_id=p.id, mac=p.mac)
    db.commit()
    return {"url": home.url, "username": home.username, "password": home.password, "admin_password": admin}


class RedirectIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    confirmed: bool = False
    serial: str = Field("", max_length=40)


def _register_now(phone_id: uuid.UUID) -> None:
    with SystemSession() as s:
        yealink.register(s, s.get(Phone, phone_id))
        s.commit()


@router.post("/phones/{phone_id}/redirect", status_code=202)
def redirect(phone_id: uuid.UUID, body: RedirectIn, background: BackgroundTasks, ctx: Ctx = Depends(require(ENROLL, sites=True)),
             db: Session = Depends(get_db)) -> Dict[str, Any]:
    p = _phone(db, ctx, phone_id)
    db.refresh(p, with_for_update=True)
    serial = SPACES.sub("", body.serial).upper() or p.serial
    if not body.confirmed:
        raise _bad("confirm_redirect", CONFIRM_REDIRECT)
    if not SERIAL.fullmatch(serial):
        raise _bad("bad_serial", "Yealink's redirect service needs the phone's serial number: the S/N on its label.")
    if p.state != "ready":
        raise _bad("busy", "This phone is still being added or removed.", status.HTTP_409_CONFLICT)
    with SystemSession() as s:
        _open_device(s, p)
    p.serial = serial
    yealink.note(p, rps_ok=True)
    audit.record(db, **shared._who(ctx), action="phone.redirect_confirmed", target_type="phone", target_id=p.id, mac=p.mac)
    db.commit()
    background.add_task(_register_now, p.id)
    return shared._view(p, shared._published(db, shared._ps(db, ctx)), shared._latest(db, p.id))


# ---- a site's phones moved by the provider they come from ----

class MoveIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    site_id: uuid.UUID
    days: int = Field(7, ge=1, le=access.MOVE_DAYS_MAX)
    networks: str = Field("", max_length=400)       # the site's internet address, or several: phones are answered there only. "": the first phone's is taken


def _site(db: Session, ctx: Ctx, site_id: uuid.UUID) -> uuid.UUID:
    if site_id not in {s.id for s in shared.visible_sites(db, ctx, ENROLL)}:
        raise _bad("no_site", "There is no such site.", status.HTTP_404_NOT_FOUND)
    return site_id


def _move_view(db: Session, ctx: Ctx, site_id: uuid.UUID) -> Dict[str, Any]:
    """Whether the site's move address is open, and how far each of its phones has got."""
    doc = shared._published(db, shared._ps(db, ctx))
    phones = db.execute(select(Phone).where(Phone.tenant_id == ctx.tenant_id, Phone.site_id == site_id, Phone.vendor == YEALINK, Phone.state == "ready")
                        .order_by(Phone.extension, Phone.mac)).scalars().all()
    with SystemSession() as s:
        move = access.current_move(s, ctx.tenant_id, site_id, utcnow())
        handed = {d.phone_id for d in s.execute(select(YealinkDevice).where(YealinkDevice.tenant_id == ctx.tenant_id, YealinkDevice.handed_at.is_not(None))).scalars()}
    out = []
    for p in phones:
        user = shared._user_view(doc, p.user_key)
        state = "working" if p.registered else "here" if p.online_at is not None else "told" if p.id in handed else "waiting"
        out.append({"id": str(p.id), "mac": colon(p.mac), "model": p.model, "name": user["name"] if user else "", "extension": user["extension"] if user else "", "state": state})
    return {"open": move is not None, "until": move.expires_at.isoformat() if move is not None else None,
            "networks": [n.removesuffix("/32") for n in move.networks] if move is not None else [], "phones": out}


@router.get("/move")
def get_move(site_id: uuid.UUID = Query(), ctx: Ctx = Depends(require(ENROLL, sites=True)), db: Session = Depends(get_db)) -> Dict[str, Any]:
    return _move_view(db, ctx, _site(db, ctx, site_id))


@router.post("/move", status_code=201)
def open_move(body: MoveIn, ctx: Ctx = Depends(require(ENROLL, sites=True)), db: Session = Depends(get_db)) -> Dict[str, Any]:
    """Opens it (and closes the one that was open). The address, name and password are shown this once."""
    site_id = _site(db, ctx, body.site_id)
    try:
        networks = access.read_networks(body.networks)
    except ValueError as err:
        raise _bad("bad_network", str(err)) from None
    with SystemSession() as s:
        _row, home = access.open_move(s, ctx.tenant_id, site_id, body.days, ctx.who.id, ctx.who.label, networks)
        s.commit()
    audit.record(db, **shared._who(ctx), action="yealink.move_opened", target_type="site", target_id=site_id, days=body.days, one_place=bool(networks))
    db.commit()
    return {**_move_view(db, ctx, site_id), "url": home.url, "username": home.username, "password": home.password}


@router.delete("/move")
def close_move(site_id: uuid.UUID = Query(), ctx: Ctx = Depends(require(ENROLL, sites=True)), db: Session = Depends(get_db)) -> Dict[str, Any]:
    _site(db, ctx, site_id)
    with SystemSession() as s:
        closed = access.close_move(s, ctx.tenant_id, site_id)
        s.commit()
    if closed:
        audit.record(db, **shared._who(ctx), action="yealink.move_closed", target_type="site", target_id=site_id)
        db.commit()
    return _move_view(db, ctx, site_id)


# ---- the files ----

@files.get(access.PATH + "/{token}/{name}")
def give_file(token: str, name: str, request: Request, connect: service.Connect = Depends(get_connect)) -> Response:
    if not access.on():
        got = deliver.NOT_HERE
    else:
        asked = deliver.Asked(token, name, request.headers.get("authorization", ""), request.headers.get("user-agent", ""), request.client.host if request.client else "")
        with SystemSession() as s:
            got = deliver.answer(s, asked, utcnow(), connect)
        if got is deliver.NOT_HERE and not unknown.allow(client_key(request)):
            got = deliver.Answer(429, "Too many")
    return Response(got.body, status_code=got.status, media_type="text/plain; charset=utf-8", headers={**got.headers, "Cache-Control": "no-store"})


# ---- Photon staff ----

@platform.get("/yealink")
def yealink_status(who: Who = Depends(platform_admin)) -> Dict[str, Any]:
    """Whether Yealink phones are switched on, how many there are, and whether the redirect service answers; never a credential."""
    with SystemSession() as s:
        row = s.get(YealinkConnection, "default")
        live = s.execute(select(Phone).where(Phone.vendor == YEALINK, Phone.state != "removed")).scalars().all()
        quiet = utcnow() - timedelta(days=3)
        silent = s.execute(select(func.count()).select_from(YealinkDevice).where(YealinkDevice.closed_at.is_(None), YealinkDevice.last_fetch_at < quiet)).scalar()
        return {"on": access.on(), "phones": len(live), "not_seen_for_3_days": silent, "redirect": bool(row is not None and row.host), "host": row.host if row else "",
                "redirected": sum((p.provision or {}).get("rps") == "registered" for p in live),
                "last_ok_at": row.last_ok_at.isoformat() if row is not None and row.last_ok_at else None, "last_error": row.last_error if row else "",
                "firmware": row.firmware if row else {}}
