"""What PhotonVox answers a phone that asks for its settings (docs/YEALINK.md, section 3). CRITICAL module (100% branch coverage): the one place a phone's
SIP password leaves PhotonVox for a Yealink phone.

An answer is a file, or one of these, and the phone goes on with the settings it has for each of them:
- **404** for everything that isn't there *for this caller*: an address nobody has (or that is closed, or over), another phone's file, a name we don't serve, a
  phone of an organization that is gone. They all read the same, so nothing can be learned by trying.
- **401** at an address that exists, without its name and password. A phone always asks once without them; then it shows them.
- **503** when the file can't be written now: the phone is still being added, or the engine that holds the password doesn't answer.

Which file a phone's own address gives:
- its settings, while the phone is in use;
- the file that clears it, from the moment its removal begins, until it has fetched it once (30 days at most); then the address is gone;
- for a removed phone that was added again in the same organization: where its new files are.
A site's move address gives one thing only, once: where a phone's own files are, to a phone that was added at that site and has not been here yet.

Written down of every fetch: when, from which address (for staff, never on a page), the model and firmware the phone says it has. The audit log gets the
first one, one from another address than the last, the hand-over, and refusals (once an hour for a phone at most, or somebody could fill the log).
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Dict, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from app import audit
from app.engine import service
from app.models import Phone, Tenant, YealinkDevice, YealinkMove
from app.phones import enroll, yealink
from app.phones.provider import YEALINK
from app.yealink import access, catalog, files
from app.yealink.buttons import ButtonError

log = logging.getLogger("photonvox.yealink")
CLEARS_FOR = timedelta(days=30)
ONCE_MORE = timedelta(minutes=10)       # a phone that didn't get the whole file asks again within seconds: "once" lasts this long
REFUSALS_EVERY = timedelta(hours=1)
RETRY_AFTER_S = 60


@dataclass(frozen=True)
class Asked:
    """One request of a phone (or of somebody who says so)."""
    token: str
    name: str                           # the file
    authorization: str = ""
    agent: str = ""
    address: str = ""                   # where from


@dataclass(frozen=True)
class Answer:
    status: int
    body: str = ""
    headers: Dict[str, str] = field(default_factory=dict)


NOT_HERE = Answer(404, "Not found")
WHO = Answer(401, "Not signed in", {"WWW-Authenticate": access.REALM})
LATER = Answer(503, "Not now", {"Retry-After": str(RETRY_AFTER_S)})


def _record(db: Session, phone: Phone, action: str, **detail: object) -> None:
    audit.record(db, actor_id=None, actor_label="the phone", actor_source="direct", action=action, tenant_id=phone.tenant_id, target_type="phone",
                 target_id=phone.id, mac=phone.mac, **detail)


def _refused(db: Session, device: YealinkDevice, phone: Phone, why: str, now: datetime) -> None:
    if device.refused_at is None or device.refused_at <= now - REFUSALS_EVERY:
        device.refused_at = now
        _record(db, phone, "phone.files_refused", why=why)


def answer(db: Session, asked: Asked, now: datetime, connect: service.Connect = service.connect) -> Answer:
    """The answer to one request; what it changes is committed here."""
    out = _answer(db, asked, now, connect)
    db.commit()
    return out


def _answer(db: Session, asked: Asked, now: datetime, connect: service.Connect) -> Answer:
    door = access.find(db, asked.token, now)
    if door is None:
        return NOT_HERE
    shown = access.presented(asked.authorization)
    if isinstance(door, YealinkMove):
        return _move(db, door, asked, now) if access.allowed(door, shown) else WHO
    phone = db.get(Phone, door.phone_id)
    if phone is None:                               # (its row was deleted by a downgrade and an upgrade again: nobody's)
        return NOT_HERE
    if not access.allowed(door, shown):
        if shown is not None:
            _refused(db, door, phone, "password", now)
        return WHO
    wanted, agent = files.asked_for(asked.name), catalog.read_agent(asked.agent)
    if wanted is None or wanted[0] != phone.mac or agent.mac not in ("", phone.mac):
        if wanted is not None:                      # (a phone asks for files of other names too, and is told there are none)
            _refused(db, door, phone, "another phone", now)
        return NOT_HERE
    tenant = db.get(Tenant, phone.tenant_id)
    if tenant is None or tenant.status == "removed":
        return NOT_HERE
    if door.closed_at is not None or phone.state in ("removing", "removed"):
        return _leaving(db, door, phone, wanted[1], now)
    if phone.state != "ready":
        return LATER
    if wanted[1] == "boot":
        return Answer(200, files.boot(phone.mac))
    try:
        body = files.settings(yealink.facts(db, phone, door, agent, connect, now), now)
    except (enroll.StepFailed, files.FileError, ButtonError) as err:
        log.warning("phone %s: its settings can't be written now (%s)", phone.id, type(err).__name__ if isinstance(err, enroll.StepFailed) else err)
        return LATER
    _fetched(db, door, phone, agent, asked.address, now)
    return Answer(200, body)


def _fetched(db: Session, device: YealinkDevice, phone: Phone, agent: catalog.Agent, address: str, now: datetime) -> None:
    """The phone has its settings: what that says of it."""
    if device.first_fetch_at is None:
        device.first_fetch_at = now
        _record(db, phone, "phone.files_first", model=agent.model, firmware=agent.firmware)
    elif device.last_address != address:
        _record(db, phone, "phone.files_new_address", model=agent.model, firmware=agent.firmware)
    device.last_fetch_at, device.last_address = now, address[:64]
    if phone.online_at is None:
        phone.online_at = now
    phone.status_due_at = now                       # its registration is looked at right away
    phone.model = agent.model or phone.model
    yealink.note(phone, first_at=device.first_fetch_at.isoformat(), last_at=now.isoformat(), firmware=agent.firmware or (phone.provision or {}).get("firmware", ""))


def _home_again(db: Session, phone: Phone) -> Optional[YealinkDevice]:
    """The same phone, added again in the same organization: its new address."""
    return db.execute(select(YealinkDevice).join(Phone, Phone.id == YealinkDevice.phone_id)
                      .where(Phone.mac == phone.mac, Phone.tenant_id == phone.tenant_id, Phone.vendor == YEALINK, Phone.id != phone.id, Phone.state == "ready",
                             YealinkDevice.closed_at.is_(None))).scalar_one_or_none()


def _leaving(db: Session, device: YealinkDevice, phone: Phone, kind: str, now: datetime) -> Answer:
    since = device.closed_at or phone.removed_at or now
    if now - since > CLEARS_FOR or (device.cleared_at is not None and now - device.cleared_at > ONCE_MORE):
        return NOT_HERE
    again = _home_again(db, phone)
    if kind == "boot":
        return Answer(200, files.boot(phone.mac, overwrite=again is None))
    if again is not None:
        _record(db, phone, "phone.files_sent_on")
        return Answer(200, files.handover(access.home(again)))
    if device.closed_at is not None and device.cleared_at is None:      # (a removal that is only just beginning hasn't closed it yet)
        device.cleared_at = now
        _record(db, phone, "phone.files_cleared")
    return Answer(200, files.cleared())


def _move(db: Session, move: YealinkMove, asked: Asked, now: datetime) -> Answer:
    wanted, agent = files.asked_for(asked.name), catalog.read_agent(asked.agent)
    if wanted is None or agent.mac not in ("", wanted[0]):
        return NOT_HERE
    row = db.execute(select(Phone, YealinkDevice).join(YealinkDevice, YealinkDevice.phone_id == Phone.id)
                     .where(Phone.mac == wanted[0], Phone.tenant_id == move.tenant_id, Phone.site_id == move.site_id, Phone.vendor == YEALINK,
                            Phone.state == "ready", YealinkDevice.closed_at.is_(None))).first()
    if row is None:
        return NOT_HERE
    phone, device = row
    if device.first_fetch_at is not None or (device.handed_at is not None and device.handed_address != asked.address):
        _refused(db, device, phone, "already moved", now)       # it has its own address now; or the first who asked was somewhere else
        return NOT_HERE
    if wanted[1] == "boot":
        return Answer(200, files.boot(phone.mac, overwrite=False))
    if device.handed_at is None:
        device.handed_at, device.handed_address = now, asked.address[:64]
        _record(db, phone, "phone.files_handed_over")
    return Answer(200, files.handover(access.home(device)))
