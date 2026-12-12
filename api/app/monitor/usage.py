"""The usage figures (docs/STEP5-PLAN.md §3.11, WP5): what PhotonConsole's FusionPBX poller reads from an engine's database today, with its
semantics exactly (photon `api/app/pollers/fusionpbx.py`), for one phone system's domain and each timezone asked for. The collector
(app/monitor/collector.py) reads them every USAGE_EVERY_S through the monitor's own connection (read only, one at a time per engine) and
stores them in `system_status.usage`, which the PhotonConsole feed (WP10) serves. contract/console-feed/figures.py says the same in Python
from rows: tests/api/test_monitor_usage_sql.py holds the two equal on the contract's samples, on values worked out by hand from
PhotonConsole's query text, and where clocks change at midnight (Havana, Santiago).

Only counts and minutes come back: never a number, never an address (`network_addr` is not read; the monitor's login may not read it).

On purpose, as contract/console-feed/README.md says:
- the time is the monitor's (`now`, passed in), where PhotonConsole used the engine's now(): the same instant, and testable;
- inbound minutes are the a-legs of calls to a number the organization holds from the trunk's carrier (`caller_destination`, else
  `destination_number`, each to its last ten digits, the first that is held), where PhotonConsole matched the carrier's address;
- minutes are rounded in Python, as PhotonConsole rounds them (half to even: 1215 s is 20.2), never by Postgres' round();
- a gateway leg is matched with starts_with, where PhotonConsole used LIKE: the same for a gateway id, which has no wildcard in it.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from sqlalchemy import text

TEN = "right(regexp_replace(coalesce({}, ''), '[^0-9]', '', 'g'), 10)"     # dashboard._digits10 in SQL: the digits, the last ten of them
DIALED, DESTINATION = TEN.format("caller_destination"), TEN.format("destination_number")

# A trunk's rows (figures.on_trunk). Outbound: bridged to the trunk's gateway, as PhotonConsole matches them. Inbound: the a-leg of a call to
# a number whose carrier is this trunk: the number as dialed when the organization holds it, else the destination as routed.
ON_TRUNK = f"""(
    (direction = 'outbound' and last_app = 'bridge' and starts_with(coalesce(last_arg, ''), :bridge))
    or (direction = 'inbound' and coalesce(leg, 'a') = 'a' and case when {DIALED} = any(cast(:held_all as text[]))
                                                                    then {DIALED} = any(cast(:held as text[]))
                                                                    else {DESTINATION} = any(cast(:held as text[])) end)
  )"""

# PhotonConsole's _PEAK_SQL: the most rows in progress at once among finished rows since the month began; +1 at each start, -1 at each end,
# ends first on a tie (back-to-back calls do not overlap). Rows, not calls: an a-leg and its b-leg are two.
PEAK = """with cx as (
  select start_stamp, end_stamp from v_xml_cdr
  where domain_uuid = :domain and start_stamp >= :month and end_stamp is not null {extra}
), ev as (
  select start_stamp t, 1 d from cx union all select end_stamp, -1 from cx
)
select coalesce(max(c), 0) from (select sum(d) over (order by t, d rows unbounded preceding) c from ev) x"""

# PhotonConsole's _TRUNK_MINUTES_SQL: seconds today, this month, and this month by direction, of the trunk's calls with talk time.
TRUNK_SECONDS = f"""select
  coalesce(sum(billsec) filter (where start_stamp >= :day), 0),
  coalesce(sum(billsec), 0),
  coalesce(sum(billsec) filter (where direction = 'inbound'), 0),
  coalesce(sum(billsec) filter (where direction = 'outbound'), 0)
from v_xml_cdr
where domain_uuid = :domain and start_stamp >= :month and billsec > 0 and {ON_TRUNK}"""

# Every row in a rolling seven days: no leg filter, unanswered calls included (unlike the dashboard's a-legs). Strictly after.
COUNT_7D = "select count(*) from v_xml_cdr where domain_uuid = :domain and start_stamp > cast(:now as timestamptz) - interval '7 days'"
# The domain's extensions: `enabled` is text ('true') on older FusionPBX and boolean on 5.x; either reads as text 'true'.
EXTENSIONS = ("select extension, coalesce(enabled::text = 'true', false) as enabled from v_extensions where domain_uuid = :domain "
              "order by extension")
# Local midnight today and on the 1st, in the timezone asked for, as PhotonConsole's _windows (Postgres' own reading of a midnight that
# is skipped or happens twice: figures.local_midnight).
WINDOWS = ("select date_trunc('day', cast(:now as timestamptz) at time zone :tz) at time zone :tz, "
           "date_trunc('month', cast(:now as timestamptz) at time zone :tz) at time zone :tz")


@dataclass(frozen=True)
class Trunk:
    """One of the instance's carrier gateways: its key (the upstream's or the own gateway's, `trunks[].id` in the feed) and its id on the
    engine (`engineGatewayId`: upstreams.gateway_uuid, or the own gateway's value)."""
    id: str
    gateway_id: str


def digits10(n: Optional[str]) -> str:
    """dashboard._digits10 (and figures.digits10): the digits, the last ten of them when there are more."""
    d = re.sub(r"[^0-9]", "", n or "")
    return d[-10:] if len(d) >= 10 else d


def minutes(seconds: Any) -> float:
    """PhotonConsole's rounding: round(float(seconds) / 60, 1), half to even on an exact tie."""
    return round(float(seconds) / 60, 1)


def iso(t: datetime) -> str:
    return t.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def windows(conn: Any, tz: str, now: datetime) -> Tuple[datetime, datetime]:
    """The day's and the month's start in `tz`, as instants."""
    day, month = conn.execute(text(WINDOWS), {"now": now, "tz": tz}).one()
    return day, month


def peak(conn: Any, params: Mapping[str, Any], on_trunk: bool = False) -> int:
    return int(conn.execute(text(PEAK.format(extra=f"and {ON_TRUNK}" if on_trunk else "")), dict(params)).scalar() or 0)


def trunk_figures(conn: Any, domain: str, day: datetime, month: datetime, trunk: Trunk, held: Mapping[str, str]) -> Dict[str, Any]:
    """One trunk's minutes (today, this month, this month in and out) and its peak channels this month."""
    p = {"domain": domain, "day": day, "month": month, "bridge": f"sofia/gateway/{trunk.gateway_id}/", "held_all": sorted(held),
         "held": sorted(n for n, carrier in held.items() if carrier == trunk.id)}
    today, month_s, inbound, outbound = conn.execute(text(TRUNK_SECONDS), p).one()
    return {"id": trunk.id, "engineGatewayId": trunk.gateway_id, "minutesToday": minutes(today), "minutesMonth": minutes(month_s),
            "minutesMonthInbound": minutes(inbound), "minutesMonthOutbound": minutes(outbound),
            "inboundAttribution": "dialed_number_carrier", "channelsPeakMonth": peak(conn, p, on_trunk=True)}


def figures(conn: Any, domain_uuid: str, now: datetime, timezones: Sequence[str], trunks: Iterable[Trunk], held: Mapping[str, str]
            ) -> Dict[str, Dict[str, Any]]:
    """One phone system's figures for each timezone: {timezone: {dayStart, monthStart, cdrCount7d, enabledExtensions, totalExtensions,
    concurrentCallsPeakMonth, extensions: [{extension, enabled}], trunks: [{id, engineGatewayId, minutes..., channelsPeakMonth}]}}
    (system_status.usage, STEP5-PLAN §3.9). `held`: the organization's numbers, ten digits -> carrier. A few short reads on one connection:
    the caller holds it (`with eng.connect() as conn`)."""
    trunks = list(trunks)
    count = int(conn.execute(text(COUNT_7D), {"domain": domain_uuid, "now": now}).scalar() or 0)
    extensions: List[Dict[str, Any]] = [{"extension": str(e), "enabled": bool(on)}
                                        for e, on in conn.execute(text(EXTENSIONS), {"domain": domain_uuid})]
    out: Dict[str, Dict[str, Any]] = {}
    for tz in timezones:
        day, month = windows(conn, tz, now)
        out[tz] = {"dayStart": iso(day), "monthStart": iso(month), "cdrCount7d": count,
                   "enabledExtensions": sum(1 for x in extensions if x["enabled"]), "totalExtensions": len(extensions),
                   "concurrentCallsPeakMonth": peak(conn, {"domain": domain_uuid, "month": month}),
                   "extensions": extensions, "trunks": [trunk_figures(conn, domain_uuid, day, month, t, held) for t in trunks]}
    return out
