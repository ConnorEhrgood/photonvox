"""Which way a 911 call went (docs/911-SECOND-WAY-OUT.md, part 2): for the phones of a published document that have a second way out, the two carriers in
their order, and what a call record says of them. Pure: the monitor (app/monitor/collector.py) and the dashboard (app/dashboard.py) read the engine.
CRITICAL (tests/check_critical.py): staff learn from this that a carrier did not take a 911 call, or that neither did."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, Mapping, Optional, Tuple

from app.carrier import carrier, of_gateway
from app.document.model import EmergencyBackup, PhoneSystem as Document
from app.document.validate import emergency_caller_id, emergency_lines

FIRST, SECOND = "first", "second"


@dataclass(frozen=True)
class Ways:
    """One phone's 911, in the order it is tried: the engine's gateway ids and the carriers' names."""
    gateways: Tuple[str, str]
    carriers: Tuple[str, str]


def seconds(doc: Document) -> Dict[str, EmergencyBackup]:
    """911 number -> its second way out. By the number, as the engine's route goes by it: every phone that shows the number has it."""
    return {ln.number: ln.backup for ln in emergency_lines(doc) if ln.backup}


def by_extension(doc: Document, first: str, gateways: Mapping[str, str]) -> Dict[str, Ways]:
    """Extension -> its two ways, for the people and door stations whose 911 calls have a second one. `first`: the gateway key the phone system's 911
    route has; `gateways`: the engine's, key -> id (one the engine does not have is empty, and matches no call)."""
    lines: Dict[str, Ways] = {}
    for number, b in seconds(doc).items():
        c = carrier(b.carrier)
        ways = [(gateways.get(first, ""), of_gateway(first).label), (gateways.get(c.gateway, ""), c.label)]
        (g1, c1), (g2, c2) = ways[::-1] if b.leads else ways
        lines[number] = Ways((g1, g2), (c1, c2))
    shows = {u.extension: emergency_caller_id(doc, k) for k, u in doc.users.items()} | {d.extension: doc.sites[d.site].emergency_number for d in doc.doors.values()}
    return {ext: lines[number] for ext, number in shows.items() if number in lines}


def went(ways: Optional[Ways], record: Mapping[str, Any]) -> Optional[str]:
    """The way a call record says the call went last: its last application is a bridge to one of the two gateways. SECOND means that the first carrier did
    not take the call: the route goes on for no other reason. None: not known (the phone has no second way, or the record does not say)."""
    if ways is None or record.get("last_app") != "bridge":
        return None
    to = str(record.get("last_arg") or "")
    return next((way for way, g in ((SECOND, ways.gateways[1]), (FIRST, ways.gateways[0])) if g and to.startswith(f"sofia/gateway/{g}/")), None)
