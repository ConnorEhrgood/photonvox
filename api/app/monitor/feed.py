"""The PhotonConsole feed (docs/STEP5-PLAN.md §3.11, WP10; contract/console-feed/): one organization's phone system as the monitor last
stored it, in the contract's shape (`photonvox.console-feed/v1`). Pure: no I/O and no clock (`document` is given `now`, which becomes
`generatedAt`); app/routes/console.py reads the rows (as the system: the caller is a token, not a person) and serves what this returns.
CRITICAL (tests/check_critical.py): this is what PhotonConsole records, and runs its customers' own alert rules on.

Served only from the stored readings, never by reading an engine. The rules it keeps (contract/console-feed/README.md; check.py and the
schema refuse a document that breaks them; tests/api/test_console_feed_api.py validates every answer the route makes against both):
- **Null means "not known", never false or zero.** Each figure has a source, and a figure whose source is not `ok` is null:
  - `engine` (registrations, calls in progress, trunk channels, the sites' offline counts and outage, the verdicts) is `ok` while the
    phone system's latest `live` read answered and is at most FRESH_S["engine"] old at `generatedAt`; `stale` when the monitor has read
    nothing newer for longer (it is behind or stopped); `unavailable` when the latest read failed, or there never was one;
  - `usage` (the call-record figures, the extensions' `enabled`, the day and month windows) is `ok` while the figures for the timezone asked
    for were worked out at most FRESH_S["usage"] before and the latest attempt did not fail; `stale` and `unavailable` as for the engine;
  - `gdms` is `not_connected`: no GDMS reading reaches the feed before Step 4 adds desk phones to `phones[]` (STEP5-PLAN §3.13).
- **A site's `phonesOffline` and `outage` are null together** while the engine source is not ok, while the engine reports itself broken (the
  pane's `engine_down`: its verdicts read unknown), and while the rules hold the site `unknown`. `outage` is the site's state now (§3.5),
  told only beside its `site_offline` problem and while all of at least 2 of its phones (by the published document now) are still down;
  a stored state that says outage otherwise is not known either.
- **Today's PhotonConsole point keys come from the same figures** (contract/console-feed/points.py): `registered` follows PhotonConsole's
  rule (some registration answers FreeSWITCH's pings: `system_status.registrations`, collector.registrations), every extension of
  `v_extensions` is listed (`system_status.usage`, usage.py), and so is any other extension with a registration (kind `other`). A door
  station's `phones[]` entry (`phone_<id>_*`) has its endpoint's id and its extension's figures.
- **Problems** are the organization's customer problems (open, and back to normal while they wait out RECOVER_AFTER), never Photon staff's;
  worst first, then the oldest. A 933 call (the 911 address check) is `info`.
- **No address and no full number:** a problem's message and every name (the organization's, a site's, a door's label) are masked alike:
  an IPv4 or IPv6 address becomes "…", and an outside number shows its last four digits (alerts.mask_numbers).
"""
from __future__ import annotations

import re
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Dict, List, Mapping, Optional, Tuple

from app import alerts
from app.monitor import classify, pane, providers, rules
from app.monitor.rules import Endpoint, EndpointSpec

CONTRACT = "photonvox.console-feed/v1"
# How old a source's data may be at generatedAt and still be `ok`, in seconds (contract/console-feed check.FRESH_S and points.FRESH_S).
FRESH_S = {"engine": 60, "usage": 600}
OK, STALE, UNAVAILABLE, NOT_CONNECTED = "ok", "stale", "unavailable", "not_connected"
# schema.json's problem codes: STEP5-PLAN §3.7's customer kinds, with WP1's emergency_route_down (911 calls will not go through) and the
# breaker reserved for Step 2.
CODES = ("site_offline", "phone_offline", "engine_down", "trunk_trouble", "emergency_route_down", "emergency_call",
         "emergency_address_invalid", "fraud_breaker")
SEVERITY = ("error", "warning", "info")      # worst first
TRUNK_NAME = "PhotonVox Trunking"           # Photon's carrier service: a trunk's name in PhotonConsole (its points' names)
NAME_MAX, MESSAGE_MAX, EXTENSION_MAX = 200, 300, 64
TIMEZONE = re.compile(r"^(UTC|[A-Z][A-Za-z_]+(/[A-Za-z0-9_+-]+){1,2})$")      # schema.json's windows.timezone
TRUNK_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,59}$")                  # schema.json's trunks[].id
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")


@dataclass(frozen=True)
class System:
    """One phone system as the monitor stored it, and what the route read beside it."""
    id: str
    status: str                                                  # phone_system.status
    specs: Tuple[EndpointSpec, ...] = ()                         # the published document's users and doors (none before publishing)
    site_order: Tuple[str, ...] = ()                             # the published document's sites, in its order
    stored: pane.Stored = field(default_factory=pane.Stored)     # what app/monitor/reads.py builds from the rows
    good_at: Optional[datetime] = None                           # its last good `live` read (system_status.rules_state)
    registrations: Optional[Mapping[str, Mapping[str, Any]]] = None   # system_status.registrations: {extension: {registered, fixed, soft, app}}
    active_calls: Optional[int] = None
    trunk_channels: Optional[Mapping[str, int]] = None
    usage: Mapping[str, Any] = field(default_factory=dict)       # system_status.usage: {timezone: figures}
    usage_at: Optional[datetime] = None
    usage_error: Optional[str] = None
    gateways: Mapping[str, str] = field(default_factory=dict)    # the instance's carrier gateways: key -> engine gateway id
    primary: Optional[str] = None                                # the first carrier gateway the instance's routing names: "PhotonVox Trunking"


@dataclass(frozen=True)
class Org:
    id: str                                                      # the directory's organization id, which PhotonConsole's tenant ids are too
    name: str
    sites: Mapping[str, str] = field(default_factory=dict)       # site id -> name (the directory copy)


def iso(t: Optional[datetime]) -> Optional[str]:
    return t.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ") if t else None


def _age(now: datetime, t: datetime) -> float:
    return (now - t).total_seconds()


def text(value: Any, limit: int, fallback: str) -> str:
    """One line of printable text within `limit` characters (a schema `name`), or `fallback` when nothing printable is left."""
    out = _CONTROL.sub(" ", str(value or "")).strip()
    out = out if len(out) <= limit else out[: limit - 1].rstrip() + "…"
    return out or fallback


def _plain(words: Any) -> str:
    """Words with no address (classify's own patterns) and an outside number by its last four digits (alerts.mask_numbers)."""
    return alerts.mask_numbers(classify.IPV6.sub("…", classify.IPV4.sub("…", str(words or ""))))


def name(value: Any, fallback: str) -> str:
    """A name PhotonConsole shows (an organization's, a site's, a door's): one printable line, as message() masks it. A door's label may be
    its address or carry a number ("Intercom 192.168.1.50", "Gate (call 570-555-0100)"), and PhotonConsole sees neither."""
    return text(_plain(value), NAME_MAX, fallback)


def message(words: str, kind: str) -> str:
    """A problem's words for PhotonConsole: never an address, an outside number by its last four digits."""
    return text(_plain(words), MESSAGE_MAX, kind.replace("_", " ").capitalize())


def _uuid(value: Any) -> Optional[str]:
    try:
        return str(uuid.UUID(str(value)))
    except ValueError:
        return None


def _natural(extension: str) -> Tuple[int, int, str]:
    return (0, int(extension), extension) if extension.isdigit() else (1, 0, extension)


# ---- the sources ----

def engine_source(s: System, now: datetime) -> Tuple[str, Optional[datetime]]:
    st = s.stored
    if st.live_at is None:
        return UNAVAILABLE, None
    if not st.live_ok or s.registrations is None or s.active_calls is None:
        return UNAVAILABLE, s.good_at
    if _age(now, st.live_at) > FRESH_S["engine"]:
        return STALE, st.live_at
    return OK, st.live_at


def usage_source(s: System, tz: str, now: datetime) -> Tuple[str, Optional[datetime]]:
    if s.usage_at is None or not isinstance(s.usage.get(tz), Mapping):
        return UNAVAILABLE, None
    if s.usage_error:
        return UNAVAILABLE, s.usage_at
    if _age(now, s.usage_at) > FRESH_S["usage"]:
        return STALE, s.usage_at
    return OK, s.usage_at


def _source(state: str, at: Optional[datetime]) -> Dict[str, Any]:
    return {"state": state, "collectedAt": iso(at)}


# ---- one phone system ----

def _registration(s: System, extension: str) -> Tuple[bool, Dict[str, int]]:
    row = (s.registrations or {}).get(extension) or {}
    return row.get("registered") is True, {c: int(row.get(c) or 0) for c in ("fixed", "soft", "app")}


def _verdict(e: Optional[Endpoint], engine_ok: bool, view: pane.View, site: str, instance: str,
             unknown_since: Optional[datetime]) -> Tuple[str, Optional[datetime]]:
    """The extension's verdict (rules.phone_verdict, GDMS not yet a source) and since when it holds."""
    if e is None:                                   # published since the monitor last read: not known yet
        return "unknown", None
    if not engine_ok:
        return "unknown", e.state_since if e.state == "unknown" else unknown_since
    if view.state == "engine_down":                 # the engine reports itself broken: "Photon's phone engine isn't working right"
        return "unknown", view.since
    return rules.phone_verdict(e, None, site, instance).code, e.state_since


def _site(st: pane.Stored, sid: str, site_name: str, eps: List[Endpoint], shown: bool, listed: List[Dict[str, Any]]) -> Dict[str, Any]:
    """`eps` are the site's endpoints by the published document read now; the site's state is the rules' at the monitor's last round. A
    stored outage is told only while it still holds for them: all of at least 2 down (a phone kept up only by an unrecognized second device
    counts as down, as the site rule counts it) and its `site_offline` problem listed. A version published since the round that moved or
    removed one of its phones makes it not known until the next round."""
    members = rules.site_members(eps)
    offline: Optional[int] = None
    outage: Optional[bool] = None
    if shown:
        state = pane.site_state(st, sid, eps)
        if state == "outage":
            down = len(members) >= 2 and all(e.state == "offline" or rules.kept_by_unknown(e) for e in members)
            if down and any(p["code"] == "site_offline" and p["siteId"] == sid for p in listed):
                offline, outage = len(members), True
        elif state != "unknown":
            offline, outage = sum(1 for e in members if e.state == "offline"), False
    return {"id": sid, "name": name(site_name, "Site"), "phonesTotal": len(members), "phonesOffline": offline, "outage": outage}


def _problems(st: pane.Stored) -> List[Dict[str, Any]]:
    out = []
    for p in st.problems:
        if p.audience != "customer" or p.kind not in CODES:
            continue
        severity = "info" if pane.address_check(p) else p.severity          # rules.SEVERITIES: error or warning
        out.append((SEVERITY.index(severity), p.since or p.opened_at, p.kind, p.subject,
                    {"code": p.kind, "severity": severity, "message": message(p.words, p.kind), "siteId": p.site_id,
                     "since": iso(p.since or p.opened_at)}))
    return [row for *_k, row in sorted(out, key=lambda x: x[:4])]


def _trunks(s: System, usage: Optional[Mapping[str, Any]], channels: Optional[Mapping[str, int]]) -> List[Dict[str, Any]]:
    """The organization's carrier trunks: with usage ok, those its figures were worked out for (each with its figures); otherwise the
    instance's carrier gateways now, with their figures null. Each is named for PhotonConsole's points: "PhotonVox Trunking" for the only
    one or the routing's first, "PhotonVox Trunking (<key>)" for the others."""
    rows = list(usage.get("trunks") or []) if usage is not None else [{"id": k, "engineGatewayId": g} for k, g in sorted(s.gateways.items())]
    good = [(str(r.get("id")), _uuid(r.get("engineGatewayId")), r) for r in rows if isinstance(r, Mapping)]
    good = [(tid, gid, r) for tid, gid, r in good if TRUNK_ID.match(tid) and gid is not None]
    out = []
    for tid, gid, r in sorted(good, key=lambda x: x[0]):
        def fig(k: str) -> Any:
            return r.get(k) if usage is not None else None
        out.append({"id": tid, "engineGatewayId": gid, "name": TRUNK_NAME if len(good) == 1 or tid == s.primary else f"{TRUNK_NAME} ({tid})",
                    "minutesToday": fig("minutesToday"), "minutesMonth": fig("minutesMonth"), "minutesMonthInbound": fig("minutesMonthInbound"),
                    "minutesMonthOutbound": fig("minutesMonthOutbound"), "inboundAttribution": "dialed_number_carrier",
                    "channelsInUse": channels.get(tid) if channels is not None else None, "channelsPeakMonth": fig("channelsPeakMonth")})
    return out


def phone_system(org: Org, s: System, tz: str, engine_ok: bool, usage_ok: bool, now: datetime) -> Dict[str, Any]:
    st = s.stored
    v = pane.view(st, now) if engine_ok else pane.View(UNAVAILABLE)
    shown = engine_ok and v.state == "ok"
    instance = "blind" if st.instance == "blind" else "ok"          # a blind instance whose `live` still reads: its phones as read (pane)
    unknown_since = st.failing_since if not st.live_ok and st.failing_since else st.live_at
    specs = {x.id: x for x in s.specs}
    eps = {e.id: e for e in st.endpoints if e.id in specs and e.state != "removed"}
    by_site: Dict[str, List[Endpoint]] = {}
    for e in eps.values():
        by_site.setdefault(specs[e.id].site_id, []).append(e)
    usage = s.usage[tz] if usage_ok else None
    # v_extensions as last read (any timezone's figures list the same extensions): listed whatever the source's state, `enabled` only when ok
    listing = s.usage.get(tz) or next(iter(s.usage.values()), None) or {}
    enabled = {str(x["extension"]): bool(x["enabled"]) for x in listing.get("extensions") or []}

    rows: Dict[str, Dict[str, Any]] = {}
    for spec in sorted(s.specs, key=lambda x: (x.kind != "user", x.doc_key)):
        if spec.extension in rows:
            continue
        e = eps.get(spec.id)
        state = pane.site_state(st, spec.site_id, by_site.get(spec.site_id, [])) if shown else "unknown"
        verdict, since = _verdict(e, engine_ok, v, state, instance, unknown_since)
        rows[spec.extension] = {"siteId": spec.site_id, "kind": spec.kind, "monitored": bool(e and e.monitored), "verdict": verdict,
                                "since": iso(since)}
    for ext in list(enabled) + (list(s.registrations or {}) if engine_ok else []):
        rows.setdefault(ext, {"siteId": None, "kind": "other", "monitored": False, "verdict": None, "since": None})
    extensions = []
    for ext in sorted((x for x in rows if x and len(x) <= EXTENSION_MAX and not _CONTROL.search(x)), key=_natural):
        r = rows[ext]
        registered, counts = _registration(s, ext) if engine_ok else (None, None)
        extensions.append({"extension": ext, "siteId": r["siteId"], "kind": r["kind"], "enabled": enabled.get(ext) if usage_ok else None,
                           "registered": registered, "registrations": counts, "monitored": r["monitored"], "verdict": r["verdict"],
                           "since": r["since"]})
    figures = {x["extension"]: x for x in extensions}

    phones = []
    for p in providers.phones(eps.values(), kinds=providers.FEED_KINDS):
        spec = specs[p.id]
        ext = figures.get(spec.extension, {})
        phones.append({"id": uuid.UUID(p.id).hex, "kind": p.kind, "name": name(spec.name, f"Door {spec.extension}"),
                       "siteId": spec.site_id, "extension": spec.extension, "registered": ext.get("registered"), "online": None,
                       "verdict": ext.get("verdict", "unknown"), "lastSeenAt": iso(p.last_seen_at)})

    problems = _problems(st)
    named = {x["siteId"] for x in extensions + phones + problems if x["siteId"]}
    site_ids = [k for k in s.site_order if k in named] + sorted(named - set(s.site_order))
    sites = [_site(st, sid, org.sites.get(sid, ""), by_site.get(sid, []), shown, problems) for sid in site_ids]

    def fig(key: str) -> Any:
        return usage[key] if usage is not None else None

    return {
        "id": s.id, "name": name(org.name, "Organization"), "status": s.status,
        "windows": {"timezone": tz, "dayStart": fig("dayStart"), "monthStart": fig("monthStart")},
        "totals": {"cdrCount7d": fig("cdrCount7d"), "enabledExtensions": fig("enabledExtensions"), "totalExtensions": fig("totalExtensions"),
                   "registeredExtensions": sum(1 for x in extensions if x["registered"] is True) if engine_ok else None,
                   "activeCalls": s.active_calls if engine_ok else None, "concurrentCallsPeakMonth": fig("concurrentCallsPeakMonth")},
        "extensions": extensions,
        "trunks": _trunks(s, usage, s.trunk_channels if engine_ok else None),
        "phones": phones,
        "sites": sites,
        "problems": problems,
    }


def document(org: Org, system: Optional[System], tz: str, now: datetime) -> Dict[str, Any]:
    """The feed for one organization: its phone system (none before it has one), its figures for `tz` (one of its sites' timezones).
    `generatedAt` is `now`, or the latest time its data was read when that is later (the monitor's clock and the API's, on one host)."""
    read = [t for t in ((system.stored.live_at, system.usage_at) if system is not None else ()) if t is not None]
    made = max([now] + read)
    engine, usage = (engine_source(system, made), usage_source(system, tz, made)) if system is not None else ((UNAVAILABLE, None),) * 2
    return {
        "contract": CONTRACT,
        "organization": {"id": org.id, "name": name(org.name, "Organization"), "consoleTenantId": org.id},
        "generatedAt": iso(made),
        "sources": {"engine": _source(*engine), "usage": _source(*usage), "gdms": {"state": NOT_CONNECTED, "collectedAt": None}},
        "phoneSystems": [phone_system(org, system, tz, engine[0] == OK, usage[0] == OK, made)] if system is not None else [],
    }
