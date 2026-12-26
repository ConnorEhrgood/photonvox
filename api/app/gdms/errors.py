"""GDMS's error codes as PhotonVox treats them (the reference's "Error codes" table; docs/GDMS.md §6): a sentence an integrator can act on,
and whether trying again later could help."""
from __future__ import annotations

from typing import Dict, Optional, Tuple

from app.config import settings
from app.phones.provider import ProviderError


class GdmsError(ProviderError):
    """GDMS refused (a `retCode` other than 0, or a device's own `errorMsg` in a batch), or could not be reached (`code` None).
    `transient`: worth trying again later (network, GDMS's own service errors, a clock that drifted)."""
    who = "GDMS"

    def __init__(self, code: Optional[int], message: str = "", transient: bool = False) -> None:
        super().__init__(f"GDMS {code}: {message}" if code is not None else f"GDMS unreachable: {message}")
        self.code, self.message, self.transient = code, message, transient

    def tag(self) -> str:
        return f"gdms_{self.code}"

    def sentence(self) -> str:
        return plain(self.code)

    def gave_up(self) -> Tuple[str, str]:
        return "gdms_unreachable", "PhotonVox could not reach GDMS after several tries. Try again in a few minutes."


# code -> (what the integrator is told, transient)
KNOWN: Dict[int, Tuple[str, bool]] = {
    30010: ("The serial number does not match this MAC. Check both against the label and scan again.", False),
    30011: ("This phone belongs to another company's GDMS account. Ask the seller (or the previous owner) to release it, then try again.", False),
    30012: ("Grandstream's device management does not support this model.", False),
    30004: ("The serial number is not in Grandstream's format. Check it against the label.", False),
    30007: ("This MAC is already in GDMS.", False),
    50007: ("That is not a valid MAC address.", False),
    30068: ("Grandstream's device management does not support this model.", False),
    31019: ("Line 1 of this phone already has another account in GDMS.", False),
    40002: ("GDMS refused the request's time. PhotonVox will try again.", True),
    40003: ("GDMS refused PhotonVox's signature (Photon has been told).", False),
    50004: ("GDMS had a problem of its own. PhotonVox will try again.", True),
    50012: ("GDMS had a problem of its own. PhotonVox will try again.", True),
    30014: ("GDMS does not have this device. Check that it is still in Photon's GDMS account.", False),
    30050: ("This device is not in Photon's GDMS account.", False),
    80002: ("GDMS could not read the settings PhotonVox sent (Photon has been told).", False),
    50023: ("GDMS would not take the file just now. Try again in a few minutes.", False),
    13000: ("GDMS could not check the device just now. PhotonVox will try again.", True),
}
GENERIC = "GDMS refused the change (Photon has been told)."
UNREACHABLE = "PhotonVox can't reach GDMS right now. It will try again."


def plain(code: Optional[int]) -> str:
    if code is None:
        return UNREACHABLE
    return KNOWN.get(code, (GENERIC, False))[0].replace("Photon has been told", settings.photon_told)


def transient(code: Optional[int]) -> bool:
    if code is None:
        return True
    return KNOWN.get(code, ("", False))[1]
