"""The PhotonConsole feed's reference mapper: a feed document (schema.json) in, PhotonConsole point readings out.

This is the specification PhotonConsole's `photonvox` poller copies (STEP5-PLAN §3.11 and §8 C4): pure, the standard library only, no I/O.
Each sample in this folder has a `*.points.json` golden file holding what this returns for it; PhotonConsole's poller tests run on copies of
both. A reading is a dict with PhotonConsole's `PointReading` fields: key, value, data_type ("bool", "number" or "text"), display_name, unit.

The keys, values, units and names are those PhotonConsole's FusionPBX poller writes today (photon `api/app/pollers/fusionpbx.py`), so a
device converted in place keeps its points, their history and the rules on them. Beyond that:
- Null means "not known": no reading is made, so PhotonConsole's stale rule fires instead of a false alarm. A figure whose source is not
  `ok`, or is `ok` but older at generatedAt than its freshness window (FRESH_S), is treated as null even when a value is present.
- `ext_<slug>_registered`: in the legacy mode (the default) only for an extension with a registration, exactly as today; in the new mode
  also false for a monitored extension with none whose verdict is known. While its verdict reads `unknown` (the rules hold its site after an
  engine restart, whose registrations all collapse at once, and the engine source is still ok) no reading is made: a false there would be
  the false alarm the hold exists to prevent. Connor chooses the mode at the switch (STEP5-PLAN §9 7c).
- `phone_<id>_registered` / `_online`: new points per device, from `phones[]`. `_registered` false, like new mode's `ext_*` false, only
  while the phone's verdict is known (in the engine hold its true still comes through: a registration answered).
- With `proposed_points`, the PhotonBoard-style points for PhotonConsole's own rules (STEP5-PLAN §3.11 "proposed"): per site
  `site_<id>_outage` and `site_<id>_phones_offline`, and `alert_count` / `alert_worst`. All four are engine figures: none is written while
  the engine source is not ok (problems are neither opened nor closed then, so a count would read as a fresh all-clear).
- A key is written once per fetch, the first wins (PhotonConsole's sync_device skips a repeat), and never beyond Point.key's 100 characters;
  a display name is cut to Point.display_name's 200, from the name and never the label.
- Trunk points are written only under a saved key. The poller calls `trunk_keys_for` first, saves the result when it changed, and passes it
  in `trunk_keys`; a trunk without a saved key gets no points, so no history ever moves to another trunk.

config (PhotonConsole's device.config):
  {"trunk_keys": {"<feed trunk id>": "<PhotonConsole trunk key>"},   # {"htc": "sip"}; each trunk's own; trunk_keys_for adds new ones
   "ext_mode": "legacy" | "new",                                       # default legacy
   "proposed_points": false,
   "phone_system_id": "<uuid>"}                                        # only needed if the organization ever has several
"""
from __future__ import annotations

import re
from datetime import datetime
from typing import Any, Dict, List, Mapping, Optional

CONTRACT = "photonvox.console-feed/v1"
MAX_KEY = 100  # PhotonConsole's Point.key column
MAX_NAME = 200  # PhotonConsole's Point.display_name column
# How old an ok source's data may be at the document's generatedAt, in seconds (README, the sources), with 1 s of slack for times written to
# the second. GDMS's window comes with Step 4; until then its state alone counts.
FRESH_S = {"engine": 60, "usage": 600}
SLACK_S = 1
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


def _saved(config: Mapping[str, Any]) -> Dict[str, str]:
    """config's trunk_keys, refused when two trunks share a key: one trunk's points would silently carry the other's figures."""
    keys = dict(config.get("trunk_keys") or {})
    shared = sorted({k for k in keys.values() if list(keys.values()).count(k) > 1})
    if shared:
        raise FeedError(f"Two PhotonVox trunks share the PhotonConsole trunk key {shared[0]}; fix this source's trunk keys.")
    return keys


def _assign(trunks: List[Any], known: Mapping[str, str]) -> Dict[str, str]:
    keys = dict(known)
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
    stays taken after its trunk goes, so a later trunk never inherits another's history. The poller saves the result when it changed and
    passes it to readings_for, which writes trunk points only under a saved key. Two trunks sharing a key raise FeedError."""
    config = config or {}
    ps = _phone_system(body, config)
    return _assign(list((ps or {}).get("trunks") or []), _saved(config))


def _time(value: Any) -> Optional[datetime]:
    try:
        at = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return at if at.tzinfo is not None else None


def _ok(body: Mapping[str, Any], source: str) -> bool:
    """The source is ok, and (engine, usage) its data was read within its window before the document was made."""
    s = (body.get("sources") or {}).get(source) or {}
    if s.get("state") != "ok":
        return False
    if source not in FRESH_S:
        return True
    read, made = _time(s.get("collectedAt")), _time(body.get("generatedAt"))
    return read is not None and made is not None and (made - read).total_seconds() <= FRESH_S[source] + SLACK_S


def _title(name: str, label: str) -> str:
    """"<name> <label>" within MAX_NAME characters, cutting the name (a customer's site, door or trunk name can be 200 on its own)."""
    room = MAX_NAME - len(label) - 1
    return f"{name if len(name) <= room else name[: room - 1].rstrip() + '…'} {label}"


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
        out.append({"key": key, "value": value, "data_type": data_type, "display_name": name[:MAX_NAME], "unit": unit})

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

    keys = _saved(config)
    trunks = [t for t in ps.get("trunks") or [] if isinstance(t, Mapping) and isinstance(t.get("id"), str) and t["id"] in keys]
    for t in trunks:
        prefix, name = f"trunk_{keys[t['id']]}", str(t.get("name") or t["id"])
        in_use = _number(from_engine(t.get("channelsInUse")))
        for suffix, label, field in TRUNK_MINUTES:
            minutes = _number(from_usage(t.get(field)))
            add(f"{prefix}_{suffix}", None if minutes is None else round(minutes, 1), NUMBER, _title(name, label), "min")
        add(f"{prefix}_channels_peak_month", _peak(_number(from_usage(t.get("channelsPeakMonth"))), in_use), NUMBER,
            _title(name, "Peak Channels This Month"))
        add(f"{prefix}_channels_in_use", in_use, NUMBER, _title(name, "Channels In Use"))

    for x in ps.get("extensions") or []:
        regs = x.get("registrations") or {}
        has_registration = sum(_number(regs.get(c)) or 0.0 for c in ("fixed", "soft", "app")) > 0
        known = x.get("verdict") not in (None, "unknown")  # new mode's false only where PhotonVox can tell (not while the rules hold it)
        if has_registration or (mode == NEW and x.get("monitored") is True and known):
            ext = str(x.get("extension") or "")
            add(f"ext_{slug(ext)}_registered", from_engine(x.get("registered")), BOOL, f"Extension {ext} Registered")
    add("active_call_count", active, NUMBER, "Active Calls")
    add("registered_extension_count", from_engine(totals.get("registeredExtensions")), NUMBER, "Total SIP Registrations")

    for p in ps.get("phones") or []:
        pid = str(p.get("id") or "")
        if PHONE_ID.match(pid):  # a key that never changes and fits (49 characters at most)
            name = str(p.get("name") or f"Phone {pid[:8]}")
            registered = p.get("registered")
            if registered is False and p.get("verdict") in (None, "unknown"):
                registered = None  # not while the rules hold it (an engine restart): the false alarm the hold exists to prevent
            add(f"phone_{pid}_registered", from_engine(registered), BOOL, _title(name, "Registered"))
            add(f"phone_{pid}_online", p.get("online") if gdms else None, BOOL, _title(name, "Online"))

    if config.get("proposed_points"):
        for s in ps.get("sites") or []:
            sid = str(s.get("id") or "")
            if SITE_ID.match(sid):
                name = str(s.get("name") or "Site")
                add(f"site_{sid.replace('-', '')}_outage", from_engine(s.get("outage")), BOOL, _title(name, "Outage"))
                add(f"site_{sid.replace('-', '')}_phones_offline", from_engine(s.get("phonesOffline")), NUMBER, _title(name, "Phones Offline"))
        problems = [p for p in ps.get("problems") or [] if isinstance(p, Mapping)]
        add("alert_count", from_engine(len(problems)), NUMBER, "Open Problems")
        worst = max((WORST.index(p["severity"]) for p in problems if p.get("severity") in WORST), default=0)
        add("alert_worst", from_engine(WORST[worst]), TEXT, "Worst Open Problem")
    return out
