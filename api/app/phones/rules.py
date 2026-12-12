"""Who may add a phone where, and what a scanned MAC and serial must look like (ARCHITECTURE §13). CRITICAL module (100% branch coverage).

Pure: the route gathers the facts, this decides. The rule that cannot be skipped (§11, §13): **a site gets no phone until its emergency address
is validated** (the published phone system names the site's emergency location, and that location is validated). Also:
- the person enrolls only at sites where their role holds `vox.phone.enroll` (anywhere else reads as "not found");
- a phone goes on a user **at the same site**: the extension's 911 caller ID and address are its site's, so a phone at another site would send
  the wrong address;
- a new user needs `vox.phone_system.build` at that site too (it publishes a new extension);
- never on a phone system taken over in place (decision 32: PhotonVox holds none of its SIP passwords) or on a simulated engine (the demo);
- a MAC is on one live phone at a time.

MAC prefixes: Grandstream's assignments in the IEEE registry (MA-L, read 2026-12-12: 00-0B-82, 14-4C-FF, C0-74-AD, EC-74-D7; none in MA-M or
MA-S). Another prefix is not refused here (a new assignment must not block a real phone): the screen warns and GDMS decides.
Serial: Grandstream's reference shows 16 letters and digits whose last six are the MAC's last six (e.g. MAC 00:0B:82:ED:16:CF, serial
20EYZK0JA0ED16CF); a mismatch is a warning, since only GDMS knows (its error 30010). web/src/phones/label.ts holds the same rules for the scanner.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Optional, Tuple

GRANDSTREAM_OUIS = ("000B82", "144CFF", "C074AD", "EC74D7")
HEX12 = re.compile(r"^[0-9A-F]{12}$")
SERIAL = re.compile(r"^[0-9A-Z]{8,24}$")


def normalize_mac(raw: str) -> Optional[str]:
    """12 hex digits, upper case, separators (colons, dashes, dots, spaces) removed; None when it is not a MAC."""
    m = re.sub(r"[\s:.\-]", "", raw or "").upper()
    return m if HEX12.fullmatch(m) else None


def is_grandstream(mac: str) -> bool:
    return mac[:6] in GRANDSTREAM_OUIS


def normalize_serial(raw: str) -> Optional[str]:
    s = re.sub(r"[\s\-]", "", raw or "").upper()
    return s if SERIAL.fullmatch(s) else None


def serial_matches_mac(serial: str, mac: str) -> bool:
    """The reference's examples: a serial ends with the MAC's last six hex digits."""
    return serial.endswith(mac[-6:])


@dataclass(frozen=True)
class Facts:
    """What the route found, for one site."""
    site_reached: bool          # the person holds vox.phone.enroll at this site and can see it
    gdms: bool                  # Photon's GDMS connection exists
    published: bool             # the phone system has a published version
    adopted: bool               # taken over in place (decision 32)
    simulated: bool             # on a simulated engine (the demo)
    address_validated: bool     # the published document names this site's emergency location, and it is validated


Refusal = Tuple[int, str, str]          # (HTTP status, code, sentence)


def site_refusal(f: Facts) -> Optional[Refusal]:
    """Why no phone can be added at this site now, or None. Said at the start of the scan screen, before any scan (§13)."""
    if not f.site_reached:
        return (404, "no_site", "There is no such site.")
    if f.adopted:
        return (409, "adopted", "Phones for this phone system are managed by Photon (it was taken over as it was). Ask Photon to add one.")
    if f.simulated:
        return (409, "simulated", "This phone system runs on Photon's demo engine: real phones cannot join it.")
    if not f.published:
        return (409, "not_published", "Publish the phone system first: phones join a published phone system.")
    if not f.address_validated:
        return (409, "no_emergency_address", "This site has no validated emergency (911) address yet. Phones can be added once Photon has "
                "validated it.")
    if not f.gdms:
        return (409, "no_gdms", "Photon has not connected Grandstream's device management yet.")
    return None


@dataclass(frozen=True)
class Choice:
    """Who the phone is for: an existing user (`user`), a new one (`new`), or nobody yet (`none`)."""
    kind: str
    user_exists: bool = False       # the user is in the published phone system
    user_site_matches: bool = False  # and at the phone's site
    can_build: bool = False         # the person holds vox.phone_system.build at the site (for a new user)


def enroll_refusal(f: Facts, mac_taken: bool, c: Choice) -> Optional[Refusal]:
    refused = site_refusal(f)
    if refused:
        return refused
    if mac_taken:
        return (409, "mac_taken", "This phone is already added. Remove it first to add it again.")
    if c.kind == "user":
        if not c.user_exists:
            return (404, "no_user", "There is no such user in the published phone system.")
        if not c.user_site_matches:
            return (409, "user_other_site", "This user is at another site. A phone goes on a user at its own site, so its 911 address is right.")
        return None
    if c.kind == "new":
        if not c.can_build:
            return (403, "not_allowed", "Your role does not include adding users at this site.")
        return None
    if c.kind == "none":
        return None
    return (422, "bad_choice", "Choose a user, a new user, or no user yet.")
