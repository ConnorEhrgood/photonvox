"""The FusionPBX adapter's builder: an engine plan (app/compiler) in, the FusionPBX rows that run it out. CRITICAL module (100% branch coverage).

Pure and deterministic: no database, no clock. Every row carries the phone system's `domain_uuid` (FusionPBX has no row-level security; this is
the scoping), and every id is derived from the phone system's own id and the object's key, so a republish addresses the same rows. The writer
(app/engine/writer.py) applies a build in one transaction; vox-agent then clears the cache entries it lists.

Rows and XML copy what FusionPBX 5.5.12's own pages write (docs/SPIKES.md §1), with these deliberate differences:
- call classes are matched anchored (`(^|:)national(:|$)`), since the pages' bare name would also match `international`;
- the emergency route takes the extension's emergency caller ID (as FusionPBX does only for the exact 911 pattern);
- the block route (decision 29) rejects with CALL_REJECTED and records its category in the call record (`photonvox_blocked`);
- one `call_direction-outbound` dial plan per domain, not one per route;
- dial plans are written as XML (what FreeSWITCH reads), with detail rows only where FusionPBX's editor would regenerate the XML from them
  (outbound routes, inbound numbers, time conditions) so a re-save in FusionPBX's screens does not erase them;
- an extension's dial string is FusionPBX's default (none) unless its user's calls ring in the PhotonVox app only (docs/A1-PLAN.md D10), and is
  never written on a domain taken over in place (D11).
Secrets (SIP passwords, voicemail PINs) are not built here: the writer keeps the engine's value or generates one on first write.
Every free text a row gets goes through `plain` (app/document/names.py): FreeSWITCH would run `${...}` in it.
"""
from __future__ import annotations

import hashlib
import json
import re
import uuid
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple
from xml.sax.saxutils import quoteattr

from app import speech
from app.compiler.classes import HABIT_PREFIXES
from app.document.names import plain

OUTBOUND_APP = "8c914ec3-9fc0-8ab5-4cda-6c9288bdc9a3"
INBOUND_APP = "c03b422e-13a8-bd1b-e42b-b6b9b4d27ce4"
TIME_APP = "4b821450-926b-175a-af93-a03c441818b1"
RING_GROUP_APP = "1d61fb65-1eec-bc73-a6ee-a6203b4fe6f2"
IVR_APP = "a5788e9b-58bc-bd1b-df59-fff5d51253ab"
# Menu timing (Connor, 2026-12-21). FreeSWITCH's IVR plays the greeting and waits MENU_KEY_WAIT_MS for a key; on each silence it counts a timeout
# and plays again, and on each key that matches nothing it counts a failure. A count that reaches max-timeouts (or max-failures) runs the menu's
# exit action, so MENU_TRIES = 3 gives three plays in all (two repeats), then the timeout action. (From mod_ivr's `++count >= max`; confirmed
# on a real call by Connor, 2026-12-22.)
# The short greeting (what FreeSWITCH plays on the repeats) is the long one's file, so each play is the whole greeting.
MENU_KEY_WAIT_MS = 8000
MENU_TRIES = 3
# FusionPBX's standard per-domain dial plans that let one phone reach into another's calls (switched off unless the document says otherwise).
FEATURE_APPS = {"eavesdrop": ("e944af7e-8fcc-429b-a32f-0dcdce1585d8",),
                "intercept": ("2b7b2f82-edfe-4339-8cc5-7d0cf36e1e68", "15332e83-12f5-44d3-8472-633736eb4b9b")}
CONTINUE_ON_FAIL = "1,2,3,6,18,21,27,28,31,34,38,41,42,44,58,88,111,403,501,602,607,809"
# The second way out for 911 (docs/911-SECOND-WAY-OUT.md; read in FreeSWITCH 1.11.1's and 1.11.5's source, and tried on both). Until the first carrier has
# sent sound or answered, whatever ends its attempt moves the call on (`continue_on_fail=true`): then nobody can be on the line. Not a list of causes: a
# carrier may give a reason of its own with any status (`Reason: Q.850;cause=47` with a 503), FreeSWITCH then goes by that one, and a cause missing from a list
# would end a 911 call with nobody. FreeSWITCH can't tell "forbidden" (403) from "declined" (603) either; neither is a 911 center saying no.
# After sound the caller may have talked with the center (some 911 trunks never say "answered"), so a call that is hung up then is over. Only what says that the
# network failed or refused still moves it on: these, by name (FreeSWITCH changed the numbers of some in 1.11), and 47, which FreeSWITCH has no name for.
# Not among them: hung up (Q.850 16, 31; 480, 487), no answer.
AFTER_SOUND = ("PROGRESS_TIMEOUT", "NORMAL_TEMPORARY_FAILURE", "NETWORK_OUT_OF_ORDER", "DESTINATION_OUT_OF_ORDER", "RECOVERY_ON_TIMER_EXPIRE", "SERVICE_UNAVAILABLE",
               "SERVICE_NOT_IMPLEMENTED", "INTERWORKING", "PROTOCOL_ERROR", "NORMAL_CIRCUIT_CONGESTION", "SWITCH_CONGESTION", "REQUESTED_CHAN_UNAVAIL", "47",
               "NO_ROUTE_DESTINATION", "NO_ROUTE_TRANSIT_NET", "UNALLOCATED_NUMBER", "NUMBER_CHANGED", "INVALID_NUMBER_FORMAT", "EXCHANGE_ROUTING_ERROR",
               "INCOMPATIBLE_DESTINATION", "USER_BUSY", "CALL_REJECTED", "UNWANTED", "BEARERCAPABILITY_NOTAUTH", "BEARERCAPABILITY_NOTAVAIL")
# FreeSWITCH runs this on the first carrier's leg when its sound begins: from then on the caller's own channel goes on for those causes alone. (PROGRESS_TIMEOUT
# among them: sound that crosses with our giving up must not end the call with neither carrier.)
HEARD = "api_on_media"
HEARD_DATA = "uuid_setvar ${uuid} continue_on_fail " + ",".join(AFTER_SOUND)
NO_DETOUR = "outbound_redirect_fatal"      # a first carrier that answers "ask over there" (302) has not taken the call: FreeSWITCH would call that address instead
RING_S = 300                    # how long a 911 center may ring before FreeSWITCH gives up on it (its own limit is 60 seconds: a center with a queue takes longer)
LAST_SILENT_S = 60              # how long the second carrier may say nothing at all: nothing comes after it
HANGUP = "photonvox-hangup"     # where "unreachable: none" forwards: a one-line dial plan that hangs up

# FusionPBX's route orders run 100–300 (after its standard dial plans, before call forwarding's loop guard).
ORDER = {"synthetic": 1, "door": 2, "emergency_backup": 99, "emergency": 100, "block": 105, "service": 110, "information": 115, "directory": 116, "national": 120, "toll_free": 130, "international": 140, "group": 101, "menu": 101, "page": 101,
         "hangup": 102, "hours": 300, "inbound": 100}
# Tables, parents before children: the writer inserts in this order and deletes in reverse.
AUDIT = ("insert_date", "insert_user", "update_date", "update_user")     # FusionPBX's own bookkeeping columns: never written by PhotonVox
def norm(v: Any) -> Any:
    """Values compared the same however they were read (numbers as text, JSON text parsed): as app/engine/compare.py's norm."""
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return str(v)
    if isinstance(v, str) and v[:1] in "[{":
        try:
            return json.loads(v)
        except ValueError:
            return v
    if isinstance(v, str) and v in ("true", "false", "t", "f"):       # FusionPBX keeps some switches as text: "true" is the True PhotonVox builds
        return v in ("true", "t")
    return v


# What the protections version writes on every adopted extension, whatever else stays as it was: its call classes, and what its 911 calls show.
PROTECTED = {"v_extensions": ("toll_allow", "emergency_caller_id_number")}
# What phone users and FusionPBX change on an adopted row after the takeover (feature codes *72/*73, *78/*79, follow-me, a chosen greeting), and
# that PhotonVox never generates: left out of what is written and compared for adopted rows, so a publish of anything else never puts back the
# adoption day's value (audit VOX-B-4). A row PhotonVox builds itself never names these columns at all.
USER_STATE = {"v_extensions": frozenset({"forward_all_enabled", "forward_all_destination", "forward_busy_enabled", "forward_busy_destination",
                                         "forward_no_answer_enabled", "forward_no_answer_destination", "follow_me_enabled", "follow_me_uuid",
                                         "follow_me_destinations", "do_not_disturb"}),
              "v_voicemails": frozenset({"greeting_id"})}
# The columns call handling writes on an extension (docs/CALL-HANDLING-PLAN.md): a plan's `calls` key names them, and only then. A phone user's own
# settings (forward all, follow-me, Do Not Disturb) are never among them. What a column holds when nothing names it (a put-back on a row PhotonVox built).
CALL_KINDS = {"no_answer": ("forward_no_answer_enabled", "forward_no_answer_destination"),
              "busy": ("forward_busy_enabled", "forward_busy_destination"),
              "offline": ("forward_user_not_registered_enabled", "forward_user_not_registered_destination")}
NEUTRAL = {"call_timeout": 30, **{c: None for cols in CALL_KINDS.values() for c in cols}}
# Where a forward goes: only these shapes, built from the document's own keys (a person's extension, their box or a shared one, a ring group, a menu,
# the hang-up plan). Never a number typed by anyone, so 911 and 933 can never be a destination (an extension starts 1 to 8).
FORWARD = re.compile(r"^(?:[1-8][0-9]{1,4}|\*99[0-9]{2,5}|group-[a-z0-9][a-z0-9_-]{0,39}|menu-[a-z0-9][a-z0-9_-]{0,39}|" + re.escape("photonvox-hangup") + r")$")


# What a taken-over domain's own ring group or menu is dialed as (its extension on the engine, whatever the hand-built domain calls it): digits, never an
# emergency or service number or one dialed after an outside-line digit.
LIVE_EXTENSION = re.compile(r"^[0-9]{2,6}$")
SERVICE = frozenset(p + c for p in ("", "8", "9") for c in ("211", "311", "411", "511", "611", "711", "811", "911", "933", "988"))


def check_forward(number: str, live: bool = False) -> str:
    """The only destinations a call rule's forward may name (the C1 rule, as `check_dial_string`): one of the six shapes above; with `live`, also the
    extension a taken-over domain's own ring group or menu has (read from the adoption, never typed). A service number (SERVICE, also after an 8 or a 9) never is."""
    if number in SERVICE or not (FORWARD.fullmatch(number) or (live and LIVE_EXTENSION.fullmatch(number))):      # never a service number (911, 933, 8911...), in any mode
        raise ValueError(f"not a destination a call rule may forward to: {number!r}")
    return number


TABLES = ("v_extensions", "v_voicemails", "v_ring_groups", "v_ring_group_destinations", "v_ivr_menus", "v_ivr_menu_options", "v_dialplans",
          "v_dialplan_details", "v_destinations")
KEYS = {"v_extensions": "extension_uuid", "v_voicemails": "voicemail_uuid", "v_ring_groups": "ring_group_uuid",
        "v_ring_group_destinations": "ring_group_destination_uuid", "v_ivr_menus": "ivr_menu_uuid", "v_ivr_menu_options": "ivr_menu_option_uuid",
        "v_dialplans": "dialplan_uuid", "v_dialplan_details": "dialplan_detail_uuid", "v_destinations": "destination_uuid"}
# US federal holidays as FreeSWITCH time conditions (a Monday-holiday is "the nth Monday": mday range plus wday 2). Fixed dates are not moved
# to a weekday (FusionPBX's presets do not either).
US_FEDERAL = (
    ("new-year", {"mon": "1", "mday": "1"}), ("mlk", {"mon": "1", "mday": "15-21", "wday": "2"}),
    ("presidents", {"mon": "2", "mday": "15-21", "wday": "2"}), ("memorial", {"mon": "5", "mday": "25-31", "wday": "2"}),
    ("juneteenth", {"mon": "6", "mday": "19"}), ("independence", {"mon": "7", "mday": "4"}), ("labor", {"mon": "9", "mday": "1-7", "wday": "2"}),
    ("columbus", {"mon": "10", "mday": "8-14", "wday": "2"}), ("veterans", {"mon": "11", "mday": "11"}),
    ("thanksgiving", {"mon": "11", "mday": "22-28", "wday": "5"}), ("christmas", {"mon": "12", "mday": "25"}),
)
WDAY = {"sun": 1, "mon": 2, "tue": 3, "wed": 4, "thu": 5, "fri": 6, "sat": 7}


# Where calls ring (docs/A1-PLAN.md D10, §9.3). FusionPBX 5.5.12 dials an extension with its row's `dial_string` verbatim when it is not empty,
# else with the default setting `domain/dial_string` (read on staging: docs/SPIKES.md §2e), whose `*/` reaches the extension's contacts on
# every sofia profile: desk phones and apps ring together. "App only" is that default with the contact part limited to the `apps` profile,
# where only vox-gateway registers. The variables are FreeSWITCH's, expanded when the extension is dialed, so the string is the same for every
# extension. Every other user's row holds NULL, as every row on staging does (none holds ''), so publishing this changes no existing row.
DEFAULT_DIAL_STRING = ("{sip_invite_domain=${domain_name},leg_timeout=${call_timeout},presence_id=${dialed_user}@${dialed_domain}}"
                       "${sofia_contact(*/${dialed_user}@${dialed_domain})}")
APP_DIAL_STRING = ("{sip_invite_domain=${domain_name},leg_timeout=${call_timeout},presence_id=${dialed_user}@${dialed_domain}}"
                   "${sofia_contact(apps/${dialed_user}@${dialed_domain})}")


def check_dial_string(value: Optional[str]) -> None:
    """The only dial strings PhotonVox writes: none (FusionPBX's default) or the app-only one, exactly. A dial string is FreeSWITCH's own
    language (a bridge to anywhere, a variable that runs a command), so nothing else ever reaches the engine (the C1 rule, as `check_xml`)."""
    if value is not None and value != APP_DIAL_STRING:
        raise ValueError("an extension's dial string is FusionPBX's default (none) or the app-only one, never anything else")


class Secret(str):
    """A column the writer fills: the engine's current value if the row exists, else a new one of this kind ("sip" or "pin")."""


@dataclass(frozen=True)
class Target:
    """Where a phone system goes: its FusionPBX domain, the instance's gateways by upstream key, and the phone system's id (the namespace of
    every row id)."""
    phone_system_id: str
    domain_uuid: str
    gateways: Mapping[str, str]          # upstream key -> v_gateways.gateway_uuid
    speech: bool = False                 # greetings were spoken and put on the engine (app/speech): menus name their files
    adoption: Optional["Adoption"] = None   # a hand-built domain taken over in place (decision 32)
    # What the previous publish wrote in the columns call handling manages: "table:id" -> {column: the value written}. A column that was managed and is
    # no longer named goes back to what it was (the adoption day's value on an adopted row), unless someone changed it by hand meanwhile.
    managed: Mapping[str, Mapping[str, Any]] = field(default_factory=dict)


@dataclass(frozen=True)
class Adoption:
    """What the takeover importer (app/engine/importer.py) found, for a domain taken over in place (ARCHITECTURE §17.4):
    `objects`: builder object key ("extension:100", "inbound:+1…", "ivr:main") -> the live rows (table, id) that make it up;
    `rows`: "table:id" -> the live row; `ids`: builder name -> the live id it keeps; `meanings`: object key -> its meaning when adopted.
    While an object's meaning is unchanged the builder emits exactly its live rows, so a publish changes nothing; when it changes, the object is
    regenerated with the same ids, over its live columns. Outside calls, 911 and blocking stay the engine's own: no routes are generated."""
    objects: Mapping[str, Any]
    rows: Mapping[str, Mapping[str, Any]]
    ids: Mapping[str, str]
    meanings: Mapping[str, str]
    # The rows a fresh build of the adopted document gave ("table:id" -> row): when an object changes later, only the columns whose value the
    # document now gives differently are written; every other column keeps what is on the engine (hold music, a ring time the document has
    # no word for).
    fresh: Mapping[str, Mapping[str, Any]] = field(default_factory=dict)
    # Hand-built dial plans PhotonVox manages from the protections on (ARCHITECTURE §17 stage 5): switched off in a protected version (the plan's
    # `protected`, from the document), and back on exactly as they were in one without, so an undo is a real undo. Never deleted.
    retire: Sequence[str] = ()                                           # v_dialplans ids
    retired_rows: Mapping[str, Mapping[str, Any]] = field(default_factory=dict)   # "table:id" -> the row as it was (the dial plans and their details)
    # Hand-built dial plans PhotonVox manages exactly as they are (`manage import-routes-apply`; HUEPC's Emergency-911 since 2026-12-12): each
    # dial plan and its details, every column as read from the engine then. Emitted in every build, whatever the version (an undo to an
    # earlier version never drops, so never deletes, them), so a publish puts back a row that was changed or removed, and the drift check
    # compares them like any row PhotonVox writes. Never generated, never checked against PhotonVox's own dial plan rules (check_xml):
    # they are the engine's own rows, kept byte for byte.
    kept: Mapping[str, Mapping[str, Any]] = field(default_factory=dict)  # "table:id" -> the row


@dataclass
class Build:
    rows: Dict[str, List[Dict[str, Any]]] = field(default_factory=lambda: {t: [] for t in TABLES})
    secrets: Dict[Tuple[str, str], str] = field(default_factory=dict)   # (table, uuid) -> column holding a Secret
    meanings: Dict[str, str] = field(default_factory=dict)              # object key -> what it means (a hash of its part of the plan)
    adopted: List[str] = field(default_factory=list)                    # objects emitted exactly as they are on the engine
    row_cache: Dict[Tuple[str, str], List[str]] = field(default_factory=dict)   # (table, uuid) -> its object's cache entries, for a row rewritten alone
    features: Dict[str, bool] = field(default_factory=dict)             # standard dial plan app_uuid -> enabled
    cache: List[str] = field(default_factory=list)                      # /var/cache/fusionpbx file names to delete
    managed: Dict[Tuple[str, str], Dict[str, Any]] = field(default_factory=dict)       # (table, uuid) -> the call-handling columns this build names, as written
    # (table, uuid) -> {column: the value the previous publish wrote} for managed columns this build no longer names: they are put back, and only where
    # the engine still holds what was written (the writer; a hand edit meanwhile is left alone)
    conditional: Dict[Tuple[str, str], Dict[str, Any]] = field(default_factory=dict)

    def manifest(self) -> List[Dict[str, Any]]:
        """What was written, for PhotonVox's engine_object records: table, id and a hash of the columns (secrets excluded), sorted."""
        out = []
        for table in TABLES:
            for r in self.rows[table]:
                out.append({"table": table, "uuid": r[KEYS[table]], "hash": row_hash(r),
                            **({"managed": dict(self.managed[(table, r[KEYS[table]])])} if self.managed.get((table, r[KEYS[table]])) else {})})
        return sorted(out, key=lambda m: (TABLES.index(m["table"]), m["uuid"]))


def row_hash(r: Mapping[str, Any]) -> str:
    """A built row's fingerprint, as the manifest keeps it."""
    return hashlib.sha256(json.dumps({k: v for k, v in r.items() if not isinstance(v, Secret)}, sort_keys=True, default=str).encode()).hexdigest()


def build(plan: Mapping[str, Any], target: Target) -> Build:
    return _Builder(plan, target).run()


def checks(plan: Mapping[str, Any], target: Target) -> List[Dict[str, Any]]:
    """The post-publish check (ARCHITECTURE §5): one synthetic call per inbound number (it must reach its outcome; a time condition either of
    its two), plus one premium number, which the block route must refuse. Each lists what the call may find, in the agent's words
    (app/engine/agent.py); anything else fails. **No call is ever placed to 911, 933 or 9911, not even a synthetic one** (operator's rule,
    2026-11-14): the emergency route is verified by reading what was built (`emergency_read`)."""
    b = _Builder(plan, target)
    hours = {tc["key"]: tc for tc in plan["time_conditions"]}
    # Where each number sends a call, as built (an adopted number keeps its live destination, which may name its menu or a person by extension).
    built = {r["destination_number"][-10:]: r["destination_data"] for r in _Builder(plan, target).run().rows["v_destinations"]}
    out: List[Dict[str, Any]] = []
    for n in plan["inbound"]:
        kind, _, key = n["to"].partition(":")
        dests = [hours[key]["open"], hours[key]["closed"]] if kind == "time_condition" else [n["to"]]
        expect = sorted({"reached " + b.transfer(d)[1].split(" ")[0] for d in dests})      # a number's outcomes are never "hang up"
        first = built[n["number"][-10:]].split(" ")[0]
        if kind != "time_condition" and not first.startswith("hours-"):
            expect = ["reached " + first]
        # Dialed as the ten digits, the form carriers send and every inbound route takes (a hand-built one may take nothing else).
        out.append({"kind": "inbound", "number": n["number"], "dial": n["number"][-10:], "expect": expect})
    block = next(r for r in plan["outbound_routes"] if r["key"] == "block")
    if any(c["category"] == "premium" for c in block["categories"]):
        out.append({"kind": "route", "number": "19005550100", "expect": ["blocked premium"]})
    return out


def answers(xml: str, number: str) -> bool:
    """Whether a dial plan would take a call to `number`, from its destination conditions alone: every one that must hold does (or, with
    only break="on-true" ones, one of them does). Any other condition is taken to hold, so this errs toward taking the call. A dial plan
    that continues, or has no destination condition, takes no call."""
    ext = ET.fromstring(xml)
    if ext.get("continue") in ("true", "1"):
        return False
    conds = [c for c in ext.findall("condition") if c.get("field") == "destination_number"]
    must = [c for c in conds if c.get("break", "on-false") == "on-false"]
    if must:
        return all(_matches(c.get("expression") or "", number) for c in must)
    return any(_matches(c.get("expression") or "", number) for c in conds)


def _matches(expression: str, number: str) -> bool:
    """re.search, but an expression Python cannot read (PCRE's \\Q…\\E, which FreeSWITCH reads) is taken to match: errs toward taking."""
    try:
        return re.search(expression, number) is not None
    except re.error:
        return True


def emergency_numbers(plan: Mapping[str, Any]) -> List[str]:
    """911 and 933 alone and behind each digit people dial for an outside line (8 and 9), whether or not the site uses one: the forms the
    emergency route takes at every site."""
    return [p + code for p in dict.fromkeys(["", *HABIT_PREFIXES, *plan["outside_prefixes"]]) for code in ("911", "933")]


def kept_before_emergency(kept: Mapping[str, Mapping[str, Any]], numbers: Sequence[str], before: int = ORDER["emergency"]) -> List[Tuple[str, Any, str]]:
    """Kept hand-built dial plans (Adoption.kept) that are enabled, ordered before the emergency route (`before`), and take one of these numbers by
    their destination conditions: (name, order, number). One of them takes that call on any transfer within the domain (redial *870, *67,
    a speed dial, a blind transfer), whatever it tests besides: on the first hunt FusionPBX's ${user_exists} is still empty before order
    10, on a re-hunt it holds the last number's value (docs/ENGINE.md, "What actually carries 911 on HUEPC")."""
    out: List[Tuple[str, Any, str]] = []
    for k, r in sorted(kept.items()):
        if not k.startswith("v_dialplans:") or str(r.get("dialplan_enabled")).lower() not in ("true", "t", "1"):
            continue
        if int(r.get("dialplan_order") or 0) >= before:
            continue
        try:
            took = [n for n in numbers if answers(r.get("dialplan_xml") or "", n)]
        except ET.ParseError:
            took = list(numbers)                    # unreadable: taken to take them (errs toward flagging)
        out += [(str(r.get("dialplan_name")), r.get("dialplan_order"), n) for n in took]
    return out


def taken_by(routes: Sequence[Mapping[str, Any]], digits: str) -> Optional[str]:
    """Which of the plan's outbound routes takes these digits, in the order FreeSWITCH tries them: its key, "block <category>" when the block
    route rejects them (an exception gate lets them past it), None when no route does."""
    for r in sorted(routes, key=lambda r: ORDER.get(r["key"], ORDER["international"])):
        if r.get("reject"):
            if r.get("except") and re.search(r["except"], digits):
                continue
            hit = next((c["category"] for c in r["categories"] if re.search(c["pattern"], digits)), None)
            if hit:
                return f"block {hit}"
        elif re.search(r["pattern"], digits):
            return str(r["key"])
    return None


def emergency_read(plan: Mapping[str, Any], target: Target) -> List[Dict[str, Any]]:
    """The emergency route, verified by reading the plan as built, never by calling: 911 and 933, alone and behind an 8 or a 9 at every site
    (emergency_numbers), are matched first by the emergency route (it is ordered before every other route), which sends the number dialed
    through the instance's 911 upstream and never hides the caller's number; and no blocked category matches them. One result per number, in
    the checks' shape (kind "emergency, read"). And a kept hand-built dial plan ordered before the emergency route that takes an emergency
    number is a failed result of its own: it carries that call on a transfer within the domain, with its own caller ID
    (kept_before_emergency)."""
    routes = plan["outbound_routes"]
    emergency = next(r for r in routes if r["key"] == "emergency")
    gws = [target.gateways.get(g) for g in emergency["gateways"]]
    first = min(routes, key=lambda r: ORDER.get(r["key"], ORDER["international"]))
    blocked = [c["pattern"] for r in routes if r.get("reject") for c in r["categories"]]
    out: List[Dict[str, Any]] = []
    for n in emergency_numbers(plan):
        code, took = n[-3:], taken_by(routes, n)
        m = re.search(emergency["pattern"], n)
        ok = (took == "emergency" and first is emergency and m is not None and m.group(1) == code and all(gws) and bool(emergency.get("clear_privacy"))
              and not any(re.search(b, n) for b in blocked))
        got = f"emergency {','.join(map(str, gws))} {m.group(1)}" if m else f"route {took}" if took else None
        out.append({"kind": "emergency, read", "number": n, "expect": [f"emergency {','.join(map(str, gws))} {code}"],
                    "got": got if emergency.get("clear_privacy") else f"{got}, and the caller's number can be hidden", "ok": ok})
    backups = plan.get("emergency_backups", [])
    for r in backups:
        out += [_backup_read(r, n, emergency, blocked, target) for n in emergency_numbers(plan)]
    kept = target.adoption.kept if target.adoption else {}
    for name, order, n in kept_before_emergency(kept, emergency_numbers(plan), ORDER["emergency_backup" if backups else "emergency"]):
        out.append({"kind": "emergency, read", "number": n, "expect": ["only the emergency route"],
                    "got": f"kept dial plan {name} (order {order}) before it, on a transfer", "ok": False})
    return out


def _backup_read(r: Mapping[str, Any], n: str, emergency: Mapping[str, Any], blocked: Sequence[str], target: Target) -> Dict[str, Any]:
    """One number dialed on phones with a second way out, read in the plan as `emergency_read` reads the others: taken as the emergency route takes it,
    through two gateways this engine has, each showing a number of its own, one of the two being what these phones showed all along."""
    code, m = n[-3:], re.search(r["pattern"], n)
    legs = [(target.gateways.get(leg["gateway"]), leg["caller_id"]) for leg in r["legs"]]
    said = " then ".join(f"{g} as {cid}" for g, cid in legs)
    ok = (m is not None and m.group(1) == code and r["pattern"] == emergency["pattern"] and len(legs) == 2 and all(g for g, _ in legs) and legs[0][0] != legs[1][0]
          and legs[0][1] != legs[1][1] and r["for"] in (legs[0][1], legs[1][1]) and r["answer_within_s"] > 0 and bool(r.get("clear_privacy"))
          and not any(re.search(b, n) for b in blocked))
    return {"kind": "emergency, second way read", "number": n, "expect": [f"two carriers, each with its own number, for phones that show {r['for']}"],
            "got": f"{said}, {m.group(1)}" if m else None, "ok": ok}


class _Builder:
    def __init__(self, plan: Mapping[str, Any], target: Target) -> None:
        self.p, self.t, self.b = plan, target, Build()
        self.domain = plan["domain"]
        self.ns = uuid.UUID(target.phone_system_id)
        # A shared box's voicemail id is the number the document stores for it (9901 and up; extensions start 1-8, so they never collide).
        self.box_id = {x["key"]: str(x["number"]) for x in plan["voicemail_boxes"]}
        self.a = target.adoption
        self.obj: Optional[str] = None                     # the object being built: its rows and cache entries are recorded under it
        self.obj_rows: Dict[str, List[Tuple[str, Dict[str, Any]]]] = {}
        self.obj_cache: Dict[str, List[str]] = {}
        self.explicit: Dict[Tuple[str, str], frozenset] = {}   # (table, id) -> the columns the plan names on purpose: written even when they equal the adoption day's

    # ---- helpers ----
    def uid(self, name: str) -> str:
        if self.a and name in self.a.ids:          # an adopted row keeps its id
            return self.a.ids[name]
        return str(uuid.uuid5(self.ns, name))

    def begin(self, obj: str, fragment: Any) -> None:
        """Start an object: what follows belongs to it; its meaning is its part of the plan."""
        self.obj = obj
        self.b.meanings[obj] = hashlib.sha256(json.dumps(fragment, sort_keys=True, default=str).encode()).hexdigest()

    def cache(self, entry: str) -> None:
        """A cache entry of the object being built (every one belongs to an object; the domain's own entry is added in run)."""
        self.b.cache.append(entry)
        self.obj_cache.setdefault(str(self.obj), []).append(entry)

    def row(self, table: str, **cols: Any) -> Dict[str, Any]:
        cols["domain_uuid"] = self.t.domain_uuid
        self.b.rows[table].append(cols)
        if self.obj:
            self.obj_rows.setdefault(self.obj, []).append((table, cols))
        for k, v in cols.items():
            if isinstance(v, Secret):
                self.b.secrets[(table, cols[KEYS[table]])] = k
        return cols

    def live_number(self, kind: str, key: str) -> Optional[str]:
        """The extension a taken-over domain's own ring group or menu has on the engine (hand-built, so not `group-<key>` or `menu-<key>`), else None."""
        table, column = {"ring_group": ("v_ring_groups", "ring_group_extension"), "ivr": ("v_ivr_menus", "ivr_menu_extension")}[kind]
        for t, uid in (self.a.objects.get(f"{kind}:{key}", ()) if self.a else ()):
            if t == table and self.a.rows.get(f"{t}:{uid}", {}).get(column):
                return str(self.a.rows[f"{t}:{uid}"][column])
        return None

    def number_of(self, kind: str, key: str) -> Tuple[str, bool]:
        """The number a plan destination is dialed as within the domain, and whether it is a taken-over domain's own extension for a ring group or menu.
        An unknown kind gives "" (nothing a forward may name)."""
        if kind == "voicemail_box":
            return (f"*99{self.box_id[key]}" if key in self.box_id else ""), False
        if kind in ("ring_group", "ivr"):
            live = self.live_number(kind, key)
            return live or (f"group-{key}" if kind == "ring_group" else f"menu-{key}"), bool(live)
        return {"extension": key, "voicemail": f"*99{key}", "time_condition": f"hours-{key}"}.get(kind, ""), False

    def transfer(self, dest: str) -> Tuple[str, str]:
        """An engine destination from the plan as a FusionPBX (application, data) pair."""
        kind, _, key = dest.partition(":")
        if kind == "hangup":
            return "hangup", "NORMAL_CLEARING"
        if kind == "voicemail_box":
            number = f"*99{self.box_id[key]}"
        else:
            number = {"extension": key, "voicemail": f"*99{key}", "ring_group": f"group-{key}", "ivr": f"menu-{key}",
                      "time_condition": f"hours-{key}"}[kind]
        return "transfer", f"{number} XML {self.domain}"

    def dialplan(self, key: str, name: str, order: int, app_uuid: Optional[str], body: str, number: Optional[str] = None, context: Optional[str] = None,
                 cont: bool = False, details: Optional[List[Tuple[Any, ...]]] = None) -> str:
        dp = self.uid("dialplan:" + key)
        xml = f'<extension name={quoteattr(name)} continue="{"true" if cont else "false"}" uuid="{dp}">\n{body}</extension>'
        check_xml(xml)
        self.row("v_dialplans", dialplan_uuid=dp, app_uuid=app_uuid, dialplan_context=context or self.domain, dialplan_name=name,
                 dialplan_number=number, dialplan_continue=cont, dialplan_xml=xml, dialplan_order=order, dialplan_enabled=True,
                 dialplan_description="PhotonVox")
        for i, (tag, typ, data, inline, *group) in enumerate(details or []):
            self.row("v_dialplan_details", dialplan_detail_uuid=self.uid(f"detail:{key}:{i}"), dialplan_uuid=dp, dialplan_detail_tag=tag,
                     dialplan_detail_type=typ, dialplan_detail_data=data, dialplan_detail_inline="true" if inline else None,
                     dialplan_detail_group=group[0] if group else 0, dialplan_detail_order=(i + 1) * 10, dialplan_detail_enabled=True)
        return dp

    # ---- the parts ----
    def run(self) -> Build:
        for x in self.p["extensions"]:
            self.begin("extension:" + x["extension"], x)
            self.extension(x)
        for box in self.p["voicemail_boxes"]:
            self.begin("box:" + box["key"], box)
            self.voicemail(self.box_id[box["key"]], box["name"], box.get("email"), f"box:{box['key']}")
        self.obj = None
        if not self.a or self.p.get("protected"):
            # An adopted domain keeps its own outside calls, 911 and blocking (hand-built) until the protections version: none generated before.
            self.direction()
            self.hangup()
            self.synthetic()
            for r in self.p.get("emergency_backups", []):
                self.emergency_backup(r)
            for r in self.p["outbound_routes"]:
                self.block(r) if r.get("reject") else self.route(r)
        elif any(v == "hangup" for x in self.p["extensions"] for v in (x.get("calls") or {}).values()):
            self.hangup()          # a call rule ends calls by forwarding to it: the one dial plan an adopted domain gets before its protections
        for g in self.p["ring_groups"]:
            self.begin("ring_group:" + g["key"], g)
            self.ring_group(g)
        for m in self.p["ivr_menus"]:
            self.begin("ivr:" + m["key"], m)
            self.menu(m)
        for tc in self.p["time_conditions"]:
            self.begin("hours:" + tc["key"], tc)
            self.hours(tc)
        for n in self.p["inbound"]:
            self.begin("inbound:" + n["number"], n)
            self.inbound(n)
        for d in self.p.get("doors", []):
            self.begin("door:" + d["key"], d)
            self.door(d)
        for pg in self.p.get("pages", []):
            self.begin("page:" + pg["key"], pg)
            self.page(pg)
        self.obj = None
        if not self.a:
            for name, enabled in self.p["features"].items():
                for app in FEATURE_APPS[name]:
                    self.b.features[app] = enabled
        self.b.cache.append(f"dialplan.{self.domain}")
        if self.a:
            self.adopt()
        for obj, built in self.obj_rows.items():
            for table, cols in built:
                self.b.row_cache[(table, cols[KEYS[table]])] = sorted(set(self.obj_cache.get(obj, [])))
        if self.a:
            for obj in self.b.adopted:
                for table, uid in self.a.objects[obj]:
                    self.b.row_cache[(table, uid)] = sorted(set(self.obj_cache.get(obj, [])))
        self.b.cache = sorted(set(self.b.cache))
        return self.b

    def adopt(self) -> None:
        """Objects whose meaning is what it was when adopted: their live rows, exactly. Changed or new objects: as built, over the live columns of
        rows that keep their id, writing only the columns whose value the document now gives differently from when it was adopted (what the
        document does not say stays as it was). Protected: the PROTECTED columns as built on every adopted row too. Only the cache entries of
        what changed are cleared."""
        assert self.a
        keep: List[str] = []
        prot = {t: cols for t, cols in PROTECTED.items()} if self.p.get("protected") else {}
        for obj, built in self.obj_rows.items():
            live = self.a.objects.get(obj)
            if live is not None and self.a.meanings.get(obj) == self.b.meanings[obj]:
                by_id = {(t, c[KEYS[t]]): c for t, c in built}
                for table, cols in built:
                    self.b.rows[table].remove(cols)
                for table, uid in live:
                    row = {c: v for c, v in self.a.rows[f"{table}:{uid}"].items() if c not in USER_STATE.get(table, ())}
                    for c in self.b.conditional.get((table, uid), {}):            # a call-handling column no longer named: what it was when adopted
                        row[c] = self.a.rows[f"{table}:{uid}"].get(c, NEUTRAL[c])       # (the object's plan is the adoption's, so the build gives what the adoption day's did)
                    for c in prot.get(table, ()):
                        if (table, uid) in by_id and norm(row.get(c)) != norm(by_id[(table, uid)].get(c)):
                            row[c] = by_id[(table, uid)][c]
                            keep += self.obj_cache.get(obj, [])
                    self.b.rows[table].append(row)
                self.b.adopted.append(obj)
                continue
            for table, cols in built:
                base = self.a.rows.get(f"{table}:{cols[KEYS[table]]}")
                if base:
                    fresh = self.a.fresh.get(f"{table}:{cols[KEYS[table]]}")
                    merged = {k: v for k, v in base.items() if k not in AUDIT and k not in USER_STATE.get(table, ())}
                    key = (table, cols[KEYS[table]])
                    for c, v in cols.items():
                        # An explicit call-handling value always writes, even one the adoption day's build gave too (a ring time of 30 set on purpose).
                        if (fresh is None or c not in fresh or c in prot.get(table, ()) or c in self.explicit.get(key, ()) or norm(fresh[c]) != norm(v)
                                or isinstance(v, Secret)):
                            merged[c] = v
                    for c in self.b.conditional.get(key, {}):                       # no longer named: what it was when adopted
                        if self.put_back(table, key[1], c, cols):
                            merged[c] = base.get(c, NEUTRAL[c])
                    cols.clear()
                    cols.update(merged)
            keep += self.obj_cache.get(obj, [])
        changed = set(self.obj_rows) - set(self.b.adopted)
        for uid in self.a.retire:                  # off while protected, as they were otherwise (their details are left as they are)
            row = {**self.a.retired_rows[f"v_dialplans:{uid}"]}
            row["dialplan_enabled"] = False if self.p.get("protected") else row.get("dialplan_enabled")
            self.b.rows["v_dialplans"].append(row)
        for k in sorted(self.a.kept):              # managed exactly as they are, in every version; a put-back clears the domain's dial plans
            table, uid = k.split(":", 1)
            self.b.rows[table].append({c: v for c, v in self.a.kept[k].items() if c not in AUDIT})
            self.b.row_cache[(table, uid)] = [f"dialplan.{self.domain}"]
        domain_wide = changed or self.p.get("protected") or self.a.retire
        self.b.cache = sorted(set(keep) | ({f"dialplan.{self.domain}"} if domain_wide else set()))
        for table in TABLES:
            self.b.rows[table].sort(key=lambda r: r[KEYS[table]])

    def put_back(self, table: str, uid: str, c: str, built: Optional[Mapping[str, Any]]) -> bool:
        """Whether a call-handling column no longer named goes back to the adoption day's value: not when this very version gives the column a value
        other than the adoption day's build gave it (the site's `unreachable` changed with the rule cleared): that value is written as built."""
        fresh = self.a.fresh.get(f"{table}:{uid}") if self.a else None
        return built is None or fresh is None or c not in fresh or norm(fresh[c]) == norm(built.get(c))

    def extension(self, x: Mapping[str, Any]) -> None:
        ext = x["extension"]
        none = x["unreachable"] == "hangup"
        dial = APP_DIAL_STRING if x.get("ring") == "app" else None
        check_dial_string(dial)
        # Written on every row PhotonVox builds, so a user switched back from "app only" gets the default again (the writer writes only the
        # columns a row names). Never on an adopted domain (D11): it keeps the dial string the engine has, and adopt() would write a column
        # missing from the adoption's fresh rows over a hand-set one.
        ring = {} if self.a else {"dial_string": dial}
        cols: Dict[str, Any] = dict(
            extension_uuid=self.uid("extension:" + ext), extension=ext, password=Secret("sip"), accountcode=self.domain,
            effective_caller_id_name=plain(x["name"]), effective_caller_id_number=ext, outbound_caller_id_name=None,
            outbound_caller_id_number=x["caller_id_number"], emergency_caller_id_name=None,
            emergency_caller_id_number=x["emergency_caller_id_number"], directory_first_name=plain(x["name"]), directory_visible=False,
            directory_exten_visible=False, limit_max="5", limit_destination="!USER_BUSY", user_context=self.domain,
            toll_allow=f"door:{ext}" if x.get("door") else ":".join(x["toll_allow"]), call_timeout=30, call_screen_enabled=False, extension_dialect="us",
            extension_voice="callie", extension_type="default", enabled=True, description="PhotonVox", force_ping=False,
            forward_user_not_registered_enabled=none, forward_user_not_registered_destination=HANGUP if none else None, **ring)
        # Call handling (docs/CALL-HANDLING-PLAN.md): the columns the plan's `calls` names, only those (an unset setting writes nothing, so a
        # hand-set ring time survives), and the ones a previous publish wrote that nothing names now, put back where the engine still holds them.
        calls = x.get("calls") or {}
        named: Dict[str, Any] = {"call_timeout": calls["ring_seconds"]} if "ring_seconds" in calls else {}
        for kind, (enabled, destination) in CALL_KINDS.items():
            if kind in calls:
                named[enabled], named[destination] = True, self.forward_number(calls[kind])
        cols.update(named)
        was = self.t.managed.get(f"v_extensions:{cols['extension_uuid']}", {})
        back = {c: v for c, v in was.items() if c not in named}
        for c in back:
            cols.setdefault(c, NEUTRAL[c])
        self.row("v_extensions", **cols)
        if named:
            self.b.managed[("v_extensions", cols["extension_uuid"])] = named
        if back:
            self.b.conditional[("v_extensions", cols["extension_uuid"])] = back
        self.explicit[("v_extensions", cols["extension_uuid"])] = frozenset(named)
        if not x.get("door"):                       # a door station has no voicemail box at all
            self.voicemail(ext, x["name"], x.get("email"), "extension:" + ext, x.get("voicemail", True))
        self.cache(f"directory.{ext}@{self.domain}")

    def forward_number(self, dest: str) -> str:
        """A call rule's destination from the plan, as the number FusionPBX's forward column holds (built from the document's own keys; `check_forward`)."""
        kind, _, key = dest.partition(":")
        if kind == "hangup":
            return check_forward(HANGUP)
        number, live = self.number_of(kind, key)
        return check_forward(number, live)

    def voicemail(self, box: str, name: str, email: Optional[str], key: str, enabled: bool = True) -> None:
        self.row("v_voicemails", voicemail_uuid=self.uid("voicemail:" + key), voicemail_id=box, voicemail_password=Secret("pin"),
                 voicemail_mail_to=email, voicemail_file="attach" if email else None, voicemail_local_after_email=True, voicemail_enabled=enabled,
                 voicemail_recording_instructions=True, voicemail_recording_options=True, voicemail_description=plain(name))

    def direction(self) -> None:
        body = ('\t<condition field="${user_exists}" expression="false"/>\n\t<condition field="${call_direction}" expression="^$"/>\n'
                '\t<condition field="destination_number" expression="^.+$">\n' + _act("export", "call_direction=outbound", True) + "\t</condition>\n")
        self.dialplan("call-direction", "call_direction-outbound", 22, OUTBOUND_APP, body, cont=True)

    def synthetic(self) -> None:
        """First in the domain: a synthetic inbound call (the post-publish check) stops at the first place its number sends it and logs where,
        so no phone rings. Time conditions are let through, so the check also sees them choose. Real calls never carry the variable."""
        body = ('\t<condition field="${photonvox_synthetic}" expression="^inbound$"/>\n'
                '\t<condition field="destination_number" expression="^(?!hours-)(.+)$">\n'
                + _act("log", "NOTICE PhotonVox-synthetic token=${photonvox_token} reached=$1") + _act("hangup", "NORMAL_CLEARING")
                + "\t</condition>\n")
        self.dialplan("synthetic", "photonvox.synthetic", ORDER["synthetic"], None, body)

    def hangup(self) -> None:
        body = f'\t<condition field="destination_number" expression="^{HANGUP}$">\n' + _act("hangup", "NO_USER_RESPONSE") + "\t</condition>\n"
        self.dialplan("hangup", HANGUP, ORDER["hangup"], None, body)

    def route(self, r: Mapping[str, Any]) -> None:
        key = r["key"]
        # An international route comes after the others, in the plan's order. The information route (211, 511...) and the directory route (411)
        # have an order of their own, so they are not counted: switching either on moves no other route's order, hence changes no other row.
        order = ORDER.get(key) or ORDER["international"] + [x["key"] for x in self.p["outbound_routes"] if x["key"] not in ("information", "directory")].index(key)
        details = [("condition", "${user_exists}", "false", None)]
        conds = '\t<condition field="${user_exists}" expression="false"/>\n'
        if r["requires"]:
            cls = f"(^|:){r['requires']}(:|$)"
            conds += f'\t<condition field="${{toll_allow}}" expression={quoteattr(cls)}/>\n'
            details.append(("condition", "${toll_allow}", cls, None))
        conds += f'\t<condition field="destination_number" expression={quoteattr(r["pattern"])}>\n'
        details.append(("condition", "destination_number", r["pattern"], None))
        cid = "emergency_caller_id" if r["caller_id"] == "emergency_caller_id_number" else "outbound_caller_id"
        actions = [("export", "call_direction=outbound", True), ("unset", "call_timeout", False), ("set", "hangup_after_bridge=true", False),
                   ("set", f"effective_caller_id_name=${{{cid}_name}}", False), ("set", f"effective_caller_id_number=${{{cid}_number}}", False),
                   ("set", "inherit_codec=true", False), ("set", "ignore_display_updates=true", False), ("set", "callee_id_number=$1", False),
                   ("set", f"continue_on_fail={CONTINUE_ON_FAIL}", False),
                   # The number to send is captured here: $1 means the matching condition's capture, and the bridges below sit in another one.
                   ("set", f"photonvox_dial={r['send']}", False)]
        if r.get("clear_privacy"):
            # The emergency route only: undo what FusionPBX's call_privacy (*67 before 911 or 933) set, so the caller ID is never hidden from the
            # carrier on an emergency call. Its privacy(full) sets the caller profile's hide-name and hide-number flags and sip_h_Privacy=id;
            # `privacy no` clears both flags (mod_dptools), the unsets and privacy=no remove the rest. All of it sits before the bridge.
            actions[5:5] = [("unset", "sip_h_Privacy", False), ("unset", "origination_privacy", False), ("set", "privacy=no", False), ("privacy", "no", False)]
        if r.get("sip_cid_type"):
            # A carrier that reads the caller from P-Asserted-Identity (Telnyx, docs/TELNYX.md): only the plan of a route on its gateways says so.
            actions.insert(5, ("set", f"sip_cid_type={r['sip_cid_type']}", False))
        bridges = [f"sofia/gateway/{self.t.gateways[g]}/${{photonvox_dial}}" for g in r["gateways"]]
        gws = ",".join(self.t.gateways[g] for g in r["gateways"])
        # The bridges sit behind a condition every real call passes (the variable is never set on one). The post-publish check's synthetic
        # call sets it, and gets this route's name and gateways in the log instead of a call leaving the engine (ARCHITECTURE §5).
        probe = [("log", f"NOTICE PhotonVox-synthetic token=${{photonvox_token}} route={key} gateways={gws} dial=${{photonvox_dial}}"),
                 ("hangup", "NORMAL_CLEARING")]
        body = (conds + "".join(_act(a, d, i) for a, d, i in actions) + "\t</condition>\n"
                + '\t<condition field="${photonvox_synthetic}" expression="^$">\n' + "".join(_act("bridge", b) for b in bridges)
                + "".join(_act(a, d, anti=True) for a, d in probe) + "\t</condition>\n")
        details += [("action", a, d, i or None) for a, d, i in actions]
        details += ([("condition", "${photonvox_synthetic}", "^$", None, 1)] + [("action", "bridge", b, None, 1) for b in bridges]
                    + [("anti-action", a, d, None, 1) for a, d in probe])
        self.dialplan("route:" + key, f"photonvox.{key}", order, OUTBOUND_APP, body, details=details)

    def emergency_backup(self, r: Mapping[str, Any]) -> None:
        """911 for the phones that show one number (`for`, their emergency caller ID on the engine), with a second way out: the first carrier, and when it
        does not take the call, the second, each shown its own number and neither ever a hidden one. Right before the emergency route, which these calls
        reach too should this one not match (a phone whose caller ID is empty or was changed by hand on the engine).
        The first carrier has `answer_within_s` to say anything (`leg_progress_timeout`: ringing, sound or an answer; "100 Trying", which only says that
        the request arrived, does not count); the second a minute, since nothing comes after it. A center that rings may ring for RING_S. AFTER_SOUND says
        when the call goes on. What it ends with then is the second carrier's own word (`continue_on_fail=false`), and the call record names the gateway
        tried last."""
        first, second = r["legs"]
        conds = [("${user_exists}", "false"), ("${emergency_caller_id_number}", "^" + re.escape(r["for"]) + "$"), ("destination_number", r["pattern"])]
        actions = [("export", "call_direction=outbound", True), ("set", f"call_timeout={RING_S}", False), ("set", "hangup_after_bridge=true", False),
                   ("set", "effective_caller_id_name=${emergency_caller_id_name}", False),
                   ("unset", "sip_h_Privacy", False), ("unset", "origination_privacy", False), ("set", "privacy=no", False), ("privacy", "no", False),
                   ("set", "inherit_codec=true", False), ("set", "ignore_display_updates=true", False), ("set", "callee_id_number=$1", False),
                   ("set", f"photonvox_dial={r['send']}", False)]
        way = lambda leg: [("set", f"effective_caller_id_number={leg['caller_id']}"),              # noqa: E731
                           ("set", f"sip_cid_type={leg['sip_cid_type']}") if leg["sip_cid_type"] else ("unset", "sip_cid_type")]
        out = lambda leg: ("bridge", f"sofia/gateway/{self.t.gateways[leg['gateway']]}/${{photonvox_dial}}")      # noqa: E731
        ways = [*way(first), ("set", "continue_on_fail=true"), ("export", f"nolocal:leg_progress_timeout={r['answer_within_s']}"),
                ("export", f"nolocal:{HEARD}={HEARD_DATA}"), ("export", f"nolocal:{NO_DETOUR}=true"), out(first),
                ("log", f"WARNING PhotonVox-911 domain={self.domain} call=${{uuid}} first=${{originate_disposition}}: going out the second way"),
                ("unset", f"nolocal:{HEARD}"), ("unset", f"nolocal:{NO_DETOUR}"), ("export", f"nolocal:leg_progress_timeout={LAST_SILENT_S}"), ("set", "continue_on_fail=false"), *way(second), out(second)]
        gws = ",".join(self.t.gateways[leg["gateway"]] for leg in r["legs"])
        probe = [("log", f"NOTICE PhotonVox-synthetic token=${{photonvox_token}} route={r['key']} gateways={gws} dial=${{photonvox_dial}}"),
                 ("hangup", "NORMAL_CLEARING")]
        body = ("".join(f"\t<condition field={quoteattr(f)} expression={quoteattr(e)}/>\n" for f, e in conds[:-1])
                + f"\t<condition field={quoteattr(conds[-1][0])} expression={quoteattr(conds[-1][1])}>\n" + "".join(_act(a, d, i) for a, d, i in actions)
                + '\t</condition>\n\t<condition field="${photonvox_synthetic}" expression="^$">\n' + "".join(_act(a, d) for a, d in ways)
                + "".join(_act(a, d, anti=True) for a, d in probe) + "\t</condition>\n")
        details = ([("condition", f, e, None) for f, e in conds] + [("action", a, d, i or None) for a, d, i in actions]
                   + [("condition", "${photonvox_synthetic}", "^$", None, 1)] + [("action", a, d, None, 1) for a, d in ways]
                   + [("anti-action", a, d, None, 1) for a, d in probe])
        self.dialplan("route:" + r["key"], f"photonvox.{r['key']}", ORDER["emergency_backup"], OUTBOUND_APP, body, details=details)

    def block(self, r: Mapping[str, Any]) -> None:
        """One condition per category (the first match names the block), behind an optional exception gate."""
        body = ""
        if r["except"]:
            body += f'\t<condition field="destination_number" expression={quoteattr("^(?!" + r["except"][1:-1] + "$)")}/>\n'
        for c in r["categories"]:
            body += (f'\t<condition field="destination_number" expression={quoteattr(c["pattern"])} break="on-true">\n'
                     + _act("export", f"photonvox_blocked={c['category']}", True)
                     + _act("log", f"WARNING PhotonVox blocked {c['category']} call to ${{destination_number}} from ${{caller_id_number}} "
                            "token=${photonvox_token}")
                     + _act("hangup", "CALL_REJECTED") + "\t</condition>\n")
        self.dialplan("route:block", "photonvox.block", ORDER["block"], OUTBOUND_APP, body)

    def ring_group(self, g: Mapping[str, Any]) -> None:
        key = g["key"]
        rg = self.uid("ring_group:" + key)
        number = f"group-{key}"
        body = (f'\t<condition field="destination_number" expression={_exact(number)}>\n' + _act("ring_ready", "") + _act("set", f"ring_group_uuid={rg}")
                + _act("lua", "app.lua ring_groups") + "\t</condition>\n")
        dp = self.dialplan("ring_group:" + key, f"photonvox.group.{key}", ORDER["group"], RING_GROUP_APP, body, number=number)
        app, data = self.transfer(g["then"])
        # One after another, each phone rings for the time, and the group for as long as that takes (the group's own time limit covers them
        # all: at one phone's time only the first would ever ring).
        total = g["ring_seconds"] * (len(g["members"]) if g["strategy"] == "sequence" else 1)
        self.row("v_ring_groups", ring_group_uuid=rg, ring_group_name=key, ring_group_extension=number, ring_group_call_timeout=total,
                 ring_group_forward_enabled=False, ring_group_strategy=g["strategy"], ring_group_timeout_app=app, ring_group_timeout_data=data,
                 ring_group_call_screen_enabled=False, ring_group_call_forward_enabled=False, ring_group_follow_me_enabled=False,
                 ring_group_context=self.domain, ring_group_enabled=True, ring_group_description="PhotonVox", dialplan_uuid=dp)
        # A member whose calls ring in the app only is written like any other: FusionPBX's ring group dials an extension's contacts on every
        # profile (`sofia_contact */`) and never reads its dial string, so the group rings that member's desk phones too (docs/A1-PLAN.md §9.6,
        # open until L2 proves a fix on staging).
        for m in g["members"]:
            self.row("v_ring_group_destinations", ring_group_destination_uuid=self.uid(f"ring_group:{key}:{m}"), ring_group_uuid=rg,
                     destination_number=m, destination_delay=0, destination_timeout=g["ring_seconds"], destination_enabled=True)

    def menu(self, m: Mapping[str, Any]) -> None:
        key = m["key"]
        menu = self.uid("ivr:" + key)
        number = f"menu-{key}"
        app, data = self.transfer(m["timeout"])
        body = (f'\t<condition field="destination_number" expression={_exact(number)}>\n' + _act("ring_ready", "") + _act("answer", "")
                + _act("sleep", "1000") + _act("set", "hangup_after_bridge=true") + _act("set", f"ivr_menu_uuid={menu}") + _act("ivr", menu)
                + _act(app, data) + "\t</condition>\n")
        dp = self.dialplan("ivr:" + key, f"photonvox.menu.{key}", ORDER["menu"], IVR_APP, body, number=number)
        # The greeting is text in the document, spoken at publish (decision 30) into a file in the domain's recordings, which FusionPBX finds by name.
        if m["greeting"].startswith("recording:"):
            greeting: Optional[str] = m["greeting"][len("recording:"):]        # a recording already in the domain's recordings
        else:
            greeting = speech.file_name(m["greeting"], self.p.get("voice", speech.DEFAULT_VOICE)) if self.t.speech else None
        self.row("v_ivr_menus", ivr_menu_uuid=menu, dialplan_uuid=dp, ivr_menu_name=key, ivr_menu_extension=number, ivr_menu_greet_long=greeting,
                 ivr_menu_greet_short=greeting,
                 ivr_menu_dialect="us", ivr_menu_voice="callie", ivr_menu_confirm_attempts=1, ivr_menu_timeout=MENU_KEY_WAIT_MS,
                 ivr_menu_exit_app=app, ivr_menu_exit_data=data, ivr_menu_inter_digit_timeout=2000, ivr_menu_max_failures=MENU_TRIES,
                 ivr_menu_max_timeouts=MENU_TRIES, ivr_menu_digit_len=1, ivr_menu_direct_dial=False, ivr_menu_ringback="local_stream://default", ivr_menu_context=self.domain,
                 ivr_menu_enabled=True, ivr_menu_description=plain(m["greeting"])[:255])
        for i, (digits, dest) in enumerate(sorted(m["options"].items())):
            oa, od = self.transfer(dest)
            self.row("v_ivr_menu_options", ivr_menu_option_uuid=self.uid(f"ivr:{key}:{digits}"), ivr_menu_uuid=menu, ivr_menu_option_digits=digits,
                     ivr_menu_option_action="menu-exec-app", ivr_menu_option_param=f"{oa} {od}", ivr_menu_option_order=i,
                     ivr_menu_option_enabled=True)
        self.cache(f"configuration.ivr.conf.{menu}")

    def hours(self, tc: Mapping[str, Any]) -> None:
        """Open hours in the site's time zone (FreeSWITCH evaluates time conditions in the `timezone` channel variable, set inline first);
        holidays closed; the first condition that holds decides."""
        key = tc["key"]
        number = f"hours-{key}"
        oa, od = self.transfer(tc["open"])
        ca, cd = self.transfer(tc["closed"])
        body = (f'\t<condition field="destination_number" expression={_exact(number)}>\n' + _act("set", f"timezone={tc['timezone']}", True)
                + "\t</condition>\n")
        details: List[Tuple[str, str, str, Optional[bool]]] = [("condition", "destination_number", f"^{number}$", None),
                                                               ("action", "set", f"timezone={tc['timezone']}", True)]
        if tc["holidays"] == "us-federal":
            for _name, when in US_FEDERAL:
                body += "\t<condition " + " ".join(f'{k}="{v}"' for k, v in when.items()) + ' break="on-true">\n' + _act(ca, cd) + "\t</condition>\n"
        for day, spans in tc["week"].items():
            for span in spans:
                start, end = span.split("-")
                body += (f'\t<condition wday="{WDAY[day]}" time-of-day="{start}-{_before(end)}" break="on-true">\n' + _act(oa, od)
                         + "\t</condition>\n")
        body += f'\t<condition field="destination_number" expression={_exact(number)}>\n' + _act(ca, cd) + "\t</condition>\n"
        self.dialplan("hours:" + key, f"photonvox.hours.{key}", ORDER["hours"], TIME_APP, body, number=number, details=details)

    def door(self, d: Mapping[str, Any]) -> None:
        """A door station's calls: whatever it dials goes to its flow, once (the transfer comes back through the dial plan; the variable set
        here lets it pass the second time), except 911 and 933 with or without an outside-line prefix, which go on to the emergency route.
        Its toll_allow ("door:<extension>", from the directory, which a phone cannot change) is what recognizes it: another phone dialing
        anything never comes here, and the door reaches nothing but its flow and 911. Ordered right after the synthetic check, before any
        hand-built route of an adopted domain. Nothing here touches the call's DTMF: the "#" the person answering presses reaches the
        intercom as RFC 2833 (PhotonEntry's unlock code). Two log lines say when the call started and who answered it (vox-agent reads them
        for PhotonEntry's door-calls); the second runs when the door's own leg is answered, which is when the flow's call is bridged, and
        names the leg it was bridged to (callee_id_number: the extension, or the number sent out). Its variables are escaped twice, so they
        are expanded then (an exported one would be refused by the answering leg; the hangup hook is FusionPBX's own after the transfer)."""
        ext, key = d["extension"], d["key"]
        app, data = self.transfer(d["to"])
        started = f"NOTICE PhotonVox-door domain={self.domain} door={ext} call=${{uuid}} started=${{strepoch()}}"
        late = "\\\\\\$"         # \\\$ : survives the action's expansion and `set`'s own, so it is expanded when the call is answered
        answered = (f"api_on_answer=log NOTICE PhotonVox-door domain={self.domain} door={ext} call=${{uuid}} answered={late}{{strepoch()}} "
                    f"callee={late}{{callee_id_number}}")
        actions = [("set", f"photonvox_door={key}", True), ("log", started, False), ("set", answered, False),
                   ("unset", "bridge_terminate_key", False), ("set", "hangup_after_bridge=true", False), (app, data, False)]
        conds = [("${toll_allow}", "^door:" + ext + "$"), ("${photonvox_door}", "^$"), ("destination_number", DOOR_NOT_EMERGENCY)]
        body = ("".join(f"\t<condition field={quoteattr(f)} expression={quoteattr(e)}/>\n" for f, e in conds[:-1])
                + f"\t<condition field={quoteattr(conds[-1][0])} expression={quoteattr(conds[-1][1])}>\n"
                + "".join(_act(a, v, i) for a, v, i in actions) + "\t</condition>\n")
        details = [("condition", f, e, None) for f, e in conds] + [("action", a, v, i or None) for a, v, i in actions]
        self.dialplan("door:" + key, f"photonvox.door.{key}", ORDER["door"], None, body, details=details)

    def page(self, pg: Mapping[str, Any]) -> None:
        """A paging group, as FusionPBX's own page dial plan does it: page.lua calls every member with auto-answer into a conference where they
        are muted (one way). No PIN; any phone of the domain may page (a door station never gets here: its own dial plan runs first). The group's
        name never goes into the dial plan (FreeSWITCH would expand "${...}" in it): the phones show "Page". page.lua calls each member as
        `user/<ext>@<domain>`, which follows the extension's dial string, so a member whose calls ring in the app only is paged in the app alone,
        and the gateway refuses pages (docs/A1-PLAN.md D16, §9.6: open until L2 and Connor settle it)."""
        ext = pg["extension"]
        body = (f'\t<condition field="destination_number" expression={_exact(ext)}>\n' + _act("set", "caller_id_name=Page")
                + _act("set", "destinations=" + ",".join(pg["members"])) + _act("set", "mute=true") + _act("set", "moderator=false")
                + _act("set", "delay=false") + _act("lua", "page.lua") + "\t</condition>\n")
        self.dialplan("page:" + pg["key"], f"photonvox.page.{pg['key']}", ORDER["page"], None, body, number=ext)

    def inbound(self, n: Mapping[str, Any]) -> None:
        """The destination row and its public dial plan describe the same number, in every form a carrier may send it: +1NXXNXXXXXX,
        1NXXNXXXXXX or NXXNXXXXXX (FusionPBX's single mode matches prefix + number, + prefix + number, or the number alone)."""
        number = n["number"]
        ten = number[2:]
        regex = f"^\\+?1?({ten})$"
        app, data = self.transfer(n["to"])
        actions = [("export", "call_direction=inbound", True), ("set", f"domain_uuid={self.t.domain_uuid}", True),
                   ("set", f"domain_name={self.domain}", True), (app, data, False)]
        body = (f'\t<condition field="destination_number" expression={quoteattr(regex)}>\n' + "".join(_act(a, d, i) for a, d, i in actions)
                + "\t</condition>\n")
        details = [("condition", "destination_number", regex, None)] + [("action", a, d, i or None) for a, d, i in actions]
        dp = self.dialplan("inbound:" + number, number, ORDER["inbound"], INBOUND_APP, body, number=number, context="public", details=details)
        self.row("v_destinations", destination_uuid=self.uid("destination:" + number), dialplan_uuid=dp, destination_type="inbound",
                 destination_prefix="1", destination_number=ten, destination_number_regex=regex, destination_context="public",
                 destination_record=False, destination_actions=[{"destination_app": app, "destination_data": data}], destination_app=app,
                 destination_data=data, destination_order=100, destination_enabled=True, destination_description="PhotonVox")
        for form in (number, number[1:], ten):
            self.cache(f"dialplan.public.{form}")


# Every number a door may dial except an emergency one (911 or 933, with an 8 or 9 in front or not): those go on to the emergency route.
DOOR_NOT_EMERGENCY = r"^(?![89]?(?:911|933)$)"
# The commands a PhotonVox dial plan has the engine run on an event: HEARD above, and a door call's answering leg logs who it is (both checked in check_xml).
DOOR_ANSWERED = re.compile(r"^api_on_answer=log NOTICE PhotonVox-door domain=[a-z0-9.-]+ door=[1-8][0-9]{1,4} call=\$\{uuid\} "
                           r"answered=\\\\\\\$\{strepoch\(\)\} callee=\\\\\\\$\{callee_id_number\}$")


def _exact(number: str) -> str:
    """A destination matched exactly, as an XML attribute: regex-escaped and quoted (names are constrained by the document too: review C1)."""
    return quoteattr("^" + re.escape(number) + "$")


# What PhotonVox's dial plans may do. Every dial plan is parsed and checked against this before it is written, so nothing a document says can
# become another application (FreeSWITCH's `system`, `eavesdrop`, a bridge to anywhere): security review C1, 2026-11-13.
ALLOWED_APPS = {"answer", "bridge", "export", "hangup", "ivr", "log", "lua", "privacy", "ring_ready", "set", "sleep", "transfer", "unset"}
ALLOWED_ELEMENTS = {"extension", "condition", "action", "anti-action"}


def check_xml(xml: str) -> None:
    root = ET.fromstring(xml)
    for el in root.iter():
        if el.tag not in ALLOWED_ELEMENTS:
            raise ValueError(f"dial plan element {el.tag!r} is not one PhotonVox writes")
        app = el.get("application")
        if el.tag in ("action", "anti-action") and app not in ALLOWED_APPS:
            raise ValueError(f"dial plan application {app!r} is not one PhotonVox writes")
        if app == "lua" and el.get("data") not in ("app.lua ring_groups", "page.lua"):
            raise ValueError("the only Lua a PhotonVox dial plan runs is FusionPBX's ring groups and paging")
        if app in ("set", "export"):
            var = el.get("data", "").split("=", 1)[0].removeprefix("nolocal:")
            if (re.match(r"^(api_|execute_on_|exec_after_bridge|bridge_pre_execute)", var) and not DOOR_ANSWERED.fullmatch(el.get("data", ""))
                    and (app, el.get("data")) != ("export", f"nolocal:{HEARD}={HEARD_DATA}")):
                raise ValueError(f"a PhotonVox dial plan never sets {var!r} (it would run a command), except the door's own answer log and 911's own ear")
        if app == "bridge" and not re.fullmatch(r"^sofia/gateway/[0-9a-f-]{36}/\$\{photonvox_dial\}$", el.get("data", "")):
            raise ValueError("a PhotonVox dial plan bridges only to an upstream gateway")


def _act(app: str, data: str, inline: bool = False, anti: bool = False) -> str:
    flag = ' inline="true"' if inline else ""
    tag = "anti-action" if anti else "action"
    return f"\t\t<{tag} application={quoteattr(app)} data={quoteattr(data)}{flag}/>\n"


def _before(end: str) -> str:
    """FreeSWITCH's time-of-day includes its end; a span "08:00-17:00" ends at 16:59:59 (and 24:00 at 23:59:59)."""
    h, m = (int(x) for x in end.split(":"))
    total = h * 60 + m - 1
    return f"{total // 60:02d}:{total % 60:02d}:59"
