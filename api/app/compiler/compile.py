"""The compiler: a validated phone-system document in, the engine plan out. CRITICAL module (100% branch coverage).

The engine plan is everything the phone system needs, in engine terms but not yet in FusionPBX's tables: extensions with their caller IDs and
call classes, voicemail boxes, ring groups, menus, time conditions, inbound numbers, outbound routes per call class with Photon's upstream order,
the locked emergency route, then the locked block route (decision 29). The FusionPBX adapter (app/engine) turns the plan into rows; nothing in it is FusionPBX's
own vocabulary beyond what any FreeSWITCH system has.

Deterministic: the same document and context always give the same plan, byte for byte (keys sorted, lists ordered), which is what makes golden
tests, drift checks and "undo" possible.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import AbstractSet, Any, Dict, FrozenSet, List, Mapping, Optional

from app.carrier import carrier, shown
from app.compiler import blocking, classes
from app.document import calls
from app.document.model import PhoneSystem, Target, ToGroup, ToMenu, ToUser
from app.document.validate import Problem, emergency_caller_id, emergency_lines, problems


@dataclass(frozen=True)
class CarrierGate:
    """What a phone system on a carrier's own routes (Telnyx, docs/TELNYX.md) must prove before it publishes: built fresh from the database at each
    compile (app/carrier/gate.py), so a lost or stale 911 registration blocks the next publish with the same plain sentence everywhere."""
    provider: str                                        # "telnyx"
    gateway_keys: FrozenSet[str]                         # the gateway keys the phone system's override uses
    known_gateways: FrozenSet[str]                       # the instance's upstream keys and its own gateways' keys
    held: FrozenSet[str]                                 # the numbers assigned to the organization that this provider holds, in service
    registered: Mapping[str, str]                        # number -> hash of the address registered, for every number registered for 911
    location_hashes: Mapping[str, Mapping[str, str]]     # site id -> emergency location key -> hash of its validated address


@dataclass(frozen=True)
class Context:
    """What the compiler needs from outside the document: the domain it builds, site time zones (from the directory), the instance's upstream
    gateways in Photon's order per class (§9: never shown to integrators), the gateway that carries 911 (the upstream holding the emergency
    numbers' records), and which emergency locations are validated."""
    domain: str
    timezones: Mapping[str, str]
    upstreams: Mapping[str, List[str]]          # class -> gateway keys, cheapest healthy first: "national", "toll_free", "international", "service"
    emergency_gateway: str
    validated_locations: Mapping[str, AbstractSet[str]] = field(default_factory=dict)
    premium_allowed: bool = False               # Photon staff have let premium numbers through for this organization (§15a)
    assigned_numbers: Optional[AbstractSet[str]] = None   # the numbers assigned to the organization (always given when publishing; review C2)
    # An adopted, hand-built domain (decision 32, ARCHITECTURE §17): its outside calls, 911 and blocking stay hand-built until the protections
    # version, so the 911 address problem does not stop it (its 911 is the engine's own, unchanged), and the builder generates no routes.
    adopted: bool = False
    # How an upstream wants North American numbers: "e164" (+1 and ten digits, the default) or "nanp10" (ten digits, as HUEPC's hand-built
    # routes send HTC today). Upstream key -> format.
    dial_formats: Mapping[str, str] = field(default_factory=dict)
    # The instance's engine serves the PhotonVox app (it has a gateway, docs/A1-PLAN.md §8.1). Until then every user's calls ring everywhere: a
    # dial string that reaches only the `apps` profile would reach no phone (A1 lands dormant, §1).
    apps: bool = False
    # Set when the phone system uses a carrier's own routes (a `phone_system_carrier` row): the proofs the carrier needs (app/carrier/gate.py).
    carrier_gate: Optional[CarrierGate] = None
    # False when the context rebuilds a version that is ALREADY running (the drift check, the put-back after a failed publish): the carrier's proofs
    # (the gate, and the rule below) are for what is about to be published, never for what already runs. The carrier's routes still apply.
    enforce_carrier: bool = True
    # The numbers of the organization held through a carrier with an API (Telnyx), whatever their state. Without a carrier gate (a phone system on the
    # instance's own routes) none of them may be a caller ID or a 911 number: the instance's routes would send it out through another carrier.
    provider_held: FrozenSet[str] = frozenset()
    # Those of them that are still with the old provider (docs/PORTING.md): they ring here from the first minute after the move, and until then nothing may show them.
    porting: FrozenSet[str] = frozenset()
    # The numbers whose carrier has never confirmed a 911 address for them and that the running version does not already use for 911: none of them may
    # start being what a 911 call shows (December audit VOX-A-7; app/engine/service.py says when this applies).
    unconfirmed_911: FrozenSet[str] = frozenset()
    # The second way out for 911 (docs/911-SECOND-WAY-OUT.md): for each carrier with an API that holds numbers of the organization, the same proofs a
    # carrier's own routes need (app/carrier/gate.py), and how long the first carrier may say nothing before the second is tried.
    backup_gates: Mapping[str, CarrierGate] = field(default_factory=dict)
    backup_after_s: int = 6
    # The carrier override these routes are built from, as a version keeps it (`phone_system_version.carrier`), or None: read once with the rest of the
    # context, so a publish stores exactly what it compiled (app/engine/service.py).
    applied_carrier: Optional[Mapping[str, Any]] = None


class CompileError(Exception):
    def __init__(self, found: List[Problem]) -> None:
        super().__init__(f"{len(found)} problem(s); the first: {found[0].path}: {found[0].message}" if found else "no upstream")
        self.problems = found


def _dest(doc: PhoneSystem, t: Target) -> str:
    if isinstance(t, ToUser):
        return f"extension:{doc.users[t.user].extension}"
    if isinstance(t, ToGroup):
        return f"ring_group:{t.group}"
    if isinstance(t, ToMenu):
        return f"ivr:{t.menu}"
    return f"voicemail:{doc.users[t.voicemail].extension}" if t.voicemail in doc.users else f"voicemail_box:{t.voicemail}"


def _prefixed(pattern: str, prefixes: List[str]) -> str:
    """Accept the digits with any site's outside-line prefix in front ("9" + number) as well as without."""
    if not prefixes:
        return pattern
    return "^(?:" + "|".join(prefixes) + ")?" + pattern[1:]


def _send(ctx: Context, cls: str) -> str:
    """The number a North American route sends: +1 and the ten digits, or the ten digits alone when every upstream of the class wants them so."""
    gws = list(ctx.upstreams.get(cls) or ctx.upstreams["national"])
    return "$1" if gws and all(ctx.dial_formats.get(g) == "nanp10" for g in gws) else "+1$1"


def _e911_reason(g: CarrierGate, number: str, site_hash: Optional[str], lead: str = "911 can't be published for this site yet") -> Optional[str]:
    """Why a 911 caller ID is not ready at this site, in the words staff and admins read; None when the carrier has it registered at the site's address."""
    if number not in g.registered:
        return f"{lead}: {number} is not registered for 911 at the site's 911 address with the carrier. Photon staff register it (Platform, Number stock)."
    if g.registered[number] != site_hash:
        return f"{lead}: the site's 911 address changed after {number} was registered; Photon staff must register it again."
    return None


def backup_problems(doc: PhoneSystem, ctx: Context) -> List[Problem]:
    """What a second way out for 911 must prove at every publish (docs/911-SECOND-WAY-OUT.md): another carrier than the first, one whose 911 reaches the
    site, which holds the number and has it registered at the site's address, and whose gateway this engine has. A 911 call with a wrong address, or
    none, is worse than one that fails fast and says so."""
    out: List[Problem] = []
    hand_built = ctx.adopted and doc.protections is not True
    for ln in emergency_lines(doc):
        if ln.backup is None:
            continue
        c, number = carrier(ln.backup.carrier), ln.backup.number
        g = ctx.backup_gates.get(c.key)

        def no(code: str, why: str) -> None:
            out.append(Problem(f"{ln.path}.emergency_backup", code, why))
        if hand_built:
            no("backup_adopted", "This phone system still has its hand-built 911 route, so PhotonVox can't give it a second way out.")
        elif number in ctx.porting:
            no("number_porting", STILL_THERE.format(number=shown(number)))
        elif c.no_backup:
            no("backup_carrier", c.no_backup)
        elif c.gateway == ctx.emergency_gateway:
            no("backup_same_carrier", f"911 already goes out through {c.label} here. The second way out must be another carrier: choose one, or take the second way out.")
        elif g is None or number not in g.held:
            no("backup_not_held", f"{number} is not a number this organization has with {c.label}, so 911 can't go out through {c.label} with it.")
        elif not g.gateway_keys <= g.known_gateways:
            no("backup_gateway_missing", f"This engine has no {c.label} gateway, so 911 has no second way out through it. Photon staff must add it first.")
        elif reason := _e911_reason(g, number, g.location_hashes.get(ln.site, {}).get(doc.sites[ln.site].emergency_location), "The second way out for 911 isn't ready"):
            no("backup_not_registered", reason)
    return out


def _emergency_backups(doc: PhoneSystem, ctx: Context, emergency: Mapping[str, Any]) -> List[Dict[str, Any]]:
    """The 911 route of every number that has a second way out: the phones whose 911 calls show it try the two carriers one after the other, each with
    its own number. Beside the emergency route, which stays as it is for everybody else, and takes these phones' calls too should this one not match."""
    out: Dict[str, Dict[str, Any]] = {}
    for ln in emergency_lines(doc):
        if ln.backup is not None:
            c = carrier(ln.backup.carrier)
            legs = [{"gateway": ctx.emergency_gateway, "caller_id": ln.number, "sip_cid_type": emergency.get("sip_cid_type")},
                    {"gateway": c.gateway, "caller_id": ln.backup.number, "sip_cid_type": c.cid_type}]
            out[ln.number] = {"key": f"emergency-{ln.number.lstrip('+')}", "locked": True, "pattern": emergency["pattern"], "for": ln.number,
                              "legs": legs[::-1] if ln.backup.leads else legs, "answer_within_s": ctx.backup_after_s, "send": emergency["send"], "clear_privacy": True}
    return [out[k] for k in sorted(out)]


def carrier_problems(doc: PhoneSystem, ctx: Context) -> List[Problem]:
    """What a carrier's own routes need beyond the document's own rules (docs/TELNYX.md): every caller ID one of the carrier's numbers, no
    international calls, the gateway on the engine, and 911 published only from a number the carrier has registered at the site's address."""
    g = ctx.carrier_gate
    assert g is not None
    out: List[Problem] = []
    if ctx.adopted:
        out.append(Problem("instance", "carrier_adopted", "An adopted phone system keeps its own routes; it can not use a carrier override."))
    if not g.gateway_keys <= g.known_gateways:
        out.append(Problem("instance", "carrier_gateway_missing",
                           "This engine has no Telnyx gateway yet. Photon staff must add it before this phone system can publish."))
    if doc.calling.international:
        out.append(Problem("calling.international", "carrier_international", "International calling is not available on this carrier yet."))
    not_ours = "Calls out use this carrier's numbers only. Pick one of the numbers Photon assigned from Telnyx."
    for sid, site in sorted(doc.sites.items()):
        if site.caller_id not in g.held:
            out.append(Problem(f"sites.{sid}.caller_id", "caller_id_not_carrier", not_ours))
        site_hash = g.location_hashes.get(sid, {}).get(site.emergency_location)
        if site.emergency_number not in g.held:         # the 911 caller ID is an outside call's identity too: the carrier's own number, before its registration is looked at
            out.append(Problem(f"sites.{sid}.emergency_number", "caller_id_not_carrier", not_ours))
        elif reason := _e911_reason(g, site.emergency_number, site_hash):
            out.append(Problem(f"sites.{sid}.emergency_number", "e911_not_registered", reason))
        for uid, u in sorted(doc.users.items()):
            if u.site != sid:
                continue
            if u.show == "direct" and u.direct_number and u.direct_number not in g.held:
                out.append(Problem(f"users.{uid}.direct_number", "caller_id_not_carrier", not_ours))
            if not u.caller_id or u.caller_id == site.emergency_number:
                continue                                    # nothing of its own to prove (the site's emergency number is proven above)
            if u.caller_id not in g.held:
                out.append(Problem(f"users.{uid}.caller_id", "caller_id_not_carrier", not_ours))
                continue
            reason = _e911_reason(g, u.caller_id, site_hash) if emergency_caller_id(doc, uid) == u.caller_id else None      # (else 911 shows the site's)
            if reason:
                out.append(Problem(f"users.{uid}.caller_id", "e911_not_registered", reason))
    return out


def other_carrier_problems(doc: PhoneSystem, ctx: Context) -> List[Problem]:
    """A phone system on the instance's own routes may not use a number held through a carrier with an API (Telnyx) as a caller ID or as a 911 number:
    its calls would go out through the other carrier. The gate has the same rule the other way (every caller ID must be the carrier's)."""
    out: List[Problem] = []

    def check(path: str, number: Optional[str]) -> None:
        if number and number in ctx.provider_held:
            out.append(Problem(path, "caller_id_other_carrier",
                               f"{number} is a Telnyx number, and this phone system's calls do not go out through Telnyx. "
                               "Pick another number, or ask Photon staff to switch the phone system to Telnyx."))

    for sid, site in sorted(doc.sites.items()):
        check(f"sites.{sid}.caller_id", site.caller_id)
        check(f"sites.{sid}.emergency_number", site.emergency_number)
    for uid, u in sorted(doc.users.items()):
        check(f"users.{uid}.caller_id", u.caller_id)
        if u.show == "direct":
            check(f"users.{uid}.direct_number", u.direct_number)
    return out


STILL_THERE = "{number} is still with the old provider. It can be used for calls out and for 911 once it has moved."


def porting_problems(doc: PhoneSystem, ctx: Context) -> List[Problem]:
    """A number on its way here may ring people, and nothing may show it before it is Photon's: not a call out, whose carrier would refuse to sign it or pass it as somebody else's,
    and above all not a 911 call, whose dispatcher would see the old provider's address. (The second way out for 911 has the same rule: `backup_problems`.)"""
    out: List[Problem] = []

    def check(path: str, number: Optional[str]) -> None:
        if number in ctx.porting:
            out.append(Problem(path, "number_porting", STILL_THERE.format(number=shown(str(number)))))
    for sid, site in sorted(doc.sites.items()):
        check(f"sites.{sid}.caller_id", site.caller_id)
        check(f"sites.{sid}.emergency_number", site.emergency_number)
    for uid, u in sorted(doc.users.items()):
        check(f"users.{uid}.caller_id", u.caller_id)
        if u.show == "direct":
            check(f"users.{uid}.direct_number", u.direct_number)
    return out


def unconfirmed_911_problems(doc: PhoneSystem, ctx: Context) -> List[Problem]:
    """A number the carrier has never confirmed would send a 911 call's help to an address nobody has checked, or to none."""
    out = [Problem(f"sites.{sid}.emergency_number", "e911_unconfirmed", UNCONFIRMED_911.format(number=s.emergency_number))
           for sid, s in sorted(doc.sites.items()) if s.emergency_number in ctx.unconfirmed_911]
    return out + [Problem(f"users.{uid}.caller_id", "e911_unconfirmed", UNCONFIRMED_911.format(number=u.caller_id))
                  for uid, u in sorted(doc.users.items()) if u.caller_id in ctx.unconfirmed_911 and emergency_caller_id(doc, uid) == u.caller_id]


UNCONFIRMED_911 = ("{number} can't be used for 911 yet: the carrier has not confirmed its 911 address. Photon staff arrange this before the phone "
                   "system is published. Contact Photon.")


def compile_plan(doc: PhoneSystem, ctx: Context) -> Dict[str, Any]:
    found = problems(doc, ctx.validated_locations, ctx.assigned_numbers, adopted=ctx.adopted, apps=ctx.apps)
    protected = ctx.adopted and doc.protections is True      # the adopted domain's protections version: routes generated, 911 address validated
    if ctx.adopted and not protected:
        found = [p for p in found if p.code != "emergency_location_unvalidated"]
    if found:
        raise CompileError(found)
    if "premium" in doc.calling.blocking.allow and not ctx.premium_allowed:
        raise CompileError([Problem("calling.blocking.allow", "premium_staff_only", "Only Photon staff can let premium numbers through.")])
    if not ctx.emergency_gateway or not ctx.upstreams.get("national"):
        raise CompileError([Problem("instance", "no_upstream", "This instance has no upstream for 911 or national calls; nothing can be published to it.")])
    if ctx.enforce_carrier:
        moving = porting_problems(doc, ctx)
        said = {p.path for p in moving}              # the one sentence that says why, not also what follows from it
        unproven = moving + [p for p in (carrier_problems(doc, ctx) if ctx.carrier_gate is not None else other_carrier_problems(doc, ctx)) if p.path not in said] + backup_problems(doc, ctx)
        if unproven:
            raise CompileError(unproven)
    unconfirmed = unconfirmed_911_problems(doc, ctx)
    if unconfirmed:
        raise CompileError(unconfirmed)

    allowed: List[str] = ["service"]
    if doc.calling.national:
        allowed.append("national")
    if doc.calling.toll_free:
        allowed.append("toll_free")
    countries = sorted(c for c in doc.calling.international if classes.is_valid_international(c))
    if countries:
        allowed.append("international")
    toll_allow = sorted(allowed)

    extensions = []
    for uid in sorted(doc.users, key=lambda u: doc.users[u].extension):
        u = doc.users[uid]
        site = doc.sites[u.site]
        extensions.append({
            "extension": u.extension, "user": uid, "name": u.name, "site": u.site, "email": u.email,
            "caller_id_number": u.direct_number if u.show == "direct" else (u.caller_id or site.caller_id),
            "emergency_caller_id_number": emergency_caller_id(doc, uid),
            "toll_allow": toll_allow,
            "unreachable": f"voicemail:{u.extension}" if site.unreachable == "voicemail" else "hangup",
            **({} if u.voicemail else {"voicemail": False}),       # only when off, so the plans of documents that never say stay as they were
            **({} if u.ring == "everywhere" else {"ring": u.ring}),  # likewise: only when not everywhere (docs/A1-PLAN.md D10)
            **({"calls": c} if (c := calls.plan_calls(doc, uid)) else {}),    # likewise: only what differs from FusionPBX's own (docs/CALL-HANDLING-PLAN.md)
        })
    for did in sorted(doc.doors, key=lambda d: doc.doors[d].extension):
        d = doc.doors[did]
        site = doc.sites[d.site]
        # A door station: no voicemail, no call class (it reaches only its own flow), and 911 shows the site's emergency number.
        extensions.append({"extension": d.extension, "door": did, "name": d.name, "site": d.site, "email": None,
                           "caller_id_number": site.caller_id, "emergency_caller_id_number": site.emergency_number, "toll_allow": [],
                           "unreachable": "hangup", "voicemail": False})
    extensions.sort(key=lambda x: x["extension"])
    boxes = [{"key": k, "name": b.name, "email": b.email, "number": b.number} for k, b in sorted(doc.boxes.items())]
    groups = [{"key": k, "strategy": g.strategy, "ring_seconds": g.ring_seconds, "members": [doc.users[m].extension for m in g.members],
               "then": _dest(doc, g.then) if g.then else "hangup"} for k, g in sorted(doc.groups.items())]
    menus = [{"key": k, "greeting": m.greeting, "options": {d: _dest(doc, t) for d, t in sorted(m.options.items())},
              "timeout": _dest(doc, m.timeout) if m.timeout else "hangup"} for k, m in sorted(doc.menus.items())]

    time_conditions, inbound = [], []
    for num, n in sorted(doc.numbers.items()):
        site = doc.sites[n.site]
        if n.closed is None:
            inbound.append({"number": num, "site": n.site, "to": _dest(doc, n.open)})
            continue
        hours_name = n.hours or site.hours
        h = doc.hours[hours_name]
        key = f"number-{num.lstrip('+')}"
        time_conditions.append({"key": key, "hours": hours_name, "week": {d: list(h.week[d]) for d in sorted(h.week)}, "holidays": h.holidays,
                                "timezone": ctx.timezones.get(n.site, "America/New_York"), "open": _dest(doc, n.open), "closed": _dest(doc, n.closed)})
        inbound.append({"number": num, "site": n.site, "to": f"time_condition:{key}"})

    doors = []
    for did, d in sorted(doc.doors.items()):
        if d.closed is None:
            doors.append({"key": did, "extension": d.extension, "name": d.name, "site": d.site, "to": _dest(doc, d.open)})
            continue
        hours_name = d.hours or doc.sites[d.site].hours
        h = doc.hours[hours_name]
        key = f"door-{did}"
        time_conditions.append({"key": key, "hours": hours_name, "week": {w: list(h.week[w]) for w in sorted(h.week)}, "holidays": h.holidays,
                                "timezone": ctx.timezones.get(d.site, "America/New_York"), "open": _dest(doc, d.open), "closed": _dest(doc, d.closed)})
        doors.append({"key": did, "extension": d.extension, "name": d.name, "site": d.site, "to": f"time_condition:{key}"})
    time_conditions.sort(key=lambda t: t["key"])

    pages = [{"key": k, "extension": pg.extension, "name": pg.name, "site": pg.site, "members": [doc.users[m].extension for m in pg.members]}
             for k, pg in sorted(doc.pages.items())]

    prefixes = sorted({s.outside_prefix for s in doc.sites.values() if s.outside_prefix})
    routes = [
        # First and locked: 911 and 933, always to the emergency upstream, showing the site's emergency number. No call class, spend limit or
        # restriction applies to it (§11). An 8 or a 9 in front is taken at EVERY site, whether or not it has an outside-line prefix (December
        # audit VOX-B-5): people dial 9 first from habit, and 8911 and 9911 are never extensions (validate.RESERVED), so nothing else is lost.
        # And a 911 or 933 call never hides its number, on any carrier (VOX-B-6): FusionPBX's *67 (call_privacy) sets privacy before it
        # re-enters this route, so the route cancels it before the bridge (proved on the live engine 2026-12-21).
        {"key": "emergency", "locked": True, "pattern": _prefixed(r"^(" + "|".join(classes.EMERGENCY) + r")$", list(classes.HABIT_PREFIXES)),
         "requires": None, "gateways": [ctx.emergency_gateway], "caller_id": "emergency_caller_id_number", "send": "$1", "clear_privacy": True},
        # Second and locked: the blocked destinations, rejected and recorded (decision 29). The emergency routes come first, so 911 never reaches it.
        blocking.block_route(list(doc.calling.blocking.allow), list(doc.calling.blocking.block), list(doc.calling.blocking.allow_numbers),
                             countries, prefixes, ctx.premium_allowed),
        {"key": "service", "locked": True, "pattern": _prefixed(r"^(" + "|".join(classes.SERVICES) + r")$", prefixes),
         "requires": "service", "gateways": list(ctx.upstreams.get("service") or ctx.upstreams["national"]), "caller_id": "caller_id_number", "send": "$1"},
    ]
    # 211, 511, 611, 811 (information) and 411 (directory): each on its own switch, each its own route when on, never when off. Sent as dialed
    # (three digits, as the service route sends 988) through the service upstreams. They need the same extension class as the service route
    # ("service", which every extension has), so no extension row changes when either is switched on, and neither switch changes the other's route.
    for key, on, codes in (("information", doc.calling.information, classes.INFORMATION),
                           ("directory", doc.calling.directory_assistance, classes.DIRECTORY_ASSISTANCE)):
        if on:
            routes.append({"key": key, "locked": False, "pattern": _prefixed(r"^(" + "|".join(codes) + r")$", prefixes),
                           "requires": "service", "gateways": list(ctx.upstreams.get("service") or ctx.upstreams["national"]),
                           "caller_id": "caller_id_number", "send": "$1"})
    for cls in ("national", "toll_free"):
        if cls in allowed:
            routes.append({"key": cls, "locked": False, "pattern": _prefixed(classes.PATTERNS[cls], prefixes), "requires": cls,
                           "gateways": list(ctx.upstreams.get(cls) or ctx.upstreams["national"]), "caller_id": "caller_id_number", "send": _send(ctx, cls)})
    for code in countries:
        routes.append({"key": f"international-{code}", "locked": False, "pattern": _prefixed(classes.international_pattern(code), prefixes),
                       "requires": "international", "gateways": list(ctx.upstreams.get("international") or ctx.upstreams["national"]),
                       "caller_id": "caller_id_number", "send": ("+1$1" if len(code) == 4 else "+$1")})

    if ctx.carrier_gate is not None:
        # The carrier reads who is calling from P-Asserted-Identity: every route that goes only through its gateways says so (docs/TELNYX.md).
        for r in routes:
            if r.get("gateways") and all(gw in ctx.carrier_gate.gateway_keys for gw in r["gateways"]):
                r["sip_cid_type"] = "pid"
    backups = _emergency_backups(doc, ctx, routes[0])

    return {
        "domain": ctx.domain,
        "extensions": extensions,
        "voicemail_boxes": boxes,
        "ring_groups": groups,
        "ivr_menus": menus,
        "time_conditions": time_conditions,
        "inbound": inbound,
        **({"doors": doors} if doors else {}),       # only when there are doors, so the plans of documents without stay as they were
        **({"pages": pages} if pages else {}),       # the same for paging groups
        "outbound_routes": routes,
        **({"emergency_backups": backups} if backups else {}),       # only when somebody has one, so every other plan stays as it was
        "outside_prefixes": prefixes,
        "voice": doc.voice,
        "spend_limit_usd": doc.calling.spend_limit_usd,
        "features": {"eavesdrop": doc.features.eavesdrop, "intercept": doc.features.intercept},
        "adopted": ctx.adopted,
        "protected": protected,
    }
