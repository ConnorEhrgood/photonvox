"""What staff do with a carrier that has an API (Telnyx; docs/TELNYX.md), behind the routes in app/routes/carriers.py and app/routes/platform.py. CRITICAL
module (100% branch coverage): it spends Photon's money (an order) and says what the 911 caller ID of a published phone system is registered at.

Every function takes a SYSTEM session (the sealed key and the numbers' carrier state are the system's own) and the person acting. Telnyx is reached
only through `client_factory(key)`, replaced in tests with the fake (tests/fake_telnyx.py); the key comes only from `carrier_connection`.

Rules that hold throughout:
  - An order is committed as `ordering` BEFORE Telnyx is asked, and the number is the primary key, so a double click or a retry meets the row and never
    places a second order. A POST whose outcome is unknown (the network, a 5xx) leaves the row `ordering` for the worker's sweep to resolve by reading
    the account; only a definite refusal marks it failed.
  - 911 is registered only from a validated emergency location of the number's own organization, never for a demo organization or a simulated engine.
  - Nothing here returns or stores the key, a response body or a street address in an audit row.
"""
from __future__ import annotations

import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Callable, Dict, List, Optional, Tuple

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app import audit, crypto
from app.carrier import balance as balances, carrier, e911, shown
from app.emergency import address_line, refresh_provider_number, second_ways
from app.carrier.telnyx import REFUSED_KEY, AccountNumber, Address, Balance, EmergencyState, NumberQuery, TelnyxClient, TelnyxError, is_registered
from app.config import settings
from app.models import (CarrierConnection, EmergencyLocation, HeldNumber, PbxInstance, PhoneSystem, PhoneSystemVersion, Site, Tenant, utcnow)

PROVIDER = "telnyx"
GIVE_UP = timedelta(minutes=30)                 # an order or a 911 registration that has made no progress this long is failed
TIMEOUT = "Telnyx did not finish in time; check in Telnyx."
POLLS, POLL_WAIT_S = 4, 2.0                     # an order is looked at this many times, this far apart, before the sweep takes over
client_factory: Callable[[str], TelnyxClient] = TelnyxClient


# Telnyx's words for a number that it lists while another provider has it: on its way here, a move here that failed, or gone to somebody else (docs/PORTING.md).
ELSEWHERE = frozenset({"port-pending", "port-failed", "ported-out"})
ON_ITS_WAY = "This number is on its way here from another provider. It changes only through its transfer (Platform, Transfers)."


class CarrierError(Exception):
    """A refusal with the HTTP status and body a staff route answers it with: {"code", "detail"} and any extra the caller needs."""

    def __init__(self, status: int, code: str, detail: str, **extra: Any) -> None:
        super().__init__(detail)
        self.status, self.body = status, {"code": code, "detail": detail, **extra}


@dataclass(frozen=True)
class Actor:
    """Who did it, for the audit log (a staff member, or the operator's command line, or nobody: the worker)."""
    id: Optional[uuid.UUID]
    label: str


SYSTEM = Actor(None, "PhotonVox")


def _audit(s: Session, who: Actor, action: str, tenant_id: Optional[uuid.UUID], number: str, **detail: Any) -> None:
    audit.record(s, actor_id=who.id, actor_label=who.label, actor_source="platform", action=action, tenant_id=tenant_id, target_type="number",
                 target_id=number, **detail)


def money(c: int) -> str:
    return f"${c // 100}.{c % 100:02d}"


# ---- the connection and the client ----

def connection(s: Session, provider: str = PROVIDER) -> CarrierConnection:
    conn = s.execute(select(CarrierConnection).where(CarrierConnection.provider == provider)).scalar_one_or_none()
    if conn is None:
        raise CarrierError(409, "carrier_not_connected", "Telnyx is not connected. An operator sets the key with `manage carrier-set telnyx`.")
    return conn


def make_client(conn: CarrierConnection, factory: Optional[Callable[[str], TelnyxClient]] = None) -> TelnyxClient:
    return (factory or client_factory)(crypto.unseal(conn.api_key_sealed))


def failure(s: Session, conn: CarrierConnection, e: TelnyxError) -> CarrierError:
    """A Telnyx failure as the staff route's refusal. A refused key or an unreachable Telnyx is also kept on the connection, for the Upstreams page
    (committed now: the route's own work is rolled back by the error). An unreachable Telnyx never replaces the refused-key sentence (that one stays
    until a key is proved: the sweep's latch reads it). A call not made for want of time (the sweep's deadline) is no failure of Telnyx's."""
    if e.out_of_time:
        return CarrierError(502, "out_of_time", e.message)
    if e.key_refused or (e.transient and conn.last_error != REFUSED_KEY):
        conn.last_error = e.message
        s.commit()
    if e.key_refused:
        return CarrierError(502, "carrier_refused", e.message)
    return CarrierError(502, "carrier_unreachable" if e.transient else "carrier_error", e.message)


def keep_balance(conn: CarrierConnection, read: Balance, at: datetime) -> None:
    """A balance just read: it proves the key too, so an error kept from before is gone."""
    conn.last_balance, conn.last_ok_at, conn.last_error = balances.keep(read.as_dict(), conn.last_balance, at), at, ""


# ---- the status page ----

def _low_cents() -> int:
    """Under how many cents the page warns (CARRIER_LOW_BALANCE)."""
    return round(settings.carrier_low_balance * 100)


def status(s: Session, provider: str = PROVIDER) -> Dict[str, Any]:
    """The carrier as Platform shows it: no Telnyx call, no key."""
    conn = s.execute(select(CarrierConnection).where(CarrierConnection.provider == provider)).scalar_one_or_none()
    if conn is None:
        return {"provider": provider, "connected": False, "gateway_key": PROVIDER, "connection_id": None, "connection_name": None, "profile_id": None,
                "profile_name": None, "engine": None, "balance": None, "low_balance_cents": _low_cents(), "checked_at": None, "last_error": "",
                "numbers": {"active": 0, "ordering": 0, "e911_registered": 0}, "instances": []}
    held = s.execute(select(HeldNumber).where(HeldNumber.carrier == provider)).scalars().all()
    instances = s.execute(select(PbxInstance).order_by(PbxInstance.name)).scalars().all()
    return {"provider": provider, "connected": True, "gateway_key": conn.gateway_key, "connection_id": conn.connection_id,
            "connection_name": conn.connection_name, "profile_id": conn.profile_id, "profile_name": conn.profile_name,
            "engine": {"address": conn.engine_address, "port": conn.engine_port},
            "balance": {k: v for k, v in (conn.last_balance or {}).items() if k != "low_since"} or None, "low_balance_cents": _low_cents(),
            "checked_at": conn.last_ok_at.isoformat() if conn.last_ok_at else None, "last_error": conn.last_error,
            "numbers": {"active": sum(n.state == "active" for n in held), "ordering": sum(n.state == "ordering" for n in held),
                        "e911_registered": sum(n.e911_status == "registered" for n in held)},
            "instances": [{"name": i.name, "gateway_present": conn.gateway_key in (i.own_gateways or {}) or any(u.get("key") == conn.gateway_key for u in i.upstreams or [])}
                          for i in instances]}


def check(s: Session, who: Actor, factory: Optional[Callable[[str], TelnyxClient]] = None) -> Dict[str, Any]:
    """Ask Telnyx for the balance (the one call): proves the key still works and refreshes what the page shows."""
    conn = connection(s)
    try:
        balance = make_client(conn, factory).balance()
    except TelnyxError as e:
        raise failure(s, conn, e)
    keep_balance(conn, balance, utcnow())
    audit.record(s, actor_id=who.id, actor_label=who.label, actor_source="platform", action="carrier.checked", target_type="carrier", target_id=PROVIDER)
    s.commit()
    return status(s)


def search(s: Session, q: NumberQuery) -> Dict[str, Any]:
    conn = connection(s)
    try:
        found = make_client(conn).search(q)
    except TelnyxError as e:
        raise failure(s, conn, e)
    return {"results": [{"number": n.number, "type": n.type, "city": n.city, "state": n.state, "monthly_cents": n.monthly_cents,
                         "upfront_cents": n.upfront_cents, "currency": n.currency, "e911_capable": n.e911_capable} for n in found],
            "searched_at": utcnow().isoformat()}


# ---- ordering ----

def order_body(row: HeldNumber, adopted: bool = False) -> Dict[str, Any]:
    return {"number": row.number, "state": row.state, "tenant_id": str(row.tenant_id) if row.tenant_id else None, "monthly_cents": row.monthly_cents,
            "upfront_cents": row.upfront_cents, "adopted": adopted}


def _order_failed(s: Session, row: HeldNumber, who: Actor, detail: str) -> str:
    before, row.tenant_id, row.state, row.state_detail = row.tenant_id, None, "failed", detail[:300]
    _audit(s, who, "number.order_failed", before, row.number, provider=PROVIDER, detail=detail[:200])
    s.commit()
    return "failed"


def resolve_order(s: Session, client: TelnyxClient, conn: CarrierConnection, row: HeldNumber, who: Actor) -> str:
    """Where an order stands, read from Telnyx: `active` (on the account and on our connection: the row is made so), `failed`, or `ordering`. An order
    placed whose answer was lost has no order id: the account itself is read."""
    if row.provider_order_ref:
        order = client.get_order(row.provider_order_ref)
        if order.status == "failure":
            return _order_failed(s, row, who, "Telnyx did not complete the order.")
        if order.status != "success":
            return "ordering"
    account = client.find_number(row.number)
    if account is None or account.status in ELSEWHERE:
        return "ordering"
    if account.connection_id != conn.connection_id:
        client.set_connection(account.id, conn.connection_id)
    row.provider_ref, row.state, row.state_detail = account.id, "active", ""
    _audit(s, who, "number.ordered", row.tenant_id, row.number, provider=PROVIDER, order_ref=row.provider_order_ref, monthly_cents=row.monthly_cents,
           upfront_cents=row.upfront_cents, adopted=False)
    if row.tenant_id is not None:
        _audit(s, who, "number.assigned", row.tenant_id, row.number, before=None, after=str(row.tenant_id))
    s.commit()
    return "active"


def adopt(s: Session, who: Actor, conn: CarrierConnection, client: TelnyxClient, account: AccountNumber, tenant_id: Optional[uuid.UUID],
          note: str) -> HeldNumber:
    """A number already on the Telnyx account becomes Photon's stock: no order, no spend. One with no connection is put on ours; one that sits on
    another connection is a live number somebody else uses and is refused (409 on_other_connection): it is never moved from here."""
    if account.connection_id not in ("", conn.connection_id):
        raise CarrierError(409, "on_other_connection", "That number is in use on another Telnyx connection. Move it in Telnyx first if it should be used here.")
    if account.status in ELSEWHERE:
        raise CarrierError(409, "not_in_service", "Telnyx lists that number, but another provider has it, so it can't be used here. Move it in with a transfer (Platform, Transfers).")
    if account.connection_id != conn.connection_id:
        client.set_connection(account.id, conn.connection_id)
    row = HeldNumber(number=account.number, tenant_id=tenant_id, carrier=PROVIDER, note=note, state="active", provider_ref=account.id,
                     ordered_by_label=who.label[:320])
    s.add(row)
    _audit(s, who, "number.ordered", tenant_id, account.number, provider=PROVIDER, adopted=True)
    if tenant_id is not None:
        _audit(s, who, "number.assigned", tenant_id, account.number, before=None, after=str(tenant_id))
    s.commit()
    return row


def order_number(s: Session, who: Actor, number: str, tenant_id: Optional[uuid.UUID], note: str, expect_monthly: int, expect_upfront: int,
                 sleep: Callable[[float], None] = time.sleep, adopt_existing: bool = False) -> Tuple[int, Dict[str, Any]]:
    """Buy a number from Telnyx and put it on the connection. Returns (HTTP status, body). A number the account already has is taken (adopted: nothing
    is spent) only when `adopt_existing` is sent: otherwise it is refused, so a click meant as an order never takes a number that is not for sale."""
    tenant = s.get(Tenant, tenant_id) if tenant_id is not None else None
    if tenant_id is not None and tenant is None:
        raise CarrierError(404, "no_organization", "There is no such organization.")
    if tenant is not None and tenant.demo:
        raise CarrierError(409, "demo_never_ordered", "A demo organization never gets a real number.")
    conn = connection(s)
    held = s.get(HeldNumber, number)
    if held is not None:
        if held.carrier != conn.provider:
            raise CarrierError(409, "held_elsewhere", "Photon already holds this number with another carrier.")
        if held.state == "failed":
            raise CarrierError(409, "held_failed", "The last order failed: give it back, then order again.")
        if held.state == "porting":
            raise CarrierError(409, "number_porting", ON_ITS_WAY)
        return 200, order_body(held)
    client = make_client(conn)
    try:
        account = client.find_number(number)
        if account is not None:
            if not adopt_existing:
                raise CarrierError(409, "already_on_account", "Telnyx already has this number on Photon's account. Use it without paying, or pick another.")
            return 201, order_body(adopt(s, who, conn, client, account, tenant_id, note), adopted=True)
        offer = client.available(number)
    except TelnyxError as e:
        raise failure(s, conn, e)
    if offer is None:
        raise CarrierError(409, "not_available", "That number was just taken. Search again.")
    if (offer.monthly_cents, offer.upfront_cents) != (expect_monthly, expect_upfront):
        raise CarrierError(409, "price_changed", f"The price changed: it is now {money(offer.upfront_cents)} once and {money(offer.monthly_cents)} a month. "
                           "Confirm it again.", monthly_cents=offer.monthly_cents, upfront_cents=offer.upfront_cents)
    row = HeldNumber(number=number, tenant_id=tenant_id, carrier=PROVIDER, note=note, state="ordering", monthly_cents=offer.monthly_cents,
                     upfront_cents=offer.upfront_cents, ordered_at=utcnow(), ordered_by_label=who.label[:320])
    s.add(row)
    _audit(s, who, "number.order_requested", tenant_id, number, provider=PROVIDER, monthly_cents=offer.monthly_cents, upfront_cents=offer.upfront_cents)
    try:
        s.commit()                              # before Telnyx is asked: the number is the key, so no second order can follow this one
    except IntegrityError:                      # the same order, a moment ago, from another request: it is the one that orders
        s.rollback()
        return 200, order_body(s.get(HeldNumber, number))
    try:
        order = client.order(number, conn.connection_id, f"photonvox:{number}")
    except TelnyxError as e:
        if e.status is None or e.status >= 500:  # the order may have been placed: the row stays, and the sweep reads the account
            failure(s, conn, e)
            return 202, order_body(row)
        _order_failed(s, row, who, e.message)
        raise failure(s, conn, e) if e.key_refused else CarrierError(409, "order_failed", e.message)
    row.provider_order_ref = order.id[:40]
    s.commit()
    state = "ordering"
    for attempt in range(POLLS):
        try:
            state = resolve_order(s, client, conn, row, who)
        except TelnyxError:
            break                                # Telnyx is not answering: the sweep resolves it
        if state != "ordering":
            break
        if attempt < POLLS - 1:
            sleep(POLL_WAIT_S)
    if state == "failed":
        raise CarrierError(409, "order_failed", row.state_detail)
    return (201 if state == "active" else 202), order_body(row)


# ---- 911 ----

def _document_names(doc: Dict[str, Any], number: str) -> bool:
    """Whether a phone system document uses the number: an inbound number, a site's 911 number or caller ID, a user's caller ID or direct number, a second
    way out for 911."""
    return (number in (doc.get("numbers") or {}) or number in second_ways(doc)
            or any(number in (site.get("emergency_number"), site.get("caller_id")) for site in (doc.get("sites") or {}).values())
            or any(number in (user.get("caller_id"), user.get("direct_number")) for user in (doc.get("users") or {}).values()))


def in_use(s: Session, tenant_id: uuid.UUID, number: str) -> bool:
    """Whether the organization's draft or published version names the number: as an inbound number, a site's 911 number or caller ID, or a user's
    caller ID or direct number (any of them would make the next publish fail, or send a call out as a number the organization no longer has)."""
    ps = s.execute(select(PhoneSystem).where(PhoneSystem.tenant_id == tenant_id)).scalar_one_or_none()
    if ps is None:
        return False
    docs = [ps.draft or {}]
    if ps.published_version is not None:
        live = s.execute(select(PhoneSystemVersion).where(PhoneSystemVersion.phone_system_id == ps.id,
                                                          PhoneSystemVersion.number == ps.published_version)).scalar_one_or_none()
        docs.append(live.document if live else {})
    return any(_document_names(d, number) for d in docs)


def _number(s: Session, number: str) -> HeldNumber:
    row = s.get(HeldNumber, number)
    if row is None:
        raise CarrierError(404, "no_number", "Photon does not hold this number.")
    if row.carrier != PROVIDER:
        raise CarrierError(409, "not_telnyx", "Only a number held through Telnyx is registered for 911 here; Hickory's are handled by Hickory.")
    return row


def _location_address(s: Session, row: HeldNumber) -> Optional[Dict[str, Any]]:
    loc = s.get(EmergencyLocation, row.e911_location_id) if row.e911_location_id else None
    return dict(loc.address) if loc is not None else None


def e911_body(s: Session, row: HeldNumber) -> Dict[str, Any]:
    return {"number": row.number, "e911": e911.staff_view(row, _location_address(s, row))}


def locations(s: Session, number: str) -> List[Dict[str, Any]]:
    """The number's organization's validated emergency locations: what staff may register it at."""
    row = _number(s, number)
    if row.tenant_id is None:
        raise CarrierError(409, "not_assigned", "Assign the number to an organization first.")
    rows = s.execute(select(EmergencyLocation, Site.name).outerjoin(Site, Site.id == EmergencyLocation.site_id).where(
        EmergencyLocation.tenant_id == row.tenant_id, EmergencyLocation.status == "validated").order_by(Site.name, EmergencyLocation.key)).all()
    return [{"id": str(loc.id), "site_name": name or "", "key": loc.key, "address_line": address_line(loc.address),
             "address": dict(loc.address)} for loc, name in rows]


def _never_demo(s: Session, tenant_id: uuid.UUID) -> bool:
    tenant = s.get(Tenant, tenant_id)
    ps = s.execute(select(PhoneSystem).where(PhoneSystem.tenant_id == tenant_id)).scalar_one_or_none()
    instance = s.get(PbxInstance, ps.instance_id) if ps is not None else None
    return bool(tenant is not None and tenant.demo) or bool(instance is not None and instance.simulated)


def _from_telnyx(row: HeldNumber, state: Any) -> Optional[Tuple[str, str]]:
    """The number's 911 status and its plain detail from what Telnyx now says of it (the address record PhotonVox made is `row.e911_address_ref`).
    None when Telnyx did not say (no status anywhere): nothing is concluded from silence."""
    if state.status == "unknown":
        return None
    if is_registered(state, row.e911_address_ref):
        return "registered", ""
    if state.status == "provisioning" and state.enabled:
        return "provisioning", ""
    if state.status == "provisioning-failed":
        return "failed", "Telnyx could not set up 911 for this number. Check the address in Telnyx or ask Telnyx support."
    if state.status == "deprovisioning":
        return "failed", "Telnyx is turning 911 off for this number."
    if not state.enabled:
        return "failed", "Telnyx shows 911 turned off for this number."
    return "failed", "Telnyx has a different 911 address on this number."


def _apply(s: Session, row: HeldNumber, who: Actor, new: str, detail: str) -> None:
    """Move the row's 911 status. Every move is audited with where it came from and where it went. A move brings the organization's mirror of the number
    (the 911 record its emergency page reads) up to date in the same transaction, so that page never stays `confirmed` for a registration the carrier no
    longer holds."""
    old = row.e911_status
    row.e911_detail = detail[:300]
    if new == "registered":
        row.e911_at = utcnow()
    if new == old:
        return
    row.e911_status = new
    extra = {"provider": PROVIDER, "from": old, "to": new, "address_ref": row.e911_address_ref}
    if new == "registered":
        _audit(s, who, "number.e911_registered", row.tenant_id, row.number, **extra)
    elif new == "failed":
        _audit(s, who, "number.e911_lost" if old == "registered" else "number.e911_failed", row.tenant_id, row.number, detail=detail[:200], **extra)
    else:
        _audit(s, who, f"number.e911_{new}", row.tenant_id, row.number, **extra)
    refresh_provider_number(s, row)


def register_e911(s: Session, who: Actor, number: str, location_id: uuid.UUID) -> Tuple[int, Dict[str, Any]]:
    """Register the number's 911 address with Telnyx and wait for Telnyx to say `active`. Returns (200 | 202, {"number", "e911"})."""
    row = _number(s, number)
    if row.state == "porting":
        raise CarrierError(409, "number_porting", f"{shown(number)} is still with the old provider. Its 911 address can be registered once it has moved.")
    if row.state != "active":
        raise CarrierError(409, "not_active", "The number is not in service with Telnyx yet.")
    if row.tenant_id is None:
        raise CarrierError(409, "not_assigned", "Assign the number to an organization first.")
    if _never_demo(s, row.tenant_id):
        raise CarrierError(409, "demo_never_registered", "Demo organizations never register real 911 addresses.")
    loc = s.get(EmergencyLocation, location_id)
    if loc is None:
        raise CarrierError(404, "no_location", "There is no such 911 location.")
    if loc.tenant_id != row.tenant_id or loc.status != "validated":
        raise CarrierError(422, "location_not_validated", "Pick a 911 location of this organization that Photon staff have validated.")
    conn = connection(s)
    digest = e911.address_hash(loc.address)
    if row.e911_location_id == loc.id and row.e911_address_hash == digest and row.e911_status in ("registered", "provisioning"):
        return 200, e911_body(s, row)
    client = make_client(conn)
    address = e911.address_from_location(loc.address)
    # An address record is immutable and free: the organization's other numbers at this very address share one.
    # This number's own record is reused first (a number put back to an address it had before).
    ref = row.e911_address_ref if row.e911_address_ref and row.e911_address_hash == digest else s.execute(
        select(HeldNumber.e911_address_ref).where(HeldNumber.tenant_id == row.tenant_id, HeldNumber.number != number, HeldNumber.e911_address_hash == digest,
                                                  HeldNumber.e911_address_ref != "").limit(1)).scalar()
    _audit(s, who, "number.e911_requested", row.tenant_id, number, provider=PROVIDER, location=str(loc.id), address_ref=ref or "")
    s.commit()                                   # the request is on record before Telnyx is written to
    reused = ref is not None
    try:
        if ref is None:
            ref = _new_address(s, client, row.tenant_id, loc, address)
    except TelnyxError as e:
        raise failure(s, conn, e)
    # The new address is stored as `provisioning`, committed BEFORE Telnyx is asked to turn 911 on there: a stored address and its hash never name a
    # registration Telnyx does not hold while the row says `registered` (a number registered before drops out of `registered` here, so the publish gate
    # refuses it until Telnyx says active at this address).
    row.e911_address_ref, row.e911_location_id, row.e911_address_hash, row.e911_at = ref, loc.id, digest, utcnow()
    _apply(s, row, who, "provisioning", "")
    s.commit()
    state, e = _enable(client, row, ref)
    if e is not None and reused and _dead_record(e):
        # The address record we reused is gone at Telnyx (deleted in its portal): drop it from the number, make a new record from the location, and
        # ask once more. Never again: a second refusal is stored as it is, with no stale reference left on the number.
        _audit(s, who, "number.e911_address_dropped", row.tenant_id, number, provider=PROVIDER, address_ref=ref, detail=e.message[:200])
        row.e911_address_ref, row.e911_address_hash = "", ""
        s.commit()
        try:
            ref = _new_address(s, client, row.tenant_id, loc, address)
        except (CarrierError, TelnyxError) as again:
            _apply(s, row, who, "failed", again.message if isinstance(again, TelnyxError) else again.body["detail"])
            s.commit()
            raise failure(s, conn, again) if isinstance(again, TelnyxError) else again
        row.e911_address_ref, row.e911_address_hash, row.e911_at = ref, digest, utcnow()
        _audit(s, who, "number.e911_requested", row.tenant_id, number, provider=PROVIDER, location=str(loc.id), address_ref=ref)
        s.commit()
        state, e = _enable(client, row, ref)
    if e is not None:
        if e.key_refused:                        # nothing was done at Telnyx; the row says so (staff register again once the key is proved)
            _apply(s, row, who, "failed", e.message)
            raise failure(s, conn, e)
        if e.transient:                          # the request may have reached Telnyx: the sweep reads it back
            _apply(s, row, who, "provisioning", "Telnyx is setting this up. Check again in a few minutes.")
            s.commit()
            return 202, e911_body(s, row)
        _apply(s, row, who, "failed", e.message)
        s.commit()
        return 200, e911_body(s, row)
    new, detail = _from_telnyx(row, state) or ("provisioning", "")        # no status in the answer: the sweep reads it back
    _apply(s, row, who, new, detail)
    s.commit()
    return (202 if new == "provisioning" else 200), e911_body(s, row)


def _new_address(s: Session, client: TelnyxClient, tenant_id: uuid.UUID, loc: EmergencyLocation, address: Address) -> str:
    """A new address record at Telnyx from the location: validated first (an address Telnyx can not use is a CarrierError that suggests its own), then made."""
    check = client.validate_address(address)
    if not check.valid:
        raise CarrierError(422, "address_invalid", f"Telnyx can not use this address for 911: {check.message or 'it did not validate'}",
                           suggested=None if check.suggested is None else {"street": check.suggested.street, "unit": check.suggested.unit,
                                                                            "city": check.suggested.city, "state": check.suggested.state,
                                                                            "zip": check.suggested.zip})
    tenant = s.get(Tenant, tenant_id)
    return client.create_address(address, (tenant.name if tenant else "")[:80], f"photonvox:{loc.id}")


def _enable(client: TelnyxClient, row: HeldNumber, ref: str) -> Tuple[Optional[EmergencyState], Optional[TelnyxError]]:
    """One enable_emergency, as (what Telnyx answered, None) or (None, the refusal). A POST: never repeated by the client."""
    try:
        return client.enable_emergency(row.provider_ref, ref, True), None
    except TelnyxError as e:
        return None, e


def _dead_record(e: TelnyxError) -> bool:
    """Telnyx answered with a 4xx that is about this call (not the key, not a rate limit or an outage): a reused address record may be the cause."""
    return not e.key_refused and not e.transient and e.status is not None and 400 <= e.status < 500


def _on_account(client: TelnyxClient, number: str) -> Optional[AccountNumber]:
    """The number on the account; gone only when TWO reads in a row say so (one empty answer is not proof)."""
    return client.find_number(number) or client.find_number(number)


def _e911_read(row: HeldNumber, client: TelnyxClient) -> Optional[Tuple[str, str]]:
    """The number's 911 as Telnyx says it now, or None (Telnyx did not say). A bad answer for a number that was not failed is read once more at once, and
    counts only when the second agrees: one odd read never turns a working 911 into a lost one."""
    got = _from_telnyx(row, client.emergency_state(row.provider_ref))
    if got is not None and got[0] == "failed" and row.e911_status != "failed":
        again = _from_telnyx(row, client.emergency_state(row.provider_ref))
        return again if again is None or again[0] != "failed" else got
    return got


def refresh(s: Session, who: Actor, number: str, client: Optional[TelnyxClient] = None, conn: Optional[CarrierConnection] = None) -> Dict[str, Any]:
    """Read the number back from Telnyx and bring its state and 911 status up to date (the staff's "Check again", and the sweep's way). Nothing turns
    bad on a single read (the number gone, 911 lost: two reads in a row must agree), and a number that was marked bad and is now good again is healed,
    audited."""
    row = _number(s, number)
    conn = conn or connection(s)
    client = client or make_client(conn)
    try:
        if row.state == "ordering":
            resolve_order(s, client, conn, row, who)
        elif not row.provider_ref and row.state == "failed" and client.find_number(number) is not None:
            resolve_order(s, client, conn, row, who)     # given up on, and Telnyx finished it after all (it is billed): ours, unassigned
        elif row.provider_ref and row.state == "active" and _on_account(client, number) is None:
            row.state, row.state_detail = "failed", "Telnyx no longer has this number."
            _audit(s, who, "number.order_failed", row.tenant_id, number, provider=PROVIDER, detail="no longer on the account")
        elif row.provider_ref and row.state == "failed" and client.find_number(number) is not None:
            row.state, row.state_detail = "active", ""
            _audit(s, who, "number.recovered", row.tenant_id, number, provider=PROVIDER, **{"from": "failed", "to": "active"})
        if row.state == "active" and row.e911_status != "none":
            got = _e911_read(row, client)
            if got is not None:
                _apply(s, row, who, got[0], got[1])
        if row.provider_ref or row.state == "failed":
            row.checked_at = utcnow()
    except TelnyxError as e:
        raise failure(s, conn, e)
    refresh_provider_number(s, row)              # also when nothing moved: a site's address changed in place ("stale"), or the number left the account
    s.commit()
    return {"number": number, "state": row.state, **e911_body(s, row)}


def confirmed(number: str, confirm: Optional[str]) -> None:
    """A destructive staff action on a Telnyx number is asked for with the number typed back (`confirm`), so a stray request can not do it."""
    if confirm != number:
        raise CarrierError(422, "confirm_required", "Send the number itself as `confirm` to do this.")


def deregister_e911(s: Session, who: Actor, number: str, confirm: Optional[str] = None) -> Dict[str, Any]:
    """Turn the number's 911 off at Telnyx and forget its registration. Never while a phone system names the number: its next publish would fail.
    `confirm` must be the number."""
    row = _number(s, number)
    confirmed(number, confirm)
    if row.tenant_id is not None and in_use(s, row.tenant_id, number):
        raise CarrierError(409, "in_use", "Its organization's phone system still uses this number (published or in the draft): take it out there first.")
    if row.e911_status != "none":
        conn = connection(s)
        try:
            make_client(conn).enable_emergency(row.provider_ref, row.e911_address_ref, False)
        except TelnyxError as e:
            raise failure(s, conn, e)
        was = row.e911_status
        row.e911_status, row.e911_address_ref, row.e911_location_id, row.e911_address_hash, row.e911_at, row.e911_detail = "none", "", None, "", None, ""
        _audit(s, who, "number.e911_removed", row.tenant_id, number, provider=PROVIDER, **{"from": was, "to": "none"})
        refresh_provider_number(s, row)
        s.commit()
    return e911_body(s, row)


def release_number(s: Session, who: Actor, number: str, confirm: Optional[str] = None) -> None:
    """Give a Telnyx number back: only unassigned, and not while an order is in flight. Irreversible; the upfront cost is not refunded. `confirm` must
    be the number."""
    row = _number(s, number)
    if row.state == "porting":
        raise CarrierError(409, "number_porting", ON_ITS_WAY)
    confirmed(number, confirm)
    if row.tenant_id is not None:
        raise CarrierError(409, "assigned", "Unassign it from its organization first.")
    if row.state == "ordering":
        raise CarrierError(409, "ordering", "Telnyx is still processing the order.")
    conn = connection(s)
    client, ref = make_client(conn), row.provider_ref
    try:
        if not ref:
            # An order given up on has no id here, and Telnyx may have finished it since: the account is asked, or the charge would go on unseen
            # (December audit VOX-A-8). One that sits on another connection is somebody else's by now: never given back from here.
            account = client.find_number(number)
            if account is not None and account.connection_id not in ("", conn.connection_id):
                raise CarrierError(409, "on_other_connection", "Telnyx has that number on another connection. Look at it in Telnyx first.")
            ref = account.id if account is not None else ""
        if ref:
            client.release(ref)
    except TelnyxError as e:
        raise failure(s, conn, e)
    s.delete(row)
    _audit(s, who, "number.released", None, number, provider=PROVIDER)
    s.commit()


def held_rows(db: Session) -> List[Dict[str, Any]]:
    """Every held number as Platform's Number stock lists it: the original keys, and for a Telnyx number its state, price and 911 (null for HTC's)."""
    rows = db.execute(select(HeldNumber, Tenant.name).outerjoin(Tenant, Tenant.id == HeldNumber.tenant_id).order_by(HeldNumber.number)).all()
    wanted = {n.e911_location_id for n, _ in rows if n.e911_location_id}
    addresses = {loc.id: dict(loc.address) for loc in db.execute(select(EmergencyLocation).where(EmergencyLocation.id.in_(wanted))).scalars()} if wanted else {}
    return [{"number": n.number, "tenant_id": str(n.tenant_id) if n.tenant_id else None, "organization": name, "carrier": n.carrier, "note": n.note,
             "state": n.state, "state_detail": n.state_detail, "provider": n.carrier if n.carrier == PROVIDER else None, "monthly_cents": n.monthly_cents,
             "upfront_cents": n.upfront_cents, "ordered_at": n.ordered_at.isoformat() if n.ordered_at else None,
             "e911": e911.staff_view(n, addresses.get(n.e911_location_id)) if n.carrier == PROVIDER else None} for n, name in rows]


def customer_rows(db: Session, tenant_id: uuid.UUID) -> List[Dict[str, Any]]:
    """The organization's numbers as its admins read them: the carrier's name and, for a Telnyx number, its 911 in plain words (no ids, no prices)."""
    rows = db.execute(select(HeldNumber).where(HeldNumber.tenant_id == tenant_id).order_by(HeldNumber.number)).scalars().all()
    wanted = {n.e911_location_id for n in rows if n.e911_location_id}
    addresses = {loc.id: dict(loc.address) for loc in db.execute(select(EmergencyLocation).where(EmergencyLocation.id.in_(wanted))).scalars()} if wanted else {}
    return [{"number": n.number, "carrier": n.carrier, "carrier_label": carrier(n.carrier).label,
             "e911": e911.customer_view(n, addresses.get(n.e911_location_id)) if n.carrier == PROVIDER else None} for n in rows]
