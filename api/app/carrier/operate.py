"""What the operator does by hand about a carrier (`python -m app.manage …`; docs/TELNYX.md): connect the carrier with its key (read on standard input,
proved by a call first), adopt a number the account already has, give an engine its own gateway's id, and switch one organization's phone system to the
carrier's routes. Each writes the audit log with the operator's name and prints JSON with no secret in it. Refusals are `SystemExit` sentences.

Nothing here writes to an engine or to Telnyx: `set-own-gateway` only records the id of a gateway the engine already has (and reads the engine once to
prove it is there), and the carrier's routes reach the engine at the next publish."""
from __future__ import annotations

import re
import uuid
from typing import Any, Callable, Dict, List, Optional

from pydantic import ValidationError
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app import audit, crypto
from app.carrier import carrier, service
from app.carrier.telnyx import TelnyxClient, TelnyxError
from app.compiler.compile import CompileError, compile_plan
from app.document.model import PhoneSystem as Document
from app.emergency import published, second_ways
from app.engine import service as engine_service, upstreams
from app.models import CarrierConnection, HeldNumber, PbxInstance, PhoneSystem, PhoneSystemCarrier, Tenant, utcnow

OPERATOR = "operator (app.manage)"
WHO = service.Actor(None, OPERATOR)
KEY = re.compile(r"^KEY[A-Za-z0-9_-]{16,}$")
GATEWAY_KEY = re.compile(r"^[a-z0-9][a-z0-9-]{0,39}$")
ENGINE = re.compile(r"^([0-9]{1,3}(\.[0-9]{1,3}){3}):([0-9]{1,5})$")


def _audit(s: Session, action: str, tenant_id: Optional[uuid.UUID], target_type: str, target_id: Any, **detail: Any) -> None:
    audit.record(s, actor_id=None, actor_label=OPERATOR, actor_source="platform", action=action, tenant_id=tenant_id, target_type=target_type,
                 target_id=target_id, **detail)


def carrier_set(s: Session, key: str, connection_name: str, profile_name: str, engine: Optional[str],
                client_for: Callable[[str], TelnyxClient]) -> Dict[str, Any]:
    """Keep the key (sealed) with the ids of Telnyx's connection and outbound profile, once the key is proved by reading the balance. Again with a new
    key: the same row, the key rotated. Refused with nothing kept when the key does not work or Telnyx lacks the connection or the profile (they are made
    by engine/telnyx/telnyx_setup.py)."""
    if not KEY.fullmatch(key):
        raise SystemExit("the Telnyx API v2 key (it starts with KEY) goes on standard input, one line")
    address, port = "", 5080
    if engine is not None:
        m = ENGINE.fullmatch(engine)
        if m is None or int(m.group(3)) > 65535:
            raise SystemExit("--engine is <ip>:<port>, for example 192.234.34.66:5080")
        address, port = m.group(1), int(m.group(3))
    client = client_for(key)
    try:
        balance = client.balance()
        connection, profile = client.find_connection(connection_name), client.find_profile(profile_name)
    except TelnyxError as e:
        raise SystemExit(f"{e.message} Nothing was kept.") from None
    if connection is None or profile is None:
        raise SystemExit(f"Telnyx has no {'connection' if connection is None else 'outbound profile'} of that name: run engine/telnyx/telnyx_setup.py apply first; nothing was kept")
    conn = s.execute(select(CarrierConnection).where(CarrierConnection.provider == service.PROVIDER)).scalar_one_or_none()
    if conn is None:
        conn = CarrierConnection(provider=service.PROVIDER)
        s.add(conn)
    conn.api_key_sealed = crypto.seal(key)
    conn.connection_id, conn.connection_name, conn.profile_id, conn.profile_name = connection.id, connection.name, profile.id, profile.name
    if engine is not None:
        conn.engine_address, conn.engine_port = address, port
    service.keep_balance(conn, balance, utcnow())
    s.flush()
    _audit(s, "carrier.connected", None, "carrier", service.PROVIDER, provider=service.PROVIDER, connection_id=connection.id, profile_id=profile.id)
    s.commit()
    return {"provider": service.PROVIDER, "connection_id": connection.id, "profile_id": profile.id, "balance": balance.balance, "currency": balance.currency}


def carrier_clear(s: Session) -> Dict[str, Any]:
    conn = s.execute(select(CarrierConnection).where(CarrierConnection.provider == service.PROVIDER)).scalar_one_or_none()
    if conn is None:
        raise SystemExit("Telnyx is not connected")
    if s.execute(select(HeldNumber.number).where(HeldNumber.carrier == service.PROVIDER).limit(1)).first() or \
            s.execute(select(PhoneSystemCarrier.tenant_id).limit(1)).first():
        raise SystemExit("release the numbers and clear the routing first (a number or a phone system still uses Telnyx)")
    s.delete(conn)
    _audit(s, "carrier.cleared", None, "carrier", service.PROVIDER, provider=service.PROVIDER)
    s.commit()
    return {"provider": service.PROVIDER, "connected": False}


def adopt_number(s: Session, number: str, client_for: Callable[[str], TelnyxClient]) -> Dict[str, Any]:
    """A number the Telnyx account already has (the one ordered by hand) becomes Photon's stock. Never an order: nothing is spent."""
    if not re.fullmatch(r"^\+1[2-9][0-9]{2}[2-9][0-9]{6}$", number):
        raise SystemExit("a North American number in +1 form")
    try:
        conn = service.connection(s)
    except service.CarrierError as e:
        raise SystemExit(e.body["detail"]) from None
    if s.get(HeldNumber, number) is not None:
        raise SystemExit("Photon already holds this number")
    client = service.make_client(conn, client_for)
    try:
        account = client.find_number(number)
    except TelnyxError as e:
        raise SystemExit(e.message) from None
    if account is None:
        raise SystemExit("that number is not on Photon's Telnyx account (an order is placed in Platform, Number stock)")
    if account.connection_id != conn.connection_id:
        raise SystemExit("it is on another Telnyx connection; move it in Telnyx first")
    try:
        row = service.adopt(s, WHO, conn, client, account, None, "")
    except service.CarrierError as e:
        raise SystemExit(e.body["detail"]) from None
    return {"number": number, "state": row.state, "provider_ref_set": bool(row.provider_ref), "adopted": True}


def register_911(s: Session, number: str, location_id: str, client_for: Callable[[str], TelnyxClient]) -> Dict[str, Any]:
    """The same registration the staff button makes (service.register_e911): the number's address record at Telnyx from a validated 911 location of its
    organization, 911 turned on, and Telnyx's answer read. It writes to Telnyx (an address record and the number's emergency setting), never calls anyone.
    The answer carries the 911 state: `registered` only when Telnyx says active at that address."""
    try:
        loc = uuid.UUID(location_id)
    except ValueError:
        raise SystemExit("the 911 location id is a UUID") from None
    if not re.fullmatch(r"^\+1[2-9][0-9]{2}[2-9][0-9]{6}$", number):
        raise SystemExit("a North American number in +1 form")
    was = service.client_factory
    service.client_factory = client_for
    try:
        code, out = service.register_e911(s, WHO, number, loc)
    except service.CarrierError as e:
        raise SystemExit(e.body["detail"]) from None
    finally:
        service.client_factory = was
    return {"http": code, **out}


def set_own_gateway(s: Session, name: str, key: str, gateway_id: Optional[str], skip_engine_check: bool, remove: bool,
                    connect: engine_service.Connect) -> Dict[str, Any]:
    """Record that the engine has its own gateway under this key (hand-built, never written by PhotonVox), so a phone system's routing may name it.
    The id defaults to the one engine/live/telnyx-gateway.sh makes. The engine is read once (a SELECT) to prove the gateway is there and enabled."""
    i = s.execute(select(PbxInstance).where(PbxInstance.name == name)).scalar_one_or_none()
    if i is None:
        raise SystemExit(f"there is no instance named {name!r}")
    if not GATEWAY_KEY.fullmatch(key) or key == "htc":
        raise SystemExit("the key is lowercase letters, digits and dashes, and htc's gateway is never changed here")
    own = dict(i.own_gateways or {})
    if remove:
        if key not in own:
            raise SystemExit(f"{name} has no own gateway {key!r}")
        users = [f"{p.tenant_id} (routing)" for p in s.execute(select(PhoneSystemCarrier)).scalars()
                 if key in {g for v in p.routing.values() for g in v} | {p.emergency_gateway}]
        users += [f"{p.tenant_id} (911's second way out)" for p in s.execute(select(PhoneSystem).where(PhoneSystem.instance_id == i.id)).scalars()
                  if key in {carrier(c).gateway for d in (p.draft or {}, published(s, p)) for c in second_ways(d).values()}]
        if key in {g for v in (i.routing or {}).values() for g in v} or i.emergency_upstream == key or users:
            raise SystemExit(f"{key!r} is still named by the instance's routing or 911 upstream, by a phone system's carrier override, or by a second way out for 911 "
                             f"({', '.join(users) or 'the instance'}); change those first")
        del own[key]
        i.own_gateways = own
        _audit(s, "instance.own_gateway_removed", None, "pbx_instance", i.id, instance=name, key=key)
        s.commit()
        return {"instance": name, "own_gateways": own}
    try:
        gid = str(uuid.UUID(gateway_id)) if gateway_id else upstreams.gateway_uuid(str(i.id), key)
    except ValueError:
        raise SystemExit("the gateway id is a UUID") from None
    if own.get(key) not in (None, gid):
        raise SystemExit(f"{key!r} already maps to another gateway id on {name}")
    if not skip_engine_check:
        eng, _agent = connect(i)
        try:
            with eng.connect() as conn:
                row = conn.execute(text("select enabled from v_gateways where gateway_uuid = :g"), {"g": gid}).first()
        finally:
            eng.dispose()
        if row is None or str(row[0]).lower() not in ("true", "t", "1"):
            raise SystemExit(f"the engine has no enabled gateway {gid}: add it first (engine/live/telnyx-gateway.sh), or --skip-engine-check")
    if own.get(key) == gid:
        return {"instance": name, "own_gateways": own, "changed": False}
    own[key] = gid
    i.own_gateways = own
    _audit(s, "instance.own_gateway_set", None, "pbx_instance", i.id, instance=name, key=key, gateway=gid)
    s.commit()
    return {"instance": name, "own_gateways": own, "changed": True}


def _problems(s: Session, ps: PhoneSystem) -> List[Dict[str, str]]:
    """What compiling the draft finds with the context as it is now (nothing is written to the engine)."""
    instance = s.get(PbxInstance, ps.instance_id)
    try:
        compile_plan(Document.model_validate(ps.draft), engine_service.context(s, ps, instance))
    except CompileError as e:
        return [{"path": p.path, "code": p.code, "message": p.message} for p in e.problems]
    except ValidationError:
        return [{"path": "draft", "code": "invalid_document", "message": "The phone system's draft is not a valid document."}]
    return []


def set_routing(s: Session, ps: PhoneSystem, provider: str, dry_run: bool) -> Dict[str, Any]:
    """Switch the organization's phone system to the carrier's routes for outside calls and 911 (a publish applies it). Refused for an adopted phone
    system (its routes are hand-built), for a demo, and while the engine lacks the carrier's gateway. Every number must then be the carrier's and
    registered for 911 before the publish is allowed (the compiler's gate): the printed problems say what is still missing."""
    tenant = s.get(Tenant, ps.tenant_id)
    if ps.adoption is not None:
        raise SystemExit("this phone system was taken over in place: its routes are hand-built and can not be switched")
    if tenant is not None and tenant.demo:
        raise SystemExit("a demo organization is never switched to a real carrier (docs/DEMO.md)")
    try:
        conn = service.connection(s, provider)
    except service.CarrierError as e:
        raise SystemExit(e.body["detail"]) from None
    i = s.get(PbxInstance, ps.instance_id)
    if i.simulated:
        raise SystemExit("a simulated engine never reaches a real carrier")
    if conn.gateway_key not in (i.own_gateways or {}) and conn.gateway_key not in {u["key"] for u in i.upstreams or []}:
        raise SystemExit(f"instance {i.name} has no gateway {conn.gateway_key!r}: `set-own-gateway {i.name} {conn.gateway_key}` first")
    g = conn.gateway_key
    row = s.get(PhoneSystemCarrier, ps.tenant_id)
    if row is None:
        row = PhoneSystemCarrier(tenant_id=ps.tenant_id, provider=provider)
        s.add(row)
    row.routing, row.emergency_gateway, row.set_by_label, row.set_at = {"national": [g], "toll_free": [g], "service": [g]}, g, OPERATOR, utcnow()
    s.flush()
    problems = _problems(s, ps)
    if dry_run:
        s.rollback()
        return {"set": False, "dry_run": True, "publishable": not problems, "problems": problems}
    _audit(s, "phone_system.carrier_set", ps.tenant_id, "phone_system", ps.id, provider=provider, routing=row.routing)
    s.commit()
    return {"set": True, "publishable": not problems, "problems": problems, "next": f"publish applies it: manage publish {ps.tenant_id} <note>"}


def clear_routing(s: Session, ps: PhoneSystem) -> Dict[str, Any]:
    row = s.get(PhoneSystemCarrier, ps.tenant_id)
    if row is None:
        raise SystemExit("this phone system has no carrier override")
    s.delete(row)
    _audit(s, "phone_system.carrier_cleared", ps.tenant_id, "phone_system", ps.id, provider=row.provider)
    s.commit()
    return {"cleared": True, "next": "the next publish puts the instance's routes back"}


def show_routing(s: Session, ps: PhoneSystem) -> Dict[str, Any]:
    row = s.get(PhoneSystemCarrier, ps.tenant_id)
    i = s.get(PbxInstance, ps.instance_id)
    return {"override": None if row is None else {"provider": row.provider, "routing": row.routing, "emergency_gateway": row.emergency_gateway,
                                                  "set_by": row.set_by_label, "set_at": row.set_at.isoformat()},
            "instance_default": {"routing": i.routing, "emergency_upstream": i.emergency_upstream}, "problems": _problems(s, ps)}
