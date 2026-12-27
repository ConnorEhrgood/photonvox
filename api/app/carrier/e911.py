"""911 addresses at a carrier with an API (docs/TELNYX.md). CRITICAL module (100% branch coverage): what PhotonVox calls "the same address", and
what each side is told about a number's 911 state.

An emergency location's address is replaced in place (same id), so "the number was registered at the address the site has now" can be told only
by comparing a hash of the address registered with a hash of the address now. A registered number whose hashes differ is `stale`: not stored,
computed each time it is read."""
from __future__ import annotations

import hashlib
import json
import re
from typing import Any, Dict, Mapping, Optional

from app.carrier.telnyx import Address
from app.config import settings
from app.emergency import address_line
from app.models import HeldNumber


def _norm(v: Any) -> str:
    return re.sub(r"\s+", " ", str(v or "")).strip().upper()


def address_from_location(address: Mapping[str, Any]) -> Address:
    """An emergency location's address ({street, unit, city, state, zip}) as the carrier's client takes it."""
    return Address(str(address.get("street") or "").strip(), str(address.get("unit") or "").strip(), str(address.get("city") or "").strip(),
                   str(address.get("state") or "").strip().upper(), str(address.get("zip") or "").strip())


def address_hash(address: Mapping[str, Any]) -> str:
    """The same address, however it is typed: case, spaces and key order do not change it; any other change does."""
    a = address_from_location(address)
    body = {"street": _norm(a.street), "unit": _norm(a.unit), "city": _norm(a.city), "state": _norm(a.state), "zip": _norm(a.zip)}
    return hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()


def state_for_staff(row: HeldNumber, current_hash: Optional[str]) -> str:
    """none | provisioning | registered | failed | stale. `current_hash`: the hash of the validated address its location has now (None: gone)."""
    if row.e911_status == "registered" and current_hash != row.e911_address_hash:
        return "stale"
    return row.e911_status


def _status(row: HeldNumber, location_address: Optional[Mapping[str, Any]]) -> str:
    return state_for_staff(row, address_hash(location_address) if location_address else None)


def staff_view(row: HeldNumber, location_address: Optional[Mapping[str, Any]]) -> Dict[str, Any]:
    """A Telnyx number's 911 as Platform shows it (docs/TELNYX.md)."""
    return {"status": _status(row, location_address), "detail": row.e911_detail,
            "location_id": str(row.e911_location_id) if row.e911_location_id else None,
            "address_line": address_line(location_address) if location_address else None, "at": row.e911_at.isoformat() if row.e911_at else None}


def customer_view(row: HeldNumber, location_address: Optional[Mapping[str, Any]]) -> Dict[str, str]:
    """What the organization's admins read of a number's 911 (never an id, a price or the carrier's words)."""
    status = _status(row, location_address)
    if row.state == "porting":
        return {"state": "not_set_up", "text": "This number is still with the old provider. 911 is set up for it once it has moved."}
    if status == "registered":
        return {"state": "registered", "text": f"911 is set up for this number at {address_line(location_address or {})}."}
    if status == "provisioning":
        return {"state": "in_progress", "text": "Photon is waiting for the carrier to confirm 911 for this number."}
    if status in ("failed", "stale"):
        return {"state": "needs_attention", "text": f"911 for this number needs attention. {settings.photon_told[0].upper()}{settings.photon_told[1:]}."}
    return {"state": "not_set_up", "text": "911 is not set up for this number yet. Photon staff do this before the phone system can be published."}
