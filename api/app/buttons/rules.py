"""What may be on a button, which layout wins, and what one phone gets (docs/PHONE-BUTTONS.md, sections 2 and 5). Pure: no clock, network or database.
CRITICAL module (100% branch coverage).

**911.** No button dials 911, 933, 988, 112 or an N11 number, in any form, and no button is labeled as if it did. It is decided here, for every make of phone,
when a layout is saved (`read_number`, `check_label`), again when a phone's buttons are worked out (`resolve`), and once more by each writer on what it is about
to send (`guard`). So nothing a page, an older layout or a changed extension brings along gets past. The keypad is not touched: a writer sends keys and the few
settings that keys need, and nothing about dialing (grandstream.ALLOWED). Key 1 is always the phone's own line, whatever anybody saves.

**Who may be watched.** A button names a person of the same phone system by PhotonVox's key, and it becomes that person's extension on the phone's own line; there is
no way to write another organization's extension. Somebody on the organization's list of people nobody watches is refused when a layout is saved, and dropped from what a
phone gets if they were put on that list later.
"""
from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from dataclasses import dataclass, field
from typing import Any, Dict, FrozenSet, List, Mapping, Optional, Sequence, Tuple

from app.buttons import model as m
from app.buttons.shapes import Shape
from app.compiler import blocking, classes
from app.document.model import Calling
from app.document.names import plain

VOICEMAIL_CODE = "*97"              # the caller's own box, on every phone system PhotonVox built (docs/GDMS.md, "The voicemail code")
FIRST_PARK = 5900                   # the parking places are 5901-5999 on the engine (FusionPBX's own); here they are 1-99
# Never on a button, in any form: emergencies (911; 933, its test; 112, which many phones treat as 911), the crisis line, and every N11 number.
SHORT = frozenset(classes.EMERGENCY + classes.SERVICES + classes.INFORMATION + classes.DIRECTORY_ASSISTANCE + ("112",))
EXTENSION = re.compile(r"^[1-8][0-9]{1,4}$")
OUTSIDE = re.compile(r"^(?:1[2-9][0-9]{2}[2-9][0-9]{6}|011[1-9][0-9]{7,14})$")
NANP = re.compile(r"^[2-9][0-9]{2}[2-9][0-9]{6}$")
N11 = re.compile(r"^[0-9]11$")
CALLS_911 = re.compile(r"(?<![0-9])(?:9[\W_]{0,3}1[\W_]{0,3}1|9[\W_]{0,3}8[\W_]{0,3}8)(?![0-9])")

NOT_ON_A_BUTTON = "911, 988 and other short service numbers can't be put on a button: it is too easily pressed by mistake. Dial them on the keypad."
NOT_ON_A_LABEL = "A button can't say 911 or 988: in an emergency somebody would press it, and it would call somewhere else. Dial those numbers on the keypad."
KEEPS_LINE = "Button 1 is the phone's own line. It stays that, so that anybody can pick up the phone and dial."


class ButtonError(ValueError):
    """Something can't be on a button; the message is for the person."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class Problem:
    place: str
    field: str                      # "" (the button), "number", "label", "person", "group", "slot"
    code: str
    message: str

    def view(self) -> Dict[str, str]:
        return {"place": self.place, "field": self.field, "code": self.code, "message": self.message}


@dataclass(frozen=True)
class Engine:
    """What the phone system can do for a button (docs/PHONE-BUTTONS.md, section 4). Photon switches one on when the engine has it (PHONE_BUTTONS_ENGINE)."""
    pickup: bool = False            # a press on a ringing colleague answers for them
    intercom: bool = False          # one colleague's phone answers by itself


@dataclass(frozen=True)
class Person:
    name: str
    extension: str
    live: bool = True               # on the phones now (the published phone system), not only in the draft


@dataclass(frozen=True)
class Directory:
    """Who and what a button can name in one phone system."""
    people: Mapping[str, Person] = field(default_factory=dict)
    groups: Mapping[str, Person] = field(default_factory=dict)      # paging groups
    private: FrozenSet[str] = frozenset()                           # people nobody watches
    reach: Optional[FrozenSet[str]] = None                          # the people and groups whoever is saving may name (None: all)


@dataclass(frozen=True)
class Key:
    """One key of one phone, worked out: what a writer needs, and nothing about its make. `value`: what it dials or watches, as the phone system knows it: an
    extension, a number (1 and ten digits, or 011...), a parking place (5901-5999), the voicemail code; "" where there is none."""
    area: str                       # main | extra | module
    module: int                     # 1, 2, ... for a side module's key, else 0
    n: int
    kind: str
    value: str = ""
    label: str = ""
    scope: str = ""                 # which layout it came from; "" for the phone's own line and for a key nobody set

    @property
    def place(self) -> str:
        return m.named(self.area, self.module, self.n)

    def stored(self) -> Dict[str, Any]:
        return {"area": self.area, "module": self.module, "n": self.n, "kind": self.kind, "value": self.value, "label": self.label, "scope": self.scope}


# ---- numbers and labels ----

def service(extension: str) -> bool:
    """Whether what is dialed is one of the numbers that are never on a button, also behind an outside-line digit (9911). An extension can be one of them: 112."""
    return extension in SHORT or (extension[:1] in classes.HABIT_PREFIXES and extension[1:] in SHORT)


def not_an_extension(name: str, extension: str, them: str = "them") -> str:
    """Why somebody (or a paging group) can't be on a button although they are here: their extension is such a number (112, or 8112 behind an outside-line digit)."""
    return f"{name} has extension {extension}, and many phones take {extension} for an emergency or service number, so it can't be on a button. Give {them} another extension first."


def _short(raw: str, digits: str) -> bool:
    """The same for what somebody types, in the forms people know: 911, 9911, 1911, 0911, *67911, +911, 011911."""
    forms = [digits, digits[2:] if raw.startswith("*") else "", digits[3:] if digits.startswith("011") else ""]
    return any(f in SHORT or (f[:1] in ("0", "1") + classes.HABIT_PREFIXES and f[1:] in SHORT) for f in forms)


def read_number(text: str) -> str:
    """A number as somebody types it, in + form ("+17245550123", "+442079460000"). ButtonError for anything that is not a whole outside number."""
    raw = (text or "").strip()
    digits = re.sub(r"[^0-9]", "", raw)
    if _short(raw, digits):
        raise ButtonError("emergency", NOT_ON_A_BUTTON)
    if not digits or not re.fullmatch(r"\+?[0-9 ()./\- ]+", raw):
        raise ButtonError("bad_number", "Type a phone number, digits only: 724 555 0123.")
    if not raw.startswith("+") and digits.startswith("011"):
        raw, digits = "+", digits[3:]
    if raw.startswith("+") and not digits.startswith("1"):
        if not any(digits.startswith(c) for c in classes.COUNTRY_CODES) or not 8 <= len(digits) <= 15:
            raise ButtonError("bad_number", "That isn't a number in another country. Start with + and the country's code: +44 20 7946 0000.")
        return f"+{digits}"
    ten = digits[1:] if len(digits) == 11 and digits.startswith("1") else digits
    if len(ten) == 11 and ten[0] in classes.HABIT_PREFIXES and NANP.fullmatch(ten[1:]):
        raise ButtonError("outside_line", f"Leave out the {ten[0]} for an outside line. The button doesn't need it.")
    if 2 <= len(ten) <= 5:
        raise ButtonError("extension", "That looks like an extension. Choose the person by name instead: then the button follows them.")
    if len(ten) == 7:
        raise ButtonError("area_code", "Add the area code.")
    if not NANP.fullmatch(ten) or N11.fullmatch(ten[:3]) or N11.fullmatch(ten[3:6]):
        raise ButtonError("bad_number", "That isn't a phone number. A US number has 10 digits: 724 555 0123.")
    return f"+1{ten}"


def dialed(number: str) -> str:
    """A number in + form as a phone dials it. No outside-line digit: no site needs one (app/document/model.py `Site.outside_prefix`)."""
    return number[1:] if number.startswith("+1") else f"011{number[1:]}"


def on_screen(text: str) -> str:
    """What of a name or a label goes to a phone: nothing the engine would run (a phone may say its label in a call), and no invisible character: a pasted one can make the whole file
    unreadable, and then the phone would get no buttons at all."""
    seen = "".join(c for c in text if unicodedata.category(c) not in ("Cc", "Cf", "Cs", "Co", "Cn", "Zl", "Zp"))
    return plain(seen)[:m.MAX_LABEL].strip()           # last: without an invisible character between them, a "$" and a "{" are side by side


def says_911(label: str) -> bool:
    """Also in wide, raised or circled figures, which look the same on a phone's screen."""
    return CALLS_911.search(unicodedata.normalize("NFKC", label)) is not None


def check_label(label: str) -> None:
    if says_911(label):
        raise ButtonError("emergency_label", NOT_ON_A_LABEL)


def blocked(number: str, calling: Calling) -> str:
    """Why a call to this number would not go out from this phone system, in a sentence, or "" when nothing here stops it. A note, never a refusal: the number may
    be let through tomorrow, and the engine decides at each call."""
    dial, b = dialed(number), calling.blocking
    route = blocking.block_route(list(b.allow), list(b.block), list(b.allow_numbers), list(calling.international), [], premium_allowed=False)
    excepted = route["except"]
    hit = next((c["category"] for c in route["categories"] if re.match(str(c["pattern"]), dial)), None)      # type: ignore[union-attr,index]
    if hit is not None and not (excepted and re.match(str(excepted), dial)):
        return ("Calls to that country are switched off for this phone system, so this button won't get through." if hit == "international"
                else "This number is blocked for this phone system, so this button won't get through.")
    kind = next((k for k, p in classes.PATTERNS.items() if re.match(p, dial)), None)
    if (kind == "national" and not calling.national) or (kind == "toll_free" and not calling.toll_free):
        return "Outside calls like this one are switched off for this phone system, so this button won't get through."
    return ""


# ---- saving a layout ----

def check(layout: m.Layout, scope: str, before: m.Layout, who: Directory, engine: Engine, shape: Optional[Shape] = None) -> Tuple[m.Layout, List[Problem]]:
    """A submitted layout, its numbers in + form, and everything that is wrong with it, place by place. `before`: the layout as it was, because a button nobody touched
    stays as it is even when its person has left since; `shape`: for one model's own layout, which keys that model has."""
    out: m.Layout = {}
    problems: List[Problem] = []
    kept = [b for b in before.values()]

    def wrong(place: str, field_: str, code: str, message: str) -> None:
        problems.append(Problem(place, field_, code, message))

    if len(layout) > m.MAX_BUTTONS:
        return {}, [Problem("", "", "too_many", f"A layout holds up to {m.MAX_BUTTONS} buttons.")]
    fits = None if shape is None else {m.named(*p) for p in shape.places(shape.modules)}
    for at, b in layout.items():
        spot = m.place(at)
        if spot is None:
            wrong(at[:20], "", "no_place", "There is no such button.")
            continue
        if at == m.FIRST and b.kind != "line":
            wrong(at, "", "first_line", KEEPS_LINE)
            continue
        if fits is not None and at not in fits:
            wrong(at, "", "no_place", f"A {shape.model} has no button {at}.")       # type: ignore[union-attr]
        if b.kind == "line" and (spot[0] != "main" or (shape is not None and spot[2] > shape.lines)):
            wrong(at, "", "not_a_line", "This button can't be a line. The buttons beside the screen, on the first page, can.")
        label = getattr(b, "label", "")
        try:
            check_label(label)
        except ButtonError as e:
            wrong(at, "label", e.code, str(e))
        if b not in kept:
            if b.kind in ("dial", "transfer"):
                b = _target(at, b, who, wrong)
            elif b.kind in ("watch", "intercom"):
                _person(at, b.person, who, wrong)
                if b.kind == "watch" and b.person in who.private:
                    wrong(at, "person", "private", f"Nobody can see when {_name(who, b.person)} is on a call: your admin chose that.")
                if b.kind == "intercom" and not engine.intercom:
                    wrong(at, "", "not_yet", "The phone system can't do this yet. Ask Photon.")
            elif b.kind == "page":
                group = who.groups.get(b.group) if who.reach is None or b.group in who.reach else None
                if group is None:
                    wrong(at, "group", "unknown", "There is no such paging group here.")
                elif service(group.extension):
                    wrong(at, "group", "emergency", not_an_extension(group.name, group.extension, "it"))
        out[at] = b
    return out, problems


def _name(who: Directory, key: str) -> str:
    p = who.people.get(key)
    return p.name if p is not None else "this person"


def _person(at: str, key: str, who: Directory, wrong: Any) -> None:
    p = who.people.get(key) if who.reach is None or key in who.reach else None
    if p is None:
        wrong(at, "person", "unknown", "There is no such person here. Choose somebody from the list.")
    elif service(p.extension):
        wrong(at, "person", "emergency", not_an_extension(p.name, p.extension))


def _target(at: str, b: Any, who: Directory, wrong: Any) -> Any:
    """Speed dial and transfer: a colleague or a number, one of the two."""
    if (b.person is None) == (not (b.number or "").strip()):
        wrong(at, "number", "one_target", "Choose a person, or type a number.")
        return b
    if b.person is not None:
        _person(at, b.person, who, wrong)
        return b.model_copy(update={"number": None})
    try:
        return b.model_copy(update={"number": read_number(b.number)})
    except ButtonError as e:
        wrong(at, "number", e.code, str(e))
        return b


# ---- what one phone gets ----

Layer = Tuple[str, m.Layout]


def merge(layers: Sequence[Layer]) -> Dict[str, Tuple[Any, str]]:
    """Place -> (button, the scope it came from). The layers in the order of model.SCOPES: a later one wins, place by place; a place a layer leaves out is as the
    layers before it say. Button 1 is the phone's own line whatever they say (its label may be theirs)."""
    out: Dict[str, Tuple[Any, str]] = {}
    for scope, layout in layers:
        for at, b in layout.items():
            out[at] = (b, scope)
    first = out.get(m.FIRST)
    if first is None or first[0].kind != "line":
        out[m.FIRST] = (m.Line(kind="line"), "")
    return out


@dataclass(frozen=True)
class Result:
    keys: List[Key]
    problems: List[Problem]         # buttons somebody set that this phone does not get, and why
    modules: int                    # how many side modules the layout names keys of

    @property
    def any(self) -> bool:
        """Whether anybody set anything for this phone."""
        return any(k.scope for k in self.keys) or bool(self.problems)


def resolve(shape: Shape, layers: Sequence[Layer], who: Directory, engine: Engine, calling: Calling) -> Result:
    """Every key of one phone, in order. A button that can't be on it becomes an empty key, with a problem that says why: never something else than was chosen."""
    merged = merge(layers)
    modules = max([m.place(at)[1] for at, (b, _s) in merged.items() if b.kind != "none"] + [0])         # type: ignore[index]
    keys: List[Key] = []
    problems: List[Problem] = []
    for area, module, n in shape.places(modules):
        at = m.named(area, module, n)
        b, scope = merged.pop(at, (None, ""))
        if b is None or b.kind == "none":
            keys.append(Key(area, module, n, "none", scope=scope))
            continue
        why = None
        if b.kind == "line" and (area != "main" or n > shape.lines):
            why = Problem(at, "", "not_a_line", "This button can't be a line on this phone.")
        else:
            value, name, why = _value(at, b, who, engine)
        if why is not None:
            problems.append(why)
            keys.append(Key(area, module, n, "none", scope=scope))
            continue
        label = on_screen(b.label or name)
        if says_911(label):                             # a colleague or a group whose name has 911 in it
            label = value
            problems.append(Problem(at, "label", "emergency_label", NOT_ON_A_LABEL))
        keys.append(Key(area, module, n, b.kind, value, label, scope))
        note = blocked(b.number, calling) if b.kind in ("dial", "transfer") and b.number else ""
        if note:
            problems.append(Problem(at, "number", "blocked", note))
    for at, (b, _scope) in sorted(merged.items()):
        if b.kind != "none":
            problems.append(Problem(at, "", "no_room", f"This phone has no button {at}."))
    guard(keys)
    return Result(keys, problems, min(modules, shape.modules))


def _value(at: str, b: Any, who: Directory, engine: Engine) -> Tuple[str, str, Optional[Problem]]:
    """(what the key dials or watches, its label when nobody gave one, why it can't be). People and groups as they are on the phones now."""
    if b.kind in ("line", "voicemail"):
        return (VOICEMAIL_CODE if b.kind == "voicemail" else ""), ("Voicemail" if b.kind == "voicemail" else ""), None
    if b.kind == "park":
        return str(FIRST_PARK + b.slot), f"Park {b.slot}", None
    if getattr(b, "number", None):
        try:
            number = read_number(b.number)              # again: what may be on a button can have changed since it was saved
        except ButtonError as e:
            return "", "", Problem(at, "number", e.code, str(e))
        return dialed(number), pretty(number), None
    found = who.groups.get(b.group) if b.kind == "page" else who.people.get(b.person)
    what = "group" if b.kind == "page" else "person"
    if found is None:
        return "", "", Problem(at, what, "gone", "The paging group on this button is gone." if b.kind == "page" else "The person on this button is no longer here.")
    if not found.live:
        return "", "", Problem(at, what, "not_live", f"{found.name} is not on the phones yet. Publish the phone system, then put the buttons on again.")
    if service(found.extension):
        return "", "", Problem(at, what, "emergency", not_an_extension(found.name, found.extension, "it" if b.kind == "page" else "them"))
    if b.kind == "watch" and b.person in who.private:
        return "", "", Problem(at, what, "private", f"Nobody can see when {found.name} is on a call: your admin chose that.")
    if b.kind == "intercom" and not engine.intercom:
        return "", "", Problem(at, "", "not_yet", "The phone system can't do this yet. Ask Photon.")
    return found.extension, found.name, None


def pretty(number: str) -> str:
    return f"{number[2:5]}-{number[5:8]}-{number[8:]}" if number.startswith("+1") else number


def guard(keys: Sequence[Key]) -> None:
    """The last look before anything is sent, on what is really in the keys: ValueError when one could dial an emergency or service number, or is not of a kind and
    form we write. Every writer calls it. It can't fail for what `resolve` made; it is here for what somebody adds later."""
    for k in keys:
        ok = {"line": k.value == "", "none": k.value == "", "voicemail": k.value == VOICEMAIL_CODE, "park": re.fullmatch(r"59(0[1-9]|[1-9][0-9])", k.value) is not None,
              "dial": _dialable(k.value), "transfer": _dialable(k.value), "watch": EXTENSION.fullmatch(k.value) is not None,
              "page": EXTENSION.fullmatch(k.value) is not None, "intercom": EXTENSION.fullmatch(k.value) is not None}.get(k.kind, False)
        if not ok or service(k.value) or says_911(k.label):
            raise ValueError(f"button {k.place} ({k.kind}) would not be safe")
    if keys and (keys[0].place, keys[0].kind) != (m.FIRST, "line"):
        raise ValueError("button 1 is not the phone's own line")


def _dialable(value: str) -> bool:
    return EXTENSION.fullmatch(value) is not None or OUTSIDE.fullmatch(value) is not None


def digest(keys: Sequence[Key], engine: Engine) -> str:
    """What a phone gets, as a fingerprint: two phones with the same one get the same. Not where each button came from: that a button moved from everybody's layout to a person's
    own changes nothing on the phone."""
    what = [[k.place, k.kind, k.value, k.label] for k in keys]
    return hashlib.sha256(json.dumps([what, engine.pickup], separators=(",", ":"), ensure_ascii=False).encode()).hexdigest()
