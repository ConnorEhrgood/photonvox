"""Yealink phones behind the provider interface (docs/YEALINK.md; app/phones/provider.py). CRITICAL module (100% branch coverage): it decides whose line a
phone's file holds, and that a removed phone's password dies.

PhotonVox keeps no copy of a phone's settings anywhere: a file is written at the moment its phone asks for it (app/yealink/deliver.py), from the published
phone system as it is then. So a renamed user, a changed extension or a new password reaches the phone the next time it looks: every night, and whenever it
starts. Adding a phone therefore only makes its address:
  published  a new user's extension is on the engine
  account    the extension's password can be read (asked now, while somebody is looking, not in the night when the phone asks)
  device     the phone's own address, name and password exist
and then, if somebody confirmed that it may be, the phone is entered at Yealink's redirect service, so that a phone that has never been anywhere finds its
address by itself. That never holds up or fails the adding: there are other ways to tell a phone its address, and a service that didn't answer is asked again
(`look`).

Removing one, each step recorded and safe to run again:
  files_closed      first of all: from here on the phone's address gives it nothing but the file that clears it
  user_unpublished  (with the user only) as for every phone
  credential_done   the password it holds stops working (app/phones/retire.py, the same rules as for a Grandstream phone)
  redirect_removed  Yealink's redirect service forgets it, so that whoever has the phone next can use it
  records           (with the user only) the stored password and PIN are dropped
Nothing here can reset the phone itself: it clears its own line when it next looks for settings.
"""
from __future__ import annotations

import logging
import time
import uuid
from datetime import datetime
from typing import Any, Callable, Dict, List, Optional, Sequence, Set
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from app import audit, crypto
from app.buttons import rules as button_rules, service as phone_buttons
from app.buttons.rules import Key
from app.engine import service
from app.models import Enrollment, PbxInstance, Phone, PhoneSystem, Site, YealinkConnection, YealinkDevice, utcnow
from app.phones import enroll, retire, rules
from app.phones.provider import YEALINK
from app.yealink import access, catalog, files, rps
from app.yealink import buttons as layout

log = logging.getLogger("photonvox.phones")
NIGHT = range(1, 5)             # the hours, at the phone's site, in which it may be told to load newer firmware: it is out of order for some minutes, 911 included
OFF = "Yealink phones are not switched on here yet. Ask Photon."
# What the page says of the redirect service (`phone.provision.rps`).
RPS_WORDS = {
    "registered": "Yealink's redirect service sends this phone here when it is new, or after a factory reset. Some older phones then ask for a PIN on their screen: ask "
                  "Photon for it.",
    "waiting": "Yealink's redirect service did not answer. PhotonVox tries again by itself.",
    "no_account": "Photon has no account at Yealink's redirect service yet, so the phone has to be told its address.",
    "no_serial": "Add its serial number to enter it at Yealink's redirect service. Until then the phone has to be told its address.",
    "not_confirmed": "It is not entered at Yealink's redirect service, because nobody confirmed that it may be. Until then the phone has to be told its address.",
}
RESET_WORDS = {
    "clears_itself": "The phone clears its line the next time it looks for settings: at night, or at once when it is restarted. If it leaves the building before that, "
                     "reset it by hand.",
    "never_here": "The phone never fetched its settings from PhotonVox, so there is nothing of ours on it.",
}


def note(phone: Phone, **facts: Any) -> None:
    """What may be shown of the phone's files, on the phone's own row (`phone.provision`)."""
    phone.provision = {**(phone.provision or {}), **facts}


# ---- what goes into a phone's file ----

def buttons_of(db: Session, phone: Phone, model: str) -> Sequence[Key]:
    """What somebody confirmed for this phone on the page for phone buttons (docs/PHONE-BUTTONS.md), and nothing newer; none but its own line when nobody did.
    **Buttons never keep a phone from its line:** what its file couldn't hold (they were looked at before, so this is for what changes later) is left out, all of
    it, and the page says so."""
    keys = phone_buttons.keys_for(db, phone)
    try:
        button_rules.guard(keys)
        layout.lines(catalog.of(model), keys)       # type: ignore[arg-type]
    except ValueError as err:                       # (ButtonError is one)
        log.error("phone %s gets its settings without its buttons: %s", phone.id, err)
        phone_buttons.spoiled(db, phone)
        return ()
    return keys


def firmware_for(db: Session, has: str, timezone: str, now: datetime) -> str:
    """The address of newer firmware to load now, or "": only what staff chose for the phone's family (`manage yealink firmware`), only when it is newer than
    what the phone says it has, and only at night where the phone is."""
    row = db.get(YealinkConnection, "default")
    chosen = (row.firmware if row is not None else {}).get(has.partition(".")[0])
    if not chosen or not catalog.newer(chosen["version"], has):
        return ""
    return chosen["url"] if now.astimezone(ZoneInfo(timezone)).hour in NIGHT else ""


def _published_user(db: Session, ps: PhoneSystem, phone: Phone) -> Any:
    """The phone's user as the published phone system has them now, or None. Their extension may have changed since the phone was added: the phone's own record
    of it follows, because what is registered, and which password dies with the phone, go by it."""
    doc = enroll._published_doc(db, ps)
    user = doc.users.get(phone.user_key) if doc is not None and phone.user_key else None
    if user is not None and phone.extension != user.extension:
        phone.extension = user.extension
    return user


def nobodys(db: Session, phone: Phone) -> bool:
    """Whether the phone would have no line now: nobody was chosen for it, or its person is not in the published phone system."""
    return _published_user(db, db.get(PhoneSystem, phone.phone_system_id), phone) is None


def password_of(db: Session, ps: PhoneSystem, extension: str, connect: service.Connect) -> str:
    """The extension's password, as for a Grandstream phone. StepFailed when it can't be read, in words of this phone and not of GDMS."""
    try:
        return enroll.sip_password(db, ps, extension, connect)
    except enroll.StepFailed as err:
        raise enroll.StepFailed(err.code, err.message.replace("set up a GDMS account for it", "set up a phone on it"), err.retry) from None


def facts(db: Session, phone: Phone, device: YealinkDevice, agent: catalog.Agent, connect: service.Connect, now: datetime) -> files.Phone:
    """Everything the phone's own file says, as it is now. A phone without a user, or whose user left the phone system, gets no line. StepFailed when the
    extension's password can't be read (the engine doesn't answer): the phone then keeps the settings it has."""
    ps = db.get(PhoneSystem, phone.phone_system_id)
    user = _published_user(db, ps, phone)
    timezone = db.get(Site, phone.site_id).timezone
    line = None
    if user is not None:
        sip = db.get(PbxInstance, ps.instance_id).sip_access or {}
        line = files.Line(extension=user.extension, name=user.name, password=password_of(db, ps, user.extension, connect), server=ps.domain_name,
                          port=int(sip.get("port") or 5060), transport=str(sip.get("transport") or "udp"), proxy=str(sip.get("outbound_proxy") or ""),
                          voicemail=user.voicemail)
    return files.Phone(mac=phone.mac, home=access.home(device), admin_password=crypto.unseal(device.admin_password_sealed), model=agent.model or phone.model,
                       timezone=timezone, line=line, buttons=buttons_of(db, phone, agent.model or phone.model), firmware_url=firmware_for(db, agent.firmware, timezone, now))


# ---- the redirect service ----

ASK_AGAIN_S = 120                       # when Yealink's service didn't answer, nobody asks it for this long: the worker has one thread, and every phone's status is on it
_silent = {"until": 0.0}


def register(db: Session, phone: Phone) -> None:
    """The phone entered at Yealink's redirect service, or why not, noted on the phone. Only when somebody confirmed that it may be (`rps_ok`): entering a phone
    there can take it away from the provider that has it now (app/yealink/rps.py). **Never raises**, whatever that service answers: nothing depends on it, and
    the round that calls this is the one that looks after everybody's phones, Grandstream's too."""
    device = access.make_device(db, phone)
    if not access.on() or device.closed_at is not None:         # no address to give, or none any more
        return
    try:
        client = rps.client(db)
        state = "no_account" if client is None else "not_confirmed" if not (phone.provision or {}).get("rps_ok") else "no_serial" if not phone.serial else ""
        if state:
            return note(phone, rps=state, rps_words=RPS_WORDS[state])
        if time.monotonic() < _silent["until"]:
            return note(phone, rps="waiting", rps_words=RPS_WORDS["waiting"])
        home = access.home(device)
        client.add(phone.mac, phone.serial, home.url, home.username, home.password, "PhotonVox")          # type: ignore[union-attr]
        note(phone, rps="registered", rps_words=RPS_WORDS["registered"], rps_held=True)
        _answered(db, "")
    except rps.RpsError as err:
        log.warning("phone %s: Yealink %s (%s)", phone.id, err.code, "transient" if err.transient else "refused")
        note(phone, rps="waiting" if err.transient else "refused", rps_words=RPS_WORDS["waiting"] if err.transient else err.advice())
        _answered(db, err.advice() if err.transient or err.code in ("900401", "900403") else "")
    except Exception as err:  # noqa: BLE001 - an answer of a shape its reference doesn't show (never run against the real service)
        log.warning("phone %s: Yealink's answer could not be read (%s)", phone.id, type(err).__name__)
        note(phone, rps="waiting", rps_words=RPS_WORDS["waiting"])
        _answered(db, "Yealink's redirect service gave an answer PhotonVox can't read.")
    if phone.provision["rps"] == "waiting":
        _silent["until"] = time.monotonic() + ASK_AGAIN_S


def _answered(db: Session, problem: str) -> None:
    row = rps.connection(db)
    row.last_error = problem
    if not problem:
        row.last_ok_at = utcnow()


# ---- adding and removing (provider.Session) ----

class _Session:
    def add(self, db: Session, e: Enrollment, phone: Phone, connect: service.Connect) -> None:
        if not access.on():
            raise enroll.StepFailed("yealink_off", OFF)
        ps = db.get(PhoneSystem, phone.phone_system_id)

        def mark(step: str) -> None:
            e.steps = [*(s for s in e.steps or [] if s != step), step]
            db.commit()

        enroll._published(db, e, ps)
        mark("published")
        user = enroll._user(db, ps, phone)
        if user is not None:
            password_of(db, ps, user.extension, connect)
            phone.extension = user.extension
            mark("account")
        access.make_device(db, phone)
        mark("device")
        phone.state, phone.error_code, phone.error, phone.status_due_at = "ready", "", "", utcnow()
        e.state = "done"
        audit.record(db, actor_id=phone.created_by, actor_label=phone.created_by_label or "PhotonVox", actor_source="direct", action="phone.enrolled",
                     tenant_id=phone.tenant_id, target_type="phone", target_id=phone.id, mac=phone.mac, site=phone.site_id, user=phone.user_key, vendor=YEALINK)
        db.commit()                 # the phone is ready whatever Yealink's service says next
        register(db, phone)

    def remove(self, db: Session, e: Enrollment, phone: Phone, connect: service.Connect, renew: Callable[[], None], slice_s: Optional[float]) -> None:
        _inherit(db, e, phone)
        done: List[str] = list(e.steps or [])

        def mark(step: str) -> None:
            done.append(step)
            e.steps = list(done)
            db.commit()

        ps = db.get(PhoneSystem, phone.phone_system_id)
        _published_user(db, ps, phone)
        enroll.check_with_user(db, e, ps, phone, connect, begun="files_closed" in done)
        leave = retire.leaving(db, ps, phone, bool(e.with_user), enroll._published_doc(db, ps) if "user_unpublished" not in done else None)
        who_id, who_label, who_source = enroll._requester(e, phone)
        who = {"actor_id": who_id, "actor_label": who_label, "actor_source": who_source}
        extension, user_key = phone.extension, phone.user_key
        if "files_closed" not in done:              # before the password changes: the phone must not be handed the new one
            device = db.get(YealinkDevice, phone.id)
            if device is not None:
                access.close_device(device)
            here = device is not None and device.first_fetch_at is not None
            e.result = {**(e.result or {}), "reset": {"code": "clears_itself" if here else "never_here"}}
            mark("files_closed")
        if e.with_user and "user_unpublished" not in done:
            enroll._unpublish_user(db, e, ps, phone, connect)
            mark("user_unpublished")
        if "credential_done" not in done:
            retire.credential(db, e, ps, phone, None, connect, leave, mark, who)
        # The rest changes nothing when it is done again, so it is never skipped.
        entered = (phone.provision or {}).get("rps_held") or (phone.provision or {}).get("rps") == "waiting"      # held: whatever a later try came to
        client = rps.client(db) if entered else None
        if client is not None:
            client.delete(phone.mac)                # ProviderError: tried again like any step; everything that matters is done
        mark("redirect_removed")
        if e.with_user:
            enroll.drop_secrets(db, ps, extension)
            mark("records")
        e.state = "done"
        phone.state, phone.removed_at, phone.error_code, phone.error = "removed", utcnow(), "", ""
        audit.record(db, **who, action="phone.removed", tenant_id=phone.tenant_id, target_type="phone", target_id=phone.id, mac=phone.mac, vendor=YEALINK,
                     password=e.result["credential"]["code"])
        if e.with_user:
            audit.record(db, **who, action="phone.user_removed", tenant_id=phone.tenant_id, target_type="phone", target_id=phone.id, user=user_key,
                         extension=extension)

    def worked(self, now: datetime) -> None:
        """Nothing to note: the redirect service's own answers are noted where they are asked for (`_answered`)."""


def _inherit(db: Session, e: Enrollment, phone: Phone) -> None:
    """Remove pressed again after one that stopped: what it already did isn't done twice. A password it changed stays changed, whoever was added to the
    extension since (retire.inherit has the same rule for GDMS)."""
    if e.steps:
        return
    last = db.execute(select(Enrollment).where(Enrollment.phone_id == phone.id, Enrollment.kind == "remove", Enrollment.id != e.id, Enrollment.state == "failed")
                      .order_by(Enrollment.created_at.desc())).scalars().first()
    if last is None or "files_closed" not in (last.steps or []):
        return
    before, result = last.steps, last.result or {}
    keep = ["files_closed"] + (["credential_done"] if (result.get("credential") or {}).get("code") == "rotated" else [])
    e.steps = [s for s in before if s in keep]
    e.result = {**(e.result or {}), **{k: result[k] for k in ("reset", "credential") if k == "reset" or "credential_done" in keep}}
    db.commit()


def words(result: Dict[str, Any]) -> Dict[str, Dict[str, str]]:
    """What a removal came to, in sentences (retire.words for a Grandstream phone): `reset`, the phone's memory, and `credential`, its password."""
    out: Dict[str, Dict[str, str]] = {}
    if result.get("reset"):
        out["reset"] = {"code": result["reset"]["code"], "text": RESET_WORDS[result["reset"]["code"]]}
    if result.get("credential"):
        c = result["credential"]
        out["credential"] = {"code": c["code"], "text": rules.credential_words(c["code"], int(c.get("others") or 0))}
    return out


class _Files:
    """Yealink's phones: PhotonVox itself holds their settings (provider.Provider)."""
    vendor = YEALINK

    def open(self, db: Session, client_factory: Any) -> _Session:
        return _Session()

    def look(self, db: Session, phones: Sequence[Phone], shared: Set[Any], now: datetime, client_factory: Any) -> Dict[uuid.UUID, bool]:
        """A phone says nothing between two looks for settings, so there is nothing to ask: whether it works is the engine's word alone. A phone Yealink's
        service didn't answer for is entered again here. On a shared extension, a phone that never fetched its settings is certainly not the one on the line."""
        for p in phones:
            p.gdms_checked_at, p.status_due_at = now, None
            if (p.provision or {}).get("rps") == "waiting":
                register(db, p)
        return {p.id: p.online_at is not None for p in phones}


FILES = _Files()
