"""The feed's rules that JSON Schema cannot say: `invariants(document)` returns what is wrong, as sentences ([] when nothing is).

PhotonVox's side runs it, with schema.json, on every sample here and on every answer its feed route makes in tests (WP10). PhotonConsole
does not need it. Standard library only.
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta
from typing import Any, Dict, Iterable, List, Tuple
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

SEVERITY = ("error", "warning", "info")  # worst first
IPV4 = re.compile(r"(?<![0-9.])(?:[0-9]{1,3}\.){3}[0-9]{1,3}(?![0-9.])")
# A run of digits with the separators a phone number is written with; ten digits or more is an outside number written out in full.
NUMBERISH = re.compile(r"\+?[0-9][0-9 ().-]{8,}[0-9]")


def _t(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def _strings(node: Any, path: str = "") -> Iterable[Tuple[str, str]]:
    if isinstance(node, dict):
        for k, v in node.items():
            yield from _strings(v, f"{path}.{k}" if path else k)
    elif isinstance(node, list):
        for i, v in enumerate(node):
            yield from _strings(v, f"{path}[{i}]")
    elif isinstance(node, str):
        yield path, node


def _unique(errors: List[str], where: str, values: List[Any]) -> None:
    repeated = sorted({str(v) for v in values if values.count(v) > 1})
    if repeated:
        errors.append(f"{where} repeats {', '.join(repeated)}")


def _windows(errors: List[str], where: str, windows: Dict[str, Any], usage_at: str | None) -> None:
    if windows["dayStart"] is None:
        return
    try:
        tz = ZoneInfo(windows["timezone"])
    except (ZoneInfoNotFoundError, ValueError):
        errors.append(f"{where}.windows.timezone {windows['timezone']!r} is not a known timezone")
        return
    day, month = _t(windows["dayStart"]).astimezone(tz), _t(windows["monthStart"]).astimezone(tz)
    local = _t(usage_at).astimezone(tz).date() if usage_at else None
    if day.time() != datetime.min.time() or month.time() != datetime.min.time() or month.day != 1:
        errors.append(f"{where}.windows: dayStart and monthStart must be local midnights in {windows['timezone']}, monthStart on the 1st")
    elif local is None or day.date() != local or month.date() != local.replace(day=1):
        errors.append(f"{where}.windows are not the day and month of sources.usage.collectedAt in {windows['timezone']}")


def invariants(doc: Dict[str, Any]) -> List[str]:
    errors: List[str] = []
    org = doc["organization"]
    if org["consoleTenantId"] != org["id"]:
        errors.append("organization.consoleTenantId must be organization.id")
    generated = _t(doc["generatedAt"])
    for name, source in doc["sources"].items():
        if source["collectedAt"] is not None and _t(source["collectedAt"]) > generated + timedelta(seconds=1):
            errors.append(f"sources.{name}.collectedAt is after generatedAt")
    usage_at = doc["sources"]["usage"]["collectedAt"]

    for i, ps in enumerate(doc["phoneSystems"]):
        where = f"phoneSystems[{i}]"
        exts, phones, sites, trunks, problems = ps["extensions"], ps["phones"], ps["sites"], ps["trunks"], ps["problems"]
        _unique(errors, f"{where}.extensions", [x["extension"] for x in exts])
        _unique(errors, f"{where}.phones", [p["id"] for p in phones])
        _unique(errors, f"{where}.sites", [s["id"] for s in sites])
        _unique(errors, f"{where}.trunks", [t["id"] for t in trunks])
        _unique(errors, f"{where}.trunks' engineGatewayId", [t["engineGatewayId"] for t in trunks])
        site_ids = {s["id"] for s in sites}
        for what, items in (("extensions", exts), ("phones", phones), ("problems", problems)):
            missing = sorted({x["siteId"] for x in items if x["siteId"] is not None} - site_ids)
            if missing:
                errors.append(f"{where}.{what} name sites missing from sites[]: {', '.join(missing)}")
        doors = {x["extension"] for x in exts if x["kind"] == "door"}
        for p in phones:
            if p["kind"] == "door" and p["extension"] not in doors:
                errors.append(f"{where}.phones: door {p['id']} has no door extension {p['extension']!r}")

        totals = ps["totals"]
        listed = [x for x in exts if x["enabled"] is not None]
        if totals["totalExtensions"] is not None and totals["totalExtensions"] != len(listed):
            errors.append(f"{where}.totals.totalExtensions is not the number of extensions in v_extensions")
        if totals["enabledExtensions"] is not None and totals["enabledExtensions"] != sum(1 for x in listed if x["enabled"]):
            errors.append(f"{where}.totals.enabledExtensions is not the number of enabled extensions")
        if totals["registeredExtensions"] is not None and totals["registeredExtensions"] != sum(1 for x in exts if x["registered"] is True):
            errors.append(f"{where}.totals.registeredExtensions is not the number of extensions registered")
        for x in exts:
            regs = x["registrations"]
            if (x["registered"] is None) != (regs is None):
                errors.append(f"{where}.extensions {x['extension']}: registered and registrations are known together or not at all")
            elif x["registered"] is True and sum(regs.values()) == 0:
                errors.append(f"{where}.extensions {x['extension']}: registered without a registration")

        for s in sites:
            if s["phonesOffline"] is not None and s["phonesOffline"] > s["phonesTotal"]:
                errors.append(f"{where}.sites {s['id']}: more phones offline than it has")
            if s["outage"]:
                if not (s["phonesTotal"] >= 2 and s["phonesOffline"] == s["phonesTotal"]):
                    errors.append(f"{where}.sites {s['id']}: an outage needs all of at least 2 phones offline")
                if not any(p["code"] == "site_offline" and p["siteId"] == s["id"] for p in problems):
                    errors.append(f"{where}.sites {s['id']}: an outage without its site_offline problem")
        order = [(SEVERITY.index(p["severity"]), _t(p["since"])) for p in problems]
        if order != sorted(order):
            errors.append(f"{where}.problems are not worst first, then the oldest")
        _windows(errors, where, ps["windows"], usage_at)

    for path, text in _strings(doc):
        if IPV4.search(text):
            errors.append(f"{path} carries an address")
        # Only words people wrote or PhotonVox composed: ids and times are digits by nature.
        if path.endswith((".name", ".message")) and any(len(re.sub(r"[^0-9]", "", m)) >= 10 for m in NUMBERISH.findall(text)):
            errors.append(f"{path} carries a phone number in full")
    return errors
