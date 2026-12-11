"""The feed's figures worked out in Python from the engine's own rows, with PhotonConsole's semantics: the specification that PhotonVox's
usage SQL (api/app/monitor/usage.py, WP5) and its registration counts must equal. Each sample here has a `*.records.json` holding the
fictional rows it was made from; the contract test checks the sample's figures against this, so the samples, this file and PhotonConsole's
query text (photon `api/app/pollers/fusionpbx.py`) say the same thing. Standard library only.

records: {"now": the usage read's time, "v_extensions": [{extension, enabled}], "held_numbers": [{number (E.164), carrier}],
          "v_xml_cdr": [{xml_cdr_uuid, leg, direction, start_stamp, end_stamp, billsec, last_app, last_arg, caller_destination,
                         destination_number}],
          "registrations": [{extension, class, status, ping}]}      (absent when the engine was not read)

A registration's extension need not be in v_extensions (an extension deleted while its phone's registration has not expired): PhotonConsole
lists and counts it, so `figures()` does too, and the feed lists it with kind other (README, field notes).
"""
from __future__ import annotations

import re
from datetime import date, datetime, time, timedelta, timezone
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Tuple
from zoneinfo import ZoneInfo

Row = Mapping[str, Any]
FIXED = ("desk", "door", "unknown")  # STEP5-PLAN decision 6: an unknown User-Agent counts as a fixed phone


def t(value: Optional[str]) -> Optional[datetime]:
    return None if value is None else datetime.fromisoformat(value.replace("Z", "+00:00"))


def digits10(n: Optional[str]) -> str:
    """dashboard._digits10: the digits, the last ten of them when there are more."""
    d = re.sub(r"[^0-9]", "", n or "")
    return d[-10:] if len(d) >= 10 else d


def minutes(seconds: int) -> float:
    """PhotonConsole rounds in Python, not in SQL: round(float(seconds) / 60, 1), half to even on an exact tie (1215 s -> 20.2, where
    Postgres' round() would give 20.3)."""
    return round(float(seconds) / 60, 1)


def local_midnight(tz: ZoneInfo, day: date) -> datetime:
    """`day` at 00:00 in `tz`, as an instant in UTC, read the way Postgres reads `timestamp at time zone tz` (its documentation, "Handling
    of Invalid or Ambiguous Timestamps"): a midnight that does not exist (clocks jump forward at midnight, as in Havana or Santiago) takes the
    offset in force just before the jump, and a midnight that happens twice (clocks fall back to midnight, as in Havana) the offset in force
    just after it. Returned in UTC because Python never calls a time inside a gap or a fold equal to a time in another zone."""
    wall = datetime.combine(day, time())
    before, after = wall.replace(tzinfo=tz, fold=0), wall.replace(tzinfo=tz, fold=1)
    exists = before.astimezone(timezone.utc).astimezone(tz).replace(tzinfo=None) == wall
    return (after if exists else before).astimezone(timezone.utc)


def windows(timezone_name: str, now: datetime) -> Tuple[datetime, datetime]:
    """Local midnight today and on the 1st of this month in `timezone_name`, as PhotonConsole's
    date_trunc('day'|'month', now() at time zone tz) at time zone tz: instants in UTC."""
    tz = ZoneInfo(timezone_name)
    today = now.astimezone(tz).date()
    return local_midnight(tz, today), local_midnight(tz, today.replace(day=1))


def cdr_count_7d(rows: Iterable[Row], now: datetime) -> int:
    """Every row that started strictly after now - 7 days: no leg filter, unanswered calls included (unlike the dashboard's a-legs)."""
    return sum(1 for r in rows if t(r["start_stamp"]) > now - timedelta(days=7))


def peak(rows: Iterable[Row], month_start: datetime, keep: Callable[[Row], bool] = lambda r: True) -> int:
    """The most rows in progress at once among finished rows since month_start: +1 at each start, -1 at each end, ends first on a tie
    (so back-to-back calls do not overlap)."""
    events = []
    for r in rows:
        if r["end_stamp"] is not None and t(r["start_stamp"]) >= month_start and keep(r):
            events += [(t(r["start_stamp"]), 1), (t(r["end_stamp"]), -1)]
    level = top = 0
    for _, d in sorted(events):
        level += d
        top = max(top, level)
    return top


def dialed_carrier(r: Row, held: Mapping[str, str]) -> Optional[str]:
    """The carrier of the organization's number the caller dialed: caller_destination (the number as dialed), else destination_number
    (which the inbound route may have rewritten to an extension), each to ten digits, the first that is a held number."""
    for field in ("caller_destination", "destination_number"):
        carrier = held.get(digits10(r.get(field)))
        if carrier:
            return carrier
    return None


def on_trunk(r: Row, trunk_id: str, gateway_id: str, held: Mapping[str, str]) -> bool:
    """Outbound: bridged to the trunk's gateway, as PhotonConsole matches it. Inbound: the a-leg (coalesce(leg, 'a') = 'a') of a call to a
    number whose carrier is this trunk. PhotonConsole matched inbound calls by the carrier's source address (network_addr), which only the
    carrier's own leg has; network_addr is withheld from PhotonVox (GATE 1c), and a b-leg toward a phone carries the dialed number too, so
    without the a-leg rule its minutes would count twice."""
    direction = r.get("direction")
    if direction == "outbound":
        return r.get("last_app") == "bridge" and str(r.get("last_arg") or "").startswith(f"sofia/gateway/{gateway_id}/")
    return direction == "inbound" and (r.get("leg") or "a") == "a" and dialed_carrier(r, held) == trunk_id


def trunk(rows: List[Row], trunk_id: str, gateway_id: str, held: Mapping[str, str], day: datetime, month: datetime) -> Dict[str, Any]:
    mine = [r for r in rows if on_trunk(r, trunk_id, gateway_id, held)]
    billed = [r for r in mine if (r.get("billsec") or 0) > 0 and t(r["start_stamp"]) >= month]

    def total(keep: Callable[[Row], bool]) -> float:
        return minutes(sum(r["billsec"] for r in billed if keep(r)))

    return {"minutesToday": total(lambda r: t(r["start_stamp"]) >= day), "minutesMonth": total(lambda r: True),
            "minutesMonthInbound": total(lambda r: r["direction"] == "inbound"),
            "minutesMonthOutbound": total(lambda r: r["direction"] == "outbound"),
            "channelsPeakMonth": peak(mine, month)}


def registration(regs: Iterable[Row]) -> Tuple[bool, Dict[str, int]]:
    """PhotonConsole's rule: registered when some registration, of any class, is registered and its raw ping status is Reachable.
    With the counts by class (fixed: desk, door and unknown User-Agents)."""
    regs = list(regs)
    counts = {"fixed": sum(1 for r in regs if r["class"] in FIXED), "soft": sum(1 for r in regs if r["class"] == "soft"),
              "app": sum(1 for r in regs if r["class"] == "app")}
    return any("Registered" in r["status"] and r["ping"] == "Reachable" for r in regs), counts


def figures(records: Mapping[str, Any], tz_name: str, trunks: Iterable[Mapping[str, str]]) -> Dict[str, Any]:
    """What a phone system's feed entry says, worked out from records. trunks: [{id, engineGatewayId}] as in the feed."""
    now = t(records["now"])
    rows = list(records["v_xml_cdr"])
    held = {digits10(h["number"]): h["carrier"] for h in records["held_numbers"]}
    day, month = windows(tz_name, now)
    out: Dict[str, Any] = {
        "windows": {"timezone": tz_name, "dayStart": day, "monthStart": month},
        "totals": {"cdrCount7d": cdr_count_7d(rows, now), "enabledExtensions": sum(1 for x in records["v_extensions"] if x["enabled"]),
                   "totalExtensions": len(records["v_extensions"]), "concurrentCallsPeakMonth": peak(rows, month)},
        "enabled": {x["extension"]: x["enabled"] for x in records["v_extensions"]},
        "trunks": {tr["id"]: trunk(rows, tr["id"], tr["engineGatewayId"], held, day, month) for tr in trunks},
    }
    if "registrations" in records:
        exts = {x["extension"] for x in records["v_extensions"]} | {r["extension"] for r in records["registrations"]}
        out["registered"] = {e: registration(r for r in records["registrations"] if r["extension"] == e) for e in sorted(exts)}
        out["totals"]["registeredExtensions"] = sum(1 for registered, _ in out["registered"].values() if registered)
    return out
