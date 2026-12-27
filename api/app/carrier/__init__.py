"""Carriers: what PhotonVox knows of each (`CARRIERS`), and for one with an API (Telnyx: docs/TELNYX.md) the adapter (`telnyx`), the 911 address helpers
(`e911`), what a phone system must prove before it may publish a carrier's routes (`gate`), the orchestration the routes and manage use (`service`), the
worker's sweep (`sweep`), and moving numbers in from another provider (`ports`, with its calls in `telnyx_ports`: docs/PORTING.md)."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, Optional


@dataclass(frozen=True)
class Carrier:
    """One carrier, as every other part of PhotonVox may know it: nothing outside this entry and the carrier's own adapter names one. Adding a carrier
    is an entry here and an adapter (docs/911-SECOND-WAY-OUT.md, "What a carrier's adapter must offer")."""
    key: str                             # `held_number.carrier`, and a second way out's `carrier`
    label: str
    gateway: str                         # its gateway's key on every engine that has one (`pbx_instance.upstreams`, `own_gateways`)
    # How it reads who is calling: FreeSWITCH's `sip_cid_type` ("pid": P-Asserted-Identity), or None for the gateway's own way. The route says it, but what a
    # carrier gets is decided by its gateway's own row on the engine, which must say the same (docs/ENGINE.md, "The second way out for 911").
    cid_type: Optional[str] = None
    # PhotonVox registers its numbers' 911 addresses through its API and reads them back (every hour, app/carrier/sweep.py). Without it nobody could
    # say, at a publish and every day after, that a number is still registered at the site's address.
    registers_911: bool = False
    test_911: Optional[str] = None       # the number that reads back the number and address the carrier has, once the carrier has confirmed it
    # Why 911 may not leave through it as the second way, in the words staff read; None when it may.
    no_backup: Optional[str] = None


CARRIERS: Dict[str, Carrier] = {c.key: c for c in (
    # HTC hands 911 to the 911 center of its own area, as a local telephone company does. A phone system anywhere else would be answered by the wrong
    # center, so HTC is no second way out for anybody until HTC has said in writing which areas its 911 reaches (and how a record is tested).
    Carrier("htc", "Hickory Telephone", "htc", no_backup="Hickory Telephone may only reach the 911 center of its own area, so it can't be anybody's second way "
            "out until it has confirmed which areas its 911 calls reach."),
    Carrier("telnyx", "Telnyx", "telnyx", cid_type="pid", registers_911=True, test_911="933"),
)}
# The carriers PhotonVox orders and registers through an API. A number held through one of these is never part of the email-and-confirm way (Hickory's
# and any other carrier's, which is the default path): see app/emergency.py, app/compiler/compile.py.
PROVIDER_CARRIERS = frozenset(k for k, c in CARRIERS.items() if c.registers_911)


def carrier(key: str) -> Carrier:
    """The carrier's entry; one nobody wrote is known by its key alone, and carries nobody's 911 as the second way."""
    return CARRIERS.get(key) or Carrier(key, key, key, no_backup=f"PhotonVox has no adapter for the carrier {key}, so it can't check its 911 registrations.")


def shown(number: str) -> str:
    """A North American number as people read it: (724) 555-0100."""
    return f"({number[2:5]}) {number[5:8]}-{number[8:]}"


def of_gateway(gateway: str) -> Carrier:
    """The carrier behind a gateway key, as a plan or an engine names it."""
    return next((c for c in CARRIERS.values() if c.gateway == gateway), None) or carrier(gateway)
