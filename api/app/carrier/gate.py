"""The proofs a phone system on a carrier's own routes needs, read from the database at each compile (docs/TELNYX.md). CRITICAL module (100% branch
coverage): the gate that stops 911 being published from a number the carrier has not registered at the site's address.

`carrier_gate` runs in any session `service.context` runs in, the API's too (the routes that check a draft before it is saved or published), so it
reads only what the API's role may read: the organization's held numbers and its emergency locations."""
from __future__ import annotations

from typing import Any, Dict, Iterable, Mapping

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.carrier import PROVIDER_CARRIERS, carrier
from app.carrier.e911 import address_hash
from app.compiler.compile import CarrierGate
from app.models import EmergencyLocation, HeldNumber, PbxInstance, PhoneSystem


def carrier_gate(db: Session, ps: PhoneSystem, instance: PbxInstance, override: Mapping[str, Any]) -> CarrierGate:
    """`override`: {"provider", "routing", "emergency_gateway"}, from the organization's `phone_system_carrier` row or from the version being rebuilt."""
    provider = override["provider"]
    held = db.execute(select(HeldNumber).where(HeldNumber.tenant_id == ps.tenant_id, HeldNumber.carrier == provider,
                                               HeldNumber.state == "active")).scalars().all()
    hashes: Dict[str, Dict[str, str]] = {}
    for loc in db.execute(select(EmergencyLocation).where(EmergencyLocation.tenant_id == ps.tenant_id, EmergencyLocation.status == "validated")).scalars():
        hashes.setdefault(str(loc.site_id), {})[loc.key] = address_hash(loc.address)
    keys = {g for gateways in override["routing"].values() for g in gateways} | {override["emergency_gateway"]}
    return CarrierGate(provider=provider, gateway_keys=frozenset(keys),
                       known_gateways=frozenset({u["key"] for u in instance.upstreams or []} | set(instance.own_gateways or {})),
                       held=frozenset(n.number for n in held),
                       registered={n.number: n.e911_address_hash for n in held if n.e911_status == "registered"}, location_hashes=hashes)


def backup_gates(db: Session, ps: PhoneSystem, instance: PbxInstance, carriers: Iterable[str]) -> Dict[str, CarrierGate]:
    """The same proofs, for each carrier with an API among those that hold numbers of the organization (`carriers`): what a second way out for 911 through
    it needs (compile.backup_problems). None for an organization without such a number, so nothing is read for it."""
    return {c: carrier_gate(db, ps, instance, {"provider": c, "routing": {}, "emergency_gateway": carrier(c).gateway})
            for c in sorted(set(carriers) & PROVIDER_CARRIERS)}
