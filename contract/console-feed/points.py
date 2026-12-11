"""The PhotonConsole feed's reference mapper: a feed document (schema.json) in, PhotonConsole point readings out.

This is the specification PhotonConsole's `photonvox` poller copies (STEP5-PLAN §3.11 and §8 C4): pure, the standard library only, no I/O.
Each sample in this folder has a `*.points.json` golden file holding what this returns for it; PhotonConsole's poller tests run on copies of
both. A reading is a dict with PhotonConsole's `PointReading` fields: key, value, data_type ("bool", "number" or "text"), display_name, unit.

The keys, values, units and names are those PhotonConsole's FusionPBX poller writes today (photon `api/app/pollers/fusionpbx.py`), so a
device converted in place keeps its points, their history and the rules on them. Beyond that:
- Null means "not known": no reading is made, so PhotonConsole's stale rule fires instead of a false alarm. A figure whose source is not
  `ok` is treated as null even when a value is present.
- `ext_<slug>_registered`: in the legacy mode (the default) only for an extension with a registration, exactly as today; in the new mode
  also false for a monitored extension with none. Connor chooses the mode at the switch (STEP5-PLAN §9 7c).
- `phone_<id>_registered` / `_online`: new points per device, from `phones[]`.
- With `proposed_points`, the PhotonBoard-style points for PhotonConsole's own rules (STEP5-PLAN §3.11 "proposed"): per site
  `site_<id>_outage` and `site_<id>_phones_offline`, and `alert_count` / `alert_worst`.
- A key is written once per fetch, the first wins (PhotonConsole's sync_device skips a repeat), and never beyond Point.key's 100 characters.

config (PhotonConsole's device.config):
  {"trunk_keys": {"<feed trunk id>": "<PhotonConsole trunk key>"},   # {"htc": "sip"}; a trunk not in it gets the next free sipN
   "ext_mode": "legacy" | "new",                                       # default legacy
   "proposed_points": false,
   "phone_system_id": "<uuid>"}                                        # only needed if the organization ever has several
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Mapping, Optional

CONTRACT = "photonvox.console-feed/v1"
MAX_KEY = 100  # PhotonConsole's Point.key column
LEGACY, NEW = "legacy", "new"
BOOL, NUMBER, TEXT = "bool", "number", "text"
PHONE_ID = re.compile(r"^[0-9a-f]{32}$")
SITE_ID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
WORST = ("none", "info", "warning", "error")  # alert_worst, least to most severe

# Each trunk's minutes points (unit "min"), in the order PhotonConsole's FusionPBX poller makes them: (suffix, label, feed field)
TRUNK_MINUTES = (
    ("minutes_today", "Minutes Today", "minutesToday"),
    ("minutes_month", "Minutes This Month", "minutesMonth"),
    ("minutes_month_inbound", "Inbound Minutes This Month", "minutesMonthInbound"),
    ("minutes_month_outbound", "Outbound Minutes This Month", "minutesMonthOutbound"),
)


class FeedError(RuntimeError):
    """A problem worth showing the person who set the source up, word for word."""


def check_linked(body: Mapping[str, Any], tenant_id: Any) -> None:
    """Refuse a document that is not about this tenant: on adding the source, and on every poll."""
    linked = (body.get("organization") or {}).get("consoleTenantId")
    if not linked:
        raise FeedError("This PhotonVox organization isn't linked to a PhotonConsole tenant.")
    if str(linked).lower() != str(tenant_id).lower():
        raise FeedError("This PhotonVox organization is linked to a different PhotonConsole tenant.")


def slug(extension: str) -> str:
    """PhotonConsole's own: every character that is not a letter or digit becomes "_", then leading and trailing "_" go ("*97" -> "97")."""
    return "".join(c if c.isalnum() else "_" for c in extension).strip("_")


def _phone_system(body: Mapping[str, Any], config: Mapping[str, Any]) -> Optional[Mapping[str, Any]]:
    if body.get("contract") != CONTRACT or not isinstance(body.get("phoneSystems"), list):
        raise FeedError("PhotonVox returned something unexpected.")
    systems = [p for p in body["phoneSystems"] if isinstance(p, Mapping)]
    wanted = config.get("phone_system_id")
    if wanted:
        for p in systems:
            if str(p.get("id")).lower() == str(wanted).lower():
                return p
        raise FeedError("This PhotonVox organization no longer has that phone system; set this source up again.")
    if len(systems) > 1:
        raise FeedError("This PhotonVox organization has several phone systems; choose one for this source.")
    return systems[0] if systems else None


def _assign(trunks: List[Any], known: Optional[Mapping[str, str]]) -> Dict[str, str]:
    keys = dict(known or {})
    used = set(keys.values())
    for tid in sorted({t["id"] for t in trunks if isinstance(t, Mapping) and isinstance(t.get("id"), str)} - set(keys)):
        n = 1
        while (key := "sip" if n == 1 else f"sip{n}") in used:
            n += 1
        keys[tid] = key
        used.add(key)
    return keys


def trunk_keys_for(body: Mapping[str, Any], config: Optional[Mapping[str, Any]] = None) -> Dict[str, str]:
    """config's trunk_keys plus a key for each trunk it lacks: the next free of sip, sip2, sip3… in the order of the trunks' ids. A key
    stays taken after its trunk goes, so a later trunk never inherits another's history. The poller saves the result when it changed."""
    config = config or {}
    ps = _phone_system(body, config)
    return _assign(list((ps or {}).get("trunks") or []), config.get("trunk_keys"))


def _ok(body: Mapping[str, Any], source: str) -> bool:
    return ((body.get("sources") or {}).get(source) or {}).get("state") == "ok"


def _number(v: Any) -> Optional[float]:
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def _peak(peak: Optional[float], live: Optional[float]) -> Optional[float]:
    """Calls in progress are not in the call records until they end, so a peak also takes the live count (when one is known)."""
    return None if peak is None else max(peak, live or 0.0)


def readings_for(body: Mapping[str, Any], config: Optional[Mapping[str, Any]] = None) -> List[Dict[str, Any]]:
    config = config or {}
    mode = config.get("ext_mode") or LEGACY
    if mode not in (LEGACY, NEW):
        raise ValueError(f"ext_mode must be {LEGACY!r} or {NEW!r}")
    ps = _phone_system(body, config)
    if ps is None:
        return []  # nothing to read yet, like a FusionPBX device with no domain
    engine, usage, gdms = _ok(body, "engine"), _ok(body, "usage"), _ok(body, "gdms")
    out: List[Dict[str, Any]] = []
    seen: set = set()

    def add(key: str, value: Any, data_type: str, name: str, unit: Optional[str] = None) -> None:
        if data_type == BOOL:
            value = value if isinstance(value, bool) else None
        elif data_type == NUMBER:
            value = _number(value)
        else:
            value = value if isinstance(value, str) else None
        if value is None or key in seen or len(key) > MAX_KEY:
            return
        seen.add(key)
        out.append({"key": key, "value": value, "data_type": data_type, "display_name": name, "unit": unit})

    def from_engine(v: Any) -> Any:
        return v if engine else None

    def from_usage(v: Any) -> Any:
        return v if usage else None

    totals = ps.get("totals") or {}
    active = _number(from_engine(totals.get("activeCalls")))
    add("cdr_count_7d", from_usage(totals.get("cdrCount7d")), NUMBER, "Calls (7 days)")
    add("enabled_extension_count", from_usage(totals.get("enabledExtensions")), NUMBER, "Enabled Extensions")
    add("total_extension_count", from_usage(totals.get("totalExtensions")), NUMBER, "Total Extensions")
    add("concurrent_calls_peak_month", _peak(_number(from_usage(totals.get("concurrentCallsPeakMonth"))), active), NUMBER,
        "Peak Concurrent Calls This Month")

    trunks = [t for t in ps.get("trunks") or [] if isinstance(t, Mapping) and isinstance(t.get("id"), str)]
    keys = _assign(trunks, config.get("trunk_keys"))
    for t in trunks:
        prefix, name = f"trunk_{keys[t['id']]}", t.get("name") or t["id"]
        in_use = _number(from_engine(t.get("channelsInUse")))
        for suffix, label, field in TRUNK_MINUTES:
            minutes = _number(from_usage(t.get(field)))
            add(f"{prefix}_{suffix}", None if minutes is None else round(minutes, 1), NUMBER, f"{name} {label}", "min")
        add(f"{prefix}_channels_peak_month", _peak(_number(from_usage(t.get("channelsPeakMonth"))), in_use), NUMBER,
            f"{name} Peak Channels This Month")
        add(f"{prefix}_channels_in_use", in_use, NUMBER, f"{name} Channels In Use")

    for x in ps.get("extensions") or []:
        regs = x.get("registrations") or {}
        has_registration = sum(_number(regs.get(c)) or 0.0 for c in ("fixed", "soft", "app")) > 0
        if has_registration or (mode == NEW and x.get("monitored") is True):
            ext = str(x.get("extension") or "")
            add(f"ext_{slug(ext)}_registered", from_engine(x.get("registered")), BOOL, f"Extension {ext} Registered")
    add("active_call_count", active, NUMBER, "Active Calls")
    add("registered_extension_count", from_engine(totals.get("registeredExtensions")), NUMBER, "Total SIP Registrations")

    for p in ps.get("phones") or []:
        pid = str(p.get("id") or "")
        if PHONE_ID.match(pid):  # a key that never changes and fits (49 characters at most)
            name = p.get("name") or f"Phone {pid[:8]}"
            add(f"phone_{pid}_registered", from_engine(p.get("registered")), BOOL, f"{name} Registered")
            add(f"phone_{pid}_online", p.get("online") if gdms else None, BOOL, f"{name} Online")

    if config.get("proposed_points"):
        for s in ps.get("sites") or []:
            sid = str(s.get("id") or "")
            if SITE_ID.match(sid):
                name = s.get("name") or "Site"
                add(f"site_{sid.replace('-', '')}_outage", from_engine(s.get("outage")), BOOL, f"{name} Outage")
                add(f"site_{sid.replace('-', '')}_phones_offline", from_engine(s.get("phonesOffline")), NUMBER, f"{name} Phones Offline")
        problems = [p for p in ps.get("problems") or [] if isinstance(p, Mapping)]
        add("alert_count", len(problems), NUMBER, "Open Problems")
        worst = max((WORST.index(p["severity"]) for p in problems if p.get("severity") in WORST), default=0)
        add("alert_worst", WORST[worst], TEXT, "Worst Open Problem")
    return out
