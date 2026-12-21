"""Paging speakers' allow list (docs/GDMS.md "Paging speakers"). CRITICAL module (100% branch coverage).

A Grandstream GSC35xx paging speaker (GSC3516, GSC3506, ...) answers a call by itself ONLY when the caller's number is on its own allow list. What it does with
a number that is not on the list is its setting P22209: 0 block, 1 password, 2 auto answer, 3 ringing. **PhotonVox always sends 0.** There is no way through this
module to send another value, and no route takes one: "answer anyone" is never what an admin gets by default or by a slip.

What PhotonVox sends, and nothing more, is two of the speaker's parameters, as an XML file through GDMS (`device/config/xml`, app/gdms/client.py `config_xml`):
- P22313: the allow list, a JSON text `[["101","Ada Front"],["102","Ben"]]` (a pair per number: the number, then the name). Sending it REPLACES the speaker's
  list, so the list PhotonVox holds is always sent whole. Up to 150 numbers.
- P22209: `0`.
The speaker sees a caller as the extension's number (extension 101 on the list let user 101's call through, proven 2026-12-21).

A paging speaker is the one deliberate exception to "nothing is pushed to an adopted phone" (app/phones/rules.py, decision 35): a phone system taken over in
place (Hickory Church) keeps its ordinary phones untouched, but its speaker's list is what its admins need to keep. The model decides: `supported(model)` is the
only gate, checked by the route AND again here before anything is built or sent (a phone whose model does not start with GSC35 is never pushed to).

Pure: no clock, no network, no database.
"""
from __future__ import annotations

import json
import re
import unicodedata
from typing import Any, Dict, List, Optional, Sequence, Tuple
from xml.sax.saxutils import escape

from app.gdms import errors
from app.gdms.errors import GdmsError

MODEL_PREFIX = "GSC35"
MAX_NUMBERS = 150           # the speaker's own limit (GSC3516/GSC3506 manual)
MAX_NAME = 64
ALLOW_PARAM, ACTION_PARAM = "P22313", "P22209"
BLOCK_THE_REST = "0"        # P22209: a number that is not on the allow list is blocked. The only value PhotonVox ever sends.
NUMBER = re.compile(r"^(\+?[0-9]{2,15}|\*[0-9]{1,14})$")      # 2-15 digits with an optional leading +, or a star code (*digits)
CONTROLLING = {"Cc", "Cf", "Cs", "Co", "Cn", "Zl", "Zp"}      # control, format (zero-width), surrogate, private, unassigned, and line and paragraph separators
SAVED_BUT = "Saved, but the speaker was not updated: {why}. Try again."

Refusal = Tuple[int, str, str]


def supported(model: str) -> bool:
    """Whether a phone's model is a paging speaker PhotonVox may configure (GDMS reports `GSC3516`, `GSC3506`, ...)."""
    return (model or "").strip().upper().startswith(MODEL_PREFIX)


def refusal(model: str, state: str, connected: bool) -> Optional[Refusal]:
    """Why the list cannot be saved and sent now, as (HTTP status, code, sentence); None when it can. Adopted phones are NOT refused here (see the module text)."""
    if not supported(model):
        return (409, "not_a_speaker", "Only a paging speaker has an allow list. This phone is not one.")
    if state != "ready":
        return (409, "not_ready", "This speaker is not set up yet, or is being removed. Wait until it shows as ready.")
    if not connected:
        return (409, "no_gdms", "PhotonVox is not connected to Grandstream's device management yet. Ask Photon.")
    return None


class ListError(ValueError):
    """The submitted list is not acceptable: `code` for the screen, the message for the person."""

    def __init__(self, code: str, message: str, index: Optional[int] = None) -> None:
        super().__init__(message)
        self.code, self.index = code, index         # index: which entry (from 0) the message is about, when it is about one


def clean(entries: Sequence[Dict[str, Any]]) -> List[Dict[str, str]]:
    """The list as it is kept and sent: each number trimmed, each name trimmed; no duplicates, at most MAX_NUMBERS, in the order given. Raises ListError."""
    if len(entries) > MAX_NUMBERS:
        raise ListError("too_many", f"A speaker holds up to {MAX_NUMBERS} numbers. Take some off the list.")
    out: List[Dict[str, str]] = []
    seen = set()
    for i, e in enumerate(entries):
        number = str(e.get("number") or "").strip()
        name = str(e.get("name") or "").strip()
        if not NUMBER.fullmatch(number):
            raise ListError("bad_number", "That is not a number the speaker can match. Use 2 to 15 digits, with a + in front if you like, or a star code such as *72.", i)
        if number in seen:
            raise ListError("duplicate", f"{number} is on the list twice.", i)
        if len(name) > MAX_NAME:
            raise ListError("name_too_long", f"A name can have up to {MAX_NAME} letters.", i)
        if any(unicodedata.category(c) in CONTROLLING for c in name):
            raise ListError("bad_name", "A name cannot hold control characters.", i)
        seen.add(number)
        out.append({"number": number, "name": name})
    return out


def list_text(allow: Sequence[Dict[str, str]]) -> str:
    """P22313's value: a JSON list of [number, name] pairs, compact, as the speaker's own page writes it."""
    return json.dumps([[a["number"], a.get("name", "")] for a in allow], separators=(",", ":"), ensure_ascii=False)


def build_xml(mac: str, allow: Sequence[Dict[str, str]]) -> bytes:
    """The file GDMS is sent: the allow list (the JSON text, escaped for XML) and P22209 = 0, for one device. The shape proven on the real GDMS 2026-12-21."""
    bare = mac.replace(":", "").replace("-", "").upper()
    value = escape(list_text(allow))        # & < > only: a quote is plain text inside an element, and stays as the proven file wrote it
    return (f'<?xml version="1.0" encoding="UTF-8"?><gs_provision version="1"><mac>{bare}</mac><config version="1">'
            f"<{ALLOW_PARAM}>{value}</{ALLOW_PARAM}><{ACTION_PARAM}>{BLOCK_THE_REST}</{ACTION_PARAM}></config></gs_provision>").encode("utf-8")


def push(client: Any, mac: str, model: str, allow: Sequence[Dict[str, str]]) -> None:
    """Send the whole list to the speaker through GDMS (the client is app/gdms/client.py's, or a test's). Never for a phone that is not a paging speaker."""
    if not supported(model):
        raise ValueError("not a paging speaker")
    client.config_xml(mac, build_xml(mac, allow), apply=True)


def words(err: GdmsError) -> str:
    """Why a push did not go through, as one sentence without its full stop (the list is kept either way; SAVED_BUT adds the rest)."""
    if err.transient:
        return "GDMS did not answer just now"
    return errors.plain(err.code).rstrip(".")
