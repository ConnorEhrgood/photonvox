"""Whether a phone-system document may be published. CRITICAL module (100% branch coverage).

Everything here is checked before the compiler runs and before anything reaches an engine: a document with any problem is not published, and
the integrator sees each problem by its path ("numbers.+17245550100.open") in words. The rules are ARCHITECTURE §8 and §11: every reference
resolves; every site has a validated emergency location and an emergency number the organization holds (so a PSAP's call back rings something);
caller ID only from held numbers; extensions unique and never colliding with service codes or a site's outside-line prefix; no loop of automatic
forwards; where calls ring changed only where the engine serves the PhotonVox app, and never so that a 911 call-back misses the desk phone
(docs/A1-PLAN.md D10, D11).
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import AbstractSet, Dict, List, Mapping, Optional, Set, Tuple

from app.document import calls
from app.document.model import CallRules, EmergencyBackup, Outcome, PhoneSystem, Target, ToGroup, ToHangup, ToMenu, ToUser, ToVoicemail

# N11 service codes and 933 (address read-back): never extensions. 911 is among them.
SERVICE_CODES = frozenset({"211", "311", "411", "511", "611", "711", "811", "911", "933", "988"})
# A service code after an outside-line digit (8911, 9933...): an extension with that number would take the call of someone who dials 8 or 9 first
# for an outside line at any site, 911 included, because an extension is matched before every outbound route (audit VOX-B-2).
RESERVED = SERVICE_CODES | frozenset(p + c for p in ("8", "9") for c in SERVICE_CODES)


@dataclass(frozen=True, order=True)
class Problem:
    path: str
    code: str
    message: str


def _target_problem(doc: PhoneSystem, t: Target, path: str) -> Optional[Problem]:
    if isinstance(t, ToUser) and t.user not in doc.users:
        return Problem(path, "unknown_user", f"There is no user {t.user!r}.")
    if isinstance(t, ToGroup) and t.group not in doc.groups:
        return Problem(path, "unknown_group", f"There is no ring group {t.group!r}.")
    if isinstance(t, ToMenu) and t.menu not in doc.menus:
        return Problem(path, "unknown_menu", f"There is no menu {t.menu!r}.")
    if isinstance(t, ToVoicemail) and t.voicemail not in doc.users and t.voicemail not in doc.boxes:
        return Problem(path, "unknown_voicemail", f"There is no voicemail box {t.voicemail!r}.")
    return None


def _automatic_next(doc: PhoneSystem, node: str) -> Optional[str]:
    """Where a group or menu sends a call by itself (a group's "then", a menu's timeout), as "group:x" / "menu:y", or None."""
    kind, name = node.split(":", 1)
    t = doc.groups[name].then if kind == "group" else doc.menus[name].timeout
    if isinstance(t, ToGroup) and t.group in doc.groups:
        return f"group:{t.group}"
    if isinstance(t, ToMenu) and t.menu in doc.menus:
        return f"menu:{t.menu}"
    return None


def _loops(doc: PhoneSystem) -> List[Problem]:
    """A call that goes round a chain of groups and menus by itself forever (a group whose "then" leads back to it)."""
    out: List[Problem] = []
    reported: Set[str] = set()
    for start in [f"group:{g}" for g in sorted(doc.groups)] + [f"menu:{m}" for m in sorted(doc.menus)]:
        seen: List[str] = []
        node: Optional[str] = start
        while node is not None and node not in seen:
            seen.append(node)
            node = _automatic_next(doc, node)
        if node is not None and node == start and start not in reported:
            cycle = seen[seen.index(node):]
            reported.update(cycle)
            out.append(Problem(f"{start.split(':')[0]}s.{start.split(':')[1]}", "loop",
                               "Calls would go round " + " → ".join(cycle + [node]) + " forever. Send one of them somewhere that ends."))
    return out


def emergency_caller_id(doc: PhoneSystem, user_key: str) -> str:
    """What a 911 call from this user shows: their own number only when it belongs to their own site, else the site's emergency number (December
    audit VOX-B-13). A number is registered at the 911 address of the site it belongs to, so one of another site would send help there."""
    u = doc.users[user_key]
    own = doc.numbers.get(u.caller_id) if u.caller_id else None
    return u.caller_id if own is not None and own.site == u.site else doc.sites[u.site].emergency_number      # type: ignore[return-value]


# ---- the second way out for 911 (docs/911-SECOND-WAY-OUT.md, part 2) ----

@dataclass(frozen=True)
class Line:
    """Phones whose 911 calls show the same number: a site's, or one line with a number of its own (an elevator)."""
    path: str                               # where its second way out is set: "sites.<id>" or "users.<key>"
    site: str
    number: str                             # what its 911 calls show, over the first carrier
    name: str                               # the line's name and extension; empty for the site's phones
    backup: Optional[EmergencyBackup]


def emergency_lines(doc: PhoneSystem) -> List[Line]:
    """Every number this phone system's 911 calls show, with the second way out set for it: each site's, then each line's of its own."""
    out = [Line(f"sites.{sid}", sid, s.emergency_number, "", s.emergency_backup) for sid, s in sorted(doc.sites.items())]
    return out + [Line(f"users.{uid}", u.site, emergency_caller_id(doc, uid), f"{u.name} ({u.extension})", u.emergency_backup)
                  for uid, u in sorted(doc.users.items()) if u.site in doc.sites and emergency_caller_id(doc, uid) != doc.sites[u.site].emergency_number]


def _rings(doc: PhoneSystem, number: str) -> Tuple[object, ...]:
    """Where a number's calls go and when: what must be the same for a call back over either carrier."""
    n = doc.numbers[number]
    return (n.site, n.open, n.closed, (n.hours or (doc.sites[n.site].hours if n.site in doc.sites else None)) if n.closed is not None else None)


def _backup_problems(doc: PhoneSystem) -> List[Problem]:
    """What the document itself must hold for a second way out: a number of the organization's own that no 911 call shows first, ringing exactly
    what the first one rings. (That the carrier holds it and has it registered at the site's address is the compiler's: `backup_problems`.)"""
    out: List[Problem] = []
    lines = emergency_lines(doc)
    first = {ln.number for ln in lines}
    chosen: Dict[str, EmergencyBackup] = {}
    serves: Dict[str, str] = {}
    for ln in lines:
        if ln.backup is None:
            continue
        p = f"{ln.path}.emergency_backup"
        number = ln.backup.number
        if chosen.setdefault(ln.number, ln.backup) != ln.backup:
            out.append(Problem(p, "backup_conflict", f"911 calls that show {ln.number} have two different second ways out. They can have only one."))
        if serves.setdefault(number, ln.number) != ln.number:
            out.append(Problem(p, "backup_shared", f"{number} is already the second way out of {serves[number]}. Each 911 number needs one of its own, so a call back "
                               "rings the right phones."))
        if number in first:
            out.append(Problem(p, "backup_is_first", f"{number} is a number 911 calls already show over the first carrier. The second way out needs a number of its own."))
        if number not in doc.numbers:
            out.append(Problem(p, "not_held", f"{number}, the number of the second way out for 911, must be one of the organization's numbers, so a 911 call back rings someone."))
        elif ln.number in doc.numbers:
            if doc.numbers[ln.number].site != ln.site:
                out.append(Problem(p, "backup_other_site", f"{ln.number}, the 911 number here, belongs to another site. Fix that before 911 gets a second way out."))
            elif _rings(doc, number) != _rings(doc, ln.number):
                out.append(Problem(p, "backup_callback", f"911 may call back {number}, the number of the second way out, so it must ring the same place at the same "
                                   f"hours as {ln.number}. Set both the same (Numbers)."))
    has_own = {ln.path for ln in lines}
    for uid, u in sorted(doc.users.items()):
        if u.emergency_backup is not None and u.site in doc.sites and f"users.{uid}" not in has_own:
            out.append(Problem(f"users.{uid}.emergency_backup", "backup_not_own", f"{u.name}'s 911 calls show the site's number, so the site's second way out is theirs too. "
                               "Take this one out."))
    return out


def _called_back(doc: PhoneSystem) -> Set[str]:
    """The users whom a 911 call-back number rings directly (all day, or open or closed). A PSAP calls back the number a 911 call showed
    (`emergency_caller_id`; every site's emergency number counts, as the number registered at its 911 address), or the second way out's."""
    lines = emergency_lines(doc)
    callbacks = {ln.number for ln in lines} | {ln.backup.number for ln in lines if ln.backup}
    out: Set[str] = set()
    for num in callbacks & set(doc.numbers):
        n = doc.numbers[num]
        for t in (n.open, n.closed):
            if isinstance(t, ToUser) and t.user in doc.users:
                out.add(t.user)
    return out


def _called_back_in_the_app_only(doc: PhoneSystem) -> Set[str]:
    """The users whose calls ring in the app only and whom a 911 call-back number rings directly. "App only" still lets the desk phone place calls,
    911 included, so such a call-back could miss the phone that called 911 (docs/DEV.md, "Security must-haves"; docs/A1-PLAN.md D10)."""
    return {u for u in _called_back(doc) if doc.users[u].ring == "app"}


# ---- call rules (docs/CALL-HANDLING-PLAN.md): each block is checked where it is set; each person's resolved rules for loops and the 911 call-back ----

def _rule_blocks(doc: PhoneSystem) -> List[Tuple[str, CallRules, Optional[str]]]:
    """Every call-rules block in the document: its path, the rules, and the person they are the person's own for (None: a site's or the organization's)."""
    out: List[Tuple[str, CallRules, Optional[str]]] = [("call_rules", doc.call_rules, None)] if doc.call_rules else []
    out += [(f"sites.{k}.call_rules", s.call_rules, None) for k, s in sorted(doc.sites.items()) if s.call_rules]
    out += [(f"users.{k}.call_rules", u.call_rules, k) for k, u in sorted(doc.users.items()) if u.call_rules]
    return out


def _outcome_problem(doc: PhoneSystem, o: Outcome, path: str) -> Optional[Problem]:
    """A rule's outcome that cannot be followed: it names something that is not there, or a voicemail box that is switched off (always an error in a
    rule: it is new; the same on an existing number, menu, group or door is only a note, `notes`)."""
    if isinstance(o, ToHangup):
        return None
    found = _target_problem(doc, o, path)
    if found:
        return found
    if isinstance(o, ToVoicemail) and o.voicemail in doc.users and not doc.users[o.voicemail].voicemail:
        return Problem(path, "rule_voicemail_off", f"{doc.users[o.voicemail].name}’s voicemail is switched off, so a call can't go there.")
    return None


def _rule_problems(doc: PhoneSystem) -> List[Problem]:
    out: List[Problem] = []
    for base, rules, owner in _rule_blocks(doc):
        for kind in calls.KINDS:
            o = getattr(rules, kind)
            if o is None:
                continue
            path = f"{base}.{kind}"
            prob = _outcome_problem(doc, o, path)
            if prob:
                out.append(prob)
            elif owner is not None and calls.points_at(doc, owner, o):
                what = "sends calls to their own extension" if isinstance(o, ToUser) else "sends calls to a ring group they are in, which would ring them again"
                out.append(Problem(path, "rule_loops_back", f"{doc.users[owner].name} {what}. Choose somewhere else."))
    return out


def _call_graph(doc: PhoneSystem) -> Dict[str, List[Tuple[str, str]]]:
    """Where a call goes by itself, as node -> [(next node, the path of the setting that sends it)]: a person's resolved rules, a ring group's "then", a
    menu's timeout. Nodes are "user:<id>", "group:<key>", "menu:<key>"."""
    def node(t: Optional[Target]) -> Optional[str]:
        if isinstance(t, ToUser) and t.user in doc.users:
            return f"user:{t.user}"
        if isinstance(t, ToGroup) and t.group in doc.groups:
            return f"group:{t.group}"
        if isinstance(t, ToMenu) and t.menu in doc.menus:
            return f"menu:{t.menu}"
        return None
    graph: Dict[str, List[Tuple[str, str]]] = {}
    for gid, g in doc.groups.items():
        graph[f"group:{gid}"] = [(n, f"groups.{gid}.then") for n in [node(g.then)] if n]
    for mid, m in doc.menus.items():
        graph[f"menu:{mid}"] = [(n, f"menus.{mid}.timeout") for n in [node(m.timeout)] if n]
    for uid in doc.users:
        e = calls.effective_calls(doc, uid)
        seen: Set[Tuple[str, str]] = set()
        for kind in calls.KINDS:
            c = e.choice(kind)
            n = node(c.outcome) if c.outcome is not None else None
            if n and n != f"user:{uid}":          # a person's own rule that leads back to them is `_rule_problems`'
                seen.add((n, str(c.path)))
        graph[f"user:{uid}"] = sorted(seen)
    return graph


def _label(doc: PhoneSystem, n: str) -> str:
    kind, name = n.split(":", 1)
    return doc.users[name].name if kind == "user" else f"the {kind} “{name}”"


def _rule_loops(doc: PhoneSystem) -> List[Problem]:
    """A call that goes round by itself through at least one person's rules (a ring group or menu loop alone is `_loops`). One problem per loop, at the
    setting that sends the call on from the first person in it."""
    graph = _call_graph(doc)
    out: List[Problem] = []
    reported: Set[str] = set()
    done: Set[str] = set()

    def walk(n: str, trail: List[str], paths: List[str]) -> None:
        if n in trail:
            cycle, via = trail[trail.index(n):], paths[trail.index(n):]
            people = [i for i, x in enumerate(cycle) if x.startswith("user:")]
            if people and not reported & set(cycle):
                reported.update(cycle)
                names = [_label(doc, x) for x in cycle]
                out.append(Problem(via[people[0]], "loop", "Calls would go round " + " → ".join(names + [names[0]]) + " forever. "
                                   "Change one of the settings so a call ends or reaches a voicemail."))
            return
        if n in done:
            return
        for nxt, path in graph.get(n, []):
            walk(nxt, trail + [n], paths + [path])
        done.add(n)
    for start in sorted(graph):
        walk(start, [], [])
    return out


def _callback_problems(doc: PhoneSystem) -> List[Problem]:
    """A rule may not end the call of a user whom a 911 call-back number rings (decision 4): the PSAP's call back must reach someone or a voicemail."""
    named: Dict[str, List[str]] = {}            # where the rule is set -> the call-back users it ends the call of (one rule, one problem, however many kinds and people)
    for uid in sorted(_called_back(doc)):
        e = calls.effective_calls(doc, uid)
        for kind in calls.KINDS:
            c = e.choice(kind)
            if isinstance(c.outcome, ToHangup) and c.source != "site-unreachable":
                who = named.setdefault(str(c.path), [])
                if doc.users[uid].name not in who:
                    who.append(doc.users[uid].name)
    def words(who: List[str]) -> str:
        if len(who) == 1:
            return f"{who[0]}’s number is the emergency call-back number"
        return f"the emergency call-back numbers ring {', '.join(who[:-1])} and {who[-1]}"
    return [Problem(path, "rule_emergency_callback", f"The call can't end here: {words(who)}, so a call must reach someone or a voicemail.") for path, who in named.items()]


def notes(doc: PhoneSystem) -> List[Problem]:
    """What is worth knowing and does not stop publishing (decision 5): an existing target (a number, menu, ring group or door, which Hickory's adopted
    document has and a publish must never be newly refused for) that sends callers to a voicemail box that is switched off, and a shared box nobody is
    emailed about."""
    out: List[Problem] = []
    targets: List[Tuple[str, Optional[Target]]] = []
    for num, n in doc.numbers.items():
        targets += [(f"numbers.{num}.open", n.open), (f"numbers.{num}.closed", n.closed)]
    for mid, m in doc.menus.items():
        targets += [(f"menus.{mid}.options.{d}", t) for d, t in m.options.items()] + [(f"menus.{mid}.timeout", m.timeout)]
    for gid, g in doc.groups.items():
        targets.append((f"groups.{gid}.then", g.then))
    targets += [(f"doors.{did}.{w}", t) for did, d in doc.doors.items() for w, t in (("open", d.open), ("closed", d.closed))]
    for path, t in sorted(targets, key=lambda x: x[0]):
        if isinstance(t, ToVoicemail) and t.voicemail in doc.users and not doc.users[t.voicemail].voicemail:
            out.append(Problem(path, "voicemail_off", f"{doc.users[t.voicemail].name}’s voicemail is switched off, so callers who get here hear it ring and then the call ends."))
    for base, rules, _owner in _rule_blocks(doc):
        for kind in calls.KINDS:
            o = getattr(rules, kind)
            if isinstance(o, ToVoicemail) and o.voicemail in doc.boxes and not doc.boxes[o.voicemail].email:
                out.append(Problem(f"{base}.{kind}", "box_no_email", f"Nobody is emailed when a message arrives in the {doc.boxes[o.voicemail].name}: "
                                   "it is heard by dialing *98 and its number."))
    return sorted(out)


def problems(doc: PhoneSystem, validated_locations: Mapping[str, AbstractSet[str]], assigned: Optional[AbstractSet[str]] = None,
             adopted: bool = False, apps: bool = False) -> List[Problem]:
    """Every problem in the document, sorted by path. `validated_locations`: site id -> the emergency locations validated for that site.
    `assigned`: the numbers Photon has assigned to this organization (the held-number inventory); a document may only use those (security
    review C2). Every caller that publishes passes it; None is for checking a document's own consistency alone. `adopted`: the phone system
    was taken over in place (decision 32); where calls ring stays as the engine has it there (docs/A1-PLAN.md D11). `apps`: the phone
    system's engine serves the PhotonVox app (its instance has a gateway); until then calls ring everywhere (A1 lands dormant, §1)."""
    out: List[Problem] = []
    held = set(doc.numbers)
    if assigned is not None:
        for number in sorted(held - set(assigned)):
            out.append(Problem(f"numbers.{number}", "number_not_assigned", "This number is not one of the organization's: Photon assigns numbers."))

    for sid, site in doc.sites.items():
        p = f"sites.{sid}"
        if site.emergency_location not in validated_locations.get(sid, ()):
            out.append(Problem(f"{p}.emergency_location", "emergency_location_unvalidated",
                               "This site's emergency address has not been validated. A site gets no phones until it is (911)."))
        if site.emergency_number not in held:
            out.append(Problem(f"{p}.emergency_number", "not_held", "The emergency number must be one of the organization's numbers, so a 911 call back rings someone."))
        if site.caller_id not in held:
            out.append(Problem(f"{p}.caller_id", "not_held", "Calls can show only the organization's own numbers."))
        if site.hours is not None and site.hours not in doc.hours:
            out.append(Problem(f"{p}.hours", "unknown_hours", f"There are no hours called {site.hours!r}."))

    for num, n in doc.numbers.items():
        p = f"numbers.{num}"
        if n.site not in doc.sites:
            out.append(Problem(f"{p}.site", "unknown_site", "This number's site is not in the phone system."))
        for name, t in (("open", n.open), ("closed", n.closed)):
            if t is not None:
                prob = _target_problem(doc, t, f"{p}.{name}")
                if prob:
                    out.append(prob)
        hours = n.hours or (doc.sites[n.site].hours if n.site in doc.sites else None)
        if n.hours is not None and n.hours not in doc.hours:
            out.append(Problem(f"{p}.hours", "unknown_hours", f"There are no hours called {n.hours!r}."))
        if n.closed is not None and hours is None:
            out.append(Problem(f"{p}.closed", "no_hours", "A number with a closed outcome needs hours (its own, or its site's)."))

    for mid, m in doc.menus.items():
        for digit, t in sorted(m.options.items()):
            prob = _target_problem(doc, t, f"menus.{mid}.options.{digit}")
            if prob:
                out.append(prob)
        prob = _target_problem(doc, m.timeout, f"menus.{mid}.timeout") if m.timeout else None
        if prob:
            out.append(prob)

    for gid, g in doc.groups.items():
        for i, member in enumerate(g.members):
            if member not in doc.users:
                out.append(Problem(f"groups.{gid}.members.{i}", "unknown_user", f"There is no user {member!r}."))
        if len(set(g.members)) != len(g.members):
            out.append(Problem(f"groups.{gid}.members", "duplicate_member", "Someone is in this group twice."))
        if g.then is not None:
            prob = _target_problem(doc, g.then, f"groups.{gid}.then")
            if prob:
                out.append(prob)

    by_box: Dict[int, str] = {}
    for bid, b in sorted(doc.boxes.items()):
        if b.number in by_box:
            out.append(Problem(f"boxes.{bid}.number", "box_number_taken", f"Voicemail box number {b.number} is already {by_box[b.number]}'s."))
        else:
            by_box[b.number] = bid

    by_ext: Dict[str, str] = {}
    by_direct: Dict[str, str] = {}
    called_back = _called_back_in_the_app_only(doc)
    for uid, u in doc.users.items():
        p = f"users.{uid}"
        if u.site not in doc.sites:
            out.append(Problem(f"{p}.site", "unknown_site", "This user's site is not in the phone system."))
        elif doc.sites[u.site].outside_prefix and u.extension.startswith(doc.sites[u.site].outside_prefix):
            out.append(Problem(f"{p}.extension", "extension_prefix", f"At this site {doc.sites[u.site].outside_prefix} starts an outside call, so no extension may start with it."))
        if u.extension in RESERVED:
            out.append(Problem(f"{p}.extension", "extension_reserved", f"{u.extension} is a service number (911, 988, 311…), or one dialed after 8 or 9 for an outside line, and can't be an extension."))
        if u.extension in by_ext:
            out.append(Problem(f"{p}.extension", "extension_taken", f"Extension {u.extension} is already {by_ext[u.extension]}'s."))
        else:
            by_ext[u.extension] = uid
        if u.direct_number is not None:
            if u.direct_number not in held:
                out.append(Problem(f"{p}.direct_number", "not_held", "A direct number must be one of the organization's numbers."))
            if u.direct_number in by_direct:
                out.append(Problem(f"{p}.direct_number", "direct_taken", f"That number is already {by_direct[u.direct_number]}'s direct number."))
            else:
                by_direct[u.direct_number] = uid
        elif u.show == "direct":
            out.append(Problem(f"{p}.show", "no_direct_number", "This user has no direct number to show."))
        if u.caller_id and u.caller_id not in held:
            out.append(Problem(f"{p}.caller_id", "not_held", "What a user's calls show must be one of the organization's numbers."))
        if u.ring != "everywhere" and (adopted or not apps):
            # Not on an engine without the app's gateway: "app only" would reach no phone there (A1 lands dormant). Nor, in A1, on a domain
            # taken over in place: its extensions' SIP passwords are not PhotonVox's (decision 32), and a dial string set by hand there must
            # never be written over (D11).
            out.append(Problem(f"{p}.ring", "ring_not_available", "Where calls ring can't be changed on this phone system yet."))
        elif uid in called_back:
            out.append(Problem(f"{p}.ring", "ring_emergency_callback",
                               "A 911 call-back number rings this user, so their calls must also ring their desk phone: it may be the phone that "
                               "called 911."))

    for did, d in doc.doors.items():
        p = f"doors.{did}"
        if d.site not in doc.sites:
            out.append(Problem(f"{p}.site", "unknown_site", "This door's site is not in the phone system."))
        elif doc.sites[d.site].outside_prefix and d.extension.startswith(doc.sites[d.site].outside_prefix):
            out.append(Problem(f"{p}.extension", "extension_prefix", f"At this site {doc.sites[d.site].outside_prefix} starts an outside call, so no extension may start with it."))
        if d.extension in RESERVED:
            out.append(Problem(f"{p}.extension", "extension_reserved", f"{d.extension} is a service number (911, 988, 311…), or one dialed after 8 or 9 for an outside line, and can't be an extension."))
        if d.extension in by_ext:
            out.append(Problem(f"{p}.extension", "extension_taken", f"Extension {d.extension} is already {by_ext[d.extension]}'s."))
        else:
            by_ext[d.extension] = did
        for name, t in (("open", d.open), ("closed", d.closed)):
            if t is not None:
                prob = _target_problem(doc, t, f"{p}.{name}")
                if prob:
                    out.append(prob)
        hours = d.hours or (doc.sites[d.site].hours if d.site in doc.sites else None)
        if d.hours is not None and d.hours not in doc.hours:
            out.append(Problem(f"{p}.hours", "unknown_hours", f"There are no hours called {d.hours!r}."))
        if d.closed is not None and hours is None:
            out.append(Problem(f"{p}.closed", "no_hours", "A door with an after-hours outcome needs hours (its own, or its site's)."))

    for pid, pg in doc.pages.items():
        p = f"pages.{pid}"
        if pg.site not in doc.sites:
            out.append(Problem(f"{p}.site", "unknown_site", "This paging group's site is not in the phone system."))
        elif doc.sites[pg.site].outside_prefix and pg.extension.startswith(doc.sites[pg.site].outside_prefix):
            out.append(Problem(f"{p}.extension", "extension_prefix", f"At this site {doc.sites[pg.site].outside_prefix} starts an outside call, so no extension may start with it."))
        if pg.extension in RESERVED:
            out.append(Problem(f"{p}.extension", "extension_reserved", f"{pg.extension} is a service number (911, 988, 311…), or one dialed after 8 or 9 for an outside line, and can't be an extension."))
        if pg.extension in by_ext:
            out.append(Problem(f"{p}.extension", "extension_taken", f"Extension {pg.extension} is already {by_ext[pg.extension]}'s."))
        else:
            by_ext[pg.extension] = pid
        for i, m in enumerate(pg.members):
            if m not in doc.users:
                out.append(Problem(f"{p}.members.{i}", "unknown_user", f"There is no user {m!r}."))
        if len(set(pg.members)) != len(pg.members):
            out.append(Problem(f"{p}.members", "duplicate_member", "Someone is in this paging group twice."))

    for bid, b in sorted(doc.boxes.items()):           # a box is reached as *99<number>: it may not be the number of a person, a door or a paging group
        if str(b.number) in by_ext:
            out.append(Problem(f"boxes.{bid}.number", "box_number_extension", f"Voicemail box number {b.number} is already extension {b.number} ({by_ext[str(b.number)]})."))

    out.extend(_loops(doc))
    out.extend(_rule_problems(doc))
    out.extend(_rule_loops(doc))
    out.extend(_callback_problems(doc))
    out.extend(_backup_problems(doc))
    return sorted(out)
