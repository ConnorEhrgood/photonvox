"""Which kind of device each registration is (docs/STEP5-PLAN.md §2 decision 6, §3.3), and the instance's monitoring settings. Pure: no I/O.

A registration is classed, in this order:
- `app`: on one of the instance's app profiles (`apps`, SPIKES §2b), or a User-Agent starting `PhotonVox-Gateway/` (A1's convention);
- `soft`: a known softphone (Zoiper, Linphone, MicroSIP, Bria, Groundwire...), on any extension (a softphone on a door station's extension
  is not the door station);
- `door`: on the extension of a door station in the published document;
- `desk`: a known desk-phone vendor;
- `unknown`: anything else.

`desk`, `door` and `unknown` are fixed devices: they decide whether an extension is online and take part in the site rule. An unrecognized
model therefore still counts (the demo's `PhotonVox-demo-sim` is one). `app` and `soft` never make a desk phone look online and never hold
off a site outage; nor, for the site rule, does an `unknown` device seen registered beside a known desk phone (rules.kept_by_unknown).

What is kept of a registration (`Device`) never holds a network address: vox-agent never returns the phone's address, and anything shaped
like one in the User-Agent is blanked (`scrub`). vox-agent passes the User-Agent through as the phone sent it, so this is the only guard. An
IP-shaped firmware is kept only for the vendors whose firmware has that shape (Yealink's "108.86.0.20" is a firmware, not an address), and a
MAC-shaped one never.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Collection, Dict, FrozenSet, Mapping, Optional, Tuple

from app.monitor.useragent import parse_user_agent

CLASSES = ("app", "door", "soft", "desk", "unknown")
FIXED = frozenset({"desk", "door", "unknown"})
PING_STATES = ("reachable", "unreachable", "other")
PROFILE = re.compile(r"^[a-z0-9_-]{1,40}$")          # vox-agent's own pattern for a SIP profile's name
UA_MAX = 80                                           # vox-agent cuts the User-Agent to 80 characters
# Letters or "_" before an address and a "." after it do not protect it ("ip192.168.1.5", "at 192.168.1.50."); a fifth number does (a version).
IPV4 = re.compile(r"(?<![\d.])\d{1,3}(?:\.\d{1,3}){3}(?!\.?\d)")
IPV6 = re.compile(r"(?<![0-9a-f:])(?=[:0-9a-f]*[0-9a-f])[0-9a-f]{0,4}(?::[0-9a-f]{0,4}){2,7}(?![0-9a-f:])", re.IGNORECASE)  # colon MACs too
MAC = re.compile(r"(?<![0-9a-f-])(?:[0-9a-f]{12}|[0-9a-f]{2}(?:-[0-9a-f]{2}){5})(?![0-9a-f-])", re.IGNORECASE)   # bare (Fanvil) or dashed
# What the 80-character cut can leave of an address at the very end ("... 203.0.113", "... 2001:db8")
CUT_TAIL = re.compile(r"(?<![\d.])\d{1,3}(?:\.\d{0,3}){1,3}$|(?<![0-9a-f:])[0-9a-f]{0,4}(?::[0-9a-f]{0,4}){1,7}$", re.IGNORECASE)
DOTTED_FIRMWARE = frozenset({"Grandstream", "Yealink", "Snom"})   # vendors whose firmware is shaped like an IPv4 address (1.0.11.23)

DEFAULT_APP_PROFILES = ("apps",)
DEFAULT_REQUIRED_PROFILES = ("internal",)
LIVE_EVERY_S = 15
LIVE_EVERY_MIN_S = 10
LIVE_EVERY_MAX_S = 30      # below rules.STALE_AFTER_S (60): a slower read would turn every phone unknown between reads


def _profiles(v: Any, default: Collection[str] = ()) -> FrozenSet[str]:
    return frozenset(p for p in v if isinstance(p, str) and PROFILE.match(p)) if isinstance(v, (list, tuple)) else frozenset(default)


@dataclass(frozen=True)
class MonitorSettings:
    """`pbx_instance.monitor` (STEP5-PLAN §3.9), set by staff with `manage set-monitor`:
    - pinging_profiles: the profiles where FreeSWITCH has been checked to send OPTIONS pings to registrations (decision 4). Empty until then:
      presence is "registered", and a pulled cable shows only when its registration expires.
    - trunk_profiles: profile -> trunk key, for trunk legs named by their profile (`sofia/htc/...` on CT 600).
    - app_profiles: the profiles the PhotonVox app registers on (default `apps`).
    - required_profiles: the profiles that must be RUNNING for the engine to be well (default `internal`).
    - live_every_s: how often each phone system is read (default 15 s, from 10 to 30 s)."""
    pinging_profiles: FrozenSet[str] = frozenset()
    trunk_profiles: Tuple[Tuple[str, str], ...] = ()
    app_profiles: FrozenSet[str] = frozenset(DEFAULT_APP_PROFILES)
    required_profiles: FrozenSet[str] = frozenset(DEFAULT_REQUIRED_PROFILES)
    live_every_s: int = LIVE_EVERY_S

    @classmethod
    def from_json(cls, data: Optional[Mapping[str, Any]]) -> "MonitorSettings":
        """From the stored JSON, tolerating anything missing or malformed (a bad value falls back to its default, never raises)."""
        d = data if isinstance(data, Mapping) else {}
        trunks = d.get("trunk_profiles")
        every = d.get("live_every_s")
        return cls(
            pinging_profiles=_profiles(d.get("pinging_profiles")),
            trunk_profiles=tuple(sorted((p, k) for p, k in trunks.items() if isinstance(p, str) and PROFILE.match(p) and isinstance(k, str) and k))
            if isinstance(trunks, Mapping) else (),
            app_profiles=_profiles(d.get("app_profiles"), DEFAULT_APP_PROFILES),
            required_profiles=_profiles(d.get("required_profiles"), DEFAULT_REQUIRED_PROFILES),
            live_every_s=min(LIVE_EVERY_MAX_S, max(LIVE_EVERY_MIN_S, every)) if isinstance(every, int) and not isinstance(every, bool)
            else LIVE_EVERY_S,
        )

    def to_json(self) -> Dict[str, Any]:
        return {"pinging_profiles": sorted(self.pinging_profiles), "trunk_profiles": dict(self.trunk_profiles),
                "app_profiles": sorted(self.app_profiles), "required_profiles": sorted(self.required_profiles), "live_every_s": self.live_every_s}


@dataclass(frozen=True)
class Device:
    """One registration as stored on its endpoint (`endpoint_status.devices`): never an address."""
    cls: str                           # app | door | soft | desk | unknown
    profile: str = ""
    ping: Optional[str] = None         # reachable | unreachable | other, from vox-agent 0.3.0 on; None from older agents
    reachable: Optional[bool] = None   # 0.1.0's true/false (still sent from 0.3.0 on, for older clients)
    expires_s: Optional[int] = None    # seconds until it must register again
    vendor: Optional[str] = None
    model: Optional[str] = None
    firmware: Optional[str] = None
    ua: str = ""
    device: Optional[str] = None       # the PhotonVox app's device id

    @property
    def fixed(self) -> bool:
        return self.cls in FIXED

    def to_json(self) -> Dict[str, Any]:
        return {"class": self.cls, "vendor": self.vendor, "model": self.model, "firmware": self.firmware, "profile": self.profile,
                "ping": self.ping, "expires_s": self.expires_s, "ua": self.ua, **({"device": self.device} if self.device else {})}


def ping_state(reg: Mapping[str, Any]) -> Optional[str]:
    """vox-agent's three-way `ping` (reachable, unreachable or other; 0.3.0 and later), or None from an agent that does not send it."""
    v = reg.get("ping")
    if not isinstance(v, str):
        return None
    v = v.strip().lower()
    return v if v in PING_STATES else "other"


def scrub(ua: Optional[str], keep: Optional[str] = None) -> str:
    """The User-Agent as stored: at most 80 characters, with anything shaped like an IPv4 or IPv6 address or a MAC (colon, dash or 12 bare
    hex digits) blanked except `keep` (the firmware the pattern read, when `firmware()` allows it), and, when the text reaches the
    80-character cut, whatever the cut left at its end that could be part of an address."""
    text = (ua or "")[:UA_MAX]
    out = MAC.sub("…", IPV6.sub("…", IPV4.sub(lambda m: m.group(0) if m.group(0) == keep else "…", text)))
    if len(text) >= UA_MAX:
        out = CUT_TAIL.sub("…", out)
    return out


def firmware(vendor: Optional[str], found: Optional[str]) -> Optional[str]:
    """The firmware the pattern read, unless it is shaped like an IPv4 address from a vendor whose firmware never is (then it may be one),
    or like a MAC from any vendor (a Fanvil that sends its MAC without a firmware: STEP5-PLAN WP5's no-address test found it kept)."""
    if found and (MAC.fullmatch(found) or (IPV4.fullmatch(found) and vendor not in DOTTED_FIRMWARE)):
        return None
    return found


def classify_registration(reg: Mapping[str, Any], settings: MonitorSettings, doors: Collection[str]) -> str:
    """app | soft | door | desk | unknown (decision 6)."""
    ua = parse_user_agent(reg.get("agent"))
    if (reg.get("profile") or "") in settings.app_profiles or ua.kind == "app":
        return "app"
    if ua.kind == "soft":
        return "soft"
    if str(reg.get("extension") or "") in doors:
        return "door"
    return ua.kind or "unknown"


def describe(reg: Mapping[str, Any], settings: MonitorSettings, doors: Collection[str]) -> Device:
    """One registration from vox-agent's `live`, classed and read, as stored."""
    ua = parse_user_agent(reg.get("agent"))
    expires = reg.get("expires_s")
    reachable = reg.get("reachable")
    fw = firmware(ua.vendor, ua.firmware)
    return Device(cls=classify_registration(reg, settings, doors), profile=str(reg.get("profile") or ""), ping=ping_state(reg),
                  reachable=reachable if isinstance(reachable, bool) else None,
                  expires_s=expires if isinstance(expires, int) and not isinstance(expires, bool) else None,
                  vendor=ua.vendor, model=ua.model, firmware=fw, ua=scrub(reg.get("agent"), fw), device=ua.device)
