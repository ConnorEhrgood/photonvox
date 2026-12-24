"""Who manages a phone's settings: Grandstream's GDMS (app/phones/enroll.py) or PhotonVox's own files for a Yealink phone (app/phones/yealink.py), behind
one interface, so the add screen, the worker, a phone's card and its removal don't care which.

A provider sets a phone up and takes it away in steps, each recorded on the enrollment when done, so a retry goes on where it stopped; and it says what it
knows of a phone. What is the same for every make isn't here: who may add a phone where and the 911 rule (app/phones/rules.py), the extension's password on
the engine (app/phones/retire.py), and whether the phone is registered, which is the engine's word (enroll.refresh_status). A new make is a new provider,
its value of `phone.vendor` (a migration) and its line in `of`."""
from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Callable, Dict, Optional, Protocol, Sequence, Set, Tuple

GRANDSTREAM, YEALINK = "grandstream", "yealink"
NAMES = {GRANDSTREAM: "Grandstream", YEALINK: "Yealink"}


class ProviderError(Exception):
    """The maker's service refused, or could not be reached. `transient`: worth trying again later."""
    who = "the maker's service"
    code: Any = None
    transient = False

    def tag(self) -> str:
        """The phone's `error_code`."""
        raise NotImplementedError

    def sentence(self) -> str:
        """What the integrator is told."""
        raise NotImplementedError

    def gave_up(self) -> Tuple[str, str]:
        """(code, sentence) once every try has failed."""
        raise NotImplementedError


class Session(Protocol):
    """A provider ready to work: connected, for one enrollment. `add` and `remove` raise ProviderError, enroll.StepFailed (it stops, said plainly) and
    enroll.Waiting (looked at again shortly)."""

    def add(self, db: Any, e: Any, phone: Any, connect: Any) -> None: ...

    def remove(self, db: Any, e: Any, phone: Any, connect: Any, renew: Callable[[], None], slice_s: Optional[float]) -> None: ...

    def worked(self, now: datetime) -> None: ...                    # the service answered: its page says so


class Provider(Protocol):
    vendor: str

    def open(self, db: Any, client_factory: Any) -> Session: ...    # ProviderError (transient) when Photon isn't connected to it

    def look(self, db: Any, phones: Sequence[Any], shared: Set[Any], now: datetime, client_factory: Any) -> Dict[uuid.UUID, bool]:
        """What the provider knows of these phones now, recorded on them. For a phone whose extension another phone uses too (`shared`: the engine can't
        tell the two apart), whether this one is itself on the line."""


def of(vendor: str) -> Provider:
    from app.phones import enroll, yealink          # here, not at the top: both import this module
    return {GRANDSTREAM: enroll.GDMS, YEALINK: yealink.FILES}[vendor]
