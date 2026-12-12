"""Which addresses count as inside Photon's networks (audit VOX-A-10): plain http:// goes only there. Used for an engine's vox-agent
(app/routes/platform.py) and its vox-gateway's admin API (app/gateway/client.py, docs/A1-PLAN.md §8.4)."""
from __future__ import annotations

import ipaddress

INSIDE = ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "100.64.0.0/10", "fc00::/7")


def inside(host: str) -> bool:
    """A private (RFC 1918), shared/overlay (100.64/10) or loopback address. A name is never inside: it could resolve anywhere."""
    try:
        a = ipaddress.ip_address(host.strip("[]"))
    except ValueError:
        return False
    return a.is_loopback or any(a in ipaddress.ip_network(n) for n in INSIDE if ipaddress.ip_network(n).version == a.version)
