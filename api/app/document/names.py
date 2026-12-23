"""Names that FreeSWITCH would run instead of show (attack test VOX-ATK-2, 2026-12-23). CRITICAL module (100% branch coverage).

A person's name goes into FusionPBX's columns, and FreeSWITCH expands `${...}` in what it reads from them: `${hostname}` becomes the engine's name,
`${lua ~...}` runs a script on the engine every customer shares. Two roads, both tried on staging or read in FusionPBX 5.5.12's scripts:
- the directory (every call to the extension): FusionPBX drops every `$` from the value but leaves `&` alone, so `${...}` arrives harmless and
  `&#36;{...}` arrives as `${...}`: FreeSWITCH reads the reference as a `$`. Dropping the `$` can also make one (`&$#36;`);
- the dial-by-name directory (*411) and the like read the column itself: there `${...}` is enough.

Two locks. The builder (app/engine/fusionpbx.py) writes `plain(name)`, so no stored name reaches the engine armed, whoever stored it and whenever.
And a new name of this kind is refused when it is saved (`refusal`), where somebody can still correct it. It is not part of the document's own type
on purpose: a stored document is read everywhere (pages, undo, the monitor, the publish itself), and one old name must never lock a customer
out of their phone system or stop a 911 correction.
"""
from __future__ import annotations

import re
from typing import Iterator, Tuple

from app.document.model import PhoneSystem

_VARIABLE = re.compile(r"\$[$\\]*\{")               # ${...}, $${...}, and with backslashes between
_REFERENCE = re.compile(r"&(?:amp;)*#")             # &#36; &#x24; &#x0x24;, also as &amp;#36;: a character written as a number
_ARMS = str.maketrans("", "", "$&{}\\")


def expands(name: str) -> bool:
    """Whether FreeSWITCH could find something to run in it. Ordinary names never match, with a `$`, an `&` or a `#` of their own too."""
    return bool(_VARIABLE.search(name) or _REFERENCE.search(name.replace("$", "")))


def plain(name: str) -> str:
    """The name as the engine may have it: as it is, or, when it could expand, without the characters that would make it."""
    return (name.translate(_ARMS).strip() or "-") if expands(name) else name


def _names(doc: PhoneSystem) -> Iterator[Tuple[str, str]]:
    for part in ("users", "doors", "pages", "boxes"):
        for key, x in getattr(doc, part).items():
            yield f"{part}.{key}.name", x.name


SENTENCE = "“{name}” can't be used as a name: the phone system would read part of it as a command. Take out the “${{” or the “&#”."


def refusal(old: PhoneSystem, new: PhoneSystem) -> str:
    """Why this document may not be saved over the stored one, in a sentence; empty when it may. Only a name that is new counts: one that is stored
    already stays (the builder writes it harmless), so it never stands in the way of another change."""
    stored = {n for _path, n in _names(old)}
    return next((SENTENCE.format(name=n) for _path, n in _names(new) if expands(n) and n not in stored), "")
