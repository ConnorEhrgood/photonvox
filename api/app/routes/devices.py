"""The PhotonVox app's people, lines and devices (docs/A1-PLAN.md §7, §8.3).

- **Links** (D7): an admin says which PhotonID person a phone user is. Only a direct member of the organization can be linked (never partner
  staff), and only a user of the published phone system. An email that matches is a suggestion, never a link.
- **Your lines and devices:** a linked person sees their lines and the company's people (for transfers), and enrolls a device with their
  PhotonID token and a proof of the device's key (the browser in A1). They sign their own devices out from anywhere, also while the
  organization is suspended (the route is not the organization's).
- **Admins' devices and pairing codes:** admins and owners (`vox.phone.enroll`) list and sign out the devices of the users at their sites, and
  make a one-time code a device pairs with (QR; A1 shows the code and its link as text). Signing out and canceling a code also work while the
  organization is suspended (deps.WHILE_SUSPENDED).
- **Pairing** (`POST /devices/v1/pair`): no token; throttled per address and host-wide; every failure is the same 404.
- **Waking by push** (A3, D14): an Android device may enroll or pair with a `push` registration (an FCM token) and later set a new one itself,
  with `POST /devices/v1/self/push` and a proof signed by its own key; it signs itself out the same way (`/self/sign-out`), and tells what it
  knows of itself (`/self/report`). The token is kept sealed, goes only to the gateway (inside the sealed snapshot), and is never in an answer, a
  log line or an audit row. One phone, one address: registering it takes it from every other device.
- **The gateway hears at once** (docs/A1-PLAN.md §8.4): every enrollment, pairing, sign-out, revocation and ended link marks the phone system
  due for its gateway and pushes it in a background task after the answer, so a signed-out device is refused within seconds. A push that
  fails stays due for the worker.

Who may enroll which device on which line is app/devices.py (CRITICAL). The published version is read as the system: a user's line comes from
what is on the engine, never from a draft, and SIP passwords are never read here (only whether PhotonVox holds one). Writes a person makes go
through their own session (row-level security: `app_device_self_insert`); a pairing, which has no person, and a sign-out of one's own device
(whose organization may no longer list the person) are written as the system.
"""
from __future__ import annotations

import logging
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Dict, FrozenSet, Iterable, List, Literal, Optional, Tuple
from urllib.parse import quote, urlencode

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Path, Query, Request, status
from pydantic import BaseModel, Field, StrictInt, field_validator, model_validator
from sqlalchemy import and_, func, or_, select, text, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app import access, audit, crypto, devices
from app.access import Grant
from app.config import settings, ws_origin
from app.db import SystemSession, get_db
from app.deps import Ctx, Who, current_person, require
from app.document.model import PhoneSystem as Document, User
from app.emergency import address_line
from app.engine import service
from app.gateway import hooks, sync as gateway
from app.gateway.client import HttpGateway
from app.models import (Access, AppDevice, AppDeviceEvent, EmergencyLocation, EngineSecret, PairingCode, PbxInstance, Person, PhoneSystem,
                        PhoneSystemVersion, PhoneUserLink, Tenant, utcnow)
from app.routes.phone_system import _ps, _who
from app.routes.tenants import visible_sites
from app.throttle import Throttle

log = logging.getLogger("photonvox.devices")
SELF, ENROLL = "vox.self.manage", "vox.phone.enroll"
USER_KEY = r"^[a-z0-9][a-z0-9_-]{0,39}$"
TEXT = r"^[^\x00-\x1f\x7f<>]*$"
APP_VERSION = r"^[0-9A-Za-z][0-9A-Za-z.+_-]{0,39}$"           # contract/calling/v1 `app_version`

tenant = APIRouter(prefix="/tenants/{tenant_id}")
me = APIRouter(prefix="/me")
pair = APIRouter(prefix="/devices/v1")

# Per process, like every throttle here (app/throttle.py); tests/api/conftest.py clears them all. A pairing code is 40 bits and lives 15
# minutes: 10 guesses a minute from one address and 600 a minute in all are about 9,000 guesses over a code's life against at most 50 codes
# (30 bits for someone who has seen a code's hint: devices.HINT_CHARS).
THROTTLES: Dict[str, Throttle] = {
    "pair_ip": Throttle(10, 60),            # POST /devices/v1/pair, per address (an IPv6 /64)
    "pair_all": Throttle(600, 60),          # POST /devices/v1/pair, host-wide
    "pairing_make": Throttle(30, 3600),     # new codes, per organization
    "enroll": Throttle(20, 3600),           # enrollments, per person (their PhotonID subject)
    "push_ip": Throttle(30, 60),            # POST /devices/v1/self/push, /self/sign-out and /self/report, per address (an IPv6 /64)
    "push_all": Throttle(600, 60),          # the same three, host-wide
    "push_device": Throttle(20, 3600),      # a device's own token changes (FCM rotates a token rarely)
    "report_device": Throttle(30, 3600),    # a device's own reports (one a day, and one or two for each 911 call); each of REPORT_MAX characters at most
}
EVENTS_A_DAY = 100              # of a device's reported events, how many are kept (`_keep`)


def get_gateways() -> gateway.Make:
    """How these routes reach a gateway: (admin URL, secret) -> client. Tests put a fake in its place."""
    return HttpGateway


def _push_soon(background: BackgroundTasks, make: gateway.Make, phone_system_id: uuid.UUID, marked: bool = False) -> None:
    """The phone system due for its gateway (unless the caller's own system transaction did it) and pushed after the answer."""
    if not marked:
        gateway.mark_due(phone_system_id)
    background.add_task(gateway.push_now, phone_system_id, make)


def _refuse(status_code: int, code: str, detail: str) -> HTTPException:
    return HTTPException(status_code, {"code": code, "detail": detail})


def _too_many() -> HTTPException:
    return HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "Too many attempts", headers={"Retry-After": "60"})


# Why a device cannot use a line (app/devices.py LINE_RULES), and why an enrollment is refused (ENROLL_RULES): status, code, plain sentence.
REFUSALS: Dict[str, Tuple[int, str, str]] = {
    "suspended": (403, "organization_suspended", "This organization is suspended: its phones keep working, but no device can be added. Contact Photon."),
    "not_linked": (403, "not_linked", "This phone line isn't linked to you. Ask your admin to link it to your account."),
    "not_published": (409, "not_published", "This phone line isn't on the published phone system yet."),
    "adopted": (409, "adopted", "The PhotonVox app isn't available on this phone system yet."),
    "no_credential": (409, "no_credential", "This phone line isn't ready for the app yet. Publish the phone system, then try again."),
    "no_gateway": (409, "no_gateway", "The PhotonVox app isn't available on this phone system yet."),
    "site_not_reached": (403, "site_not_reached", "Your access doesn't include this line's site."),
    "too_many_devices": (409, "too_many_devices", f"This line already has {devices.MAX_DEVICES_PER_LINE} devices. Sign one out first."),
    "key_in_use": (409, "key_in_use", "This device's key is already in use. Make a new key and try again."),
    "bad_proof": (422, "bad_proof", "The device couldn't prove that it holds its key."),
    "stale_proof": (422, "stale_proof", "The device's clock is more than five minutes off. Check its time and try again."),
}


def _refusal(code: str) -> HTTPException:
    status_code, shown, detail = REFUSALS[code]
    return _refuse(status_code, shown, detail)


# ---- the published phone system ----------------------------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class Published:
    ps: PhoneSystem
    instance: PbxInstance
    doc: Optional[Document]             # None: nothing published yet
    secrets: FrozenSet[str]             # the labels of the engine secrets PhotonVox holds ("extension:101"), never their values


def _published(s: Session, tenant_id: uuid.UUID) -> Optional[Published]:
    """The organization's phone system, its engine and its published document, read as the system (a user may not read phone systems)."""
    ps = s.execute(select(PhoneSystem).where(PhoneSystem.tenant_id == tenant_id)).scalar_one_or_none()
    if ps is None:
        return None
    doc = None
    if ps.published_version is not None:
        raw = s.execute(select(PhoneSystemVersion.document).where(PhoneSystemVersion.phone_system_id == ps.id,
                                                                  PhoneSystemVersion.number == ps.published_version)).scalar_one()
        doc = Document.model_validate(raw)
    labels = frozenset(s.execute(select(EngineSecret.label).where(EngineSecret.phone_system_id == ps.id)).scalars())
    return Published(ps, s.get(PbxInstance, ps.instance_id), doc, labels)


def _read_published(tenant_id: uuid.UUID) -> Optional[Published]:
    with SystemSession() as s:
        return _published(s, tenant_id)


def _offers_app(tenant_id: uuid.UUID) -> bool:
    """Whether the organization's phone system has a gateway (the app is offered): the instance row alone, not the published document and the
    engine secrets `_read_published` loads: that is what a person with no line, or an admin clicking through pages, needs to know."""
    with SystemSession() as s:
        ps = s.execute(select(PhoneSystem).where(PhoneSystem.tenant_id == tenant_id)).scalar_one_or_none()
        instance = s.get(PbxInstance, ps.instance_id) if ps is not None else None
        # An adopted phone system (a hand-built one PhotonVox manages in place, like Hickory's) never offers the app: its lines are never app lines.
        return instance is not None and service.serves_apps(instance) and ps.adoption is None


def _line(pub: Optional[Published], user_key: str) -> Tuple[Optional[User], devices.Line]:
    user = pub.doc.users.get(user_key) if pub is not None and pub.doc is not None else None
    return user, devices.Line(published=user is not None, adopted=pub is not None and pub.ps.adoption is not None,
                              credential=user is not None and f"extension:{user.extension}" in pub.secrets,
                              gateway=pub is not None and service.serves_apps(pub.instance))


def _device_url(pub: Published) -> Optional[str]:
    return (pub.instance.gateway or {}).get("device_url")


def _reaches(ctx: Ctx, capability: str, site_id: Any) -> bool:
    """The person holds `capability` at this site. A line with no site (its user is no longer published) is for whole-organization people only."""
    if site_id is None:
        return ctx.can_everywhere(capability)
    return ctx.can(capability, uuid.UUID(str(site_id)))


def _lock(db: Session, key: str) -> None:
    """A lock held until the transaction ends: enrollments and pairings on one line (the device cap), or codes made in one organization."""
    db.execute(text("select pg_advisory_xact_lock(hashtextextended(:k, 0))"), {"k": key})


def _line_lock(db: Session, phone_system_id: uuid.UUID, user_key: str) -> None:
    hooks.line_lock(db, phone_system_id, user_key)          # the revocation hooks take the same lock (app/gateway/hooks.py)


def _line_facts(s: Session, pub: Published, user_key: str, sha: str) -> Tuple[int, bool]:
    """How many active devices the line has, and whether the key is anyone's already (keys are unique everywhere)."""
    count = s.execute(select(func.count()).select_from(AppDevice).where(
        AppDevice.phone_system_id == pub.ps.id, AppDevice.user_key == user_key, AppDevice.revoked_at.is_(None))).scalar_one()
    in_use = s.execute(select(AppDevice.id).where(AppDevice.key_sha256 == sha)).first() is not None
    return count, in_use


def _iso(t) -> Optional[str]:
    return t.isoformat() if t else None


def _device(d: AppDevice) -> Dict[str, Any]:
    """A device as the people who may see it see it: never its key, only the key's first 8 hex digits to tell keys apart."""
    return {"id": str(d.id), "user": d.user_key, "site_id": str(d.site_id) if d.site_id else None, "person_id": str(d.person_id) if d.person_id else None,
            "enrolled_via": d.enrolled_via, "platform": d.platform, "model": d.model, "app_version": d.app_version, "label": d.label,
            "key_hint": d.key_sha256[:8], "wake": d.wake, "unwakeable_at": _iso(d.unwakeable_at),
            "ring": _ring(d), "push_updated_at": _iso(d.push_updated_at), "created_at": _iso(d.created_at), "last_seen_at": _iso(d.last_seen_at),
            "state": "active" if d.revoked_at is None else "signed_out", "revoked_at": _iso(d.revoked_at), "revoked_reason": d.revoked_reason}


def _ring(d: AppDevice) -> Optional[Dict[str, Any]]:
    """What the phone last said keeps it from ringing, and when; None: it never said."""
    return {"problems": list(d.ring_problems or []), "checked_at": _iso(d.ring_checked_at)} if d.ring_checked_at else None


def _revoke(d: AppDevice, reason: str, by_label: str) -> None:
    d.revoked_at, d.revoked_reason, d.revoked_by_label = utcnow(), reason, by_label[:120]


def _drop_push(device_id: uuid.UUID) -> None:
    """A signed-out device keeps no push token (data minimization; the snapshot never sends one). The app role's column grant (0011) does not
    reach wake or the token, so this runs as the system, after the sign-out is committed."""
    with SystemSession() as s:
        s.execute(update(AppDevice).where(AppDevice.id == device_id, AppDevice.revoked_at.is_not(None))
                  .values(wake="none", push_token_sealed="", push_token_sha256="", unwakeable_at=None))
        s.commit()


def _sole_push(s: Session, device_id: uuid.UUID, token: str) -> List[uuid.UUID]:
    """A push address belongs to one phone, and to the device that registered it last: every other device that still holds it wakes nothing any more
    (December audit APP-4: someone else signed in on the phone, and it went on ringing for the person before). In every organization, as the system,
    once the registration itself is committed: the rows are locked together in id order (as after_publish and the pull lock devices), the device's own
    among them, so two registrations never wait on each other, nor clear each other's address. Returns the phone systems to push to their gateways.
    A token set before migration 0028 has no hash yet: it is worked out here, once."""
    sha = devices.token_sha256(token)
    touched = []
    rows = s.execute(select(AppDevice).where(or_(AppDevice.id == device_id, and_(AppDevice.revoked_at.is_(None), AppDevice.wake != "none",
                                                                                 AppDevice.push_token_sha256.in_((sha, "")))))
                     .order_by(AppDevice.id).with_for_update().execution_options(populate_existing=True)).scalars().all()
    if not any(o.id == device_id and o.push_token_sha256 == sha for o in rows):
        return []                                  # it has a newer address, or is signed out, or another device took this one meanwhile
    for o in rows:
        if o.id == device_id:
            continue
        if not o.push_token_sha256:
            o.push_token_sha256 = devices.token_sha256(_sealed_token(o) or "")
        if o.push_token_sha256 == sha:
            _no_push(o)
            audit.record(s, actor_id=None, actor_label="PhotonVox", actor_source="system", action="device.push_moved", tenant_id=o.tenant_id,
                         target_type="app_device", target_id=o.id, user_key=o.user_key)
            gateway.bump(s, o.phone_system_id)
            touched.append(o.phone_system_id)
    return sorted(set(touched), key=str)


def _no_push(d: AppDevice) -> None:
    d.wake, d.push_token_sealed, d.push_token_sha256, d.unwakeable_at = "none", "", "", None


def _take_push(background: BackgroundTasks, make: gateway.Make, device_id: uuid.UUID, push: Optional["PushIn"]) -> None:
    """After a registration that brought a push address, committed by then (an enrollment's own session reaches no other device)."""
    if push is None:
        return
    with SystemSession() as s:
        touched = _sole_push(s, device_id, push.token)
        s.commit()
    for ps_id in touched:
        _push_soon(background, make, ps_id, marked=True)


# ---- request bodies ------------------------------------------------------------------------------------------------------------------------

class Proof(BaseModel):
    t: StrictInt = Field(ge=0, le=2**53 - 1)       # unix seconds, within five minutes of ours (and an integer a JavaScript client can hold)
    sig: str = Field(max_length=100)               # P1363 r‖s, base64url


class PushIn(BaseModel):
    """Where to wake the device (contract/calling/v1 README "Push registration"): an FCM registration token. Never echoed or logged."""
    kind: Literal["fcm"]
    token: str = Field(pattern=f"^{devices.PUSH_TOKEN_RE}$", repr=False)


class DeviceIn(BaseModel):
    public_key: str = Field(max_length=devices.MAX_KEY_CHARS)
    key_alg: Literal["ES256"]
    platform: Literal["browser", "desktop", "ios", "android"]
    model: str = Field("", max_length=80, pattern=TEXT)
    app_version: str = Field(pattern=APP_VERSION)
    label: str = Field("", max_length=80, pattern=TEXT)
    proof: Proof
    push: Optional[PushIn] = None
    # The version of the 911 notice the person confirmed before turning calls on (the web page; the phone app reports its own later). Kept.
    emergency_notice: Optional[str] = Field(None, pattern=f"^{devices.NOTICE_VERSION_RE}$")

    @model_validator(mode="after")
    def _wakes(self) -> "DeviceIn":
        if self.push is not None and devices.push_refusal(self.platform, self.push.kind, self.push.token):
            raise ValueError("this kind of push cannot wake a device of that platform")      # 422; never says anything of the token
        return self

    @field_validator("public_key")
    @classmethod
    def _p256(cls, value: str) -> str:
        _key, spki = devices.parse_public_key(value)          # ValueError: 422
        if devices.is_test_key(devices.key_sha256(spki)):
            raise ValueError("this is a published test key (contract/calling/v1 vectors): make a key of the device's own")
        return value


class EnrollIn(DeviceIn):
    user_key: str = Field(pattern=USER_KEY)


class PairIn(DeviceIn):
    code: str = Field(max_length=40)


def _woken(d: AppDevice) -> Dict[str, str]:
    """What an audit row says of how a device is woken: nothing for a device that is not (its rows keep their A1 shape), else the kind. Never the token."""
    return {} if d.wake == "none" else {"wake": d.wake}


def _wake(d: AppDevice, push: Optional[PushIn]) -> None:
    """A new device woken by push: its token sealed (never kept plain), its kind as `wake`. Nothing when it has none."""
    if push is not None:
        d.wake, d.push_token_sealed, d.push_updated_at = push.kind, crypto.seal(push.token), utcnow()
        d.push_token_sha256, d.unwakeable_at = devices.token_sha256(push.token), None


# ---- your lines, your company's people, your devices -------------------------------------------------------------------------------------------

def _my_links(db: Session, ctx: Ctx) -> List[PhoneUserLink]:
    """The caller's links in this organization. A link holds only for a direct member (D7): partner staff hold none, whatever a row says."""
    if ctx.grant.source != "direct":
        return []
    return list(db.execute(select(PhoneUserLink).where(PhoneUserLink.tenant_id == ctx.tenant_id, PhoneUserLink.person_id == ctx.who.id)
                           .order_by(PhoneUserLink.user_key)).scalars())


@tenant.get("/me/lines")
def my_lines(ctx: Ctx = Depends(require(SELF, sites=True)), db: Session = Depends(get_db)) -> Dict[str, Any]:
    """The phone users linked to you, from the published version (the draft never leaves), each with whether a device can use it now. A line
    at a site your access does not reach is left out."""
    links = _my_links(db, ctx)
    pub = _read_published(ctx.tenant_id) if links else None
    lines: List[Dict[str, Any]] = []
    for link in links:
        user, line = _line(pub, link.user_key)
        if user is not None and not ctx.can(SELF, uuid.UUID(user.site)):
            continue
        state = devices.line_state(line)
        out: Dict[str, Any] = {"phone_system_id": str(link.phone_system_id), "user": link.user_key,
                               "extension": user.extension if user else None, "name": user.name if user else None,
                               "site_id": user.site if user else None, "ring": user.ring if user else "everywhere", "state": state}
        if state == "ready":
            out["device_url"] = _device_url(pub)
        lines.append(out)
    # `gateway`: this organization's phone system has a gateway, so the app and the browser softphone are offered here at all (A1 lands
    # dormant without one). It lets the page say "not offered yet" apart from "you have no line yet"; it shows nothing of any other person.
    return {"lines": lines, "gateway": service.serves_apps(pub.instance) and pub.ps.adoption is None if pub is not None else _offers_app(ctx.tenant_id)}


@tenant.get("/me/directory")
def my_directory(ctx: Ctx = Depends(require(SELF, sites=True)), db: Session = Depends(get_db)) -> Dict[str, Any]:
    """The company's people on the published phone system, for transfers: name, extension and site, at the sites your access reaches. Never
    an email or a direct number. Only for a person who has a line here."""
    pub = _read_published(ctx.tenant_id) if _my_links(db, ctx) else None
    if pub is None or pub.doc is None:
        return {"people": []}
    names = {str(s.id): s.name for s in visible_sites(db, ctx, SELF)}
    people = [{"user": k, "name": u.name, "extension": u.extension, "site_name": names[u.site]} for k, u in pub.doc.users.items() if u.site in names]
    return {"people": sorted(people, key=lambda p: (p["name"].lower(), p["extension"]))}


@tenant.post("/me/devices", status_code=201)
def enroll_device(body: EnrollIn, background: BackgroundTasks, ctx: Ctx = Depends(require(SELF, sites=True)), db: Session = Depends(get_db),
                  make: gateway.Make = Depends(get_gateways)) -> Dict[str, Any]:
    """Enroll this device on one of your lines (docs/A1-PLAN.md §7.3, the PhotonID way in): the device proves it holds the key by signing
    the enroll string. Answers where the device connects."""
    if not THROTTLES["enroll"].allow(ctx.who.sub):
        raise _too_many()
    key, spki = devices.parse_public_key(body.public_key)
    sha = devices.key_sha256(spki)
    pub = _read_published(ctx.tenant_id)
    if pub is not None:
        _line_lock(db, pub.ps.id, body.user_key)            # held until commit: two enrollments on one line count each other
    with SystemSession() as s:
        user, line = _line(pub, body.user_key)
        link = s.get(PhoneUserLink, (pub.ps.id, body.user_key)) if pub is not None else None
        count, in_use = _line_facts(s, pub, body.user_key, sha) if pub is not None else (0, False)
    message = devices.enroll_string(str(ctx.tenant_id), body.user_key, sha, body.proof.t).encode()
    refusal = devices.may_enroll(devices.Enrollment(
        active=db.get(Tenant, ctx.tenant_id).status == "active",
        linked=link is not None and link.person_id == ctx.who.id and ctx.grant.source == "direct",
        line=line, site_reached=user is not None and ctx.can(SELF, uuid.UUID(user.site)), active_devices=count, key_in_use=in_use,
        proof_valid=devices.verify(key, message, body.proof.sig), proof_fresh=devices.fresh(body.proof.t, time.time())))
    if refusal:
        raise _refusal(refusal)
    d = AppDevice(id=uuid.uuid4(), tenant_id=ctx.tenant_id, phone_system_id=pub.ps.id, user_key=body.user_key, site_id=uuid.UUID(user.site),
                  person_id=ctx.who.id, enrolled_via="photonid", signed_in_at=ctx.who.signed_in_at, public_key=body.public_key, key_sha256=sha, key_alg=body.key_alg,
                  platform=body.platform, model=body.model, app_version=body.app_version, label=body.label)
    _wake(d, body.push)
    db.add(d)
    try:
        db.flush()
    except IntegrityError:          # the same key enrolled on another line a moment ago (keys are unique everywhere)
        db.rollback()
        raise _refusal("key_in_use")
    audit.record(db, **_who(ctx), action="device.enrolled", target_type="app_device", target_id=d.id, user_key=body.user_key,
                 platform=body.platform, label=body.label, key_hint=sha[:8], **_woken(d))
    db.commit()
    _take_push(background, make, d.id, body.push)
    _keep_notice(d, body.emergency_notice)
    _push_soon(background, make, pub.ps.id)
    return {"device_id": str(d.id), "gateway_url": _device_url(pub), "line": {"user": body.user_key, "extension": user.extension, "name": user.name}}


@me.get("/devices")
def my_devices(who: Who = Depends(current_person), db: Session = Depends(get_db)) -> Dict[str, Any]:
    """Your devices in every organization, newest first (row-level security: `app_device_self`)."""
    rows = db.execute(select(AppDevice, Tenant.name).outerjoin(Tenant, Tenant.id == AppDevice.tenant_id).where(AppDevice.person_id == who.id)
                      .order_by(AppDevice.created_at.desc())).all()
    return {"devices": [{**_device(d), "tenant_id": str(d.tenant_id), "organization": name} for d, name in rows]}


@me.delete("/devices/{device_id}")
def sign_out(device_id: uuid.UUID, background: BackgroundTasks, who: Who = Depends(current_person),
             make: gateway.Make = Depends(get_gateways)) -> Dict[str, Any]:
    """Sign one of your devices out. Works from anywhere, also while its organization is suspended or after your access there ended. Another
    person's device, or one that does not exist, is 404."""
    with SystemSession() as s:
        d = s.execute(select(AppDevice).where(AppDevice.id == device_id, AppDevice.person_id == who.id).with_for_update()).scalar_one_or_none()
        if d is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Not found")
        if d.revoked_at is None:
            _revoke(d, "signed_out", who.label)
            _no_push(d)
            audit.record(s, actor_id=who.id, actor_label=who.label, actor_source="direct", action="device.signed_out", tenant_id=d.tenant_id,
                         target_type="app_device", target_id=d.id)
            gateway.bump(s, d.phone_system_id)
            s.commit()
            _push_soon(background, make, d.phone_system_id, marked=True)
        return {"revoked_at": _iso(d.revoked_at)}


# ---- admins: devices ---------------------------------------------------------------------------------------------------------------------------

@tenant.get("/devices")
def list_devices(user: Optional[str] = Query(None, pattern=USER_KEY), ctx: Ctx = Depends(require(ENROLL, sites=True)),
                 db: Session = Depends(get_db)) -> Dict[str, Any]:
    """The devices of the users at the sites where you may enroll phones (active first, then newest), with their person's name."""
    q = select(AppDevice, Person.name).outerjoin(Person, Person.id == AppDevice.person_id).where(AppDevice.tenant_id == ctx.tenant_id)
    if user is not None:
        q = q.where(AppDevice.user_key == user)
    rows = db.execute(q.order_by(AppDevice.revoked_at.is_not(None), AppDevice.created_at.desc())).all()
    return {"devices": [{**_device(d), "person_name": name} for d, name in rows if _reaches(ctx, ENROLL, d.site_id)]}


@tenant.delete("/devices/{device_id}")
def revoke_device(device_id: uuid.UUID, background: BackgroundTasks, ctx: Ctx = Depends(require(ENROLL, sites=True, while_suspended=True)),
                  db: Session = Depends(get_db), make: gateway.Make = Depends(get_gateways)) -> Dict[str, Any]:
    """Sign a device out, as an admin. Also while the organization is suspended. A device already signed out is answered as it is."""
    q = select(AppDevice).where(AppDevice.id == device_id, AppDevice.tenant_id == ctx.tenant_id)
    # Only an active device can be locked here (app_device_team_update: a signed-out one stays signed out); otherwise read it as it is.
    active = db.execute(q.with_for_update()).scalar_one_or_none()
    d = active or db.execute(q).scalar_one_or_none()
    if d is None or not _reaches(ctx, ENROLL, d.site_id):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not found")
    if active is not None:
        _revoke(d, "revoked", ctx.who.label)
        audit.record(db, **_who(ctx), action="device.revoked", target_type="app_device", target_id=d.id, user_key=d.user_key, reason="revoked")
        db.commit()
        _drop_push(device_id)
        db.refresh(d)
        _push_soon(background, make, d.phone_system_id)
    return _device(d)


def _revoke_line(db: Session, ctx: Ctx, phone_system_id: uuid.UUID, user_key: str, reason: str) -> int:
    """Sign out every active device of a line (its link ended or moved), each recorded."""
    rows = db.execute(select(AppDevice).where(AppDevice.phone_system_id == phone_system_id, AppDevice.user_key == user_key,
                                              AppDevice.revoked_at.is_(None)).with_for_update()).scalars().all()
    for d in rows:
        _revoke(d, reason, ctx.who.label)
        audit.record(db, **_who(ctx), action="device.revoked", target_type="app_device", target_id=d.id, user_key=user_key, reason=reason)
    return len(rows)


# ---- admins: links ---------------------------------------------------------------------------------------------------------------------------

def _members(db: Session, ctx: Ctx) -> List[Tuple[Access, Person]]:
    """The people who can be linked: active, with a live **direct** access row here (D7), among those the admin sees (sees_member)."""
    now, reach = utcnow(), ctx.reach(ENROLL)
    rows = db.execute(select(Access, Person).join(Person, Person.id == Access.person_id).where(Access.tenant_id == ctx.tenant_id)).all()
    return [(a, p) for a, p in rows if p.active and a.source == "direct" and access.is_active(Grant.from_row(a), now)
            and access.sees_member(reach, Grant.from_row(a))]


def _person(p: Person) -> Dict[str, Any]:
    return {"person_id": str(p.id), "name": p.name, "email": p.email}


def _user_in_reach(pub: Optional[Published], ctx: Ctx, user_key: str) -> User:
    """The published user, at a site the admin reaches: 422 when it is not published (link it after publishing), 404 outside their reach."""
    user = pub.doc.users.get(user_key) if pub is not None and pub.doc is not None else None
    if user is None:
        raise _refuse(422, "not_published", "This user isn't on the published phone system. Publish it first, then link.")
    if not _reaches(ctx, ENROLL, user.site):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not found")
    return user


@tenant.get("/phone-system/links")
def list_links(ctx: Ctx = Depends(require(ENROLL, sites=True)), db: Session = Depends(get_db)) -> Dict[str, Any]:
    """The published users at your sites, each with the person linked to it, or the people whose email matches (suggestions, never links);
    and the people who can be linked."""
    ps = _ps(db, ctx)
    pub = _read_published(ctx.tenant_id)
    linked = {x.user_key: x for x in db.execute(select(PhoneUserLink).where(PhoneUserLink.phone_system_id == ps.id)).scalars()}
    members = _members(db, ctx)
    by_id = {p.id: p for p in db.execute(select(Person).where(Person.id.in_([x.person_id for x in linked.values()]))).scalars()}
    by_email: Dict[str, List[Person]] = {}
    for _a, p in members:
        if p.email:
            by_email.setdefault(p.email.lower(), []).append(p)
    users = []
    for key, u in sorted(pub.doc.users.items() if pub.doc is not None else [], key=lambda kv: kv[1].extension):
        if not _reaches(ctx, ENROLL, u.site):
            continue
        link = linked.get(key)
        shown = None
        if link is not None:
            p = by_id.get(link.person_id)
            shown = {"person_id": str(link.person_id), "name": p.name if p else None, "email": p.email if p else None,
                     "linked_by": link.linked_by_label, "linked_at": _iso(link.created_at)}
        users.append({"user": key, "name": u.name, "extension": u.extension, "site_id": u.site, "email": u.email, "link": shown,
                      "suggested": [] if link is not None else [_person(p) for p in by_email.get((u.email or "").lower(), [])]})
    return {"users": users, "people": sorted((_person(p) for _a, p in members), key=lambda x: (x["name"].lower(), x["email"]))}


class LinkIn(BaseModel):
    person_id: uuid.UUID


def _link_json(link: PhoneUserLink) -> Dict[str, Any]:
    return {"user": link.user_key, "person_id": str(link.person_id), "linked_by": link.linked_by_label, "linked_at": _iso(link.created_at)}


@tenant.put("/phone-system/users/{user_key}/link")
def link_user(body: LinkIn, background: BackgroundTasks, user_key: str = Path(pattern=USER_KEY), ctx: Ctx = Depends(require(ENROLL, sites=True)),
              db: Session = Depends(get_db), make: gateway.Make = Depends(get_gateways)) -> Dict[str, Any]:
    """Link a published user to a person, a direct member of the organization (422 otherwise). Linking someone else ends the earlier link:
    the line's devices are signed out with it."""
    ps = _ps(db, ctx)
    _user_in_reach(_read_published(ctx.tenant_id), ctx, user_key)
    if body.person_id not in {p.id for _a, p in _members(db, ctx)}:
        raise _refuse(422, "not_a_member", "Only a member of this organization can be linked to a phone user (not partner staff).")
    _line_lock(db, ps.id, user_key)
    link = db.get(PhoneUserLink, (ps.id, user_key))
    if link is not None and link.person_id == body.person_id:
        return _link_json(link)
    if link is None:
        link = PhoneUserLink(phone_system_id=ps.id, user_key=user_key, tenant_id=ctx.tenant_id)
        db.add(link)
    else:
        _revoke_line(db, ctx, ps.id, user_key, "link_removed")
        audit.record(db, **_who(ctx), action="phone_user.unlinked", target_type="phone_user", target_id=user_key, user_key=user_key,
                     person_id=link.person_id)
    link.person_id, link.linked_by, link.linked_by_label, link.created_at = body.person_id, ctx.who.id, ctx.who.label[:320], utcnow()
    db.flush()
    audit.record(db, **_who(ctx), action="phone_user.linked", target_type="phone_user", target_id=user_key, user_key=user_key,
                 person_id=body.person_id)
    db.commit()
    _push_soon(background, make, ps.id)            # a link moved signs the line's devices out; a PhotonID device counts only while linked
    return _link_json(link)


@tenant.delete("/phone-system/users/{user_key}/link")
def unlink_user(background: BackgroundTasks, user_key: str = Path(pattern=USER_KEY), ctx: Ctx = Depends(require(ENROLL, sites=True)),
                db: Session = Depends(get_db), make: gateway.Make = Depends(get_gateways)) -> Dict[str, Any]:
    """End a link: the line's devices are signed out with it."""
    ps = _ps(db, ctx)
    pub = _read_published(ctx.tenant_id)
    user = pub.doc.users.get(user_key) if pub is not None and pub.doc is not None else None
    _line_lock(db, ps.id, user_key)             # before reading the link, as link_user does: a relink or another unlink waits, or is seen
    link = db.get(PhoneUserLink, (ps.id, user_key))
    if link is None or not _reaches(ctx, ENROLL, user.site if user else None):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not found")
    signed_out = _revoke_line(db, ctx, ps.id, user_key, "link_removed")
    audit.record(db, **_who(ctx), action="phone_user.unlinked", target_type="phone_user", target_id=user_key, user_key=user_key,
                 person_id=link.person_id)
    db.delete(link)
    db.commit()
    _push_soon(background, make, ps.id)
    return {"user": user_key, "devices_signed_out": signed_out}


# ---- admins: pairing codes -------------------------------------------------------------------------------------------------------------------

def _code_json(c: PairingCode) -> Dict[str, Any]:
    return {"id": str(c.id), "user": c.user_key, "hint": c.hint, "created_by": c.created_by_label, "created_at": _iso(c.created_at),
            "expires_at": _iso(c.expires_at), "used_at": _iso(c.used_at), "canceled_at": _iso(c.canceled_at)}


def _pending(now):
    return (PairingCode.used_at.is_(None), PairingCode.canceled_at.is_(None), PairingCode.expires_at > now)


def _web_origin() -> str:
    """The web app's origin, which the pairing link names (never the API's): CORS_ORIGINS' first, which production must set."""
    return settings.cors_list[0] if settings.cors_list else "http://localhost:5183"


@tenant.post("/phone-system/users/{user_key}/pairing-codes", status_code=201)
def make_code(request: Request, user_key: str = Path(pattern=USER_KEY), ctx: Ctx = Depends(require(ENROLL, sites=True)),
              db: Session = Depends(get_db)) -> Dict[str, Any]:
    """A one-time code for a device to pair with this user's line, shown once: the code, `payload` (the web link) and `app_link` (the app's link,
    which the web app draws as a QR code; docs/A3-ANDROID.md "The pairing link") and `expires_in` (seconds left).
    15 minutes; a new code for the same user cancels the earlier one; at most 50 waiting in the organization. Never in a suspended
    organization, also not by Photon staff (tenant_ctx lets them change things there; §7.4: no new codes)."""
    if db.get(Tenant, ctx.tenant_id).status != "active":
        raise _refusal("suspended")
    ps = _ps(db, ctx)
    pub = _read_published(ctx.tenant_id)
    user, line = _line(pub, user_key)
    if user is None:
        raise _refusal("not_published")
    if not _reaches(ctx, ENROLL, user.site):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not found")
    state = devices.line_state(line)
    if state != "ready":
        raise _refusal(state)
    if not THROTTLES["pairing_make"].allow(str(ctx.tenant_id)):
        raise _too_many()
    row, code = issue_code(db, ps, user_key, ctx.who.id, ctx.who.label, _who(ctx))
    return {"id": str(row.id), "code": devices.show_code(code), "payload": pairing_link(code), "expires_at": _iso(row.expires_at),
            "expires_in": seconds_left(row), "app_link": app_link(code, _api_origin(request), _device_url(pub) or "")}


def seconds_left(row: PairingCode) -> int:
    """Whole seconds this code has left, by the server's clock: the web app counts down from this, not from `expires_at` against the
    admin's own clock, which can be minutes off (a laptop with a wrong clock would show a fresh code as expired)."""
    return max(0, int((row.expires_at - utcnow()).total_seconds()))


def pairing_link(code: str) -> str:
    return f"{_web_origin()}/pair#{code}"


def _api_origin(request: Request) -> str:
    """The origin a phone reaches this API at: API_URL, else the one this request came to (uvicorn reads the proxy's forwarded headers)."""
    return settings.api_url.strip().rstrip("/") or str(request.base_url).rstrip("/")


def app_link(code: str, api_origin: str, gateway_url: str) -> str:
    """The link the PhotonVox app opens, and the web app draws as a QR code: `photonvox://pair?c=<code>&a=<API origin>&g=<gateway device URL>[&p=<pins>]`.
    `c` is the bare code (no hyphen), `p` the gateway's pins from GATEWAY_PINS, comma separated, only when that setting lists this gateway.
    Every value is percent-encoded (a base64 `+` must not read as a space). The code is a credential for 15 minutes: it is never logged here."""
    query = [("c", code), ("a", api_origin), ("g", gateway_url)]
    pins = settings.gateway_pin_map.get(ws_origin(gateway_url) or "", [])
    if pins:
        query.append(("p", ",".join(pins)))
    return "photonvox://pair?" + urlencode(query, quote_via=quote, safe="")


def issue_code(db: Session, ps: PhoneSystem, user_key: str, by: Optional[uuid.UUID], by_label: str, actor: Dict[str, Any]) -> Tuple[PairingCode, str]:
    """A new code for a line whose state the caller checked (ready), committed: the earlier code for the same user canceled, at most 50
    waiting in the organization. Shared by the route and `manage pairing-code` (`actor` is audit.record's actor fields). The code itself is
    returned once and kept only as its HMAC."""
    tenant_id = ps.tenant_id
    _lock(db, f"photonvox-pairing:{tenant_id}")
    now = utcnow()
    waiting = db.execute(select(PairingCode).where(PairingCode.tenant_id == tenant_id, *_pending(now)).order_by(PairingCode.id)
                         .with_for_update()).scalars().all()     # in id order, as app/gateway/hooks.py locks codes
    earlier = [c for c in waiting if c.phone_system_id == ps.id and c.user_key == user_key]
    if len(waiting) - len(earlier) >= devices.PENDING_CODES_PER_ORG:
        raise _refuse(409, "too_many_codes", f"This organization already has {devices.PENDING_CODES_PER_ORG} pairing codes waiting. "
                      "Cancel some, or wait for them to expire.")
    for c in earlier:
        c.canceled_at = now
        audit.record(db, **actor, action="pairing_code.canceled", target_type="pairing_code", target_id=c.id, user_key=user_key,
                     expires_at=_iso(c.expires_at), hint=c.hint, reason="replaced")
    code = devices.new_code()
    row = PairingCode(id=uuid.uuid4(), tenant_id=tenant_id, phone_system_id=ps.id, user_key=user_key, code_mac=devices.code_macs(code)[0],
                      hint=devices.code_hint(code), created_by=by, created_by_label=by_label[:320], created_at=now,
                      expires_at=now + timedelta(seconds=devices.PAIRING_TTL_S))
    db.add(row)
    try:
        db.flush()
    except IntegrityError:          # the same 40-bit code made twice: about one in a trillion
        db.rollback()
        raise _refuse(503, "try_again", "No code could be made just now. Try again.")
    audit.record(db, **actor, action="pairing_code.made", target_type="pairing_code", target_id=row.id, user_key=user_key,
                 expires_at=_iso(row.expires_at), hint=row.hint)
    db.commit()
    return row, code


def _code_site(pub: Optional[Published], c: PairingCode) -> Optional[str]:
    user = pub.doc.users.get(c.user_key) if pub is not None and pub.doc is not None else None
    return user.site if user is not None else None


@tenant.get("/phone-system/pairing-codes")
def list_codes(ctx: Ctx = Depends(require(ENROLL, sites=True)), db: Session = Depends(get_db)) -> Dict[str, Any]:
    """The codes still waiting, for users at your sites: their hint and expiry, never the code."""
    pub = _read_published(ctx.tenant_id)
    rows = db.execute(select(PairingCode).where(PairingCode.tenant_id == ctx.tenant_id, *_pending(utcnow())).order_by(PairingCode.created_at)).scalars()
    return {"codes": [_code_json(c) for c in rows if _reaches(ctx, ENROLL, _code_site(pub, c))]}


@tenant.delete("/phone-system/pairing-codes/{code_id}")
def cancel_code(code_id: uuid.UUID, ctx: Ctx = Depends(require(ENROLL, sites=True, while_suspended=True)),
                db: Session = Depends(get_db)) -> Dict[str, Any]:
    """Cancel a waiting code. Also while the organization is suspended."""
    c = db.execute(select(PairingCode).where(PairingCode.id == code_id, PairingCode.tenant_id == ctx.tenant_id).with_for_update()).scalar_one_or_none()
    if c is None or not _reaches(ctx, ENROLL, _code_site(_read_published(ctx.tenant_id), c)):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not found")
    if c.used_at is None and c.canceled_at is None and c.expires_at > utcnow():
        c.canceled_at = utcnow()
        audit.record(db, **_who(ctx), action="pairing_code.canceled", target_type="pairing_code", target_id=c.id, user_key=c.user_key,
                     expires_at=_iso(c.expires_at), hint=c.hint)
        db.commit()
    return _code_json(c)


# ---- pairing (no token) ----------------------------------------------------------------------------------------------------------------------

def _pair_throttles(request: Request) -> None:
    """Per address, then host-wide. FastAPI runs dependencies after it has parsed the body as JSON and before it validates it, so every
    request whose body is JSON counts, also one that then fails validation; a body that is not JSON is a 422 before this runs (it cannot
    try a code)."""
    THROTTLES["pair_ip"].check(request)
    if not THROTTLES["pair_all"].allow("all"):
        raise _too_many()


def _no_code() -> HTTPException:
    return _refuse(404, "invalid_code", "That code isn't valid. Ask your admin for a new one.")


@pair.post("/pair", status_code=201)
def pair_device(body: PairIn, background: BackgroundTasks, _throttled: None = Depends(_pair_throttles),
                make: gateway.Make = Depends(get_gateways)) -> Dict[str, Any]:
    """A device pairs with an admin's code (docs/A1-PLAN.md §7.3): the code, the device's key and its proof (the pair string, signed). Every
    failure is the same 404, so nothing tells a guesser whether a code exists, was used, expired, or its line is not ready."""
    code = devices.normalize_code(body.code)
    if code is None:
        raise _no_code()
    key, spki = devices.parse_public_key(body.public_key)
    sha = devices.key_sha256(spki)
    now = utcnow()
    with SystemSession() as s:
        row = s.execute(select(PairingCode).where(PairingCode.code_mac.in_(devices.code_macs(code))).with_for_update()).scalar_one_or_none()
        if row is None or row.used_at is not None or row.canceled_at is not None or row.expires_at <= now:
            raise _no_code()
        _line_lock(s, row.phone_system_id, row.user_key)
        pub = _published(s, row.tenant_id)
        if pub is None or pub.ps.id != row.phone_system_id:              # the phone system the code was made for is gone
            log.info("pairing code %s refused: no_phone_system", row.id)
            raise _no_code()
        user, line = _line(pub, row.user_key)
        count, in_use = _line_facts(s, pub, row.user_key, sha)
        refusal = devices.may_enroll(devices.Enrollment(
            active=s.get(Tenant, row.tenant_id).status == "active", linked=True, line=line, site_reached=True, active_devices=count,
            key_in_use=in_use, proof_valid=devices.verify(key, devices.pair_string(code, sha, body.proof.t).encode(), body.proof.sig),
            proof_fresh=devices.fresh(body.proof.t, time.time())))
        if refusal:
            log.info("pairing code %s refused: %s", row.id, refusal)          # for Photon staff: the code's id, never the code
            raise _no_code()
        d = AppDevice(id=uuid.uuid4(), tenant_id=row.tenant_id, phone_system_id=row.phone_system_id, user_key=row.user_key,
                      site_id=uuid.UUID(user.site), person_id=None, enrolled_via="pairing", pairing_code_id=row.id, public_key=body.public_key,
                      key_sha256=sha, key_alg=body.key_alg, platform=body.platform, model=body.model, app_version=body.app_version, label=body.label)
        _wake(d, body.push)
        s.add(d)
        row.used_at, row.used_by_device_id = now, d.id
        try:
            s.flush()
        except IntegrityError:      # the same key enrolled elsewhere a moment ago
            s.rollback()
            raise _no_code()
        audit.record(s, actor_id=None, actor_label="paired device", actor_source="device", action="device.paired", tenant_id=row.tenant_id,
                     target_type="app_device", target_id=d.id, user_key=row.user_key, platform=body.platform, pairing_code_id=row.id, **_woken(d))
        gateway.bump(s, row.phone_system_id)
        s.commit()
        _take_push(background, make, d.id, body.push)
        _keep_notice(d, body.emergency_notice)
        _push_soon(background, make, row.phone_system_id, marked=True)
        return {"device_id": str(d.id), "tenant_id": str(row.tenant_id), "gateway_url": _device_url(pub),
                "line": {"user": row.user_key, "extension": user.extension, "name": user.name}}


# ---- a device's own push token (no bearer) ---------------------------------------------------------------------------------------------------

class SelfPushIn(BaseModel):
    device_id: uuid.UUID
    push: PushIn
    proof: Proof


def _push_throttles(request: Request) -> None:
    """Per address, then host-wide, before the body is read for anything but its JSON (as _pair_throttles)."""
    THROTTLES["push_ip"].check(request)
    if not THROTTLES["push_all"].allow("all"):
        raise _too_many()


# Why a device's own push registration is refused: status, code, plain sentence. A device that is not there (or is signed out) and a signature that does not
# hold are one answer, a plain 404: nothing tells a stranger whether a device id exists.
NOT_FOUND = ("unknown_device", "bad_proof")
STALE = "The device's clock is more than five minutes off, or the request is older than one already accepted. Try again."
PUSH_REFUSALS: Dict[str, Tuple[int, str, str]] = {
    "stale_proof": (422, "stale_proof", STALE),
    "replayed_proof": (422, "stale_proof", STALE),
    "bad_push": (422, "bad_push", "That push registration isn't one this server takes."),
    "push_platform": (422, "push_platform", "This device can't be woken by that kind of push."),
}


@pair.post("/self/push")
def set_own_push(body: SelfPushIn, background: BackgroundTasks, _throttled: None = Depends(_push_throttles),
                 make: gateway.Make = Depends(get_gateways)) -> Dict[str, Any]:
    """A device sets its own push token (FCM rotates it now and then; the app sends the new one when it gets it). Authenticated by the device
    key alone: the proof is the push string (`photonvox-push.v1`, the device id, the kind, the token's SHA-256 and a time), signed with the key
    the device enrolled with, fresh within five minutes and later than any push proof accepted before. 200 `{}`; the token itself is never
    answered, logged or audited. A signed-out device is a 404, like one that never was."""
    with SystemSession() as s:
        d = s.execute(select(AppDevice).where(AppDevice.id == body.device_id, AppDevice.revoked_at.is_(None)).with_for_update()).scalar_one_or_none()
        key = devices.parse_public_key(d.public_key)[0] if d is not None else None
        message = devices.push_string(str(body.device_id), body.push.kind, devices.token_sha256(body.push.token), body.proof.t).encode()
        refusal = devices.may_push(devices.PushUpdate(
            active=d is not None, proof_valid=key is not None and devices.verify(key, message, body.proof.sig),
            proof_fresh=devices.fresh(body.proof.t, time.time()), proof_newer=d is not None and body.proof.t > d.push_proof_t,
            refusal=devices.push_refusal(d.platform, body.push.kind, body.push.token) if d is not None else None))
        if refusal in NOT_FOUND:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Not found")
        if refusal:
            log.info("push registration of device %s refused: %s", body.device_id, refusal)
            raise _refuse(*PUSH_REFUSALS[refusal])
        # Counted only for a request that held (a stranger who knows a device id cannot use up its allowance).
        if not THROTTLES["push_device"].allow(str(body.device_id)):
            raise _too_many()
        changed = d.wake != body.push.kind or _sealed_token(d) != body.push.token
        d.push_proof_t = body.proof.t
        if changed:
            _wake(d, body.push)
            audit.record(s, actor_id=None, actor_label="device", actor_source="device", action="device.push_updated", tenant_id=d.tenant_id,
                         target_type="app_device", target_id=d.id, user_key=d.user_key, kind=body.push.kind)
            gateway.bump(s, d.phone_system_id)
        d.push_token_sha256 = devices.token_sha256(body.push.token)          # (also for the same token, set before there was a hash)
        s.commit()
        _take_push(background, make, d.id, body.push)
        if changed:
            _push_soon(background, make, d.phone_system_id, marked=True)
        return {}


class SelfSignOutIn(BaseModel):
    device_id: uuid.UUID
    proof: Proof


@pair.post("/self/sign-out")
def sign_out_self(body: SelfSignOutIn, background: BackgroundTasks, _throttled: None = Depends(_push_throttles),
                  make: gateway.Make = Depends(get_gateways)) -> Dict[str, Any]:
    """The person signed out on the device itself (December audit APP-4: the phone erased its key and told nobody, so calls kept waking it).
    Authenticated by the device key alone, like `self/push`: the proof is the sign-out string (`photonvox-sign-out.v1`, the device id, a time),
    signed with the key the device enrolled with, fresh within five minutes. It ends this one device's registration and its push token, as
    `DELETE /me/devices/{id}` does, and nothing else. Sending it again changes nothing: a device already signed out is a 404, like one that
    never was and like a signature that does not hold (nothing tells a stranger whether a device id exists)."""
    with SystemSession() as s:
        d = s.execute(select(AppDevice).where(AppDevice.id == body.device_id, AppDevice.revoked_at.is_(None)).with_for_update()).scalar_one_or_none()
        message = devices.sign_out_string(str(body.device_id), body.proof.t).encode()
        if d is None or not devices.verify(devices.parse_public_key(d.public_key)[0], message, body.proof.sig):
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Not found")
        if not devices.fresh(body.proof.t, time.time()):
            raise _refuse(*PUSH_REFUSALS["stale_proof"])
        _revoke(d, "signed_out", "the device")
        _no_push(d)
        audit.record(s, actor_id=None, actor_label="device", actor_source="device", action="device.signed_out", tenant_id=d.tenant_id,
                     target_type="app_device", target_id=d.id, user_key=d.user_key)
        gateway.bump(s, d.phone_system_id)
        s.commit()
        _push_soon(background, make, d.phone_system_id, marked=True)
        return {}


class SelfReportIn(BaseModel):
    device_id: uuid.UUID
    report: str = Field(repr=False)
    proof: Proof


@pair.post("/self/report")
def report_self(body: SelfReportIn, _throttled: None = Depends(_push_throttles)) -> Dict[str, Any]:
    """What a phone tells about itself (December audit APP-2, APP-5, APP-7; contract/calling/v1 README): the 911 notice its person confirmed, that 911
    was dialed in the app, and what keeps the phone from ringing. Authenticated by the device key alone, like `self/push`: the proof signs the SHA-256
    of the report's text. Kept once per event id, so a report sent again changes nothing. Answers the address a 911 call from this line sends (none
    without a validated one) and whether the gateway can wake the phone. 413 and 400 are for what would never be taken; the app drops those events."""
    if len(body.report) > devices.REPORT_MAX:
        raise _refuse(413, "too_large", f"A report has at most {devices.REPORT_MAX} characters.")
    now = utcnow()
    with SystemSession() as s:
        d = s.execute(select(AppDevice).where(AppDevice.id == body.device_id, AppDevice.revoked_at.is_(None)).with_for_update()).scalar_one_or_none()
        message = devices.report_string(str(body.device_id), body.report, body.proof.t).encode()
        if d is None or not devices.verify(devices.parse_public_key(d.public_key)[0], message, body.proof.sig):
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Not found")
        if not devices.fresh(body.proof.t, time.time()):
            raise _refuse(*PUSH_REFUSALS["stale_proof"])
        # Counted only for a report that held, as a push registration is.
        if not THROTTLES["report_device"].allow(str(body.device_id)):
            raise _too_many()
        try:
            report = devices.read_report(body.report, now)
        except devices.BadReport as e:
            raise _refuse(400, "bad_report", str(e)[0].upper() + str(e)[1:] + ".")
        if report.app_version:
            d.app_version = report.app_version
        d.last_seen_at = now                       # it is there: a phone that rings by push may connect to the gateway only for a call
        if report.ring is not None and (d.ring_checked_at is None or report.ring[0] >= d.ring_checked_at):
            d.ring_checked_at, d.ring_problems = report.ring[0], list(report.ring[1])
        _keep(s, d, report.events, now)
        s.commit()
        return {"emergency_address": _emergency_address(s, d), "wake": "fcm" if d.wake == "fcm" and d.unwakeable_at is None else "none"}


def _keep(s: Session, d: AppDevice, events: Iterable[devices.Event], now: datetime) -> None:
    """Each event once per (device, id), with whose device it was. (Inside a report the same id twice is the first one.) At most EVENTS_A_DAY for one
    device: a phone reports a handful in a year, and nothing deletes them, so one gone wrong must not fill the table or Photon's inbox."""
    events = list(events)
    room = 0 if not events else EVENTS_A_DAY - s.execute(select(func.count()).select_from(AppDeviceEvent).where(
        AppDeviceEvent.device_id == d.id, AppDeviceEvent.received_at > now - timedelta(days=1))).scalar_one()
    if room < len(events):
        log.warning("device %s reported more than %d events in a day: the rest is not kept", d.id, EVENTS_A_DAY)
    for e in events[:max(room, 0)]:
        s.execute(pg_insert(AppDeviceEvent).values(
            device_id=d.id, event_id=e.id, tenant_id=d.tenant_id, person_id=d.person_id, user_key=d.user_key, platform=d.platform,
            app_version=d.app_version, type=e.type, data=e.data, at=e.at, received_at=now).on_conflict_do_nothing(index_elements=["device_id", "event_id"]))


def _keep_notice(d: AppDevice, version: Optional[str]) -> None:
    """The 911 notice confirmed with an enrollment, kept like the one a phone reports."""
    if version is not None:
        now = utcnow()
        with SystemSession() as s:
            _keep(s, d, [devices.Event("enrolled", "emergency_notice", now, {"version": version})], now)
            s.commit()


def _emergency_address(s: Session, d: AppDevice) -> Optional[str]:
    """What a 911 call from the device's line sends: the validated address of its user's site, on the published phone system."""
    pub = _published(s, d.tenant_id)
    user = pub.doc.users.get(d.user_key) if pub is not None and pub.doc is not None and pub.ps.id == d.phone_system_id else None
    if user is None:
        return None
    loc = s.execute(select(EmergencyLocation).where(EmergencyLocation.site_id == uuid.UUID(user.site), EmergencyLocation.status == "validated",
                                                    EmergencyLocation.key == pub.doc.sites[user.site].emergency_location)).scalar_one_or_none()
    return address_line(loc.address) if loc is not None else None


def _sealed_token(d: AppDevice) -> Optional[str]:
    """The token a device holds now, or None when it has none or it no longer opens (then any token is a change)."""
    try:
        return crypto.unseal(d.push_token_sealed) if d.push_token_sealed else None
    except Exception:  # noqa: BLE001 - the sealed value is never named
        return None
