"""What a phone calls itself: its SIP User-Agent, read as a kind, a vendor, a model and a firmware (docs/STEP5-PLAN.md §3.3). Pure: a data
table of patterns and one function.

The kind decides how a registration counts (app/monitor/classify.py): a `desk` phone (and anything not recognized) is a fixed device that takes
part in the site rule; a `soft`phone or the PhotonVox `app` never makes a desk phone look online. The pane shows the vendor, model and
firmware. The table grows from evidence: unknown User-Agents go into the staff daily summary.

The first pattern that matches wins, so a softphone made by a desk-phone vendor (Grandstream Wave) comes before that vendor's desk phones.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Optional, Pattern, Tuple

KINDS = ("app", "soft", "desk")


@dataclass(frozen=True)
class UserAgent:
    kind: Optional[str]            # app | soft | desk, or None when no pattern matched
    vendor: Optional[str] = None
    model: Optional[str] = None
    firmware: Optional[str] = None
    device: Optional[str] = None   # the PhotonVox app's device id (`device=<id>`), joined to A1's devices by the `app` provider


FW = r"(?P<firmware>\d[\w.()-]*)"

# (kind, vendor, the model when the pattern has none, pattern). Patterns are matched at the start, ignoring case.
TABLE: Tuple[Tuple[str, str, Optional[str], Pattern[str]], ...] = tuple((k, v, m, re.compile(p, re.IGNORECASE)) for k, v, m, p in (
    # The PhotonVox app, through vox-gateway (A1): `PhotonVox-Gateway/<version> device=<device uuid>` (STEP5-PLAN §7)
    ("app", "PhotonVox", "app", r"^PhotonVox-Gateway/" + FW + r"(?:.*?\bdevice=(?P<device>[0-9a-f-]{8,64}))?"),
    # Softphones
    ("soft", "Grandstream", "Wave", r"^(?:Grandstream[ _])?Wave\b\D*" + FW + "?"),
    ("soft", "Zoiper", "Zoiper", r"^(?:Zoiper|Z)\s+(?:rv?)?" + FW),
    ("soft", "Linphone", "Linphone", r"^Linphone[\w -]*?(?:/" + FW + "|$)"),
    ("soft", "MicroSIP", "MicroSIP", r"^MicroSIP(?:/" + FW + ")?"),
    ("soft", "CounterPath", "Bria", r"^Bria\b(?:.*?\brelease\s+" + FW + ")?"),
    ("soft", "CounterPath", "X-Lite", r"^(?:X-Lite|eyeBeam)\b(?:.*?\brelease\s+" + FW + ")?"),
    ("soft", "Acrobits", "Groundwire", r"^Groundwire\b[ /]*" + FW + "?"),
    ("soft", "Acrobits", "Softphone", r"^Acrobits\b"),
    ("soft", "Jitsi", "Jitsi", r"^Jitsi\b[ /]*" + FW + "?"),
    ("soft", "3CX", "3CX", r"^3CX\s?Phone\b\D*" + FW + "?"),
    ("soft", "64 Characters", "Telephone", r"^Telephone\b[ /]*" + FW + "?"),       # macOS
    ("soft", "baresip", "baresip", r"^baresip\b\D*" + FW + "?"),
    ("soft", "AG Projects", "Blink", r"^Blink\b[ /]*" + FW + "?"),
    ("soft", "PhonerLite", "PhonerLite", r"^Phoner(?:Lite)?\b[ /]*" + FW + "?"),
    ("soft", "Sipdroid", "Sipdroid", r"^Sipdroid\b[ /]*" + FW + "?"),
    ("soft", "CSipSimple", "CSipSimple", r"^CSipSimple"),
    ("soft", "Jami", "Jami", r"^Jami\b\D*" + FW + "?"),
    ("soft", "Twinkle", "Twinkle", r"^Twinkle\b[ /]*" + FW + "?"),
    # Desk phones (and ATAs, DECT bases and intercoms: fixed devices too)
    ("desk", "Grandstream", None, r"^Grandstream\s+(?P<model>(?:GRP|GXP|GXV|WP|DP|HT|GDS|GSC|GAC)-?\d+\w*)\s+" + FW),
    ("desk", "Yealink", None, r"^Yealink\s+(?:SIP[- ])?(?P<model>[A-Z]{1,3}-?\d+\w*)\s+" + FW),
    ("desk", "Poly", None, r"^Poly(?:com)?[A-Za-z]*[-/](?P<model>[A-Za-z]+_[A-Za-z0-9]+)-UA/" + FW),
    ("desk", "Fanvil", None, r"^Fanvil\s+(?P<model>[A-Z]+\d+\w*)\s+" + FW),
    ("desk", "Snom", None, r"^snom\s?(?P<model>[A-Z]*\d+\w*)/" + FW),
    ("desk", "Cisco", None, r"^(?:Cisco|Linksys)/(?P<model>SPA\d+\w*)-" + FW),
    ("desk", "Cisco", None, r"^Cisco-(?P<model>CP-?\d+\w*)-3PCC/" + FW),
))


def parse_user_agent(ua: Optional[str]) -> UserAgent:
    """The kind, vendor, model and firmware a User-Agent names, or UserAgent(None) when it matches no pattern (an unknown model: it still
    counts as a fixed phone)."""
    text = (ua or "").strip()
    for kind, vendor, model, pattern in TABLE:
        m = pattern.match(text)
        if m:
            g = m.groupdict()
            found = g.get("model")
            return UserAgent(kind, vendor, found.replace("_", " ") if found else model, g.get("firmware"),
                             (g.get("device") or "").lower() or None)
    return UserAgent(None)
