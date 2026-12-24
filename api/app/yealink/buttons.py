"""A list of buttons, written as a Yealink phone's settings (docs/YEALINK.md, section 5). Pure.

**`Button` is provisional.** The layout itself (which buttons a phone has, who may change them, the page) is the brand-neutral model of feature/phone-buttons.
Its worked-out key (`app/buttons/rules.py` `Key`) has the same names (`kind`, `value`, `label`, `n`, `module`) and nearly the same kinds, so a list of those can be
handed to `lines` as it is, and `Button` goes. Nothing in PhotonVox stores a `Button`.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from typing import Dict, List, Sequence, Tuple

from app.document.names import plain
from app.yealink.catalog import MODULE_KEYS, Model

Setting = Tuple[str, str]
VOICEMAIL_CODE = "*97"                  # the caller's own box, on every PhotonVox phone system (docs/GDMS.md, "The voicemail code")
# kind -> Yealink's key type (V85.1 administrator guide, "Line Key Configuration"). Both keys on the phone and on a key module take these.
TYPES: Dict[str, int] = {
    "none": 0, "conference": 1, "forward": 2, "transfer": 3, "hold": 4, "dnd": 5,
    "voicemail": 12, "dial": 13, "page": 13, "line": 15, "watch": 16, "park": 16, "directory": 61,
}
WITH_NUMBER = ("dial", "page", "watch", "park")
ON_A_LINE = ("line", "voicemail", "dial", "page", "watch", "park", "transfer", "conference", "hold")
NUMBER = re.compile(r"^(\+?[0-9]{2,15}|\*[0-9]{1,14})$")
EXTENSION = re.compile(r"^[1-8][0-9]{1,4}$")
PARK_SLOT = re.compile(r"^59(0[1-9]|[1-9][0-9])$")
# A key is pressed by accident: a call for help is dialed on the keypad, never kept on a button.
EMERGENCY = re.compile(r"^[89]?(911|933|988|112)$")
MAX_TEXT = 99                           # the longest name or label a phone holds


def shown(text: str) -> str:
    """Somebody's name, or a label, as a phone's file has it: on one line, and without what the phone (`%NULL%` means "nothing") or the engine
    (app/document/names.py) would read as more than text. **It never refuses**: a phone whose file can't be written has no line and no 911, so a character that
    came along when a name was pasted (an invisible space, a line break of another kind) is taken out of the file, not a reason to write none."""
    out = "".join(" " if unicodedata.category(c) in ("Cc", "Zl", "Zp") else c for c in text if c != "%" and unicodedata.category(c) not in ("Cf", "Cs"))
    return plain(" ".join(out.split()))[:MAX_TEXT].strip()         # (`plain` last: taking a character out can put a "$" and a "{" side by side)


class ButtonError(ValueError):
    """A button this phone can't have; the message is for the person."""


@dataclass(frozen=True)
class Button:
    kind: str
    value: str = ""                      # whom or what: an extension (watch, page), a number (dial; transfer: or nobody yet), a parking place 5901-5999 (park)
    label: str = ""
    n: int = 0                           # which key, from 1; 0: the next free one, after the phone's own line on key 1
    module: int = 0                      # 0: the phone's own keys; 1, 2...: that key module


def _value(b: Button) -> str:
    if b.kind == "voicemail":
        return VOICEMAIL_CODE
    if b.kind not in WITH_NUMBER and not (b.kind == "transfer" and b.value):
        return ""
    if EMERGENCY.fullmatch(b.value):
        raise ButtonError("911 can't be put on a button: a button is easily pressed by mistake. It is always dialed on the keypad.")
    ok = {"watch": EXTENSION, "page": EXTENSION, "park": PARK_SLOT}.get(b.kind, NUMBER).fullmatch(b.value)
    if not ok:
        raise ButtonError(f"“{b.value[:20]}” can't be put on a {b.kind} button.")
    return "park+*" + b.value if b.kind == "park" else b.value


def places(model: Model, module: int) -> List[int]:
    """The key numbers of the phone itself (0) or of one key module; none when the phone doesn't have it."""
    if module == 0:
        return list(range(1, model.keys + 1))
    return list(range(1, MODULE_KEYS[model.module] + 1)) if 1 <= module <= model.modules else []


def capacity(model: Model) -> int:
    """How many buttons fit, key modules included, besides the phone's own line."""
    return max(0, sum(len(places(model, m)) for m in range(model.modules + 1)) - 1)


def lines(model: Model, buttons: Sequence[Button], pickup: str = "") -> List[Setting]:
    """Every key of the phone, as settings: the phone's own line on key 1, the buttons on theirs, and every key left over switched off (a phone taken over
    from another provider still has that provider's). A module's keys are written only when a button is on that module or on a later one. ButtonError for a
    button that doesn't fit; a conference phone has no keys at all. `pickup`: the phone system's code for answering a watched colleague's ringing phone, where it
    has one (PhotonVox's have none)."""
    taken: Dict[Tuple[int, int], Button] = {(0, 1): Button("line")} if model.keys else {}
    free = [(m, k) for m in range(model.modules + 1) for k in places(model, m)]
    for b in buttons:
        if b.kind not in TYPES:
            raise ButtonError(f"There is no “{b.kind[:20]}” button.")
        if b.kind == "line" and (b.module, b.n) == (0, 1):
            continue                    # the phone's own, which is there already
        spot = (b.module, b.n) if b.n else next((s for s in free if s not in taken), None)
        if spot is None or spot not in free:
            raise ButtonError(f"This phone has no such key{'' if spot is None else f' ({spot[1]})'}: it has room for {capacity(model)} buttons.")
        if spot in taken:
            raise ButtonError("Key 1 is the phone's own line." if spot == (0, 1) else f"Two buttons are on key {spot[1]}.")
        taken[spot] = b
    used = max((m for m, _k in taken), default=0)
    out: List[Setting] = []
    for m, k in free:
        if m > used:
            break
        b = taken.get((m, k), Button("none"))
        at = f"linekey.{k}" if m == 0 else f"expansion_module.{m}.key.{k}"
        out += [(f"{at}.type", str(TYPES[b.kind])), (f"{at}.line", "1" if b.kind in ON_A_LINE else ""), (f"{at}.value", _value(b)), (f"{at}.label", shown(b.label)),
                (f"{at}.extension", pickup if b.kind == "watch" else "")]
    return out
