"""The phone-system document: what an integrator builds, as plain outcomes (ARCHITECTURE §8).

Integrators never see dial plans, routes, gateways or caller-ID rules; they choose what each number rings, when, and what each site's calls
show. This is the stored, versioned, cloned and templated form of those choices. The compiler (app/compiler) turns it into the engine's objects;
nothing else does. Ids are PhotonVox's own: sites are the directory's site ids, users are phone users, menus/groups/boxes are short names.
"""
from __future__ import annotations

import re
from typing import Annotated, Any, Dict, List, Literal, Optional, Union

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_serializer, model_validator

E164 = r"^\+1[2-9][0-9]{2}[2-9][0-9]{6}$"          # North American numbers only in R1
NAME = r"^[a-z0-9][a-z0-9_-]{0,39}$"
UUID_RE = r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$"

# Every name the document uses as a key, and every free text, is constrained here: keys reach the engine's dial plans (security review C1,
# 2026-11-13), and names and addresses reach emails and FusionPBX's own screens (L6).
Key = Annotated[str, Field(pattern=NAME)]
SiteId = Annotated[str, Field(pattern=UUID_RE)]                # a site is the directory's site id
Label = Annotated[str, Field(min_length=1, max_length=100, pattern=r"^[^<>%\x00-\x1f\x7f]+$")]        # what the engine would run in one: app/document/names.py
Email = Annotated[str, Field(max_length=320, pattern=r"^[^@\s<>\"'%,;]+@[^@\s<>\"'%,;]+\.[^@\s<>\"'%,;]+$")]
DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
SPAN = re.compile(r"^([01][0-9]|2[0-3]):([0-5][0-9])-([01][0-9]|2[0-4]):([0-5][0-9])$")


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


# ---- where a call goes (an outcome) ----

class ToUser(Strict):
    user: Key


class ToGroup(Strict):
    group: str = Field(pattern=NAME)


class ToMenu(Strict):
    menu: str = Field(pattern=NAME)


class ToVoicemail(Strict):
    voicemail: Key          # a user's id (their own box) or a shared box's name


Target = Union[ToUser, ToGroup, ToMenu, ToVoicemail]


class ToHangup(Strict):
    """"The call ends": only valid inside call rules (CallRules), never a number's, menu's or group's target."""
    hangup: Literal[True]


Outcome = Union[ToUser, ToGroup, ToMenu, ToVoicemail, ToHangup]


class CallRules(Strict):
    """What happens to a call to a person's own extension that nobody picks up (docs/CALL-HANDLING-PLAN.md): how long the phones ring, and where the
    call goes then. Everything is optional and absent until someone sets it; the most specific setting wins, field by field (app/document/calls.py,
    `effective_calls`, the one function the compiler, the validator, the sentences and the monitor all read). `no_answer` also covers a busy line, Do Not
    Disturb and a phone that is off, until `busy` or `offline` says otherwise. A ring group's members are dialed by the group with its own time: their
    rules do not run on a group call."""
    ring_seconds: Optional[int] = Field(None, ge=5, le=120)
    no_answer: Optional[Outcome] = None
    busy: Optional[Outcome] = None
    offline: Optional[Outcome] = None


# ---- the parts ----

class Hours(Strict):
    """Open hours per weekday, in the site's time zone, as "HH:MM-HH:MM" spans (24:00 allowed as an end); days not listed are closed."""
    week: Dict[Literal["mon", "tue", "wed", "thu", "fri", "sat", "sun"], List[str]] = Field(default_factory=dict)
    holidays: Literal["none", "us-federal"] = "none"

    @field_validator("week")
    @classmethod
    def _spans(cls, week: Dict[str, List[str]]) -> Dict[str, List[str]]:
        for day, spans in week.items():
            for span in spans:
                m = SPAN.fullmatch(span)          # whole: `$` alone lets a trailing newline through (audit VOX-B-16)
                if not m or (m.group(1), m.group(2)) >= (m.group(3), m.group(4)) or (m.group(3) == "24" and m.group(4) != "00"):
                    raise ValueError(f"{day}: {span!r} is not a span like 08:00-17:00")
        return week


class EmergencyBackup(Strict):
    """A second way out for 911 (docs/911-SECOND-WAY-OUT.md, part 2): when the first carrier does not take the call, it goes out through `carrier`,
    showing `number`, one of that carrier's own numbers, registered with it for 911 at the site's address. So the 911 center sees the right address, and
    its call back comes in over the second carrier. Any two carriers, in either order. Photon staff set it (app/document/policy.py `keep_backups`); what
    it must prove before a publish is the compiler's (`backup_problems`)."""
    carrier: str = Field(pattern=r"^[a-z0-9-]{1,40}$")
    number: str = Field(pattern=E164)
    # The order turned around: 911 leaves this way first, and the way the site always had comes second. For the days a site's own number moves from one
    # carrier to another, and while the first carrier is known to be in trouble (every 911 call would wait for it first).
    leads: bool = False


class WithBackup(Strict):
    """A site, or a line with a 911 number of its own. Left out of what is stored while nobody set one: a document without a second way out is
    written exactly as it was before there was one, so an older PhotonVox still reads it."""
    emergency_backup: Optional[EmergencyBackup] = None

    @model_serializer(mode="wrap")
    def _unset_is_unsaid(self, handler: Any) -> Dict[str, Any]:
        return {k: v for k, v in handler(self).items() if k != "emergency_backup" or v is not None}


class Site(WithBackup):
    """Per site: its 911 (the emergency location and the number registered at it, both locked: §11, and its second way out if it has one), what its
    calls show, its hours."""
    emergency_location: Key
    emergency_number: str = Field(pattern=E164)
    caller_id: str = Field(pattern=E164)
    hours: Optional[str] = Field(None, pattern=NAME)
    unreachable: Literal["voicemail", "none"] = "voicemail"     # where calls go when a user's phones are not registered
    # The digit people at this site dial from habit before an outside number. Accepted before every outbound route, never required (the compiler
    # writes it as an optional `^(?:9)?`: what is dialed without it routes as before). 911 and 933 need none of it: they are taken behind an 8 or
    # a 9 at every site.
    outside_prefix: Optional[Literal["8", "9"]] = None
    call_rules: Optional[CallRules] = None      # this site's people's calls, over the organization's and under their own


class Number(Strict):
    """A number the organization holds and what it rings. Without `closed`, it rings `open` at all hours."""
    site: SiteId
    open: Target
    closed: Optional[Target] = None
    hours: Optional[str] = Field(None, pattern=NAME)   # defaults to the site's hours


# A greeting that is a recording already on the engine (a domain taken over in place keeps its own: decision 32), not text to speak.
RECORDING = re.compile(r"^recording:[A-Za-z0-9._-]{1,200}$")


class Menu(Strict):
    # Text to speak (decision 30), or "recording:<file>" for a recording already in the domain's recordings.
    greeting: str = Field(min_length=1, max_length=500, pattern=r"^[^\x00-\x1f\x7f]+$")
    options: Dict[Literal["0", "1", "2", "3", "4", "5", "6", "7", "8", "9"], Target] = Field(default_factory=dict)
    timeout: Optional[Target] = None            # where the call goes when nobody presses a key; none: the call ends

    @field_validator("greeting")
    @classmethod
    def _recording_name(cls, g: str) -> str:
        if g.startswith("recording:") and not RECORDING.fullmatch(g):
            raise ValueError("a recording is named by its file: letters, digits, dots, dashes and underscores")
        return g


GROUP_HOLDS, SYSTEM_HOLDS = 200, 2000        # people in a ring group, and in a phone system


class Group(Strict):
    members: List[Key] = Field(min_length=1, max_length=GROUP_HOLDS)
    strategy: Literal["simultaneous", "sequence"] = "simultaneous"
    ring_seconds: int = Field(25, ge=10, le=120)
    then: Optional[Target] = None


class User(WithBackup):
    # (`emergency_backup` only for a line whose 911 calls show a number of its own, `caller_id` below: every other line has its site's)
    name: Label
    site: SiteId
    extension: str = Field(pattern=r"^[1-8][0-9]{1,4}$")
    direct_number: Optional[str] = Field(None, pattern=E164)
    show: Literal["site", "direct"] = "site"
    email: Optional[Email] = None
    voicemail: bool = True                       # the user's own voicemail box answers; False: the box is kept but switched off
    # What this user's outside calls AND 911 calls show, when it is not the site's: one of the organization's numbers (its 911 address on file
    # with the carrier). An elevator or a second line, for example. A direct number shown (show "direct") takes precedence for outside calls.
    caller_id: Optional[str] = Field(None, pattern=E164)
    # Where this user's calls ring (ARCHITECTURE §18a, decision 20; docs/A1-PLAN.md D10). "everywhere": every phone and app of the extension at
    # once (today's behavior). "app": the PhotonVox app only (the extension's dial string reaches only the engine's `apps` profile). "desk": the
    # desk phones only (the app's gateway does not register the user's devices; outgoing calls from the app still work). Validation refuses
    # anything but everywhere on an engine without the app's gateway and on a phone system taken over in place (D11), and app only for a user
    # whom a 911 call-back number rings (docs/A1-PLAN.md §9.6, where ring groups and pages are also noted: they do not follow app only yet).
    ring: Literal["everywhere", "app", "desk"] = "everywhere"
    # How long this person's phones ring and where an unanswered call goes (CallRules): over the site's and the organization's. Never on a door.
    call_rules: Optional[CallRules] = None


class Door(Strict):
    """A door station (a SIP intercom, PhotonEntry's: docs/VOX.md in photonaccess): an extension with no voicemail that can call only its own
    flow. Whatever it dials goes to `open` (or `closed` outside its hours); 911 and 933 still go to the emergency route. Its flow rings
    people (a user or a ring group), never a menu (the menu would take the "#" that opens the door) or voicemail."""
    name: Label
    site: SiteId
    extension: str = Field(pattern=r"^[1-8][0-9]{1,4}$")
    open: Union[ToUser, ToGroup]
    closed: Optional[Union[ToUser, ToGroup]] = None
    hours: Optional[str] = Field(None, pattern=NAME)   # defaults to the site's hours


class Page(Strict):
    """A paging group: dialing its extension speaks one way through every member's phone at once (FusionPBX's page: each phone answers on its
    own speaker, muted). Members are users: an overhead speaker is a user with its voicemail off."""
    name: Label
    site: SiteId
    extension: str = Field(pattern=r"^[1-8][0-9]{1,4}$")
    members: List[Key] = Field(min_length=1, max_length=100)


BOX_BASE = 9900         # shared voicemail boxes are numbered 9901 and up (extensions start 1-8, so a box number never collides with one)
BOX_LAST = 99999


class Box(Strict):
    """A shared voicemail box ("general"), separate from users' own. `number` is the box's own number on the engine (the voicemail id, what a
    forward or a person dials as *99<number>, *98<number> to listen): stored, so adding or removing another box never changes it (it used to be
    the box's place in the sorted list of keys). A document that does not say gets it on read (`with_box_numbers`)."""
    name: Label
    email: Optional[Email] = None
    number: int = Field(ge=BOX_BASE + 1, le=BOX_LAST)


def with_box_numbers(data: Any) -> Any:
    """A raw document with every box numbered, the document's own meaning unchanged (docs/CALL-HANDLING-PLAN.md, phase 0). A box that has a
    number keeps it. A document that numbers none of its boxes is read as it always was: 9901, 9902... in the order of the box keys, the
    number the engine already holds for each. A box without a number among numbered ones is a new box: the highest number plus one, in key
    order. Never changes its argument; anything that is not a document with boxes in it comes back as it was (validation then says what is wrong)."""
    boxes = data.get("boxes") if isinstance(data, dict) else None
    if not isinstance(boxes, dict) or not all(isinstance(b, dict) for b in boxes.values()):
        return data
    lacking = sorted(k for k, b in boxes.items() if "number" not in b)
    if not lacking:
        return data
    numbered = [b["number"] for b in boxes.values() if "number" in b]
    if not numbered:
        given = {k: BOX_BASE + 1 + i for i, k in enumerate(sorted(boxes))}
    else:
        top = max([n for n in numbered if isinstance(n, int) and not isinstance(n, bool)], default=BOX_BASE)
        given = {k: top + 1 + i for i, k in enumerate(lacking)}
    return {**data, "boxes": {k: ({**b, "number": given[k]} if k in given else b) for k, b in boxes.items()}}


def keep_box_numbers(new: Any, old: Any) -> Any:
    """A raw document about to be saved, with the numbers its boxes already have in the stored one (`old`) filled in where it left them out: a
    page that does not send a box's number back (an older one, or an edit that rebuilt the box) never renumbers it, nor any other box."""
    nb = new.get("boxes") if isinstance(new, dict) else None
    ob = with_box_numbers(old).get("boxes") if isinstance(old, dict) else None
    if not isinstance(nb, dict) or not isinstance(ob, dict):
        return new
    return {**new, "boxes": {k: ({**b, "number": ob[k]["number"]} if isinstance(b, dict) and "number" not in b and isinstance(ob.get(k), dict)
                                 and "number" in ob[k] else b) for k, b in nb.items()}}


# a number or prefix in + form ("+1212555", "+44"); a North American one has at most 10 digits after +1 (more would match nothing)
PLUS_PREFIX = Annotated[str, Field(pattern=r"^\+(1[2-9][0-9]{0,9}|[2-9][0-9]{0,14})$")]
NANP_PREFIX = Annotated[str, Field(pattern=r"^\+1[2-9][0-9]{0,9}$")]        # a North American number or prefix in +1 form


class Blocking(Strict):
    """The organization's Call blocking page (§15a, decision 29). Photon's default list blocks international (except the countries switched on
    in `Calling.international`), premium, the high-cost North American codes and satellite ranges; this says what the organization changes."""
    allow: List[Literal["high_cost_nanp", "satellite", "premium"]] = Field(default_factory=list)   # categories let through (premium: staff only)
    block: List[PLUS_PREFIX] = Field(default_factory=list, max_length=500)           # extra numbers or prefixes to block
    allow_numbers: List[NANP_PREFIX] = Field(default_factory=list, max_length=500)   # let through a blocked category


class Calling(Strict):
    """What outside calls the organization may make (§15). Emergency, 988, 711 and 311 are always allowed and are not listed here."""
    national: bool = True
    toll_free: bool = True
    international: List[str] = Field(default_factory=list)       # country calling codes switched on by an owner ("44", "52"); empty = none
    # 211, 511, 611 and 811 (classes.INFORMATION), with a 9 first as for every route. Off unless the document says so. Switching it on is an owner's
    # (policy.widened). 988, 711 and 311 are not this: always on. 411 is not this either: it has the switch below.
    information: bool = False
    # 411 (classes.DIRECTORY_ASSISTANCE), with a 9 first as for every route, on a switch of its own and off unless the document says so: it is usually
    # a per-call charge, it can connect onward past the block list, and no spend breaker exists yet. Switching it on is an owner's (policy.widened).
    # It does not depend on `information`: either one is on or off without the other.
    directory_assistance: bool = False
    # Stored and guarded by policy (raising it is an owner's), but NOT enforced yet: no spend breaker exists (audit VOX-B-8, ARCHITECTURE §15).
    spend_limit_usd: int = Field(50, ge=0, le=100_000)
    blocking: Blocking = Field(default_factory=Blocking)


class Features(Strict):
    """Engine features that let one phone reach into another's calls. Off unless an admin switches them on (the spike found FusionPBX enables
    them in every new domain)."""
    eavesdrop: bool = False
    intercept: bool = False


class PhoneSystem(Strict):
    version: Literal[1] = 1
    # A domain taken over in place (decision 32) starts with its own outside calls, 911 and blocking (False); the protections version sets True:
    # PhotonVox's routes, block route and call classes, and the hand-built routes it was told to retire switched off. A version holds it, so an
    # undo to an earlier version undoes it. Ignored for a phone system PhotonVox built itself (always protected).
    protections: Optional[bool] = None
    voice: str = "en-US-Chirp3-HD-Kore"         # the voice greetings are spoken in (app/speech VOICES; decision 30)
    sites: Dict[SiteId, Site] = Field(default_factory=dict, max_length=200)
    hours: Dict[Key, Hours] = Field(default_factory=dict, max_length=50)
    numbers: Dict[str, Number] = Field(default_factory=dict, max_length=1000)
    menus: Dict[Key, Menu] = Field(default_factory=dict, max_length=100)
    groups: Dict[Key, Group] = Field(default_factory=dict, max_length=200)
    users: Dict[Key, User] = Field(default_factory=dict, max_length=SYSTEM_HOLDS)
    boxes: Dict[Key, Box] = Field(default_factory=dict, max_length=100)
    doors: Dict[Key, Door] = Field(default_factory=dict, max_length=200)
    pages: Dict[Key, Page] = Field(default_factory=dict, max_length=100)
    calling: Calling = Field(default_factory=Calling)
    features: Features = Field(default_factory=Features)
    call_rules: Optional[CallRules] = None      # the organization's default for everyone's unanswered calls (docs/CALL-HANDLING-PLAN.md)

    @model_validator(mode="before")
    @classmethod
    def _numbered_boxes(cls, data: Any) -> Any:
        return with_box_numbers(data)

    @field_validator("voice")
    @classmethod
    def _known_voice(cls, voice: str) -> str:
        from app.speech import VOICES
        if voice not in VOICES:
            raise ValueError(f"not one of the voices: {', '.join(VOICES)}")
        return voice

    @field_validator("numbers")
    @classmethod
    def _numbers_are_e164(cls, numbers: Dict[str, Number]) -> Dict[str, Number]:
        bad = [n for n in numbers if not re.fullmatch(E164, n)]
        if bad:
            raise ValueError(f"not a North American number in +1 form: {', '.join(sorted(bad))}")
        return numbers
