"""Numbers' 911 addresses with their carrier (ARCHITECTURE §11a, decision 31). CRITICAL module (100% branch coverage): it decides what Hickory is
told about where each number is.

After each publish, `sync_numbers` compares the numbers the organization holds (each at its site's validated emergency location) with what is
registered, and turns any difference into one carrier request (not for a phone system taken over in place: `not_checked` names its numbers). `send_open` emails open requests to the carrier; `close` records the carrier's
answer, and the numbers follow it. A number is unconfirmed from the moment its address differs from what the carrier last confirmed.
"""
from __future__ import annotations

import logging
import re
import time
import uuid
from typing import Any, Callable, Dict, List, Mapping, Optional, Tuple

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app import mail
from app.carrier import PROVIDER_CARRIERS
from app.config import settings
from app.models import (CarrierRequest, EmergencyLocation, EmergencyNumber, HeldNumber, PhoneSystem, PhoneSystemCarrier, PhoneSystemVersion,
                        Tenant, utcnow)

log = logging.getLogger("photonvox.emergency")
RETRY_FIRST_S, RETRY_MAX_S = 60.0, 3600.0
SAY_EVERY_S = 3600.0           # with no address to send to, the log says so once an hour while requests wait
_said: Dict[str, float] = {}
# A request whose email failed waits before the next try, doubling up to an hour (per worker process; a restart tries again at once).
_retry: Dict[uuid.UUID, Tuple[float, float]] = {}       # request id -> (next try, current wait)


def _clean(v: Any) -> str:
    """One line of printable text: an address can never add lines to the carrier's email (review M2; the API refuses them too)."""
    return re.sub(r"[\x00-\x1f\x7f]+", " ", str(v or ""))


def address_line(a: Mapping[str, Any]) -> str:
    unit = f", {_clean(a['unit'])}" if a.get("unit") else ""
    return f"{_clean(a.get('street'))}{unit}, {_clean(a.get('city'))}, {_clean(a.get('state'))} {_clean(a.get('zip'))}".strip()


def second_ways(document: Mapping[str, Any]) -> Dict[str, str]:
    """The numbers a document's 911 calls show on their second way out (docs/911-SECOND-WAY-OUT.md), each with its carrier."""
    return {x["emergency_backup"]["number"]: x["emergency_backup"]["carrier"] for part in ("sites", "users") for x in (document.get(part) or {}).values()
            if x.get("emergency_backup")}


def published(db: Session, ps: Optional[PhoneSystem]) -> Mapping[str, Any]:
    """The document that runs, as it is stored; empty before the first publish."""
    return (db.execute(select(PhoneSystemVersion.document).where(PhoneSystemVersion.phone_system_id == ps.id, PhoneSystemVersion.number == ps.published_version))
            .scalar_one_or_none() if ps else None) or {}


def sync_numbers(db: Session, ps: PhoneSystem, document: Mapping[str, Any], carrier: str = "htc") -> Optional[CarrierRequest]:
    """Register every number of the published document at its site's emergency location; returns the carrier request made, if any."""
    locs = {(str(loc.site_id), loc.key): loc for loc in db.execute(
        select(EmergencyLocation).where(EmergencyLocation.tenant_id == ps.tenant_id, EmergencyLocation.status == "validated")).scalars()}
    # Not a number held through a carrier with an API (Telnyx): it is registered through that carrier's API, never by an email. Every other number (no
    # held row, or any other carrier's name) takes the default way, as it always did.
    carriers = dict(db.execute(select(HeldNumber.number, HeldNumber.carrier).where(HeldNumber.number.in_(list(document.get("numbers", {}))))).all())
    desired: Dict[str, EmergencyLocation] = {}
    for number, n in document.get("numbers", {}).items():
        if carriers.get(number) in PROVIDER_CARRIERS:
            continue
        site = document["sites"][n["site"]]
        desired[number] = locs[(n["site"], site["emergency_location"])]       # the compiler refused any site without a validated location
    rows = {r.number: r for r in db.execute(select(EmergencyNumber).where(EmergencyNumber.tenant_id == ps.tenant_id)).scalars()}
    # A number Photon has since assigned to this organization may still carry its former holder's registration: it starts again here.
    moved = {r.number: r for r in db.execute(select(EmergencyNumber).where(EmergencyNumber.number.in_(list(desired)),
                                                                           EmergencyNumber.tenant_id != ps.tenant_id)).scalars()}
    items: List[Dict[str, Any]] = []
    for number, loc in sorted(desired.items()):
        row = rows.get(number)
        if row is None and number in moved:
            row = moved[number]
            row.tenant_id, row.location_id, row.confirmed_location_id, row.request_id, row.status = ps.tenant_id, None, None, None, "unconfirmed"
        if row is not None and row.carrier in PROVIDER_CARRIERS:
            # The number moved here from a carrier with an API (Telnyx's registration is that carrier's, not this one's): it starts again here.
            row.carrier, row.location_id, row.confirmed_location_id, row.confirmed_at, row.request_id, row.status = carrier, None, None, None, None, "unconfirmed"
        if row is None:
            row = EmergencyNumber(number=number, tenant_id=ps.tenant_id, carrier=carrier, status="unconfirmed")
            db.add(row)
        if row.location_id == loc.id and (row.request_id is not None or row.status == "confirmed"):
            continue                                       # already asked for (or confirmed at) this address
        row.location_id = loc.id
        if row.confirmed_location_id == loc.id:
            row.status, row.request_id = "confirmed", None   # moved back to where the carrier has it: nothing to ask
            continue
        row.status = "unconfirmed"
        items.append({"number": number, "action": "change" if row.confirmed_location_id else "add", "address": dict(loc.address)})
    for number, row in sorted(rows.items()):
        if row.carrier in PROVIDER_CARRIERS or number in desired or (row.location_id is None and row.request_id is not None):
            continue                                       # a carrier with an API's, or still held, or its removal already asked for
        pending = db.get(CarrierRequest, row.request_id) if row.request_id else None
        if row.confirmed_location_id is None and (pending is None or pending.status == "open"):
            if pending is not None:                        # never sent: take it out of the request instead of asking twice
                pending.items = [i for i in pending.items if i["number"] != number]
                if not pending.items:
                    pending.status, pending.closed_at, pending.note = "superseded", utcnow(), "nothing left to ask"
            db.delete(row)                                 # the carrier never had it: nothing to remove there
            continue
        row.location_id, row.status = None, "unconfirmed"  # the carrier has it, or may (a request was sent): ask for its removal
        items.append({"number": number, "action": "remove", "address": None})
    if not items:
        db.flush()
        return None
    asked = {i["number"] for i in items}
    for old in db.execute(select(CarrierRequest).where(CarrierRequest.tenant_id == ps.tenant_id, CarrierRequest.status == "open")).scalars():
        items += [i for i in old.items if i["number"] not in asked]     # an unsent request is folded into the new one
        asked |= {i["number"] for i in old.items}
        old.status, old.closed_at, old.note = "superseded", utcnow(), "folded into a later request"
    req = CarrierRequest(id=uuid.uuid4(), tenant_id=ps.tenant_id, carrier=carrier, method="email", items=sorted(items, key=lambda i: i["number"]))
    db.add(req)
    db.flush()
    for row in db.execute(select(EmergencyNumber).where(EmergencyNumber.tenant_id == ps.tenant_id, EmergencyNumber.number.in_(asked))).scalars():
        row.request_id = req.id
    return req


def not_checked(db: Session, tenant_id: uuid.UUID) -> List[Dict[str, Any]]:
    """The published numbers nothing here compares with the carrier: those with no 911 row. That is every number of a phone system taken over in
    place (app/engine/service.py leaves its 911 records to Photon, by hand), so a move there reaches no carrier by itself; not the number of a
    second way out, whose carrier is asked every hour (app/carrier/sweep.py). Read only: it asks nothing and stores nothing; it says which numbers
    these are and the address PhotonVox has for each."""
    ps = db.execute(select(PhoneSystem).where(PhoneSystem.tenant_id == tenant_id)).scalar_one_or_none()
    document = published(db, ps)
    if not document:
        return []
    checked = set(second_ways(document)) | set(db.execute(select(EmergencyNumber.number).where(EmergencyNumber.tenant_id == tenant_id)).scalars())
    locs = {(str(loc.site_id), loc.key): loc.id for loc in db.execute(select(EmergencyLocation).where(EmergencyLocation.tenant_id == tenant_id)).scalars()}
    out = []
    for number, n in sorted(document.get("numbers", {}).items()):
        if number not in checked:
            loc = locs.get((n["site"], document["sites"][n["site"]]["emergency_location"]))
            out.append({"number": number, "site_id": n["site"], "location_id": str(loc) if loc else None})
    return out


def _mirror(row: EmergencyNumber, h: HeldNumber, loc: Optional[EmergencyLocation], on_carrier: bool) -> None:
    """The mirror row of a carrier-with-an-API number: `confirmed` only when 911 leaves through that carrier (`on_carrier`: the phone system has its
    override, or this is the number of a second way out through it) AND the number is registered at the address the site has now (a hash of it) and
    in service, else `unconfirmed`."""
    from app.carrier.e911 import address_hash       # (e911 reads address_line from here)
    if loc is not None and on_carrier and h.state == "active" and h.e911_status == "registered" and h.e911_address_hash == address_hash(loc.address):
        row.status, row.confirmed_location_id, row.confirmed_at = "confirmed", loc.id, h.e911_at
    else:
        row.status, row.confirmed_location_id, row.confirmed_at = "unconfirmed", None, None


def sync_provider_numbers(db: Session, ps: PhoneSystem, document: Mapping[str, Any], provider: str = "telnyx") -> None:
    """The organization's numbers held through a carrier with an API (Telnyx): each one's 911 record mirrors what the carrier has (the staff route
    registered it: app/carrier/service.py), so the organization's emergency page is honest. No carrier request and no email: `_mirror` says which are
    `confirmed`.
    Numbers of this provider the document no longer holds are forgotten."""
    held = {h.number: h for h in db.execute(select(HeldNumber).where(HeldNumber.number.in_(list(document.get("numbers", {}))),
                                                                     HeldNumber.carrier == provider)).scalars()}
    locs = {(str(loc.site_id), loc.key): loc for loc in db.execute(
        select(EmergencyLocation).where(EmergencyLocation.tenant_id == ps.tenant_id, EmergencyLocation.status == "validated")).scalars()}
    override = db.get(PhoneSystemCarrier, ps.tenant_id)
    on_carrier, second = override is not None and override.provider == provider, second_ways(document)
    mine = {r.number: r for r in db.execute(select(EmergencyNumber).where(EmergencyNumber.tenant_id == ps.tenant_id,
                                                                         EmergencyNumber.carrier == provider)).scalars()}
    for number, n in sorted(document.get("numbers", {}).items()):
        h = held.get(number)
        if h is None:
            continue
        loc = locs[(n["site"], document["sites"][n["site"]]["emergency_location"])]
        row = db.get(EmergencyNumber, number)
        if row is None:
            row = EmergencyNumber(number=number)
            db.add(row)
        row.tenant_id, row.carrier, row.location_id, row.request_id = ps.tenant_id, provider, loc.id, None
        _mirror(row, h, loc, on_carrier or number in second)
    for number, row in mine.items():
        if number not in held:
            db.delete(row)
    db.flush()


def refresh_provider_number(db: Session, h: HeldNumber) -> None:
    """One carrier-with-an-API number's 911 status moved (registered, lost, failed, stale on a read: app/carrier/service.py): its mirror row, if a publish
    made one, is brought to what the carrier has now, the same way `sync_provider_numbers` does, so the organization's emergency page never stays
    `confirmed` for a registration the carrier no longer holds. A number no publish has mirrored has no row: nothing to refresh."""
    row = db.get(EmergencyNumber, h.number)
    if h.carrier not in PROVIDER_CARRIERS or row is None or row.carrier != h.carrier or row.tenant_id != h.tenant_id:
        return
    override = db.get(PhoneSystemCarrier, h.tenant_id)
    ps = db.execute(select(PhoneSystem).where(PhoneSystem.tenant_id == h.tenant_id)).scalar_one_or_none()
    leaves = (override is not None and override.provider == h.carrier) or h.number in second_ways(published(db, ps))
    _mirror(row, h, db.get(EmergencyLocation, row.location_id) if row.location_id else None, leaves)


def compose(req: CarrierRequest, organization: str) -> Dict[str, str]:
    """The email to Hickory: one line per number, the address as it should be in the 911 records, the request's id to reply about."""
    organization = _clean(organization)
    lines = []
    for i in req.items:
        what = {"add": "Add", "change": "Change", "remove": "Remove"}[i["action"]]
        lines.append(f"  {what:7} {i['number']}" + (f"  at  {address_line(i['address'])}" if i["address"] else "  (no longer in service with us)"))
    ref = str(req.id)[:8]
    body = (f"Hello,\n\nPlease update the 911 address records for these numbers ({organization}):\n\n" + "\n".join(lines)
            + f"\n\nPlease reply to confirm when the records are updated, quoting reference {ref}.\n\nThank you,\nPhoton (PhotonVox)\n")
    return {"subject": f"911 address update {ref}: {organization} ({len(req.items)} number{'s' if len(req.items) != 1 else ''})", "body": body}


def unsent(db: Session) -> int:
    """How many requests wait for an address to go to (December audit VOX-A-7: with none set nothing was sent and nothing said so)."""
    return 0 if settings.htc_e911_email else db.execute(select(func.count()).select_from(CarrierRequest).join(Tenant, Tenant.id == CarrierRequest.tenant_id)
                                                          .where(CarrierRequest.status == "open", CarrierRequest.method == "email", Tenant.demo.is_(False))).scalar() or 0


def send_open(db: Session, sender: mail.Sender = mail.send, clock: Callable[[], float] = time.monotonic) -> int:
    """Email every open request to the carrier's contact. Without an address or a mail token, requests stay open for staff to send by hand.

    Each request is committed as soon as it is sent, so a later one failing never sends it again (audit VOX-A-6); a failed one is logged and
    tried again after a growing wait. A demo organization's request is never sent to a carrier (audit DEMO-1): it is closed unsent."""
    if not settings.htc_e911_email:
        waiting = unsent(db)
        if waiting and _said.get("at", float("-inf")) + SAY_EVERY_S <= clock():
            _said["at"] = clock()
            log.warning("%d 911 address request(s) to the carrier are not sent: HTC_E911_EMAIL is not set. Send them by hand (Platform)", waiting)
        return 0
    sent = 0
    for req in db.execute(select(CarrierRequest).where(CarrierRequest.status == "open", CarrierRequest.method == "email")).scalars().all():
        tenant = db.get(Tenant, req.tenant_id)
        if tenant is not None and tenant.demo:
            req.status, req.closed_at, req.note = "superseded", utcnow(), "demo organization: never sent to a carrier"
            db.commit()
            continue
        now = clock()
        if _retry.get(req.id, (now, 0.0))[0] > now:
            continue
        msg = compose(req, tenant.name if tenant else str(req.tenant_id))
        try:
            ref = sender(settings.htc_e911_email, msg["subject"], msg["body"])
        except Exception as e:  # noqa: BLE001 - one request's failure must not hold back (or resend) the others
            wait = min(RETRY_MAX_S, max(RETRY_FIRST_S, _retry.get(req.id, (0.0, 0.0))[1] * 2))
            _retry[req.id] = (now + wait, wait)
            log.warning("carrier request %s not sent (next try in %d s): %s", req.id, wait, type(e).__name__)
            continue
        _retry.pop(req.id, None)
        if ref is None:
            continue
        mark_sent(db, req, ref)
        db.commit()
        sent += 1
    return sent


def mark_sent(db: Session, req: CarrierRequest, reference: str, method: Optional[str] = None) -> None:
    """Sent: by email (the message id), or by staff through the carrier's portal (the ticket number)."""
    req.status, req.sent_at, req.reference = "sent", utcnow(), reference[:200]
    if method:
        req.method = method
    for row in _numbers(db, req):
        row.status = "requested"


def close(db: Session, req: CarrierRequest, confirmed: bool, who_label: str, note: str = "") -> None:
    """The carrier's answer. Confirmed: its numbers are confirmed at the address asked for (a removed number is forgotten). Rejected: they stay
    unconfirmed and a new request is needed (after the address is corrected)."""
    req.status, req.closed_at, req.closed_by_label, req.note = ("confirmed" if confirmed else "rejected"), utcnow(), who_label[:320], note
    for row in _numbers(db, req):
        if not confirmed:
            row.status, row.request_id = "unconfirmed", None
        elif row.location_id is None:
            db.delete(row)
        else:
            row.status, row.confirmed_location_id, row.confirmed_at, row.request_id = "confirmed", row.location_id, utcnow(), None


def _numbers(db: Session, req: CarrierRequest) -> List[EmergencyNumber]:
    return list(db.execute(select(EmergencyNumber).where(EmergencyNumber.request_id == req.id)).scalars())
