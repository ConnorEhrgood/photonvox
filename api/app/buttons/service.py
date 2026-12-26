"""The buttons of one organization's phones: its layouts and their versions, what each phone would get, and the way there (docs/PHONE-BUTTONS.md, section 3).
CRITICAL module (100% branch coverage): nothing reaches a phone but what somebody confirmed for that phone.

- **Saving a layout changes no phone.** It adds a version (`button_layout`); the page then says which phones have something else.
- **`approve` is the only way to a phone.** It is one person's word for one phone, on exactly the keys they were shown (`digest`), and it is refused for a phone
  PhotonVox has never put buttons on unless they also say that what is on it now may go (`replace`). What they confirmed is kept (`phone_buttons.keys`) and that is what is sent, whatever
  is saved, renamed or published in the meantime. Two people who confirm the very same buttons at once send them once.
- **`run_one` takes it there**, straight after the request and then from the worker: not while the phone is offline, and not while it is on a call, because a phone may restart when its
  settings change and that would end the call. A phone that stays away for a week is given up on and says so.
- An organization without the page (PHONE_BUTTONS), and one that never opened it, has no rows here, and nothing here looks at its phones.

How a make of phone is reached is behind `Writer`. Grandstream's is app/buttons/grandstream.py. A make whose phones fetch their settings themselves (Yealink) needs none of `run_one`'s calls: its
files hold `keys_for(db, phone)`, which is what was confirmed and nothing else.
"""
from __future__ import annotations

import logging
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Callable, Dict, List, Mapping, Optional, Protocol, Sequence, Tuple

from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.buttons import grandstream, model, rules, shapes
from app.buttons.rules import Directory, Engine, Key, Person
from app.buttons.shapes import GRANDSTREAM, YEALINK, Shape
from app.config import settings
from app.document.model import PhoneSystem as Document
from app.gdms import credentials, errors
from app.gdms.errors import GdmsError
from app.models import ButtonLayout, ButtonSetting, Phone, PhoneButtons, PhoneSystem, PhoneSystemVersion, utcnow
from app.phones import enroll, retire, rules as phone_rules
from app.yealink import buttons as yealink_keys, catalog

log = logging.getLogger("photonvox.buttons")
LEASE = timedelta(minutes=3)                # a run holds its phone this long: longer than all its calls together
OFFLINE = timedelta(minutes=5)              # how soon a phone that was offline is looked at again
OFFLINE_FOR = timedelta(days=7)             # and how long until it is given up on
ON_CALL = timedelta(minutes=1)
LOOKS = (15, 30, 60, 120, 240, 435)         # seconds between the looks whether the phone has what it was sent: a quarter of an hour in all
MAX_TRIES = 8
AT_ONCE = 5                                 # phones handled straight after the request; the worker takes the rest
UPLOAD_LIMIT = 50023                        # GDMS's "upload limit": so many files at once are too many for it, so this one is tried again later
OPEN = ("waiting", "sent")
FETCHED_SINCE = timedelta(seconds=5)        # a phone that asked for its settings while somebody confirmed may have been given the ones before


class Refused(Exception):
    """Something isn't done, said in one sentence. `status`: the HTTP status for it."""

    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status, self.code = status, code


class Writer(Protocol):
    """How one make of phone is reached. Any of these may raise GdmsError (its `transient`: worth trying again)."""
    vendor: str

    def look(self, mac: str) -> Optional[Dict[str, Any]]: ...

    def on_call(self, mac: str) -> bool: ...

    def send(self, mac: str, shape: Shape, keys: Sequence[Key], engine: Engine, clear_modules: int) -> None: ...


def engine() -> Engine:
    can = settings.button_engine
    return Engine(pickup="pickup" in can, intercom="intercom" in can)


def vendor_of(phone: Phone) -> str:
    """The phone's make. Every phone is a Grandstream until feature/yealink's `phone.vendor` is merged."""
    return getattr(phone, "vendor", GRANDSTREAM)


# ---- the phone system, as buttons see it ----

@dataclass(frozen=True)
class System:
    """One organization's phone system, read once per request."""
    ps: PhoneSystem
    published: Optional[Document]           # what the phones run now
    draft: Document
    layouts: Mapping[Tuple[str, str], ButtonLayout]
    own_buttons: bool
    private: frozenset
    _parsed: Dict[Tuple[str, str], model.Layout] = field(default_factory=dict)      # five hundred phones share a few layouts

    def directory(self, reach: Optional[frozenset] = None) -> Directory:
        """Who and what a button can name: people and paging groups on the phones now, and those only in the draft (`live` false)."""
        people: Dict[str, Person] = {}
        groups: Dict[str, Person] = {}
        for doc, live in ((self.published, True), (self.draft, False)):
            if doc is not None:
                for key, u in doc.users.items():
                    people.setdefault(key, Person(u.name, u.extension, live))
                for key, g in doc.pages.items():
                    groups.setdefault(key, Person(g.name, g.extension, live))
        return Directory(people, groups, self.private, reach)

    def layout(self, scope: str, ref: str = "") -> model.Layout:
        at = (scope, ref)
        if at not in self._parsed:
            row = self.layouts.get(at)
            self._parsed[at] = model.parse(row.buttons) if row is not None else {}
        return self._parsed[at]

    def layers(self, phone: Phone) -> List[rules.Layer]:
        """The layouts of this phone, the one that wins last."""
        refs = (("org", ""), ("site", str(phone.site_id)), ("model", shapes.clean(model_of(phone))), ("person", phone.user_key or ""))
        return [(scope, self.layout(scope, ref)) for scope, ref in refs if (scope, ref) in self.layouts]


def model_of(phone: Phone) -> str:
    return phone.model or (phone.gdms or {}).get("model", "")


def load(db: Session, ps: PhoneSystem) -> System:
    published = None
    if ps.published_version is not None:
        row = db.execute(select(PhoneSystemVersion.document).where(PhoneSystemVersion.phone_system_id == ps.id, PhoneSystemVersion.number == ps.published_version)).scalar_one()
        published = Document.model_validate(row)
    newest = (select(ButtonLayout).where(ButtonLayout.phone_system_id == ps.id).distinct(ButtonLayout.scope, ButtonLayout.ref)
              .order_by(ButtonLayout.scope, ButtonLayout.ref, ButtonLayout.number.desc()))
    choice = db.get(ButtonSetting, ps.id)
    return System(ps, published, Document.model_validate(ps.draft or {"version": 1}), {(x.scope, x.ref): x for x in db.execute(newest).scalars()},
                  bool(choice is not None and choice.own_buttons), frozenset(choice.private_people if choice is not None else ()))


# ---- layouts ----

def save(db: Session, sys: System, scope: str, ref: str, base: int, layout: model.Layout, who: Mapping[str, Any], note: str = "") -> ButtonLayout:
    """A new version of one layout, or the version there is when nothing would change. `base`: the version the person started from (0: there was none); somebody else's newer
    one is never written over. Flushes; the caller commits."""
    row = sys.layouts.get((scope, ref))
    number = row.number if row is not None else 0
    if base != number:
        raise _changed()
    buttons = model.dump(layout)
    if row is not None and row.buttons == buttons:
        return row
    new = ButtonLayout(tenant_id=sys.ps.tenant_id, phone_system_id=sys.ps.id, scope=scope, ref=ref, number=number + 1, buttons=buttons, note=note[:200], created_by=who["actor_id"],
                       created_by_label=str(who["actor_label"])[:320])
    db.add(new)
    try:
        db.flush()
    except IntegrityError:                  # two people saved the same layout at the same moment: the second one is told
        db.rollback()
        raise _changed()
    return new


def _changed() -> Refused:
    return Refused(409, "changed", "Somebody else saved these buttons while you were working on them. Load them again to see what changed.")


def versions(db: Session, ps: PhoneSystem, scope: str, ref: str, limit: int = 50) -> List[ButtonLayout]:
    return list(db.execute(select(ButtonLayout).where(ButtonLayout.phone_system_id == ps.id, ButtonLayout.scope == scope, ButtonLayout.ref == ref)
                           .order_by(ButtonLayout.number.desc()).limit(limit)).scalars())


# ---- one phone ----

def refusal(phone: Phone, sys: System) -> Optional[Tuple[str, str]]:
    """Why no buttons can be put on this phone, as (code, sentence); None when they can."""
    lock = phone_rules.locked(bool(phone.adopted), retire.safety_line(phone, sys.published))
    if lock:
        return lock, phone_rules.SAFETY_LINE_SENTENCE if lock == "safety" else phone_rules.ADOPTED_SENTENCE
    if phone.state != "ready":
        return "not_ready", "This phone is being set up or removed. Wait until it is ready."
    if not phone.user_key:
        return "no_user", "Nobody uses this phone yet, so it has no line for its buttons."
    if sys.published is None or phone.user_key not in sys.published.users:
        return "no_line", "This phone's user is not on the phone system any more."
    if shapes.of(vendor_of(phone), model_of(phone)) is None:
        name = model_of(phone)
        return "unknown_model", (f"PhotonVox doesn't know the buttons of a {name} yet. Ask Photon." if name
                                 else "PhotonVox doesn't know yet which model this phone is. It finds out by itself, usually within a few minutes.")
    return None


@dataclass(frozen=True)
class Plan:
    """What a phone would get now."""
    shape: Shape
    result: rules.Result
    digest: str


def plan(phone: Phone, sys: System, who: Directory) -> Plan:
    """For a phone without a `refusal`. `who`: System.directory()."""
    shape = shapes.of(vendor_of(phone), model_of(phone))
    assert shape is not None and sys.published is not None
    r = rules.resolve(shape, sys.layers(phone), who, engine(), sys.published.calling)
    return Plan(shape, r, rules.digest(r.keys, engine()))


def keys_for(db: Session, phone: Phone) -> List[Key]:
    """The buttons somebody confirmed for this phone, whatever state they are in; none when nobody did, or when they took it back. For a make whose phones fetch their settings
    themselves: what goes into the phone's file is this and nothing newer."""
    row = db.get(PhoneButtons, phone.id)
    if row is None:
        return []
    theirs = row.state in ("sent", "done") or (row.state == "waiting" and settings.phone_buttons_for(phone.tenant_id))         # (switched off: what waits stays waiting)
    return _keys(row.keys if theirs else row.on_phone or [])


def spoiled(db: Session, phone: Phone) -> None:
    """The phone's file couldn't hold what was confirmed for it: it gets its line without them (app/phones/yealink.py `buttons_of`), and the page says so."""
    db.execute(update(PhoneButtons).where(PhoneButtons.phone_id == phone.id).values(state="failed", why="", detail=UNWRITABLE, next_try_at=None))


def unwritable(phone: Phone, keys: Sequence[Key]) -> str:
    """Why this make of phone can't be given these keys, in a sentence, or "". Asked before somebody's yes is taken: a Yealink whose file can't be written would have no line."""
    if vendor_of(phone) != YEALINK:
        return ""
    try:
        yealink_keys.lines(catalog.of(model_of(phone)), keys)       # type: ignore[arg-type]
    except yealink_keys.ButtonError as err:
        return str(err)
    return ""


def _fetched(phone: Phone, row: PhoneButtons) -> bool:
    """A phone that fetches its settings itself did so since these were confirmed: it has them. Noted on the row."""
    at = (phone.provision or {}).get("last_at") if vendor_of(phone) == YEALINK and row.state == "waiting" else None        # (yealink_device holds secrets: not the API's to read)
    if not at or datetime.fromisoformat(at) < row.approved_at + FETCHED_SINCE:
        return False
    row.state, row.why, row.detail, row.next_try_at, row.on_phone, row.on_phone_digest, row.done_at = "done", "", "", None, row.keys, row.digest, datetime.fromisoformat(at)
    return True


def _keys(stored: Sequence[Mapping[str, Any]]) -> List[Key]:
    return [Key(**k) for k in stored]


def approve(db: Session, phone: Phone, p: Plan, digest: str, replace: bool, who: Mapping[str, Any]) -> PhoneButtons:
    """One person's word that this phone gets these buttons. Refused when what they saw (`digest`) is not what the phone would get now, and for a phone whose buttons PhotonVox
    doesn't know, unless they said that those may go. Flushes; the caller commits and has the phone's row locked."""
    if digest != p.digest:
        raise Refused(409, "changed", "The buttons for this phone changed since you looked. Look at them again.")
    row = db.get(PhoneButtons, phone.id, with_for_update=True)
    if row is not None and row.digest == digest and (row.state == "waiting" or (row.state == "sent" and not row.why)):
        return row                      # somebody confirmed the very same a moment ago, and they are on their way
    if row is not None:
        _fetched(phone, row)
    known = row is not None and row.on_phone is not None
    if not known and not p.result.any:
        raise Refused(409, "nothing", "Nobody set a button for this phone yet.")
    if not known and not replace:
        raise Refused(409, "confirm", "PhotonVox doesn't know what is on this phone's buttons now. Confirm that they may be replaced.")
    if row is None:
        row = PhoneButtons(phone_id=phone.id, tenant_id=phone.tenant_id, phone_system_id=phone.phone_system_id, keys=[], digest="")
        db.add(row)
    now = utcnow()
    row.keys, row.digest, row.replaced_unknown = [k.stored() for k in p.result.keys], p.digest, not known
    row.approved_by, row.approved_by_label, row.approved_at = who["actor_id"], str(who["actor_label"])[:320], now
    row.state, row.why, row.detail, row.tries, row.next_try_at, row.sent_at = "waiting", "", "", 0, now, None
    db.flush()
    return row


def stop(db: Session, phone: Phone) -> PhoneButtons:
    """Take back what is not sent yet."""
    row = db.get(PhoneButtons, phone.id, with_for_update=True)
    if row is None or row.state != "waiting" or _fetched(phone, row):
        raise Refused(409, "not_waiting", "There is nothing waiting for this phone.")
    row.state, row.why, row.detail, row.next_try_at = "stopped", "", "", None
    db.flush()
    return row


UNWRITABLE = "One of these buttons can't be on a phone any more. Look at them, and put them on again."
WORDS = {
    ("waiting", ""): "Waiting to be sent.",
    ("waiting", "offline"): "Waiting: the phone is offline. It gets them when it is back.",
    ("waiting", "on_call"): "Waiting: the phone is on a call. It gets them when the call is over.",
    ("waiting", "service"): "Waiting: Grandstream's service isn't taking them just now. PhotonVox tries again by itself.",
    ("waiting", "next_look"): "Waiting: the phone looks for its settings at night, and whenever it starts.",
    ("sent", ""): "Sent. Waiting until the phone has them.",
    ("sent", "not_confirmed"): "Sent, but Grandstream hasn't said that the phone has them. Look at the phone.",
    ("done", ""): "On the phone.",
    ("stopped", ""): "Taken back before they were sent. The phone kept its buttons.",
}


def state_view(row: Optional[PhoneButtons], digest: str) -> Dict[str, Any]:
    """How a phone stands. `known`: PhotonVox put buttons on it before. `differs`: what it would get now is not what it was given last."""
    if row is None:
        return {"state": "", "why": "", "words": "PhotonVox doesn't know what is on this phone's buttons.", "known": False, "differs": True, "at": None, "by": ""}
    kept = row.on_phone_digest if row.state in ("stopped", "failed") else row.digest
    at = {"done": row.done_at, "sent": row.sent_at}.get(row.state) or row.approved_at
    return {"state": row.state, "why": row.why, "words": row.detail or WORDS[(row.state, row.why)], "known": row.on_phone is not None, "differs": kept != digest,
            "at": at.isoformat(), "by": row.approved_by_label}


# ---- the way there ----

def default_writer(db: Session, vendor: str, client_factory: enroll.ClientFactory) -> Optional[Writer]:
    """None: PhotonVox isn't connected to this make's service, or the make has none (its phones fetch their settings)."""
    loaded = credentials.load(db) if vendor == GRANDSTREAM else None
    return grandstream.Gdms(client_factory(loaded[1])) if loaded is not None else None


@dataclass(frozen=True)
class _Turn:
    """One run's hold on one phone: what it found there. Everything a run writes is written only while the row still says so, because its calls take seconds, and meanwhile somebody may have
    taken the buttons back or confirmed others."""
    phone_id: uuid.UUID
    approved_at: datetime
    state: str

    def _row(self) -> Any:
        return (PhoneButtons.phone_id == self.phone_id, PhoneButtons.approved_at == self.approved_at, PhoneButtons.state == self.state)

    def write(self, db: Session, **values: Any) -> str:
        db.execute(update(PhoneButtons).where(*self._row()).values(**values))
        db.commit()
        return db.execute(select(PhoneButtons.state).where(PhoneButtons.phone_id == self.phone_id)).scalar_one()

    def later(self, db: Session, why: str, at: datetime, **values: Any) -> str:
        return self.write(db, why=why, next_try_at=at, **values)

    def end(self, db: Session, state: str, why: str = "", detail: str = "", **values: Any) -> str:
        return self.write(db, state=state, why=why, detail=detail[:300], next_try_at=None, **values)

    def hold(self, db: Session) -> bool:
        """The row, locked until the commit, if it is still as this run found it."""
        return db.execute(select(PhoneButtons.phone_id).where(*self._row()).with_for_update()).first() is not None


def run_one(db: Session, phone_id: uuid.UUID, client_factory: enroll.ClientFactory = enroll.default_client) -> str:
    """Take one phone's buttons as far as they go now. Returns the state. Commits. As the system."""
    return _run(db, phone_id, client_factory)[0]


def _run(db: Session, phone_id: uuid.UUID, client_factory: enroll.ClientFactory) -> Tuple[str, bool]:
    """`run_one`, and whether the maker's service answered: when it doesn't, no other phone needs to wait for it in the same turn."""
    now = utcnow()
    mine = db.execute(update(PhoneButtons).where(PhoneButtons.phone_id == phone_id, PhoneButtons.state.in_(OPEN), PhoneButtons.next_try_at <= now)
                      .values(next_try_at=now + LEASE)).rowcount
    db.commit()
    row = db.get(PhoneButtons, phone_id, populate_existing=True)
    if row is None or not mine:
        return (row.state if row is not None else ""), True
    turn = _Turn(phone_id, row.approved_at, row.state)
    if not settings.phone_buttons_for(row.tenant_id):       # switched off since: nothing is sent, and nothing is lost if it is switched on again
        return turn.later(db, row.why, now + OFFLINE), True
    phone = db.get(Phone, phone_id, populate_existing=True)
    no = refusal(phone, load(db, db.get(PhoneSystem, row.phone_system_id)))
    if no is not None:
        return turn.end(db, "failed", detail=no[1]), True
    if vendor_of(phone) == YEALINK:                         # nothing is sent: its next look at its settings brings them, however long that takes
        if turn.hold(db) and _fetched(phone, row):
            db.commit()
            return row.state, True
        return turn.later(db, "next_look", now + OFFLINE), True
    if row.state == "waiting" and now - row.approved_at > OFFLINE_FOR:
        return turn.end(db, "failed", detail="The phone was away for a week, so its buttons were not sent. Put them on again when it is back."), True
    try:
        writer = default_writer(db, vendor_of(phone), client_factory)
        if writer is None:
            raise GdmsError(None, "not connected", transient=True)
        return (_send if row.state == "waiting" else _confirm)(db, turn, row, phone, writer, now), True
    except credentials.CredentialError:
        return _again(db, turn, row.tries, now), False
    except GdmsError as err:
        later = err.transient or err.code == UPLOAD_LIMIT
        log.warning("buttons of phone %s: GDMS %s (%s)", phone_id, err.code, "tried again" if later else "refused")
        db.rollback()
        return (_again(db, turn, row.tries, now), False) if later else (turn.end(db, "failed", detail=errors.plain(err.code)), True)


def _send(db: Session, turn: _Turn, row: PhoneButtons, phone: Phone, writer: Writer, now: datetime) -> str:
    seen = writer.look(phone.mac)
    if seen is None:
        return turn.end(db, "failed", detail=errors.plain(30014))
    if not seen["online"]:
        return turn.later(db, "offline", now + OFFLINE)
    if writer.on_call(phone.mac):
        return turn.later(db, "on_call", now + ON_CALL)
    shape = shapes.of(vendor_of(phone), model_of(phone))
    assert shape is not None                                # `refusal` looked
    keys = _keys(row.keys)
    if turn.hold(db):                                       # from here to the commit nobody takes them back or confirms others
        try:
            writer.send(phone.mac, shape, keys, engine(), row.modules)
        except ValueError as err:                           # the last look (rules.guard): the rules changed since somebody confirmed these
            log.error("buttons of phone %s were not sent: %s", phone.id, err)
            db.rollback()
            return turn.end(db, "failed", detail=UNWRITABLE)
    return turn.write(db, state="sent", why="", detail="", tries=0, sent_at=now, seen_before=seen["since"][:40], next_try_at=now + timedelta(seconds=LOOKS[0]),
                      modules=max([row.modules] + [k.module for k in keys]))


def _confirm(db: Session, turn: _Turn, row: PhoneButtons, phone: Phone, writer: Writer, now: datetime) -> str:
    """Whether the phone has them: its maker's service says that it is up to date, and that it took settings after ours were sent."""
    seen = writer.look(phone.mac)
    if seen is not None and seen["current"] and seen["since"] and seen["since"] != row.seen_before:
        return turn.end(db, "done", on_phone=row.keys, on_phone_digest=row.digest, done_at=now)
    if row.tries + 1 >= len(LOOKS):
        return turn.end(db, "sent", why="not_confirmed")
    return turn.later(db, "", now + timedelta(seconds=LOOKS[row.tries + 1]), tries=row.tries + 1)


def _again(db: Session, turn: _Turn, tries: int, now: datetime) -> str:
    """The service didn't answer: tried again, a little later each time, and given up on after a while."""
    if tries + 1 >= MAX_TRIES:
        return (turn.end(db, "failed", detail="Grandstream's service didn't take them after several tries. Put the buttons on again later.") if turn.state == "waiting"
                else turn.end(db, "sent", why="not_confirmed"))
    return turn.later(db, "service" if turn.state == "waiting" else "", now + timedelta(seconds=min(10 * 2 ** (tries + 1), 600)), tries=tries + 1)


def run_due(db: Session, client_factory: enroll.ClientFactory = enroll.default_client, slice_s: float = 20.0, clock: Callable[[], float] = time.monotonic) -> int:
    """The worker's turn: the phones whose time has come, for so many seconds; the rest at the next tick. Nothing at all while nobody has the page. The worker has one thread for
    everybody's publishes too: one sign-in at the maker's service serves them all, its silence ends the turn, and a phone that breaks doesn't hold up the next."""
    if not settings.phone_buttons.strip():
        return 0
    due = db.execute(select(PhoneButtons.phone_id).where(PhoneButtons.state.in_(OPEN), PhoneButtons.next_try_at <= func.now()).order_by(PhoneButtons.next_try_at).limit(200)).scalars().all()
    clients: Dict[Any, Any] = {}

    def one_client(creds: Any) -> Any:
        if creds not in clients:
            clients[creds] = client_factory(creds)
        return clients[creds]

    started, done, answered = clock(), 0, True
    for phone_id in due:
        if not answered or clock() - started > slice_s:
            break
        done += 1
        try:
            answered = _run(db, phone_id, one_client)[1]
        except Exception:  # noqa: BLE001 - this phone comes again when its lease is over; the others get theirs now
            log.exception("buttons of phone %s", phone_id)
            db.rollback()
    return done
