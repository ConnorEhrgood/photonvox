"""Which way a 911 call went (docs/911-SECOND-WAY-OUT.md, part 2): for the phones of a published document that have a second way out, the two carriers in
their order, and what a call record says of them. The monitor (app/monitor/collector.py) and the dashboard (app/dashboard.py) read the engine; `history` reads
the published versions, since a call is judged by the order that held when it began.
CRITICAL (tests/check_critical.py): staff learn from this that a carrier did not take a 911 call, or that neither did."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Dict, Mapping, Optional, Tuple

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.carrier import carrier, of_gateway
from app.document.model import EmergencyBackup, PhoneSystem as Document
from app.document.validate import emergency_caller_id, emergency_lines
from app.models import PhoneSystem, PhoneSystemVersion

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


@dataclass(frozen=True)
class History:
    """The two ways of a phone system's extensions as each version had them, the running one first, each from the moment it went live. A 911 call is judged
    by the version it began under: staff turn the order around (the evening it is set up, and before a number moves), and every call of that day through
    the carrier that was first until then would read as "the first carrier did not take it"."""
    versions: Tuple[Tuple[datetime, Mapping[str, Ways]], ...] = ()

    def __bool__(self) -> bool:
        return bool(self.versions)

    def at(self, extension: Optional[str], began: Optional[datetime]) -> Optional[Ways]:
        """The extension's two ways when a call began; None when it had one way, or that is not known (before the oldest version read)."""
        return next((w.get(extension or "") for live, w in self.versions if began is not None and began >= live), None)


def history(db: Session, ps: PhoneSystem, doc: Document, first: str, gateways: Mapping[str, str], since: datetime) -> History:
    """`doc`: the running version's document, `first` its 911 gateway's key (an older version's own, where it was published on a carrier's routes). The versions
    back to `since`; none at all where nobody has a second way now, so nothing more is read for such a phone system."""
    now = by_extension(doc, first, gateways)
    if not now:
        return History()
    out = []
    for number, live in db.execute(select(PhoneSystemVersion.number, PhoneSystemVersion.published_at).where(
            PhoneSystemVersion.phone_system_id == ps.id, PhoneSystemVersion.state.in_(("ready", "superseded")), PhoneSystemVersion.number <= ps.published_version)
            .order_by(PhoneSystemVersion.number.desc())).all():
        ways, live = now, live or datetime.min.replace(tzinfo=timezone.utc)
        if number != ps.published_version:
            v = db.execute(select(PhoneSystemVersion).where(PhoneSystemVersion.phone_system_id == ps.id, PhoneSystemVersion.number == number)).scalar_one()
            ways = by_extension(Document.model_validate(v.document), (v.carrier or {}).get("emergency_gateway") or first, gateways)
        out.append((live, ways))
        if live <= since:
            break
    return History(tuple(out))


def went(ways: Optional[Ways], record: Mapping[str, Any]) -> Optional[str]:
    """The way a call record says the call went last: its last application is a bridge to one of the two gateways. SECOND means that the first carrier did
    not take the call: the route goes on for no other reason. None: not known (the phone has no second way, or the record does not say)."""
    if ways is None or record.get("last_app") != "bridge":
        return None
    to = str(record.get("last_arg") or "")
    return next((way for way, g in ((SECOND, ways.gateways[1]), (FIRST, ways.gateways[0])) if g and to.startswith(f"sofia/gateway/{g}/")), None)
