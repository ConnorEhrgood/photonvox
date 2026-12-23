"""What there is to say about an integration token's age (December audit VOX-A-13): it ends soon or has ended, nobody has used it for long, or it was made before
tokens had an end date. Pure rules, read by the token pages (app/tokens.py) and by Photon staff's daily summary (app/monitor/outbox.py), which must not load
the API's routes."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, List

DEFAULT_DAYS, MAX_DAYS = 365, 1095
UNUSED_AFTER = timedelta(days=90)
ENDING = (timedelta(days=7), timedelta(days=30))        # staff hear at 30 days and again at 7
ENDED_FOR = timedelta(days=30)                          # and that it has ended, for this long


def ended(t: Any, now: datetime) -> bool:
    return t.expires_at is not None and t.expires_at <= now


def _unused(t: Any, now: datetime) -> timedelta:
    return now - (t.last_used_at or t.created_at)


def warnings(t: Any, now: datetime) -> List[str]:
    """ended | ending | no_end, and unused: what the organization's page shows beside a token that is not revoked."""
    out = []
    if ended(t, now):
        return ["ended"]
    if t.expires_at is None:
        out.append("no_end")
    elif t.expires_at - now <= ENDING[-1]:
        out.append("ending")
    if _unused(t, now) >= UNUSED_AFTER:
        out.append("unused")
    return out


def stage(t: Any, now: datetime) -> str:
    """What staff should have heard of the token by now ('' for nothing). The summary goes out when it differs from what they were last told: once for each
    step towards the end, once when it has ended, and every 90 days a token stays unused."""
    if ended(t, now):
        return "ended" if now - t.expires_at < ENDED_FOR else ""
    if t.expires_at is not None:
        for left in ENDING:
            if t.expires_at - now <= left:
                return f"ending:{left.days}"
    periods = _unused(t, now) // UNUSED_AFTER
    return f"unused:{periods}" if periods else ""


def _day(at: datetime) -> str:
    at = at.astimezone(timezone.utc)
    return f"{at:%b} {at.day}, {at.year}"


def words(t: Any, now: datetime) -> str:
    """The token's line in the daily summary, after its organization's name."""
    name = f"{t.label or 'token'} …{t.hint}"
    if ended(t, now):
        return f"{name} ended on {_day(t.expires_at)}: that product is cut off until a new token is made"
    said = []
    if t.expires_at is not None and t.expires_at - now <= ENDING[-1]:
        said.append(f"ends on {_day(t.expires_at)}")
    if _unused(t, now) >= UNUSED_AFTER:
        said.append(f"not used since {_day(t.last_used_at)}: revoke it if nobody needs it" if t.last_used_at else
                    f"never used, made on {_day(t.created_at)}: revoke it if nobody needs it")
    return f"{name}: " + "; ".join(said)
