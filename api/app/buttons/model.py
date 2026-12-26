"""What a button is, whatever the make of the phone (docs/PHONE-BUTTONS.md, section 2). Pure.

A **layout** says what some buttons do: `{"2": {"kind": "watch", "person": "u-ada"}, "3": {"kind": "park", "slot": 1}}`. There is one for everybody, one per
site, one per phone model and one per person, and a place that a layout does not name is "the same as everybody": it follows the layout above it
(app/buttons/rules.py `merge`). A button names a person or a paging group by PhotonVox's own key, never by an extension, so it follows somebody whose
extension changes, and it never says how a phone maker writes it: that is a writer's job (app/buttons/grandstream.py).

**Places.** `1`, `2`, ... are the keys beside the screen, page after page (on a phone with 4 keys, 5 is the first on the second page). `e1`, `e2`, ... are the
second block of keys some phones have on their body (GRP2604, GRP2614...). `m1.1`, `m2.40` are the keys of a side module: the module counted from the phone, then the
key, page after page.
"""
from __future__ import annotations

import re
from typing import Annotated, Any, Dict, Literal, Optional, Tuple, Union

from pydantic import Field, TypeAdapter

from app.document.model import Key as PersonKey, Strict

PLACE = re.compile(r"^(?:(?P<main>[1-9][0-9]?)|e(?P<extra>[1-9][0-9]?)|m(?P<module>[1-6])\.(?P<key>[1-9][0-9]?))$")
MAX_LABEL = 32                      # what a Grandstream key takes (its template: "Max length allowed is 32 characters")
MAX_BUTTONS = 400                   # in one layout: a phone with 56 keys and four modules of 40 has 216
PARK_SLOTS = 99
FIRST = "1"                         # the phone's own line, always
SCOPES = ("org", "site", "model", "person")     # the later one wins

Text = Annotated[str, Field(max_length=MAX_LABEL, pattern=r"^[^<>%\x00-\x1f\x7f]*$")]
NOT_A_LABEL = f"A label can't have <, > or % in it, and is at most {MAX_LABEL} letters long."


class _Labeled(Strict):
    label: Text = ""                # "": the name of whoever or whatever it is, filled in when the phone gets it, so it follows a new name


class Line(_Labeled):
    """The phone's own line. Key 1 always is one; another key can be a second one, on the keys that can be (Shape.lines)."""
    kind: Literal["line"]


class Dial(_Labeled):
    """Speed dial: a colleague, or a number outside."""
    kind: Literal["dial"]
    person: Optional[PersonKey] = None
    number: Optional[str] = Field(None, max_length=40)


class Watch(_Labeled):
    """A colleague's status: a lamp that shows whether they are on a call; a press calls them (and answers for them while they ring, where the phone system
    has a pickup code: rules.Engine)."""
    kind: Literal["watch"]
    person: PersonKey


class Park(_Labeled):
    """A parking place, 1 to 99, the same for the whole phone system: a press parks the call there or takes it back."""
    kind: Literal["park"]
    slot: int = Field(ge=1, le=PARK_SLOTS)


class Voicemail(_Labeled):
    """The person's own voicemail."""
    kind: Literal["voicemail"]


class Transfer(_Labeled):
    """During a call: sends the caller to this colleague or number, without asking first."""
    kind: Literal["transfer"]
    person: Optional[PersonKey] = None
    number: Optional[str] = Field(None, max_length=40)


class Page(_Labeled):
    """A paging group: speak through every phone in it."""
    kind: Literal["page"]
    group: PersonKey


class Intercom(_Labeled):
    """One colleague's phone answers by itself, on its speaker."""
    kind: Literal["intercom"]
    person: PersonKey


class Nothing(Strict):
    """The key does nothing. Not the same as leaving a place out, which is "the same as everybody"."""
    kind: Literal["none"]


Button = Annotated[Union[Line, Dial, Watch, Park, Voicemail, Transfer, Page, Intercom, Nothing], Field(discriminator="kind")]
Layout = Dict[str, Button]
KINDS = ("line", "dial", "watch", "park", "voicemail", "transfer", "page", "intercom", "none")
_LAYOUT: TypeAdapter[Layout] = TypeAdapter(Layout)


def parse(raw: Any) -> Layout:
    """A stored or submitted layout. ValueError (pydantic's) for one that is not a layout; the places are checked by rules.check."""
    return _LAYOUT.validate_python(raw)


def dump(layout: Layout) -> Dict[str, Dict[str, Any]]:
    """As it is stored: only what somebody set (no empty label, no null)."""
    return {place: {k: v for k, v in b.model_dump().items() if v not in (None, "")} for place, b in layout.items()}


def place(text: str) -> Optional[Tuple[str, int, int]]:
    """`(area, module, key)` of a place: ("main", 0, 5), ("extra", 0, 3), ("module", 2, 40). None when it is not one."""
    m = PLACE.fullmatch(text)
    if m is None:
        return None
    if m["main"]:
        return "main", 0, int(m["main"])
    if m["extra"]:
        return "extra", 0, int(m["extra"])
    return "module", int(m["module"]), int(m["key"])


def named(area: str, module: int, n: int) -> str:
    return {"main": f"{n}", "extra": f"e{n}", "module": f"m{module}.{n}"}[area]
