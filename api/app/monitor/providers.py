"""Who the phones are (docs/STEP5-PLAN.md §3.2 "Phone providers", §3.13): the pane's phone list and the PhotonConsole feed's `phones[]` are
assembled from providers, each giving the phones of one kind, so Step 4 (desk phones, from GDMS) and A1 (the PhotonVox app's devices) add
theirs without changing the shape. Pure: no I/O; each provider reads what the monitor stored (`endpoint_status`, as rules.Endpoint).

Step 5 ships two:
- `door`: each door station of the published document, one phone each, its id the endpoint's own (rules.endpoint_id), as the feed's
  `phones[]` holds before Step 4;
- `extension`: each user's extension as the engine sees it (the phone level before Step 4 is an extension, decision 12).
And two that give nothing until they exist:
- `desk`: Step 4's GDMS phones (per MAC, each referencing its endpoint);
- `app`: A1's devices, joined on the `device=<id>` of their User-Agent (`Endpoint.app_devices[].device`) to A1's device table, which is
  A1's follow-up (STEP5-PLAN §7); Step 5 imports nothing from A1.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Iterable, List, Optional, Protocol, Sequence, Tuple

from app.monitor.rules import WORKING, Endpoint

KINDS = ("door", "extension", "desk", "app")
FEED_KINDS = ("door", "desk", "app")       # the feed's `phones[]`: never an extension (its `extensions[]` has them), so no id changes kind


@dataclass(frozen=True)
class Phone:
    id: str                                # door and extension: the endpoint's id; desk: the GDMS phone's (Step 4); app: the device's (A1)
    kind: str                              # one of KINDS
    endpoint_id: Optional[str]
    site_id: Optional[str]
    extension: Optional[str]
    name: str
    state: str                             # the endpoint's (rules.ENDPOINT_STATES)
    since: Optional[datetime]
    registered: Optional[bool]             # the engine's view: None while it is not known
    online: Optional[bool] = None          # GDMS's view: None until Step 4
    last_seen_at: Optional[datetime] = None


def registered(e: Endpoint) -> Optional[bool]:
    """The engine's view of an endpoint: registered while working, not while offline or never seen, unknown while it reads unknown."""
    if e.state in WORKING:
        return True
    if e.state in ("offline", "never_seen"):
        return False
    return None


def _phone(e: Endpoint, kind: str) -> Phone:
    return Phone(e.id, kind, e.id, e.site_id, e.extension, e.name, e.state, e.state_since, registered(e), None, e.last_seen_at)


class PhoneProvider(Protocol):
    kind: str

    def phones(self, endpoints: Sequence[Endpoint]) -> List[Phone]: ...


class DoorProvider:
    kind = "door"

    def phones(self, endpoints: Sequence[Endpoint]) -> List[Phone]:
        return [_phone(e, "door") for e in endpoints if e.kind == "door" and e.state != "removed"]


class ExtensionProvider:
    kind = "extension"

    def phones(self, endpoints: Sequence[Endpoint]) -> List[Phone]:
        return [_phone(e, "extension") for e in endpoints if e.kind == "user" and e.state != "removed"]


class DeskProvider:
    """Step 4 (GDMS): nothing until it exists."""
    kind = "desk"

    def phones(self, endpoints: Sequence[Endpoint]) -> List[Phone]:
        return []


class AppProvider:
    """A1's devices: nothing until A1 joins `device=<id>` to its device table."""
    kind = "app"

    def phones(self, endpoints: Sequence[Endpoint]) -> List[Phone]:
        return []


PROVIDERS: Tuple[PhoneProvider, ...] = (DoorProvider(), ExtensionProvider(), DeskProvider(), AppProvider())


def phones(endpoints: Iterable[Endpoint], providers: Sequence[PhoneProvider] = PROVIDERS, kinds: Sequence[str] = KINDS) -> List[Phone]:
    """Every provider's phones of the kinds asked for (`FEED_KINDS` for the feed), by site, extension and kind."""
    eps = list(endpoints)
    out = [p for provider in providers if provider.kind in kinds for p in provider.phones(eps)]
    return sorted(out, key=lambda p: (p.site_id or "", p.extension or "", KINDS.index(p.kind), p.id))
