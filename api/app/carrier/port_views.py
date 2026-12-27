"""What staff and customers read of a transfer (docs/PORTING.md, "API"): staff's whole view with what is missing and what must be right on the day, the list, and the few
things a customer's own page shows. CRITICAL module (100% branch coverage): what is not to be told is kept out here. Nothing here asks Telnyx, and nothing changes anything.

Never in an answer: the account number, the PIN, and to a customer anything but its numbers, how they stand and the confirmed day."""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.carrier import PROVIDER_CARRIERS, carrier, port_rules as rules, shown
from app.carrier.e911 import address_hash
from app.carrier.ports import day_takers, first_day, going, missing, numbers_of, opened, orders_of, paper_of, state_of, version, waits_for_us, why_no_cancel
from app.carrier.service import PROVIDER
from app.emergency import published
from app.models import (EmergencyLocation, EmergencyNumber, HeldNumber, PbxInstance, PhoneSystem, PortNumber, PortOrder, PortRequest, Site, Tenant, utcnow)

ENDED_SHOWN = timedelta(days=30)                 # a customer still sees one that ended this recently
ADMINISTRATORS = "Only a platform administrator can send or cancel a transfer. Ask one to do it."
OVER = "This transfer is over."


def _published(s: Session, tenant_id: uuid.UUID) -> Tuple[Optional[PhoneSystem], Mapping[str, Any]]:
    ps = s.execute(select(PhoneSystem).where(PhoneSystem.tenant_id == tenant_id)).scalar_one_or_none()
    return ps, published(s, ps)


def not_ringing(s: Session, r: PortRequest, numbers: Sequence[PortNumber]) -> List[str]:
    """The transfer's numbers that no published phone system of the organization names: calls to them would reach nobody."""
    named = _published(s, r.tenant_id)[1].get("numbers") or {}
    return [n.number for n in numbers if n.state != "canceled" and n.number not in named]


def has_gateway(s: Session, tenant_id: uuid.UUID) -> Optional[bool]:
    """Whether the organization's engine can take calls from Telnyx; None without a phone system."""
    ps = _published(s, tenant_id)[0]
    if ps is None:
        return None
    i, key = s.get(PbxInstance, ps.instance_id), carrier(PROVIDER).gateway
    return key in (i.own_gateways or {}) or any(u.get("key") == key for u in i.upstreams or [])


def _checklist(s: Session, r: PortRequest, orders: Sequence[PortOrder], numbers: Sequence[PortNumber], now: datetime) -> List[Dict[str, Any]]:
    """What must be right on the day, looked at each time. None of it stops the sending."""
    def line(key: str, ok: bool, text: str, link: Optional[str]) -> Dict[str, Any]:
        return {"key": key, "ok": ok, "text": text, "link": None if ok else link}
    silent = not_ringing(s, r, numbers)
    out = [line("rings", not silent, "Every number is in the published phone system and rings something." if not silent else
                f"{rules.listed(silent)} {'isn' if len(silent) == 1 else 'aren'}'t in the published phone system: calls to {'it' if len(silent) == 1 else 'them'} would reach nobody.", "numbers")]
    gateway = has_gateway(s, r.tenant_id)
    out.append(line("gateway", bool(gateway), "The engine has the Telnyx gateway." if gateway else "This organization has no phone system yet, so nothing rings for these numbers."
                    if gateway is None else "The engine has no Telnyx gateway yet, so calls from Telnyx would reach nobody.", None if gateway is None else "upstreams"))
    why = _without_911(s, r)
    out.append(line("911", not why, why or "Every site has a registered 911 number that stays.", "911"))
    d = paper_of(s, r, "letter")
    if d is None:
        out.append(line("letter", False, "The signed letter isn't here yet.", "papers"))
    else:
        # Looked at while something still waits for us: once it is sent, the letter that went with it is the one that counts, and no other can be uploaded.
        sent = None if waits_for_us(r, orders) else max((o.sent_at for o in orders if o.sent_at is not None), default=r.submitted_at)
        age = (rules.today(sent or now) - d.signed_on).days
        if sent is None and r.details_at is not None and r.details_at > d.uploaded_at:
            out.append(line("letter", False, "The name, the signer, the billing number or the address was changed after the letter was uploaded. If the letter says something else, it must "
                            "be signed again.", "papers"))
            return out
        out.append(line("letter", age < rules.LETTER_DAYS, f"The letter {'was' if sent else 'is'} {age} day{'' if age == 1 else 's'} old"
                        + (" when the transfer was sent." if sent else f". It must be sent before it is {rules.LETTER_DAYS} days old."), "papers"))
    return out


def _without_911(s: Session, r: PortRequest) -> str:
    """Why some site's 911 isn't settled without the numbers that are still on their way, in a sentence; empty when every site shows a registered one."""
    ps, doc = _published(s, r.tenant_id)
    if not doc.get("sites"):
        return "This organization has no published phone system yet, so no site has a 911 number."
    if ps.adoption is not None:
        return "This phone system was taken over as it was, so its 911 records are kept by hand. Check with its carrier that each site has a registered number that stays."
    names = {str(i): n for i, n in s.execute(select(Site.id, Site.name).where(Site.tenant_id == r.tenant_id)).all()}
    where = {(str(x.site_id), x.key): x for x in s.execute(select(EmergencyLocation).where(EmergencyLocation.tenant_id == r.tenant_id)).scalars()}
    for sid, site in sorted(doc["sites"].items()):
        number, loc = site["emergency_number"], where.get((sid, site["emergency_location"]))
        h, said = s.get(HeldNumber, number), s.get(EmergencyNumber, number)
        if h is not None and h.carrier in PROVIDER_CARRIERS:
            fine = h.state == "active" and h.e911_status == "registered" and loc is not None and h.e911_address_hash == address_hash(loc.address)
        else:
            fine = said is not None and said.status == "confirmed"
        if not fine:
            return f"{names.get(sid, 'A site')}'s 911 number, {shown(number)}, isn't registered at its address. That must be right before the numbers move."
    return ""


def _shape(holder: Mapping[str, Any], account: str) -> Dict[str, Any]:
    a = holder.get("address") or {}
    return {"name": holder.get("name") or "", "signer": holder.get("signer") or "", "billing_number": holder.get("billing_number") or "",
            "account_number": {"set": bool(account), "ends_in": account[-4:] if len(account) >= 8 else ""},
            "address": {k: a.get(k) or "" for k in ("street", "unit", "city", "state", "zip")}}


def _iso(t: Optional[datetime]) -> Optional[str]:
    return t.isoformat() if t is not None else None


def _all_confirmed(orders: Sequence[PortOrder]) -> Optional[datetime]:
    """The day, once every order that isn't canceled has one: the first of them."""
    there = [o.day_confirmed for o in orders if state_of(o) != "canceled"]
    return min(there) if there and None not in there else None


def view(s: Session, r: PortRequest, administrator: bool, now: Optional[datetime] = None) -> Dict[str, Any]:
    """The transfer as staff's page gets it. No Telnyx call, and never the account number or the PIN."""
    now = now or utcnow()
    orders, numbers = orders_of(s, r), numbers_of(s, r)
    tenant, first = s.get(Tenant, r.tenant_id), first_day(orders)
    lacking = missing(s, r, orders, numbers, now)
    todo = waits_for_us(r, orders)
    why_not = (OVER if r.closed_at is not None else "" if not todo else lacking[0]["text"] if lacking else "" if administrator else ADMINISTRATORS)
    no_cancel = OVER if r.closed_at is not None else why_no_cancel(r, going(orders), now) or ("" if administrator else ADMINISTRATORS)
    record, got = r.record or {}, r.record_state == "got"

    def paper(kind: str) -> Optional[Dict[str, Any]]:
        d = paper_of(s, r, kind)
        return {"name": d.name, "size": d.size, "signed_on": d.signed_on.isoformat() if d.signed_on else None, "uploaded_at": _iso(d.uploaded_at),
                "too_old_on": rules.too_old_on(kind, d.signed_on).isoformat() if d.signed_on else None} if d is not None else None

    def problems(o: PortOrder) -> List[Dict[str, Any]]:
        end = rules.ends_on(state_of(o), o.created_at, [o.problem_since]) if o.status == "exception" else None
        return [{"code": p["code"], "text": p["text"], "fix": fix, "paper": p["paper"], "ends_on": end.isoformat() if end else None}
                for p in o.problems for fix in (p["fixes"] or [None])]
    end = rules.ends_on(r.state, r.created_at, [o.problem_since for o in orders if o.status == "exception"]) if r.closed_at is None else None
    return {
        "id": str(r.id), "version": version(r), "tenant_id": str(r.tenant_id), "organization": tenant.name if tenant else "", "state": r.state, "note": r.note, "created_at": _iso(r.created_at),
        "created_by": r.created_by_label, "submitted_at": _iso(r.submitted_at), "checked_at": _iso(r.checked_at), "error": r.error, "ends_on": end.isoformat() if end else None,
        "numbers": [{"number": n.number, "state": n.state, "order_id": str(n.order_id) if n.order_id else None} for n in numbers],
        "holder": {**_shape(r.holder or {}, opened(r.account_number_sealed)), "pin": {"set": bool(r.pin_sealed)}},
        "scope": {"type": r.scope.get("type"), "rest": r.scope.get("rest"), "new_billing_number": r.scope.get("new_billing_number") or ""},
        "record": {"state": r.record_state, "asked_at": _iso(r.record_asked_at), "detail": r.record_detail, "provider": record.get("provider", "") if got else "",
                   "numbers": record.get("numbers", []) if got else [], "holder": _shape(record["holder"], opened(r.record_account_sealed)) if got else None},
        "papers": {"letter": paper("letter"), "bill": paper("bill")},
        "day": {"wished": _iso(r.day_wished), "confirmed": _iso(_all_confirmed(orders)), "change_until": _iso(first - rules.CHANGE_BEFORE) if first else None,
                "cancel_until": _iso(first - rules.CANCEL_BEFORE) if first else None},
        "orders": [{"id": str(o.id), "state": state_of(o), "telnyx_status": o.status, "support_key": o.support_key, "count": sum(n.order_id == o.id for n in numbers),
                    "confirmed": _iso(o.day_confirmed), "problems": problems(o)} for o in orders],
        "missing": lacking, "checklist": _checklist(s, r, orders, numbers, now), "comments": list(r.comments),
        "can": {"edit": waits_for_us(r, orders), "edit_day": bool(day_takers(orders, now)), "submit": todo and not why_not,
                "cancel": not no_cancel, "why_not_submit": why_not, "why_not_cancel": no_cancel},
    }


def rows(s: Session) -> List[Dict[str, Any]]:
    """Every transfer, open ones first, then the newest."""
    out = []
    for r, name in s.execute(select(PortRequest, Tenant.name).outerjoin(Tenant, Tenant.id == PortRequest.tenant_id)
                             .order_by(PortRequest.closed_at.is_not(None), PortRequest.created_at.desc())).all():
        orders, numbers = orders_of(s, r), numbers_of(s, r)
        first = _problem(r, orders)
        out.append({"id": str(r.id), "tenant_id": str(r.tenant_id), "organization": name or "", "state": r.state, "count": len(numbers), "first_number": numbers[0].number,
                    "canceled": sum(n.state == "canceled" for n in numbers), "day": _iso(first_day(orders) or _all_confirmed(orders)), "wished": _iso(r.day_wished),
                    "created_at": _iso(r.created_at), "checked_at": _iso(r.checked_at), "code": first["code"] if first else None, "text": reason(r, orders)})
    return out


def _problem(r: PortRequest, orders: Sequence[PortOrder]) -> Optional[Mapping[str, Any]]:
    return next((p for o in orders if state_of(o) == "attention" for p in o.problems), None) if r.state == "attention" else None


def reason(r: PortRequest, orders: Sequence[PortOrder]) -> Optional[str]:
    """Why it needs attention: the first problem's sentence. None while it doesn't."""
    first = _problem(r, orders)
    return first["text"] if first else "Telnyx shows a state PhotonVox doesn't know." if r.state == "attention" else None


def for_customer(s: Session, tenant_id: uuid.UUID) -> List[Dict[str, Any]]:
    """What the organization itself reads: which of its numbers are on their way, how it stands, and the day once it is confirmed. Nothing else, and nobody else's."""
    out = []
    for r in s.execute(select(PortRequest).where(PortRequest.tenant_id == tenant_id, or_(PortRequest.closed_at.is_(None), PortRequest.closed_at > utcnow() - ENDED_SHOWN))
                       .order_by(PortRequest.created_at)).scalars():
        orders, groups = {o.id: o for o in orders_of(s, r)}, {}
        for n in numbers_of(s, r):
            groups.setdefault((n.order_id, n.state), []).append(n.number)
        for (order_id, state), numbers in groups.items():
            o = orders.get(order_id)
            out.append({"numbers": numbers, "state": state, "day": _iso(o.day_confirmed) if o is not None else None})
    return out
