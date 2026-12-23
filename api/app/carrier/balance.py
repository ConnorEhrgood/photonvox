"""Telnyx's prepaid balance: what is kept of a read, and when it is low (December audit OPS-10). Pure rules, for the worker's sweep, the staff routes and the
alerts. PhotonVox only reads the balance: Telnyx refills it by itself (set up at Telnyx, not here), so a balance under CARRIER_LOW_BALANCE, which is below
the point where it refills, means that the refill failed."""
from __future__ import annotations

from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, Mapping, Optional

from app.config import settings

CONFIRM_AFTER = timedelta(minutes=4)      # low at two reads this far apart is told to staff: a refill on its way takes a moment


def available(kept: Optional[Mapping[str, Any]]) -> Optional[Decimal]:
    """What can be spent, in dollars, or None when Telnyx's answer said no amount."""
    for field in ("available_credit", "balance"):
        try:
            amount = Decimal(str((kept or {}).get(field) or ""))
        except InvalidOperation:
            continue
        if amount.is_finite():
            return amount
    return None


def is_low(kept: Optional[Mapping[str, Any]]) -> bool:
    amount = available(kept)
    return amount is not None and settings.carrier_low_balance > 0 and amount < Decimal(str(settings.carrier_low_balance))


def keep(read: Mapping[str, str], before: Optional[Mapping[str, Any]], at: datetime) -> Dict[str, Any]:
    """The read as the connection keeps it (`carrier_connection.last_balance`), with since when it is low."""
    return {**read, **({"low_since": (before or {}).get("low_since") or at.isoformat()} if is_low(read) else {})}


def low_since(kept: Optional[Mapping[str, Any]], read_at: Optional[datetime]) -> Optional[datetime]:
    """Since when the balance is low, once two reads said so; None while it is not, or only one did."""
    since = (kept or {}).get("low_since")
    if not is_low(kept) or since is None or read_at is None:
        return None
    first = datetime.fromisoformat(since)
    return first if read_at - first >= CONFIRM_AFTER else None
