"""Moving numbers in from another provider (docs/PORTING.md): what staff do with a transfer, and what the worker does with the open ones. CRITICAL module (100%
branch coverage): it asks an old provider for a customer's numbers, and says when a number is Photon's to use.

Every function takes a SYSTEM session: the API's role has no privilege on these tables. The rules are in app/carrier/port_rules.py, Telnyx's calls in
app/carrier/telnyx_ports.py, and what staff and customers read of a transfer in app/carrier/port_views.py.

What holds throughout:
  - **Never twice.** A transfer and its numbers are committed before Telnyx is asked for an order, and an order is marked before it is sent. An answer that was lost is
    looked up by our reference (`photonvox:<id>`), never asked for again; and only an order that Telnyx itself shows as waiting for us (a draft, or refused) is sent.
  - **One at a time.** Whoever talks to Telnyx about a transfer holds it (`working`): a second click, a second person and the worker wait or are told so.
  - **A number is `porting` from the start** and becomes `active` only when it was found on Photon's account, in service there and on our connection. Nothing here touches the
    911 number of anything, and nothing here registers one.
  - The account number and the PIN are sealed, leave here only to Telnyx, are taken out of whatever Telnyx says, and are deleted when the transfer is over. No name,
    address or file is in a log line or an audit row."""
from __future__ import annotations

import hashlib
import json
import re
import time
import uuid
from contextlib import contextmanager
from datetime import date, datetime, timedelta
from typing import Any, Dict, Iterable, Iterator, List, Mapping, Optional, Sequence, Tuple

from sqlalchemy import delete, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app import audit, crypto
from app.carrier import port_rules as rules, service, shown, telnyx_ports
from app.carrier.service import PROVIDER, SYSTEM, Actor, CarrierError
from app.carrier.telnyx import TelnyxClient, TelnyxError, shortened
from app.models import CarrierConnection, HeldNumber, PortDocument, PortNumber, PortOrder, PortRequest, Tenant, utcnow

WORK_S = 120.0                                   # no call to Telnyx starts later than this in one request
CLAIM = timedelta(minutes=5)                     # a transfer somebody works on is free again after this, should they never say so
WAIT_S = 6.0                                     # how long a person's request waits for the worker, or for another, to finish with it
RECORD_LOST, RECORD_LATE = timedelta(minutes=15), timedelta(days=1)
ON_TIME_FOR, AFTER_FOR = timedelta(hours=1), timedelta(days=1)       # the hours around the move, when an order is read every SOON
OFTEN, SOON = timedelta(minutes=15), timedelta(minutes=2)
COMMENTS_KEPT = 50

# What a transfer's `error` says. A good read at Telnyx answers the first five, so it takes them away; what Telnyx refused stays until somebody does something about it.
LOST = ("Telnyx didn't answer, so PhotonVox doesn't know yet whether this transfer exists there. It looks by itself every few minutes. If nothing is found, cancel this one and "
        "start again.")
NONE_THERE = "Telnyx has no transfer with our reference. If that stays so, cancel this one and start again."
UNREAD = "PhotonVox couldn't look at this transfer at Telnyx: "
UNSURE_SENT = "Telnyx didn't answer when this was sent, and doesn't show it as sent. Look again in a few minutes before you send it again."
UNSURE_CANCELED = "Telnyx may not have canceled all of it: look again in a few minutes. "
UNSAVED = "Saved here, but not at Telnyx yet: "
TOLD_LATER = "Telnyx is not answering right now. It is told with the next save, and before the letter is made or anything is sent."
DAY_AGAIN = "Telnyx is not answering right now. Choose the day again to ask for it."          # (one under way: an old wish is never sent along with something else)
SENT_ALREADY = "This transfer has been sent. Its papers can be changed only when Telnyx asks for it."
CANCELED_NAMED = "The transfer was canceled. Take the number out of the phone system, then remove it here."
TOO_LATE = "The numbers move in less than 48 hours. Now only Telnyx can stop it, by phone."
MOVING = "Some of the numbers are moving right now, so this can't be canceled any more."


def reference(r: PortRequest) -> str:
    return f"photonvox:{r.id}"


def _audit(s: Session, who: Actor, action: str, r: PortRequest, **detail: Any) -> None:
    audit.record(s, actor_id=who.id, actor_label=who.label, actor_source="platform", action=action, tenant_id=r.tenant_id, target_type="transfer", target_id=r.id, **detail)


# ---- secrets ----

def opened(sealed: str) -> str:
    return crypto.unseal(sealed) if sealed else ""


def _hide(client: TelnyxClient, r: PortRequest) -> None:
    """Whatever Telnyx says from here on comes without this transfer's account number and PIN, should it repeat them: also not those that were corrected here since ("the PIN 4711 is wrong")."""
    client.hidden = tuple(map(opened, (r.account_number_sealed, r.record_account_sealed, r.pin_sealed, *r.replaced_sealed)))


def _replace(r: PortRequest, field: str, sealed: str) -> None:
    """Another account number or PIN, or none. The one before is kept sealed until the end, so that Telnyx's words about it stay hidden (`_hide`)."""
    if getattr(r, field) not in ("", sealed):
        r.replaced_sealed = [*r.replaced_sealed, getattr(r, field)]
    setattr(r, field, sealed)


def _refused(s: Session, conn: CarrierConnection, e: TelnyxError, lead: str = "") -> CarrierError:
    """A Telnyx failure as a route's refusal (service.failure keeps a refused key or an outage on the connection, and commits)."""
    if e.out_of_time:
        return CarrierError(502, "out_of_time", lead + "This took too long, so PhotonVox stopped. Look at the transfer, then try again.")
    out = service.failure(s, conn, e)
    return CarrierError(out.status, out.body["code"], lead + out.body["detail"])


def _unsure(e: TelnyxError) -> bool:
    """Whether a POST that failed like this may have been done all the same."""
    return e.status is None or e.status >= 500


# ---- who and what ----

def customer(s: Session, tenant_id: uuid.UUID) -> Tenant:
    """The organization, if numbers may really be moved for it: never a demo, never one on a simulated engine."""
    tenant = s.get(Tenant, tenant_id)
    if tenant is None:
        raise CarrierError(404, "no_organization", "There is no such organization.")
    if service._never_demo(s, tenant_id):
        raise CarrierError(409, "demo_never_transferred", "A demo organization never gets a real number.")
    if tenant.status != "active":
        raise CarrierError(409, "organization_not_active", "This organization isn't active in PhotonID, so no numbers can be moved to it.")
    return tenant


def request(s: Session, rid: uuid.UUID) -> PortRequest:
    r = s.get(PortRequest, rid)
    if r is None:
        raise CarrierError(404, "no_transfer", "There is no such transfer.")
    return r


def orders_of(s: Session, r: PortRequest) -> List[PortOrder]:
    return list(s.execute(select(PortOrder).where(PortOrder.request_id == r.id).order_by(PortOrder.created_at, PortOrder.ref)).scalars())


def numbers_of(s: Session, r: PortRequest) -> List[PortNumber]:
    return list(s.execute(select(PortNumber).where(PortNumber.request_id == r.id).order_by(PortNumber.number)).scalars())


def paper_of(s: Session, r: PortRequest, kind: str) -> Optional[PortDocument]:
    """The newest paper of this kind: the older ones stay on record."""
    return s.execute(select(PortDocument).where(PortDocument.request_id == r.id, PortDocument.kind == kind).order_by(PortDocument.uploaded_at.desc()).limit(1)).scalar_one_or_none()


def state_of(o: PortOrder) -> str:
    return rules.order_state(o.status, o.problems)


def going(orders: Iterable[PortOrder]) -> List[PortOrder]:
    return [o for o in orders if state_of(o) not in rules.OVER]


def _client(conn: CarrierConnection, r: Optional[PortRequest] = None) -> TelnyxClient:
    c = service.make_client(conn)
    if r is not None:
        _hide(c, r)
    c.retries, c.deadline = 1, c.clock() + WORK_S
    return c


def _claimed(s: Session, rid: uuid.UUID) -> Optional[datetime]:
    """Until when it is held now, or None: somebody else has it."""
    now = utcnow()
    got = s.execute(update(PortRequest).where(PortRequest.id == rid, or_(PortRequest.busy_until.is_(None), PortRequest.busy_until < now))
                    .values(busy_until=now + CLAIM).returning(PortRequest.busy_until)).scalar()
    s.commit()
    return got


@contextmanager
def working(s: Session, rid: uuid.UUID, wait_s: Optional[float] = None) -> Iterator[PortRequest]:
    """The transfer, held by this request or pass alone while it talks to Telnyx about it. Somebody who finds it held waits a moment (`wait_s`, or WAIT_S), then is told so."""
    request(s, rid)
    until = time.monotonic() + (WAIT_S if wait_s is None else wait_s)
    while (mine := _claimed(s, rid)) is None:
        if time.monotonic() >= until:
            raise CarrierError(409, "busy", "Somebody, or PhotonVox itself, is working on this transfer right now. Try again in a minute.")
        time.sleep(0.25)
    s.expire_all()
    try:
        yield request(s, rid)
    finally:
        s.rollback()                             # what the work didn't commit isn't kept
        s.execute(update(PortRequest).where(PortRequest.id == rid, PortRequest.busy_until == mine).values(busy_until=None))       # (after five minutes it may be somebody else's by now)
        s.commit()


# ---- the check ----

def _taken(s: Session, tenant_id: Optional[uuid.UUID], numbers: Sequence[str]) -> List[rules.Wrong]:
    """The numbers that are Photon's already, with any carrier, or on their way. One that a canceled transfer left behind, because the phone system still names it, may be asked
    for again for the same organization (None: whose it will be isn't known yet)."""
    held = {h.number: h for h in s.execute(select(HeldNumber).where(HeldNumber.number.in_(numbers))).scalars()}
    known = s.execute(select(PortNumber.number, PortNumber.open).where(PortNumber.number.in_(numbers))).all()
    on_the_way, before = {n for n, is_open in known if is_open}, {n for n, _ in known}
    out = []
    for n in numbers:
        h = held.get(n)
        left = h is not None and h.state == "failed" and h.carrier == PROVIDER and not h.provider_ref and tenant_id in (None, h.tenant_id) and n in before
        if n in on_the_way or (h is not None and h.state == "porting"):
            out.append(rules.Wrong(n, "This number is in another transfer already."))
        elif h is not None and not left:
            out.append(rules.Wrong(n, "Photon holds this number already."))
    return out


def _portable(client: TelnyxClient, numbers: Sequence[str]) -> List[rules.Wrong]:
    said = telnyx_ports.portable(client, numbers) if numbers else {}
    out = []
    for n in numbers:
        ok, reason = said.get(n, (False, "it said nothing about this number"))
        if not ok:
            out.append(rules.Wrong(n, f"Telnyx: {reason or 'this number can not be moved'}"))
    return out


def check(s: Session, typed: Sequence[str]) -> List[Dict[str, Any]]:
    """For each number, whether it can be moved, and why not. Nothing is started and nothing is kept."""
    conn = service.connection(s)
    good, wrong = rules.read_numbers(typed)
    taken = _taken(s, None, good)
    left = [n for n in good if n not in {w.number for w in taken}]
    try:
        no = _portable(_client(conn), left)
    except TelnyxError as e:
        raise _refused(s, conn, e)
    wrong += taken + no
    return [{"number": n, "portable": True, "reason": ""} for n in left if n not in {w.number for w in no}] + [{**w.body(), "portable": False} for w in wrong]


# ---- starting ----

def start(s: Session, who: Actor, tenant_id: uuid.UUID, typed: Sequence[str], note: str) -> PortRequest:
    """A draft here and at Telnyx, and each number in the stock as `porting`, so that it can be put into the phone system from now on. Nothing is asked of the old
    provider before it is sent (`send`)."""
    customer(s, tenant_id)
    conn = service.connection(s)
    good, wrong = rules.read_numbers(typed)
    wrong += _taken(s, tenant_id, good)
    if wrong or not good:
        raise CarrierError(422, "bad_numbers", "Nothing was started: " + ("some of these numbers can't be moved in." if wrong else "there is no number."), numbers=[w.body() for w in wrong])
    client = _client(conn)
    try:
        wrong = _portable(client, good)
    except TelnyxError as e:
        raise _refused(s, conn, e, "Nothing was started. ")
    if wrong:
        raise CarrierError(409, "not_portable", "Nothing was started: some of these numbers can't be moved in.", numbers=[w.body() for w in wrong])
    r = PortRequest(id=uuid.uuid4(), tenant_id=tenant_id, note=note, created_by=who.id, created_by_label=who.label[:320], busy_until=utcnow() + CLAIM, untold=True)
    s.add(r)
    left_behind = {}
    for n in good:
        s.add(PortNumber(request_id=r.id, number=n))
        row = s.get(HeldNumber, n)
        if row is None:
            s.add(HeldNumber(number=n, tenant_id=tenant_id, carrier=PROVIDER, note="", state="porting", ordered_by_label=who.label[:320]))
        else:
            left_behind[n], row.state, row.state_detail = row.state_detail, "porting", ""
    _audit(s, who, "transfer.started", r, numbers=len(good))
    try:
        s.commit()                               # before Telnyx is asked: its numbers are taken, so no second transfer can follow this one
    except IntegrityError:                       # the same numbers, a moment ago, from another request
        s.rollback()
        raise CarrierError(409, "numbers_taken", "Nothing was started: somebody just started a transfer of one of these numbers, or added it to the stock.")
    try:
        made = telnyx_ports.create(client, good, reference(r))
    except TelnyxError as e:
        if _unsure(e):
            r.error, r.busy_until = LOST, None
            service.failure(s, conn, e)
            s.commit()
            return r
        for n in good:                           # Telnyx refused it: as if nothing had been asked
            row = s.get(HeldNumber, n)
            if n in left_behind:
                row.state, row.state_detail = "failed", left_behind[n]
            else:
                s.delete(row)
        s.execute(delete(PortNumber).where(PortNumber.request_id == r.id))
        _audit(s, who, "transfer.not_started", r, numbers=len(good))
        s.delete(r)
        s.commit()
        raise _refused(s, conn, e, "Nothing was started. ")
    _take(s, r, made, utcnow())
    s.commit()
    _tell(s, conn, client, r)
    r.busy_until = None
    s.commit()
    return r


# ---- what Telnyx shows, taken over ----

def _note(o: PortOrder, x: telnyx_ports.Seen, now: datetime) -> None:
    o.status, o.problems, o.support_key, o.letter_ref, o.bill_ref = x.status, list(x.problems), x.support_key, x.letter_ref, x.bill_ref
    o.day_wished, o.day_confirmed = x.wished, x.confirmed
    o.problem_since = (o.problem_since or now) if state_of(o) == "attention" else None


def _take(s: Session, r: PortRequest, seen: Sequence[telnyx_ports.Seen], now: datetime) -> None:
    """The orders as Telnyx shows them, and which number is in which. One it split off is a new row; one it no longer shows is dealt with in `_gone`. When a canceled order and
    another both name a number (its porting team ended one and made a new one), it is in the other, in whatever order the list has them: a number on its way is never let go."""
    rows, numbers = {o.ref: o for o in orders_of(s, r)}, {n.number: n for n in numbers_of(s, r)}
    for x in sorted(seen, key=lambda x: telnyx_ports.STATUSES.get(x.status) != "canceled"):
        o = rows.get(x.ref)
        if o is None:
            o = rows[x.ref] = PortOrder(id=uuid.uuid4(), request_id=r.id, ref=x.ref, created_at=now)
            s.add(o)
        _note(o, x, now)
        for n in x.numbers:
            if n in numbers:
                numbers[n].order_id = o.id
    s.flush()


def _gone(orders: Iterable[PortOrder], seen: Sequence[telnyx_ports.Seen], now: datetime) -> None:
    """Orders that Telnyx shows no more. A draft: it deletes one after 30 days. Any other, and a draft that was sent without an answer: nobody knows, and somebody must ask."""
    there = {x.ref for x in seen}
    for o in orders:
        if o.ref not in there:
            draft = o.status == "draft" and o.sent_at is None
            o.status, o.day_confirmed = rules.DELETED if draft else rules.MISSING, None
            o.problems = [] if draft else [{"code": "MISSING", "text": "Telnyx doesn't show this order any more. Ask its porting team.", "fixes": [], "paper": None}]
            o.problem_since = None if draft else o.problem_since or now


def read(s: Session, conn: CarrierConnection, client: TelnyxClient, r: PortRequest, now: datetime) -> None:
    """Everything about one open transfer, read at Telnyx: its orders, the numbers that arrived, the old provider's record, the comments. Never sends anything; its only writes
    there put an arrived number on our connection. Raises TelnyxError; what was committed until then stays."""
    _hide(client, r)
    before = going(orders_of(s, r))
    seen = telnyx_ports.orders(client, reference(r))
    for o in before:
        if o.ref not in {x.ref for x in seen}:   # left out of the list: that is no proof that it is gone, so it is asked for by its id
            seen += [x for x in [telnyx_ports.order(client, o.ref, reference(r))] if x is not None]
    _take(s, r, seen, now)
    _gone(before, seen, now)
    if r.error in (LOST, NONE_THERE, UNSURE_SENT) or r.error.startswith((UNREAD, UNSURE_CANCELED)):
        r.error = "" if seen or before else NONE_THERE
    left = going(orders_of(s, r))
    if r.untold and r.error.startswith(UNSAVED) and r.day_wished is not None and left and all(o.status not in rules.SEND and o.day_wished == r.day_wished for o in left):
        r.untold, r.error = False, ""            # under way only a new day can be untold, and Telnyx shows it: just the answer was lost
    r.checked_at = now
    _settle(s, r, now)
    s.commit()
    for o in orders_of(s, r):
        if state_of(o) == "done":
            _arrive(s, conn, client, r, o, now)
    if r.record_state == "asked" and r.closed_at is None:
        _read_record(s, client, r, now)
    for o in going(orders_of(s, r)):
        if o.status != rules.MISSING and (o.status != "draft" or r.comments):
            try:
                _keep_comments(r, client, telnyx_ports.comments(client, o.ref))
            except TelnyxError:                  # the transfer itself was read: a conversation that can't be holds up no sending, no canceling and no other transfer
                break
            s.commit()


def _arrive(s: Session, conn: CarrierConnection, client: TelnyxClient, r: PortRequest, o: PortOrder, now: datetime) -> None:
    """Telnyx says that this order's numbers have moved. Each one is Photon's to use only when it is on the account, in service, and on our connection; until
    then it stays `porting`, and `port_late` tells staff."""
    for n in numbers_of(s, r):
        if n.order_id != o.id or not n.open:
            continue
        account = client.find_number(n.number)
        if account is None or account.status != "active":
            continue
        if account.connection_id != conn.connection_id:
            client.set_connection(account.id, conn.connection_id)
            account = client.find_number(n.number)
            if account is None or account.connection_id != conn.connection_id:
                continue
        row = s.get(HeldNumber, n.number)
        if row is None:
            row = HeldNumber(number=n.number, tenant_id=r.tenant_id, note="")
            s.add(row)
        row.carrier, row.state, row.state_detail, row.provider_ref, row.checked_at = PROVIDER, "active", "", account.id, now
        n.state, n.open, n.arrived_at = "done", False, now
        audit.record(s, actor_id=SYSTEM.id, actor_label=SYSTEM.label, actor_source="platform", action="number.ported_in", tenant_id=r.tenant_id, target_type="number",
                     target_id=n.number, provider=PROVIDER, transfer=str(r.id))
        _settle(s, r, now)
        s.commit()


def _let_go(s: Session, r: PortRequest, n: PortNumber) -> None:
    """A number whose order was canceled stays with the old provider. In the stock it was only on its way: gone, unless the phone system still names it."""
    n.state, n.open = "canceled", False
    row = s.get(HeldNumber, n.number)
    if row is None or row.state != "porting":
        return
    if service.in_use(s, r.tenant_id, n.number):
        row.state, row.state_detail = "failed", CANCELED_NAMED
    else:
        s.delete(row)
    audit.record(s, actor_id=SYSTEM.id, actor_label=SYSTEM.label, actor_source="platform", action="number.transfer_canceled", tenant_id=r.tenant_id, target_type="number",
                 target_id=n.number, provider=PROVIDER, transfer=str(r.id), named=row.state == "failed")


def _settle(s: Session, r: PortRequest, now: datetime) -> None:
    """Where each number and the whole transfer stand now, from its orders; and its end: the account number and the PIN are deleted then."""
    orders, numbers = {o.id: o for o in orders_of(s, r)}, numbers_of(s, r)
    for n in numbers:
        o = orders.get(n.order_id)
        if o is None or not n.open:
            continue
        state = state_of(o)
        if state == "canceled":
            _let_go(s, r, n)
        else:
            n.state = "moving" if state == "done" else state         # Telnyx says it moved; ours once it was found here (`_arrive`)
    s.flush()
    states = {state_of(o) for o in orders.values()} - {"done"} | {n.state for n in numbers}
    was, r.state = r.state, rules.overall(states if orders else {"draft"})
    if r.state in rules.OVER:
        _close(s, SYSTEM, r, now)
    elif r.state != was:
        _audit(s, SYSTEM, "transfer.moved_on", r, **{"from": was, "to": r.state})


def _close(s: Session, who: Actor, r: PortRequest, now: datetime) -> None:
    r.closed_at, r.error, r.untold = now, "", False
    r.account_number_sealed = r.pin_sealed = r.record_account_sealed = ""
    r.replaced_sealed = []
    if r.record_state == "asked":
        r.record_state, r.record = "none", None
    _audit(s, who, f"transfer.{r.state}", r)


# ---- what we tell Telnyx ----

def _details(conn: CarrierConnection, r: PortRequest) -> Dict[str, Any]:
    """Everything of ours on an order, in whole groups: Telnyx empties what a group leaves out (app/carrier/telnyx_ports.py). The papers are not in it: they are linked where
    they are uploaded, and a group that isn't sent stays."""
    h, a = r.holder or {}, (r.holder or {}).get("address") or {}
    scope: Dict[str, Any] = {}
    if r.scope.get("type") == "full":
        scope = {"misc": {"type": "full"}}
    elif r.scope.get("type") == "partial":
        keep = r.scope.get("rest") == "keep"
        # Asked for whenever something stays: the number that takes the main one's place, or the main one itself when it doesn't move.
        scope = {"misc": {"type": "partial", "remaining_numbers_action": r.scope.get("rest"),
                          "new_billing_phone_number": (r.scope.get("new_billing_number") or h.get("billing_number") or None) if keep else None}}
    return {"end_user": {"admin": {"entity_name": h.get("name") or None, "auth_person_name": h.get("signer") or None, "billing_phone_number": h.get("billing_number") or None,
                                   "account_number": opened(r.account_number_sealed) or None, "pin_passcode": opened(r.pin_sealed) or None},
                         "location": {"street_address": a.get("street") or None, "extended_address": a.get("unit") or None, "locality": a.get("city") or None,
                                      "administrative_area": a.get("state") or None, "postal_code": a.get("zip") or None, "country_code": "US"}},
            **scope, "phone_number_configuration": {"connection_id": conn.connection_id}, **_day(r)}


def _day(r: PortRequest) -> Dict[str, Any]:
    return {"activation_settings": {"foc_datetime_requested": r.day_wished.isoformat()}} if r.day_wished is not None else {}


def _tell(s: Session, conn: CarrierConnection, client: TelnyxClient, r: PortRequest, new_day: bool = False) -> None:
    """What was saved here, to every order that takes it: all of it to one that waits for us, a new day (`new_day`) also to one that is under way. The same thing told twice changes nothing. What
    Telnyx doesn't take is kept as `untold`, with its sentence, and nothing is sent to the old provider while that is so."""
    _hide(client, r)
    first, takers = "", day_takers(orders_of(s, r), utcnow())
    for o in going(orders_of(s, r)):
        body = _details(conn, r) if o.status in rules.SEND else _day(r) if new_day and o in takers else {}
        if not body:
            continue
        s.commit()                               # no transaction stays open while Telnyx is asked
        try:
            x = telnyx_ports.change(client, o.ref, body)
        except TelnyxError as e:
            said = _refused(s, conn, e).body["detail"]
            first = first or (said if not e.transient and not e.out_of_time else TOLD_LATER if o.status in rules.SEND else DAY_AGAIN)
        else:
            if x is not None:
                _note(o, x, utcnow())
    r.untold, r.error = bool(first) or not orders_of(s, r), shortened(UNSAVED + first, 400) if first else r.error if r.error in (LOST, NONE_THERE) else ""
    _settle(s, r, utcnow())
    s.commit()


# ---- staff's changes ----

def first_day(orders: Iterable[PortOrder]) -> Optional[datetime]:
    """The first day that somebody confirmed, among the orders that are still going."""
    return min((o.day_confirmed for o in going(orders) if o.day_confirmed is not None), default=None)


def moves_at(o: PortOrder) -> Optional[datetime]:
    """When an order's numbers move, for whoever must be ready (the alerts, the worker): the confirmed day; should Telnyx say that the day is confirmed and not name it, the one that was asked
    for. Never shown to anybody as confirmed."""
    return o.day_confirmed or (o.day_wished if state_of(o) in ("confirmed", "moving", "done") else None)


def day_takers(orders: Sequence[PortOrder], now: datetime) -> List[PortOrder]:
    """The orders a new day goes to: those that wait for us. When none does, those under way, each until 72 hours before its confirmed day."""
    return [o for o in going(orders) if o.status in rules.SEND] or [
        o for o in going(orders) if state_of(o) in ("waiting", "confirmed") and (o.day_confirmed is None or now < o.day_confirmed - rules.CHANGE_BEFORE)]


def _not_now(r: PortRequest) -> CarrierError:
    return CarrierError(409, "not_now", "This transfer is over." if r.state in rules.OVER else
                        "The old provider has these details already. They can be changed only when Telnyx asks for it.")


def days(s: Session, rid: uuid.UUID) -> List[Dict[str, str]]:
    """The days Telnyx offers now, for all the orders of this transfer that can still take one."""
    r = request(s, rid)
    conn = service.connection(s)
    try:
        found = _offered(s, _client(conn, r), r, utcnow())
    except TelnyxError as e:
        raise _refused(s, conn, e)
    return [{"day": a.astimezone(rules.EASTERN).date().isoformat(), "from": a.isoformat(), "to": b.isoformat()} for a, b in found]


def _offered(s: Session, client: TelnyxClient, r: PortRequest, now: datetime) -> List[Tuple[datetime, datetime]]:
    orders = orders_of(s, r)
    refs = [o.ref for o in day_takers(orders, now)]
    if not refs and first_day(orders) is not None:
        raise CarrierError(409, "too_late", "The day can be changed only until 72 hours before the numbers move.")
    if not refs:
        raise CarrierError(409, "not_there_yet", LOST) if r.state == "draft" else _not_now(r)
    s.commit()
    return rules.offered([telnyx_ports.windows(client, ref) for ref in refs])


def version(r: PortRequest) -> str:
    """What staff saved here, as one word that is another one after each change. (The account number and the PIN go in sealed.)"""
    saved = [r.holder, r.account_number_sealed, r.pin_sealed, r.scope, r.day_wished.isoformat() if r.day_wished else None, r.note]
    return hashlib.sha256(json.dumps(saved, sort_keys=True).encode()).hexdigest()[:16]


def edit(s: Session, who: Actor, rid: uuid.UUID, holder: Optional[Mapping[str, Any]] = None, scope: Optional[Mapping[str, Any]] = None, day: Optional[datetime] = None,
         set_day: bool = False, note: Optional[str] = None, from_record: bool = False, based_on: Optional[str] = None) -> PortRequest:
    """Staff's changes: saved here, then told to Telnyx in the same request. `holder` has only the fields to change ("" takes one out); `scope` is whole; `set_day` says that `day` was
    sent (None: no day). `based_on`: the `version` of what the person was looking at; somebody else has changed it since, so nothing is saved over it."""
    with working(s, rid) as r:
        now, changed = utcnow(), []
        details = holder is not None or scope is not None or from_record
        retry = r.untold and waits_for_us(r, orders_of(s, r))        # Telnyx didn't take something of one that is ours to send: any save tells it again, though nothing may be new
        conn = service.connection(s)
        client = _client(conn, r)
        if r.closed_at is not None or (details and not waits_for_us(r, orders_of(s, r))):
            raise _not_now(r)
        if based_on is not None and based_on != version(r):
            raise CarrierError(409, "changed_meanwhile", "Nothing was saved: somebody else changed this transfer meanwhile. Look at it again, then make your change once more.")
        if from_record and r.record_state != "got":
            raise CarrierError(409, "no_record", "The old provider's record isn't here.")
        if scope is not None and scope.get("new_billing_number") in {n.number for n in numbers_of(s, r)}:
            raise CarrierError(422, "bad_billing_number", f"{shown(scope['new_billing_number'])} moves too. The account's main number must then be one that stays.")
        # Also the day that is on record here already, when an order has another: the old provider confirmed its own, or Telnyx didn't hear of this one.
        if set_day and (day != r.day_wished or (day is not None and any((o.day_confirmed or o.day_wished) != day for o in day_takers(orders_of(s, r), now)))):
            if day is None and r.state != "draft":
                raise CarrierError(422, "no_day", "Choose another day.")
            if day is not None:
                try:
                    found = _offered(s, client, r, now)
                except TelnyxError as e:
                    raise _refused(s, conn, e, "The day wasn't saved. ")
                if day <= now or not rules.is_offered(day, found):
                    raise CarrierError(409, "day_not_offered", "Telnyx doesn't offer that day. Choose one of the days it offers.")
            r.day_wished = day
            changed.append("day")
        if from_record:
            got = r.record["holder"]
            holder = {**{k: v for k, v in got.items() if (any(v.values()) if isinstance(v, dict) else v)}, **(holder or {})}          # what the record doesn't have (its whole address, too) stays as typed
            if r.record_account_sealed and "account_number" not in holder:
                _replace(r, "account_number_sealed", r.record_account_sealed)
                changed.append("account_number")
        if holder is not None:
            changed += _save_holder(r, holder)
        if scope is not None and dict(scope) != r.scope:
            r.scope = dict(scope)
            changed.append("scope")
        noted = note is not None and note != r.note
        if noted:
            r.note = note
        if changed or noted:
            r.untold = r.untold or bool(changed)
            _audit(s, who, "transfer.changed", r, fields=sorted({*changed, *(["note"] if noted else [])}))       # which, never what
            if PRINTED & set(changed):
                r.details_at = now
        s.commit()
        if changed or retry:
            _tell(s, conn, client, r, new_day="day" in changed)
    return request(s, rid)


PRINTED = frozenset({"name", "signer", "billing_number", "address"})             # what the letter names besides the numbers


def _save_holder(r: PortRequest, new: Mapping[str, Any]) -> List[str]:
    kept, changed = dict(r.holder), []
    for key, value in new.items():
        if key in ("account_number", "pin"):
            sealed = "account_number_sealed" if key == "account_number" else "pin_sealed"
            if opened(getattr(r, sealed)) != value:
                _replace(r, sealed, crypto.seal(value) if value else "")
                changed.append(key)
        elif kept.get(key) != (value := {**(kept.get(key) or {}), **value} if key == "address" else value):
            kept[key] = value
            changed.append(key)
    r.holder = kept
    return changed


# ---- the old provider's record ----

NEEDS = {"name": "the name on the account", "authorized_person_name": "who may sign", "account_number": "the account number", "customer_code": "a customer code", "pin": "the PIN",
         "address_line_1": "the street", "city": "the city", "state": "the state", "zip_code": "the ZIP code", "billing_phone_number": "the main billing number"}


def ask_record(s: Session, who: Actor, rid: uuid.UUID, customer_agreed: bool) -> PortRequest:
    """Ask the old provider, through Telnyx, for its record of the account: once, and only with the customer's yes. The answer comes later (`_read_record`)."""
    if not customer_agreed:
        raise CarrierError(422, "customer_must_agree", "Ask the customer first: Photon may ask for their record only when they agreed.")
    with working(s, rid) as r:
        if not waits_for_us(r, orders_of(s, r)):
            raise _not_now(r)
        if r.record_state == "asked":
            raise CarrierError(409, "record_asked", "The old provider has been asked already. Its answer comes here.")
        h, a = r.holder or {}, (r.holder or {}).get("address") or {}
        number = h.get("billing_number") or numbers_of(s, r)[0].number
        mine = {"name": h.get("name"), "authorized_person_name": h.get("signer"), "account_number": opened(r.account_number_sealed), "pin": opened(r.pin_sealed),
                "address_line_1": a.get("street"), "city": a.get("city"), "state": a.get("state"), "zip_code": (a.get("zip") or "")[:5], "billing_phone_number": h.get("billing_number")}
        conn = service.connection(s)
        client = _client(conn, r)
        s.commit()
        try:
            covered, reason, needs = telnyx_ports.coverage(client, number)
        except TelnyxError as e:
            raise _refused(s, conn, e)
        if not covered:
            raise CarrierError(409, "no_record_there", f"Telnyx can't ask this provider for its record{f' ({reason})' if reason else ''}. Take the details from the customer's bill.")
        lacking = [NEEDS.get(n, n) for n in needs if not mine.get(n)]
        if lacking:
            raise CarrierError(409, "record_needs", f"The old provider wants to know first: {', '.join(lacking)}.")
        r.record_state, r.record_asked_at, r.record_detail, r.record_ref, r.record, r.record_account_sealed = "asked", utcnow(), "", "", {"number": number}, ""
        _audit(s, who, "transfer.record_asked", r, customer_agreed=True)
        s.commit()                               # before it is asked: a lost answer is looked up, never asked for again
        try:
            _keep_record(r, telnyx_ports.ask_record(client, number, {n: mine[n] for n in needs}))
        except TelnyxError as e:
            if not _unsure(e):
                r.record_state, r.record, r.record_detail = "failed", None, _refused(s, conn, e).body["detail"][:300]
        s.commit()
    return request(s, rid)


def _keep_record(r: PortRequest, x: telnyx_ports.Record) -> None:
    r.record_ref = x.ref[:40]
    if x.found is not None:
        got = dict(x.found)
        account = got.pop("account_number")
        provider, numbers = got.pop("provider"), got.pop("numbers")
        r.record_state, r.record_account_sealed = "got", crypto.seal(account) if account else ""
        r.record = {"provider": provider, "numbers": numbers, "holder": got}
    elif x.status != "pending":
        r.record_state, r.record, r.record_detail = "failed", None, x.detail or "The old provider gave no record."


def _read_record(s: Session, client: TelnyxClient, r: PortRequest, now: datetime) -> None:
    try:
        x = telnyx_ports.record(client, r.record_ref) if r.record_ref else telnyx_ports.find_record(client, r.record["number"], r.record_asked_at - timedelta(minutes=5))
    except TelnyxError as e:
        if e.transient or e.key_refused or e.out_of_time:
            raise
        x = None                                 # Telnyx's refusal of this one question: given up on below, once it has had its time
    if x is not None:
        _keep_record(r, x)
    waited = now - r.record_asked_at
    if r.record_state == "asked" and waited > (RECORD_LATE if r.record_ref else RECORD_LOST):
        r.record_state, r.record = "failed", None
        r.record_detail = "The old provider didn't answer within a day." if r.record_ref else "Telnyx never got the question. Ask again."
    s.commit()


# ---- papers ----

def _no_papers(r: PortRequest) -> CarrierError:
    if r.state == "draft":
        return CarrierError(409, "not_there_yet", LOST)
    return _not_now(r) if r.state in rules.OVER else CarrierError(409, "not_now", SENT_ALREADY)


def letter(s: Session, rid: uuid.UUID, order_id: Optional[uuid.UUID] = None) -> bytes:
    """The letter to sign, as Telnyx fills it in from what the order holds. Each order has its own."""
    with working(s, rid) as r:
        orders = [o for o in going(orders_of(s, r)) if o.status in rules.SEND]
        if order_id is not None:
            orders = [o for o in orders if o.id == order_id]
        if not orders:
            raise _no_papers(r)
        if len(orders) > 1:
            raise CarrierError(409, "several_letters", f"Telnyx made {len(orders)} orders of this transfer, and each has a letter of its own. Download each one; the customer signs all of them.")
        lacking = rules.missing_holder(r.holder or {}, True)
        if lacking:
            raise CarrierError(409, "missing", "The letter is printed with these details. " + lacking[0]["text"], missing=lacking)
        conn = service.connection(s)
        client = _client(conn, r)
        if r.untold:
            _tell(s, conn, client, r)
            if r.untold:
                raise CarrierError(409, "not_told", r.error)
        ref = orders[0].ref
        s.commit()
        try:
            return telnyx_ports.letter(client, ref)
        except TelnyxError as e:
            raise _refused(s, conn, e)


def add_paper(s: Session, who: Actor, rid: uuid.UUID, kind: str, content: bytes, name: str, signed_on: Optional[date]) -> PortRequest:
    """The signed letter or the bill, to every order that waits for us: uploaded and linked in one go, since Telnyx deletes a file that isn't linked within 30 minutes."""
    now, content_type = utcnow(), rules.paper_type(content)
    if content_type is None:
        raise CarrierError(422, "paper_type", "This file is no PDF, JPEG or PNG.")
    if len(content) > rules.PAPER_MAX:
        raise CarrierError(413, "paper_size", "The file is larger than 5 MB.")
    if kind == "letter" and signed_on is None:
        raise CarrierError(422, "paper_date", "Say on which day the letter was signed.")
    if signed_on is not None and signed_on > rules.today(now):
        raise CarrierError(422, "paper_date", "That day is in the future.")
    if signed_on is not None and rules.too_old(kind, signed_on, now):
        raise CarrierError(422, "paper_date", f"The letter was signed {rules.LETTER_DAYS} days ago or longer. It must be signed again." if kind == "letter" else
                           f"The bill is {rules.BILL_DAYS} days old or older. Upload the latest one.")
    with working(s, rid) as r:
        orders = [o for o in going(orders_of(s, r)) if o.status in rules.SEND]
        if not orders:
            raise _no_papers(r)
        conn = service.connection(s)
        client = _client(conn, r)
        filename = f"{kind}.{content_type.split('/')[1]}"             # ours, not the customer's
        for o in orders:
            s.commit()
            try:
                ref = telnyx_ports.upload(client, content, filename, reference(r))
                papers = {"loa": o.letter_ref or None, "invoice": o.bill_ref or None, "loa" if kind == "letter" else "invoice": ref}
                x = telnyx_ports.change(client, o.ref, {"documents": papers})
            except TelnyxError as e:
                raise _refused(s, conn, e, "The file isn't at Telnyx. Upload it again. ")
            o.letter_ref, o.bill_ref = papers["loa"] or "", papers["invoice"] or ""
            if x is not None:
                _note(o, x, now)
            s.commit()
        digest = hashlib.sha256(content).hexdigest()
        s.add(PortDocument(request_id=r.id, kind=kind, name=name[:120], content_type=content_type, size=len(content), sha256=digest, signed_on=signed_on,
                           sealed=crypto.seal_bytes(content) if kind == "letter" else None, uploaded_by=who.id, uploaded_by_label=who.label[:320]))
        _audit(s, who, "transfer.paper_added", r, kind=kind, size=len(content), sha256=digest)
        s.commit()
    return request(s, rid)


def signed_letter(s: Session, who: Actor, rid: uuid.UUID) -> Tuple[bytes, str]:
    """The signed letter back, and its type. Who asked for it is on record."""
    r = request(s, rid)
    d = paper_of(s, r, "letter")
    if d is None:
        raise CarrierError(404, "no_letter", "The signed letter isn't here.")
    _audit(s, who, "transfer.letter_read", r, sha256=d.sha256)
    s.commit()
    return crypto.unseal_bytes(d.sealed), d.content_type


# ---- sending and canceling (platform administrators) ----

def _confirmed(s: Session, r: PortRequest, confirm: Optional[int]) -> int:
    count = len(numbers_of(s, r))
    if confirm != count:
        raise CarrierError(422, "confirm_required", f"Send how many numbers it is ({count}) as `confirm` to do this.")
    return count


def _facts(s: Session, r: PortRequest, orders: Sequence[PortOrder], numbers: Sequence[PortNumber]) -> rules.Facts:
    waiting, open_numbers = [o for o in going(orders) if o.status in rules.SEND], [n.number for n in numbers if n.open]
    held = set(s.execute(select(HeldNumber.number).where(HeldNumber.number.in_(open_numbers), HeldNumber.state == "porting", HeldNumber.tenant_id == r.tenant_id)).scalars())
    signed, bill = paper_of(s, r, "letter"), paper_of(s, r, "bill")
    unlinked = {k for k, there in (("letter", all(o.letter_ref for o in waiting)), ("bill", all(o.bill_ref for o in waiting))) if not there}
    everyone = {n.number for n in numbers}
    return rules.Facts(holder=r.holder or {}, account_number=bool(r.account_number_sealed), scope=r.scope or {}, numbers=sorted(everyone),
                       without_order=[n.number for n in numbers if n.open and n.order_id is None], not_held=[n for n in open_numbers if n not in held], has_orders=bool(orders),
                       letter_signed_on=signed.signed_on if signed else None, bill=bill is not None, bill_dated=bill.signed_on if bill else None, unlinked=frozenset(unlinked),
                       wished=r.day_wished, others_on_account=[n for n in ((r.record or {}).get("numbers") or []) if n not in everyone])


def missing(s: Session, r: PortRequest, orders: Sequence[PortOrder], numbers: Sequence[PortNumber], now: datetime) -> List[Dict[str, str]]:
    """What stops sending. Nothing is missing of a transfer that isn't ours to send now."""
    return rules.missing(_facts(s, r, orders, numbers), now) if waits_for_us(r, orders) else []


def waits_for_us(r: PortRequest, orders: Sequence[PortOrder]) -> bool:
    """Whether something of it is ours to correct and to send: a draft, or an order that was refused. Also one whose orders nobody has seen yet."""
    return r.closed_at is None and (not orders or any(o.status in rules.SEND for o in orders))


def send(s: Session, who: Actor, rid: uuid.UUID, confirm: Optional[int]) -> PortRequest:
    """Send it: the old provider is asked to let the numbers go. Every order that waits for us, once: a draft, or one that was refused and corrected. One that is under way is
    never sent again, and an answer that was lost is read back."""
    with working(s, rid) as r:
        if r.closed_at is not None:              # a page that was open since before: its details are deleted here, and its numbers aren't on their way
            raise _not_now(r)
        count = _confirmed(s, r, confirm)
        customer(s, r.tenant_id)
        conn = service.connection(s)
        client = _client(conn, r)
        try:
            read(s, conn, client, r, utcnow())   # as it stands at Telnyx now: another person, or the worker, may be ahead of the page
        except TelnyxError as e:
            s.rollback()
            raise _refused(s, conn, e, "Nothing was sent. ")
        orders, now = orders_of(s, r), utcnow()
        todo = [o for o in going(orders) if o.status in rules.SEND]
        if orders and not todo:
            raise CarrierError(409, "nothing_to_send", "There is nothing to send: Telnyx has it already.")
        lacking = missing(s, r, orders, numbers_of(s, r), now)
        if lacking:
            raise CarrierError(409, "missing", lacking[0]["text"], missing=lacking)
        _tell(s, conn, client, r)
        if r.untold:
            raise CarrierError(409, "not_sent", f"Nothing was sent. {r.error}")
        try:
            fine = all(o.status != "draft" or any(a <= r.day_wished < b for a, b in telnyx_ports.windows(client, o.ref)) for o in todo)
        except TelnyxError as e:
            raise _refused(s, conn, e, "Nothing was sent. ")
        if not fine:
            raise CarrierError(409, "day_not_offered", "Nothing was sent: Telnyx doesn't offer the chosen day any more. Choose another one.")
        before, first = {o.id: o.sent_at for o in todo}, r.submitted_at is None
        for o in todo:
            o.sent_at = now
        if first:
            r.submitted_at, r.submitted_by_label = now, who.label[:320]
        _audit(s, who, "transfer.sent", r, orders=len(todo), numbers=count)
        s.commit()                               # before Telnyx is asked
        refused, unsure = [], False
        for o in todo:
            try:
                telnyx_ports.confirm(client, o.ref)
            except TelnyxError as e:
                if _unsure(e) and not e.out_of_time:
                    unsure = True
                    service.failure(s, conn, e)
                else:
                    refused.append(_why(s, conn, client, r, o, e))
                    o.sent_at = before[o.id]
            s.commit()
        if len(refused) == len(todo):
            if first:
                r.submitted_at, r.submitted_by_label = None, ""
            _audit(s, who, "transfer.not_sent", r, orders=len(todo))
        s.commit()
        try:
            read(s, conn, client, r, utcnow())
        except TelnyxError as e:
            s.rollback()
            service.failure(s, conn, e)
            unsure = True
        if len(refused) == len(todo):
            raise CarrierError(409, "not_sent", f"Nothing was sent. {refused[0]}")
        if refused:
            r.error = shortened(f"Telnyx didn't take {len(refused)} of {len(todo)} orders. {refused[0]}", 400)
        elif unsure and any(o.status in rules.SEND for o in orders_of(s, r)):
            r.error = UNSURE_SENT
        s.commit()
    return request(s, rid)


def _why(s: Session, conn: CarrierConnection, client: TelnyxClient, r: PortRequest, o: PortOrder, e: TelnyxError) -> str:
    """Why Telnyx didn't take an order: its sentence, and what it still wants, when it says so."""
    said = _refused(s, conn, e).body["detail"]
    try:
        wants = telnyx_ports.wants(client, o.ref) if e.status == 422 else []
    except TelnyxError:
        wants = []
    return said + (f" It still wants: {', '.join(wants)}." if wants else "")


def call_off(s: Session, who: Actor, rid: uuid.UUID, confirm: Optional[int]) -> PortRequest:
    """Cancel it: a draft is deleted, an order under way is asked to stop. Never in the last 48 hours, and never while numbers are moving."""
    with working(s, rid) as r:
        _confirmed(s, r, confirm)
        if r.closed_at is not None:
            raise _not_now(r)
        conn = service.connection(s)
        client = _client(conn, r)
        try:
            read(s, conn, client, r, utcnow())   # the day may have been confirmed, or the orders found, since the page was drawn
        except TelnyxError as e:
            s.rollback()
            raise _refused(s, conn, e, "Nothing was canceled. ")
        if r.closed_at is not None:              # it ended meanwhile
            raise _not_now(r)
        now, orders = utcnow(), going(orders_of(s, r))
        no = why_no_cancel(r, orders, now)
        if no:
            raise CarrierError(409, "too_late", no)
        r.cancel_asked_at, r.cancel_asked_by_label = now, who.label[:320]
        _audit(s, who, "transfer.cancel_asked", r)
        s.commit()
        failed = ""
        for o in orders:
            if state_of(o) == "canceling":
                continue
            try:
                if o.status == "draft":
                    telnyx_ports.delete(client, o.ref)
                    o.status, o.problems, o.problem_since = rules.DELETED, [], None
                else:
                    telnyx_ports.cancel(client, o.ref)
            except TelnyxError as e:
                if e.status == 404 and o.status == rules.MISSING:          # Telnyx showed it no more, and now says that it has none
                    o.status, o.problems, o.problem_since = rules.DELETED, [], None
                else:
                    failed = failed or _refused(s, conn, e).body["detail"]
            s.commit()
        if not orders:                           # never made at Telnyx, which has just said so, or its orders are over and some number was in none
            numbers = numbers_of(s, r)
            for n in numbers:
                if n.open:
                    _let_go(s, r, n)
            r.state = rules.overall(n.state for n in numbers)
            _close(s, who, r, now)
        else:
            _settle(s, r, now)
        s.commit()
        if r.closed_at is None:
            try:
                read(s, conn, client, r, utcnow())
            except TelnyxError as e:
                s.rollback()
                failed = failed or _refused(s, conn, e).body["detail"]
        if failed and any(state_of(o) != "canceling" for o in going(orders_of(s, r))):          # (only the answer was lost: what was read since says that it is being canceled)
            r.error = shortened(UNSURE_CANCELED + failed, 400)
            s.commit()
    return request(s, rid)


def why_no_cancel(r: PortRequest, orders: Sequence[PortOrder], now: datetime) -> str:
    """Why it can't be canceled now; empty when it can."""
    first = first_day(orders)
    if r.state == "moving" or any(state_of(o) == "moving" for o in orders):
        return MOVING
    return TOO_LATE if first is not None and first - now < rules.CANCEL_BEFORE else ""


# ---- comments, and looking again ----

def _keep_comments(r: PortRequest, client: TelnyxClient, found: Sequence[Mapping[str, str]]) -> None:
    kept = [{**c, "text": client.without(c["text"])} for c in r.comments]           # (one from before the account number or the PIN was typed here may name it)
    there = {(c["at"], c["from"], c["text"]) for c in kept}
    new = [{"at": c["at"], "from": c["from"], "text": re.sub(r"[\x00-\x08\x0b-\x1f\x7f]", " ", c["text"])[:2000]} for c in found]
    all_ = [*kept, *(c for c in new if (c["at"], c["from"], c["text"]) not in there)]
    r.comments = sorted(all_, key=lambda c: c["at"])[-COMMENTS_KEPT:]


def say(s: Session, who: Actor, rid: uuid.UUID, text: str) -> PortRequest:
    """A comment to Telnyx's porting team: on the order that needs attention, else on the first that is still going."""
    with working(s, rid) as r:
        orders = sorted(going(orders_of(s, r)), key=lambda o: state_of(o) != "attention")
        if not orders:
            raise _not_now(r) if r.closed_at is not None else CarrierError(409, "not_there_yet", LOST)
        conn = service.connection(s)
        client, ref = _client(conn, r), orders[0].ref
        _audit(s, who, "transfer.commented", r)
        s.commit()
        try:
            telnyx_ports.comment(client, ref, text)
        except TelnyxError as e:
            raise _refused(s, conn, e, "Look whether the comment is there before you send it again. " if _unsure(e) else "")
        try:
            _keep_comments(r, client, telnyx_ports.comments(client, ref))
        except TelnyxError as e:
            service.failure(s, conn, e)          # it is there; the next look shows it
        s.commit()
    return request(s, rid)


def refresh(s: Session, rid: uuid.UUID) -> PortRequest:
    with working(s, rid) as r:
        if r.closed_at is None:
            conn = service.connection(s)
            try:
                read(s, conn, _client(conn, r), r, utcnow())
            except TelnyxError as e:
                s.rollback()
                raise _refused(s, conn, e)
    return request(s, rid)


# ---- the worker ----

def look(s: Session, conn: CarrierConnection, client: TelnyxClient, rid: uuid.UUID, now: datetime) -> Tuple[bool, str]:
    """One transfer in the worker's pass: whether it moved on, and what went wrong (service.failure's code; "" when nothing did). A refusal that is about this one alone is
    kept for staff to read, and it waits its turn before it is asked about again."""
    with working(s, rid, 0) as r:                # (the worker waits for nobody: at its next pass)
        was, code = r.state, ""
        if r.closed_at is not None:              # somebody just canceled it: over is over, whatever Telnyx says of it now
            return False, code
        try:
            read(s, conn, client, r, now)
        except TelnyxError as e:
            s.rollback()
            no = _refused(s, conn, e).body
            code = no["code"]
            if code == "carrier_error":
                r.checked_at, r.error = now, r.error or shortened(UNREAD + no["detail"], 400)
                s.commit()
        return r.state != was, code


def due(s: Session, now: datetime) -> List[uuid.UUID]:
    """The open transfers whose turn it is, the one read longest ago first: every 15 minutes, and every 2 in the hours around the move, while the old provider's record is on its
    way, and while nobody knows whether Telnyx has it."""
    out = []
    rows = s.execute(select(PortRequest).where(PortRequest.closed_at.is_(None), or_(PortRequest.busy_until.is_(None), PortRequest.busy_until < now))
                     .order_by(PortRequest.checked_at.nulls_first(), PortRequest.created_at)).scalars().all()
    for r in rows:
        orders = orders_of(s, r)
        # (the orders still going; when all have moved and a number is still missing, theirs)
        first = min((at for o in going(orders) or orders if (at := moves_at(o)) is not None), default=None)
        soon = (r.record_state == "asked" or (not orders and now - r.created_at < ON_TIME_FOR) or (first is not None and first - ON_TIME_FOR <= now < first + AFTER_FOR))
        if r.checked_at is None or now - r.checked_at >= (SOON if soon else OFTEN):
            out.append(r.id)
    return out
