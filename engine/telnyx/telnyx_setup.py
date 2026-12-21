#!/usr/bin/env python3
"""Telnyx's side of an IP-authenticated PhotonVox trunk, made through Telnyx's API (v2) and safe to run again.

    engine/telnyx/telnyx_setup.py check                  read only: what exists (balance, the profile, the connection, its IPs, numbers)
    engine/telnyx/telnyx_setup.py apply                  make what is missing: an outbound voice profile (a daily spend cap, destinations
                                                         limited to the US, a call limit), an IP connection that sends the engine its calls
                                                         as +E.164 over UDP from the US region, and the engine's public IP and SIP port on it
    engine/telnyx/telnyx_setup.py search <area code>     read only: available local numbers with their prices
    engine/telnyx/telnyx_setup.py order <+E.164> --yes   ORDER one number (this spends money: the upfront price, then a monthly one) and put it on
                                                         the connection; without --yes it only says what it would do

The key is read from a file (default ~/keys/telnyx.key, mode 600) and is never printed or put on a command line. Everything is found by
NAME, so a second run changes nothing. Nothing here orders or releases a number and nothing touches an engine: those are separate steps.
Telnyx authenticates the engine by its source IP, so the address given must be the one the engine's SIP leaves the colo from (the router
masquerades it: CT 600's public address, 192.234.34.66), and the port is where Telnyx sends the engine's inbound INVITEs (the `external` SIP
profile, 5080). The signaling and media addresses Telnyx uses are in https://sip.telnyx.com/voice.json (see engine/telnyx/addresses.py).
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Dict, List, Optional

API = "https://api.telnyx.com/v2"
PROFILE_NAME = "photonvox-live-a"
CONNECTION_NAME = "photonvox-live-a"


class TelnyxError(Exception):
    pass


def read_key(path: str) -> str:
    key = open(os.path.expanduser(path), encoding="ascii").read().strip()
    if not key.startswith("KEY") or len(key) < 20 or any(c.isspace() for c in key):
        raise TelnyxError("the key file does not hold a Telnyx API v2 key (it starts with KEY)")
    return key


def call(key: str, method: str, path: str, body: Optional[Dict[str, Any]] = None, query: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
    url = API + path + ("?" + urllib.parse.urlencode(query, safe="[]") if query else "")
    req = urllib.request.Request(url, method=method, data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Authorization": f"Bearer {key}", "Accept": "application/json", "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            raw = r.read()
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", "replace")
        try:
            errs = json.loads(detail).get("errors") or []
            detail = "; ".join(f"{x.get('title', '')}: {x.get('detail', '')} {x.get('source', {}).get('pointer', '')}".strip() for x in errs) or detail
        except ValueError:
            pass
        raise TelnyxError(f"{method} {path} -> {e.code}: {detail[:600]}") from None
    return json.loads(raw) if raw else {}


def find_by_name(key: str, path: str, name_field: str, name: str) -> Optional[Dict[str, Any]]:
    page = 1
    while True:
        d = call(key, "GET", path, query={"page[size]": "100", "page[number]": str(page)})
        for item in d.get("data", []):
            if item.get(name_field) == name:
                return item
        meta = d.get("meta") or {}
        if page >= int(meta.get("total_pages") or 1):
            return None
        page += 1


def ensure_profile(key: str, apply: bool, daily_cap: str, calls: int) -> Optional[Dict[str, Any]]:
    p = find_by_name(key, "/outbound_voice_profiles", "name", PROFILE_NAME)
    if p:
        print(f"outbound voice profile {PROFILE_NAME}: exists (id {p['id']}), daily cap {p.get('daily_spend_limit')} "
              f"(enabled: {p.get('daily_spend_limit_enabled')}), destinations {p.get('whitelisted_destinations')}")
        return p
    if not apply:
        print(f"outbound voice profile {PROFILE_NAME}: missing")
        return None
    p = call(key, "POST", "/outbound_voice_profiles", {
        "name": PROFILE_NAME, "traffic_type": "conversational", "service_plan": "global", "enabled": True,
        "concurrent_call_limit": calls, "daily_spend_limit": daily_cap, "daily_spend_limit_enabled": True,
        "whitelisted_destinations": ["US"]})["data"]
    print(f"outbound voice profile {PROFILE_NAME}: made (id {p['id']}), daily cap {daily_cap}, US only, {calls} calls at once")
    return p


def ensure_connection(key: str, apply: bool, profile_id: Optional[str], calls: int) -> Optional[Dict[str, Any]]:
    c = find_by_name(key, "/ip_connections", "connection_name", CONNECTION_NAME)
    if c:
        print(f"IP connection {CONNECTION_NAME}: exists (id {c['id']}), active {c.get('active')}, transport {c.get('transport_protocol')}")
        return c
    if not apply:
        print(f"IP connection {CONNECTION_NAME}: missing")
        return None
    if not profile_id:
        raise TelnyxError("no outbound voice profile to attach the connection to")
    c = call(key, "POST", "/ip_connections", {
        "connection_name": CONNECTION_NAME, "active": True, "transport_protocol": "UDP",
        "inbound": {"ani_number_format": "+E.164", "dnis_number_format": "+e164", "sip_region": "US", "channel_limit": calls,
                    "codecs": ["G711U", "G711A"]},
        "outbound": {"outbound_voice_profile_id": profile_id, "channel_limit": calls},
        "tags": ["photonvox", "live-a"]})["data"]
    print(f"IP connection {CONNECTION_NAME}: made (id {c['id']})")
    return c


def ensure_ip(key: str, apply: bool, connection_id: Optional[str], address: str, port: int) -> None:
    if not connection_id:
        print(f"IP {address}:{port}: no connection yet")
        return
    d = call(key, "GET", "/ips", query={"filter[connection_id]": connection_id, "page[size]": "100"})
    for ip in d.get("data", []):
        if ip.get("ip_address") == address:
            print(f"IP {address}: registered on the connection (id {ip['id']}), port {ip.get('port')}")
            if int(ip.get("port") or 0) != port:
                print(f"  WARNING: its port is {ip.get('port')}, not {port}: change it in the portal or delete it and apply again", file=sys.stderr)
            return
    if not apply:
        print(f"IP {address}:{port}: not registered")
        return
    ip = call(key, "POST", "/ips", {"connection_id": connection_id, "ip_address": address, "port": port})["data"]
    print(f"IP {address}:{port}: registered on the connection (id {ip['id']})")


def order(key: str, number: str, yes: bool) -> int:
    import re
    import time
    if not re.fullmatch(r"\+1[2-9][0-9]{9}", number):
        raise TelnyxError("order takes a US number in +E.164, for example +17243504845")
    conn = find_by_name(key, "/ip_connections", "connection_name", CONNECTION_NAME)
    if not conn:
        raise TelnyxError("run apply first: there is no IP connection to put the number on")
    d = call(key, "GET", "/available_phone_numbers", query={"filter[phone_number][contains]": number[2:], "filter[country_code]": "US", "filter[limit]": "5"})
    found = [n for n in d.get("data", []) if n["phone_number"] == number]
    if not found:
        raise TelnyxError(f"{number} is not available any more")
    c = found[0].get("cost_information") or {}
    print(f"{number}: upfront {c.get('upfront_cost')} {c.get('currency')}, monthly {c.get('monthly_cost')}; it goes on connection {conn['id']}")
    if not yes:
        print("not ordered (add --yes to place the order)")
        return 0
    o = call(key, "POST", "/number_orders", {"phone_numbers": [{"phone_number": number}], "connection_id": conn["id"]})["data"]
    print(f"order {o['id']}: {o.get('status')}")
    for _ in range(20):
        time.sleep(3)
        o = call(key, "GET", f"/number_orders/{o['id']}")["data"]
        if o.get("status") in ("success", "failure"):
            break
    print(f"order {o['id']}: {o.get('status')}")
    mine = call(key, "GET", "/phone_numbers", query={"filter[phone_number]": number})
    for n in mine.get("data", []):
        print(f"on the account: {n['phone_number']} id {n['id']} status {n.get('status')} connection {n.get('connection_id')} "
              f"emergency enabled {n.get('emergency_enabled')}")
    return 0 if o.get("status") == "success" else 1


def numbers(key: str) -> List[str]:
    d = call(key, "GET", "/phone_numbers", query={"page[size]": "100"})
    return [f"{n['phone_number']} ({n.get('status')}, connection {n.get('connection_id')})" for n in d.get("data", [])]


def main(argv: List[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("command", choices=("check", "apply", "search", "order"))
    ap.add_argument("area_code", nargs="?", help="search: a 3-digit area code; order: the number in +E.164")
    ap.add_argument("--yes", action="store_true", help="order: really place the order")
    ap.add_argument("--key-file", default="~/keys/telnyx.key")
    ap.add_argument("--engine-ip", default="192.234.34.66", help="the engine's public IPv4 address (what Telnyx sees our SIP from)")
    ap.add_argument("--engine-port", type=int, default=5080, help="where the engine takes Telnyx's inbound INVITEs (the external profile)")
    ap.add_argument("--daily-cap", default="5.00", help="the outbound profile's daily spend limit, in USD")
    ap.add_argument("--calls", type=int, default=10, help="calls at once, each direction")
    a = ap.parse_args(argv)
    try:
        key = read_key(a.key_file)
        if a.command == "search":
            if not a.area_code or not a.area_code.isdigit() or len(a.area_code) != 3:
                raise TelnyxError("search takes a 3-digit area code")
            d = call(key, "GET", "/available_phone_numbers", query={
                "filter[country_code]": "US", "filter[national_destination_code]": a.area_code, "filter[phone_number_type]": "local",
                "filter[features][]": "voice", "filter[limit]": "10"})
            for n in d.get("data", []):
                c = n.get("cost_information") or {}
                ri = (n.get("region_information") or [{}])[0].get("region_name", "")
                print(f"{n['phone_number']}  {ri:<18} upfront {c.get('upfront_cost')} monthly {c.get('monthly_cost')} {c.get('currency')}")
            return 0
        if a.command == "order":
            return order(key, a.area_code or "", a.yes)
        bal = call(key, "GET", "/balance")["data"]
        print(f"balance {bal.get('balance')} {bal.get('currency')} (available credit {bal.get('available_credit')})")
        apply = a.command == "apply"
        profile = ensure_profile(key, apply, a.daily_cap, a.calls)
        conn = ensure_connection(key, apply, profile["id"] if profile else None, a.calls)
        ensure_ip(key, apply, conn["id"] if conn else None, a.engine_ip, a.engine_port)
        print("numbers on the account:", numbers(key) or "none")
        return 0
    except TelnyxError as e:
        print(f"STOP: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
