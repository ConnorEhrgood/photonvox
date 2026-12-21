"""Who may add a phone where, and what a scanned MAC and serial must look like (ARCHITECTURE §13). CRITICAL module (100% branch coverage).

Pure: the route gathers the facts, this decides. The rule that cannot be skipped (§11, §13): **a site gets no phone until its emergency address
is validated** (the published phone system names the site's emergency location, and that location is validated). Also:
- the person enrolls only at sites where their role holds `vox.phone.enroll` (anywhere else reads as "not found");
- a phone goes on a user **at the same site**: the extension's 911 caller ID and address are its site's, so a phone at another site would send
  the wrong address;
- a new user needs `vox.phone_system.build` at that site too (it publishes a new extension);
- never on a simulated engine (the demo);
- the person confirms the phone will sit at the site's validated 911 address (the add screen says so before anything is scanned, and asks);
- a MAC is on one live phone at a time;
- never a second phone on a safety user (the Elevator's analog adapter, an alarm line): FreeSWITCH keeps one registration per extension, so a new phone's
  registration would replace the adapter's, and an adopted adapter cannot be put right from here (`is_safety`; the operator's conversion refuses the same users);
- never a phone for a user who is being removed with their phone, and never on a user whose own 911 number has no address PhotonVox can name.

A phone system taken over in place (decision 32) used to refuse every phone ("adopted"), because PhotonVox held none of its SIP passwords and an
enrollment could not set up a GDMS account. That refusal protected three things, each now handled where it can actually happen instead
(docs/ARCHITECTURE.md decision 35, docs/GDMS.md section 4b): (1) an enrollment never invents or changes an existing extension's password (the
GDMS account an adopted extension already has is reused as it is, and one is created only with the password the engine holds, read through the
adapter's one narrow function); (2) nothing is ever pushed to a phone adopted from GDMS (a Phone's own `adopted` flag, enforced by the routes and
by the worker); (3) a removal never touches an extension that was there before PhotonVox (`removal_refusal`).

MAC prefixes: Grandstream's assignments in the IEEE registry (MA-L, read 2026-12-12: 00-0B-82, 14-4C-FF, C0-74-AD, EC-74-D7; none in MA-M or
MA-S). Another prefix is not refused here (a new assignment must not block a real phone): the screen warns and GDMS decides.
Serial: letters and digits, 8-24 long, at least one letter (a string of digits only is a retail barcode such as the box's EAN-13, never a serial). Real ones are 10 characters and are NOT related to the MAC (the GRP2602G box label of 2026-12-17: serial 34C04Y06FC,
MAC EC74D76CE70E; Hickory's devices in GDMS: 34C04YF9B4 / EC74D76CE584, 34702F8407 / EC74D74005BC). GDMS's reference examples (16 characters ending with the
MAC's last six) misled an earlier version of these rules, so a serial is never compared with its MAC; only GDMS knows whether they belong together (its error
30010). web/src/phones/label.ts holds the scanner's rules; this module checks the same two shapes again, and one table of cases
(tests/fixtures/phone_label_rules.json) is read by both test suites. The server checks shape only: whether a 12-digit MAC came from a UPC-A barcode
is the camera reader's call (typed, it is a person's MAC).
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Dict, Iterable, Optional, Tuple

GRANDSTREAM_OUIS = ("000B82", "144CFF", "C074AD", "EC74D7")
SAFETY_NAME = re.compile(r"\b(elevator|alarm|fire|panic|life.?safety)\b", re.I)
HEX12 = re.compile(r"^[0-9A-F]{12}$")
SERIAL = re.compile(r"^[0-9A-Z]{8,24}$")
# The same white space as web/src/phones/label.ts: Python's \s and JavaScript's differ at the edges (BOM, U+0085, U+001C-U+001F).
SPACE = "\t\n\v\f\r \u00a0"


def normalize_mac(raw: str) -> Optional[str]:
    """12 hex digits, upper case, separators (colons, dashes, dots, spaces) removed; None when it is not a MAC."""
    m = re.sub(f"[{SPACE}:.\\-]", "", raw or "").upper()
    return m if HEX12.fullmatch(m) else None


def is_grandstream(mac: str) -> bool:
    return mac[:6] in GRANDSTREAM_OUIS


def is_safety(name: str, models: Iterable[str]) -> bool:
    """A user whose phone is more than an inconvenience when it fails: an analog adapter (Grandstream's HT series: an elevator's line, an alarm, a fax) or a
    user named for what it is (the Elevator)."""
    return bool(SAFETY_NAME.search(name)) or any((m or "").upper().startswith("HT") for m in models)


# The two sentences a person is told when a phone cannot be changed here: the API's refusals, the worker's, and the Phones page's own words (web/src/pages/Phones.tsx
# LOCKED_WORDS: tests/unit/test_phone_rules.py reads that file and fails when they differ). The safety one is true of an analog adapter that carries no emergency line
# too (is_safety counts the whole HT series: a fax is one), so it says "an analog adapter" first and does not claim a safety line for every one.
ADOPTED_SENTENCE = ("This phone was set up before PhotonVox took over. Photon needs to take it over once before it can be changed here. Ask Photon.")
SAFETY_LINE_SENTENCE = ("This phone is an analog adapter or carries a safety line (such as the elevator's emergency line), so it is changed only by Photon staff. Ask Photon.")


def kept_safety_line(name: str, models: Iterable[str], adopted: bool, converted: bool) -> bool:
    """A safety phone that was there before PhotonVox added anything: found in GDMS as it was (`adopted`) or taken over by the operator's conversion (`converted`).
    Church staff never remove or reset it from the web, converted or not: a converted safety line is the same elevator line, and a mistaken Remove would silence it.
    A safety phone that someone enrolled here through the add screen is theirs to remove, as it always was."""
    return (adopted or converted) and is_safety(name, models)


def locked(adopted: bool, safety_line: bool) -> str:
    """Why the Phones page offers no action on a phone, as a code the page words: `safety` (kept_safety_line), `adopted` (not taken over yet), or "" (the phone can be changed)."""
    return "safety" if safety_line else "adopted" if adopted else ""


def normalize_serial(raw: str) -> Optional[str]:
    s = re.sub(f"[{SPACE}\\-]", "", raw or "").upper()
    return s if SERIAL.fullmatch(s) and re.search("[A-Z]", s) else None


@dataclass(frozen=True)
class Facts:
    """What the route found, for one site."""
    site_reached: bool          # the person holds vox.phone.enroll at this site and can see it
    gdms: bool                  # Photon's GDMS connection exists
    published: bool             # the phone system has a published version
    simulated: bool             # on a simulated engine (the demo)
    address_validated: bool     # the published document names this site's emergency location, and it is validated


Refusal = Tuple[int, str, str]          # (HTTP status, code, sentence)


def site_refusal(f: Facts) -> Optional[Refusal]:
    """Why no phone can be added at this site now, or None. Said at the start of the scan screen, before any scan (§13)."""
    if not f.site_reached:
        return (404, "no_site", "There is no such site.")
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
    safety_user: bool = False       # the user is a safety line (is_safety): no second phone
    user_leaving: bool = False      # the user is being removed with their phone (a removal with the user is queued or stopped)
    removal_pending: bool = False   # the user was taken off the Users page (out of the draft) and that is not published yet: the next publish deletes their extension
    address_unknown: bool = False   # the user's 911 calls show their own number and PhotonVox cannot name the address it is registered at
    phone_leaving: bool = False     # a phone of this user is being removed now: its device stays in GDMS until its reset has ended, and a new phone's account step would edit the very
                                    # account that device holds, putting the extension's new password into the phone that is leaving


def enroll_refusal(f: Facts, mac_taken: bool, c: Choice, location_confirmed: bool) -> Optional[Refusal]:
    refused = site_refusal(f)
    if refused:
        return refused
    if not location_confirmed:
        return (422, "confirm_location", "Confirm that this phone will be at the site's address: a 911 call from it sends that address. A phone "
                "plugged in anywhere else would send the wrong one.")
    if mac_taken:
        return (409, "mac_taken", "This phone is already added. Remove it first to add it again.")
    if c.kind == "user":
        if not c.user_exists:
            return (404, "no_user", "There is no such user in the published phone system.")
        if not c.user_site_matches:
            return (409, "user_other_site", "This user is at another site. A phone goes on a user at its own site, so its 911 address is right.")
        if c.safety_user:
            return (409, "safety_user", "This user is a safety line (an elevator or alarm adapter). A second phone on it could take its place on the phone system "
                    "and silence it, so it is not added here. Ask Photon.")
        if c.user_leaving:
            return (409, "user_leaving", "This user is being removed together with their phone. Add a phone for them once that has finished, or choose another user.")
        if c.phone_leaving:
            return (409, "phone_leaving", "A phone for this user is still being removed (GDMS is resetting it, which can take up to 5 minutes). Add the new phone once that has finished.")
        if c.removal_pending:
            return (409, "user_removal_pending", "This user was removed on the Users page, and the removal is not published yet: the next publish takes their extension off the "
                    "phone system, and a phone on it would stop working. Choose another user.")
        if c.address_unknown:
            return (409, "address_unknown", "A 911 call from this user shows their own number, and PhotonVox cannot tell which address that number is registered at. "
                    "Ask Photon before adding a phone for them.")
        return None
    if c.kind == "new":
        if not c.can_build:
            return (403, "not_allowed", "Your role does not include adding users at this site.")
        return None
    if c.kind == "none":
        return None
    return (422, "bad_choice", "Choose a user, a new user, or no user yet.")


@dataclass(frozen=True)
class Removal:
    """What the route found about removing one phone (and, when asked, its user)."""
    adopted_phone: bool         # the phone was found in GDMS as it was (`gdms adopt`): PhotonVox changes nothing on it
    state: str                  # the phone's state
    with_user: bool             # also remove the user, their extension and voicemail, and the GDMS account the enrollment made
    created_user: bool          # the enrollment that added this phone also added the user
    other_phones: bool          # another live phone is on the same user
    original_extension: bool    # the extension was there before PhotonVox and PhotonVox holds no password for it (enroll.original_extension: a converted extension is not)
    user_in_document: bool      # the user is still in the published phone system
    user_problem: str           # why the document without the user cannot be published ("" when it can), e.g. a ring group that names them
    can_build: bool             # the person holds vox.phone_system.build at the phone's site (taking a user out is a change to the phone system)
    safety_line: bool = False   # a safety phone that was there before PhotonVox (kept_safety_line): the web never removes it, converted or not. Photon's own command does not set it


def removal_refusal(r: Removal) -> Optional[Refusal]:
    """Whether this phone may be removed now, and the user with it. Every refusal here is about not hurting something that was there before, or
    that someone else still uses."""
    if r.adopted_phone:
        return (409, "adopted", ADOPTED_SENTENCE)
    if r.safety_line:
        return (409, "safety_line", SAFETY_LINE_SENTENCE)
    if r.state not in ("ready", "failed"):
        return (409, "busy", "This phone is still being added or removed.")
    if not r.with_user:
        return None
    if not r.can_build:
        return (403, "not_allowed", "Your role does not include removing users at this site.")
    if r.original_extension:
        return (409, "user_not_removable", "This user's extension was set up by hand before PhotonVox managed the phone system, and PhotonVox does not hold its password "
                "yet, so it is not removed together with the phone. Remove the phone alone.")
    if not r.created_user:
        return (409, "user_not_removable", "This user was not added together with this phone, so removing the phone leaves them in place. "
                "Remove the phone alone, or remove the user from the phone system's users.")
    if r.other_phones:
        return (409, "user_in_use", "Another phone uses this user's extension. Remove the phone alone, or the other phone first.")
    if r.user_in_document and r.user_problem:
        return (409, "user_in_use", f"The user cannot be removed: {r.user_problem}")
    return None


@dataclass(frozen=True)
class UserRemoval:
    """What the Users page's Remove found about one user of the draft (the user is only taken out of the draft: the extension and voicemail leave the
    engine when the phone system is next published)."""
    original_extension: bool        # the extension was there before PhotonVox and PhotonVox holds no password for it (enroll.original_extension: a converted one is not)
    safety_user: bool               # a safety line (is_safety): an elevator or alarm adapter, or a user named for what it is
    has_phone: bool                 # a phone (added here or adopted) is on this user and not removed yet
    used_by: Tuple[str, ...]        # where the rest of the draft still names them, in words ("the ring group “everyone”")
    voicemail_messages: Optional[int]   # messages in their box on the engine (None: not published yet, or not readable)


def where_used(path: str) -> str:
    """Where in the document a path points, in words: "groups.everyone.members.2" is "the ring group “everyone”". Any other path is read as it is."""
    kind, _, rest = path.partition(".")
    name = rest.split(".")[0]
    if kind == "call_rules":
        return "the organization’s call settings"
    words = {"numbers": "the number", "menus": "the menu", "groups": "the ring group", "doors": "the door station", "pages": "the paging group"}
    if kind in ("users", "sites") and rest.partition(".")[2].startswith("call_rules"):       # a call rule that sends calls to this person
        return f"the call settings of {'the site ' if kind == 'sites' else ''}“{name}”"
    return f"{words[kind]} “{name}”" if kind in words else path


def user_removal_refusal(r: UserRemoval) -> Optional[Refusal]:
    """Whether this user may be taken out of the draft, and if not why. Every refusal is about not hurting something that was there before, that
    a phone is using, or that the rest of the phone system still names (the same rules a phone's removal with its user applies, `removal_refusal`)."""
    if r.original_extension:
        return (409, "user_not_removable", "This user's extension was set up by hand before PhotonVox managed the phone system, and PhotonVox does not hold its password yet, "
                "so it is not removed here until Photon has taken it over. Ask Photon.")
    if r.safety_user:
        return (409, "safety_user", "This is a safety line (an elevator or alarm adapter). Taking it off the phone system could silence it, so it is not removed here. Ask Photon.")
    if r.has_phone:
        return (409, "user_has_phone", "This user has a phone. Remove the phone first (Phones), then remove the user.")
    if r.used_by:
        return (409, "user_in_use", f"This user is still used by {', '.join(r.used_by)}. Take them out of there first (Call flows), then remove them.")
    if r.voicemail_messages:
        return (409, "voicemail_not_empty", box_not_empty("The user", r.voicemail_messages))
    return None


def box_not_empty(who: str, messages: int) -> str:
    """The sentence for a voicemail box that still holds messages when its user would leave (the phone system deletes the box, never its messages)."""
    return (f"{who}'s voicemail box still has {messages} message{'' if messages == 1 else 's'}. Have them listen to or delete the messages on their phone "
            "first, then try again. If that is not possible, ask Photon.")


def dropped_user_refusal(name: str, has_phone: bool, messages: Optional[int]) -> Optional[Refusal]:
    """Whether a version that no longer has this user (the live one has) may go to the phones: not while a phone is on them, and not while their voicemail
    box holds messages. The same two facts the Remove button checks, asked again at the publish, because they change between the two."""
    if has_phone:
        return (409, "user_has_phone", f"{name} has a phone, and this version takes them off the phone system, which would stop that phone working. "
                "Remove the phone first (Phones), then publish.")
    if messages:
        return (409, "voicemail_not_empty", box_not_empty(name, messages))
    return None


@dataclass(frozen=True)
class Leaving:
    """What is known about a phone that is being removed, for what happens to its memory (a factory reset) and to the password it holds."""
    adopted: bool               # found in GDMS as it was (`gdms adopt`): PhotonVox changes nothing on it
    enrolled: bool              # PhotonVox's own: its enrollment added it, or the operator's conversion took it over (retire.enrolled): Hickory's own phones are neither until converted
    safety: bool                # a safety line (an elevator or alarm adapter, or a user named for what it is)
    has_extension: bool         # the phone is on an extension
    with_user: bool             # the user and their extension leave the phone system with the phone (the password dies with the extension)
    original_extension: bool    # the extension was there before PhotonVox managed the phone system and PhotonVox holds no password for it (a converted one does)
    others: int                 # other live phones on the same extension


def leaving_refusal(l: Leaving) -> Optional[Refusal]:
    """Whether PhotonVox may reset this phone or change its extension's password at all. Accidentally wiping or re-keying a live office phone is the worst
    thing a removal could do, so only a phone PhotonVox itself enrolled, that is not adopted and not a safety line, is ever touched; the removal itself goes on."""
    if l.adopted:
        return (409, "adopted", "This phone was adopted as it was set up: PhotonVox never resets it or changes its password.")
    if not l.enrolled:
        return (409, "not_enrolled", "PhotonVox did not add this phone, so it never resets it or changes its password.")
    if l.safety:
        return (409, "safety_user", "This is a safety line (an elevator or alarm adapter): PhotonVox never resets it or changes its password.")
    return None


def credential_plan(l: Leaving) -> str:
    """What happens to the password the phone holds: the refusal's own code (`adopted`, `not_enrolled`, `safety_user`: a phone PhotonVox may not touch), `none`
    (no extension), `user_removed` (the extension goes with the user), `original` (the extension was there before PhotonVox: never changed), `shared` (another
    live phone uses the extension: changing the password would interrupt it, so it is not changed), or `rotate` (a new password in the engine; the GDMS account PhotonVox
    made is then deleted, and the new password reaches GDMS only with a new phone for the user)."""
    refused = leaving_refusal(l)
    if refused:
        return refused[1]
    if not l.has_extension:
        return "none"
    if l.with_user:
        return "user_removed"
    if l.original_extension:
        return "original"
    if l.others > 0:
        return "shared"
    return "rotate"


def with_account(plan: str, origin: str) -> str:
    """`rotate` where the GDMS account recorded for the extension is PhotonVox's (`origin` "created") or none is recorded (""); `account_not_ours` where the record
    says GDMS had the account before PhotonVox (`existing`): nothing is changed then, not the password, not the account. One decision for the removal itself
    (retire.credential), the card's Remove dialog and the operator's plan, so they never say different things. Every other plan stays as it is."""
    return "account_not_ours" if plan == "rotate" and origin not in ("", "created") else plan


def line_words(code: str, why: str = "", changed: Optional[bool] = None) -> str:
    """The sentence for what became of the phone's line 1 in GDMS before the reset was asked for (docs/GDMS.md section 9; Connor, 2026-12-21: a reset phone that
    GDMS still holds with its line comes back with the old account). `code`: `cleared` (GDMS took the account off the line; `why` `gone`: GDMS had no such device, so
    there was nothing to clear) or `not_cleared` (GDMS would not). `changed`: whether the phone's password was changed (True: say it no longer works)."""
    if code == "not_cleared":
        return "GDMS would not clear the phone's line, so it may come back with its old account" + (" (its password no longer works)." if changed else ".")
    if why == "gone":
        return "GDMS no longer had the phone, so there was no line to clear."
    return "The phone's line was cleared in GDMS before the reset, so it comes back without its account."


def reset_words(code: str, why: str = "", status: Optional[int] = None, ended: str = "", changed: Optional[bool] = None, line: str = "") -> str:
    """The sentence for what happened to the phone's memory, and (`line` `not_cleared`: GDMS would not clear the phone's line first) the warning that it may come back
    with its old account. See `_reset_sentence`; `line` is the line's own code (`line_words`), "" when none was recorded (a removal that never touched the line)."""
    text = _reset_sentence(code, why, status, ended, changed)
    return f"{text} {line_words(line, '', changed)}" if line == "not_cleared" else text


def _reset_sentence(code: str, why: str, status: Optional[int], ended: str, changed: Optional[bool]) -> str:
    """The sentence for what happened to the phone's memory (Connor, 2026-12-20: honest, never "reset" without GDMS's word). `code`: `reset` (GDMS says the task finished:
    status 3, and only that), `requested` (asked, and GDMS did not confirm it: `why` offline or unconfirmed, `status` the last one read, `ended` how the wait ended), or
    `not_reset` (`why`: refused, gone, not_enrolled, skipped). `changed`: whether the phone's password was changed (True: it cannot register, say so; False: it can, so
    the phone has to be reset by hand; None: say nothing about it, as the operator's reset probe does, which changes no password)."""
    if code == "reset":
        return "The phone was reset (GDMS confirmed)."
    if code == "requested":
        if not ended:       # asked and not waited out (yet): the wait is under way, or a removal stopped before it. How it ends is not known, so nothing is claimed
            seen = f" (the last status GDMS showed was {status})" if status is not None else ""
            return f"A factory reset was asked for and GDMS has not finished it yet{seen}." + (" The phone's password is already changed, so it cannot register." if changed else "")
        if ended in ("restarting", "untracked"):
            what = ("GDMS did not say which task it made, so PhotonVox could not follow the reset"
                    + (" (the phone did restart, as a reset makes it)." if ended == "restarting" else " (it saw nothing change)."))
        elif ended == "skipped":
            what = "The phone was offline when the reset was asked for, and the operator chose not to wait for it, so GDMS did not confirm it."
        else:
            seen = f"status {status}" if status is not None else "it showed no status"
            what = ("The phone was offline when the reset was asked for. " if why == "offline" else "") + f"GDMS did not confirm the reset ({seen})."
            if ended == "device_gone":
                what += " The phone's device was no longer in GDMS."
        if changed:
            return f"{what} The phone's password was changed so it cannot register; reset it by hand before it goes anywhere else."
        return f"{what} Reset it by hand before it goes anywhere else." if changed is False else what
    reasons = {"refused": "GDMS would not take the request",
               "gone": "GDMS no longer had the phone",
               "adopted": "this phone was adopted as it was set up, and PhotonVox never resets it",
               "not_enrolled": "PhotonVox did not add this phone, so it never resets it",
               "safety_user": "this is a safety line, and PhotonVox never resets it",
               "skipped": "the operator chose not to reset it"}
    return f"The phone was not reset: {reasons.get(why, 'GDMS could not do it')}. It keeps its settings until someone resets it by hand."


def _kept(reset: str, line: str = "") -> str:
    """The end of every sentence where the password was not changed (shared, original, account_not_ours): a phone that holds a live password is only safe once
    someone resets it by hand (the reset's own sentence says so when GDMS did not confirm it). A finished reset (`reset`) settles it when the phone's line was cleared in GDMS
    first (`line` `cleared`: the phone came back from the reset with no account to load, proven on a real phone 2026-12-21; this touches only this phone's line, never the
    extension's other phones or the account). Without that (`line` `not_cleared`, or a result written before the line was cleared: ""), the device was still in GDMS, with its
    line, when the phone restarted, so the phone may have loaded its settings again."""
    if reset == "reset":
        if line == "cleared":
            return "The phone was reset after its line was cleared in GDMS, so it should hold no password."
        return "The phone was reset, but it may have loaded its settings again before it was removed. Reset it by hand to be sure."
    return "The removed phone may still hold the password."


def _account_words(account: str) -> str:
    """What is added to "Its password no longer works." about the extension's GDMS account (Connor, 2026-12-17: the user is dissociated from it after a removal, and
    the new password goes into GDMS only with a new phone)."""
    if account == "deleted":
        return " Its Grandstream account was deleted; a new phone for this user gets a new one."
    if account == "in_use":
        return " Another phone was added for this user meanwhile, so its Grandstream account was kept for that phone."
    if account == "kept":
        return " Grandstream would not delete the extension's account, so it still holds the old password, which no longer works. Ask Photon to delete it."
    if account == "unrecorded":
        return (" PhotonVox had lost its record of the extension's Grandstream account, so it did not delete it: it still holds the old password, which no longer works. "
                "Ask Photon to delete it.")
    return ""


def credential_words(code: str, others: int = 0, reset: str = "", account: str = "", line: str = "") -> str:
    """The sentence for what happened to the password the phone holds. `reset`: the reset's code (`reset_words`), which changes what is said where the password
    stays. `account`: what became of the extension's GDMS account after a new password (`retire.account`: deleted, none, in_use, kept, unrecorded; "" when not recorded yet,
    or in a result written before the account was deleted). `line`: the phone's line step's code (`line_words`), which changes what a finished reset says where the password stays."""
    if code == "rotated":
        return "Its password no longer works." + _account_words(account)
    if code == "user_removed":
        return "Its password no longer works: the user's extension was removed."
    if code == "none":
        return "The phone had no extension, so there was no password to change."
    if code == "shared":
        n = f"{others} other phone{'' if others == 1 else 's'}"
        return f"This extension is shared with {n}, so its password was not changed. {_kept(reset, line)}"
    if code == "original":
        return f"This extension was there before PhotonVox managed the phone system, so its password was not changed. {_kept(reset, line)}"
    if code == "account_not_ours":
        return f"GDMS had this extension's account before PhotonVox, so its password was not changed. {_kept(reset, line)}"
    if code == "adopted":
        return "This phone was adopted as it was set up, so PhotonVox never changes its password."
    if code == "safety_user":
        return "This is a safety line, so PhotonVox never changes its password."
    return "PhotonVox did not add this phone, so its password was not changed."


def removal_effects(l: Leaving, account: str = "") -> Dict[str, object]:
    """What removing this phone will do, before it is asked for (the Remove dialog and the card say it): whether a reset is requested, the password's fate, and
    `account`: "delete" when the extension's GDMS account (the record's `origin` is `account`: "created", "existing" or "" for none recorded) is PhotonVox's and is
    deleted with the new password, "" otherwise (nothing in GDMS changes, or no account of ours is recorded)."""
    plan = with_account(credential_plan(l), account)
    return {"reset": leaving_refusal(l) is None, "password": plan, "others": l.others, "account": "delete" if plan == "rotate" and account == "created" else ""}
