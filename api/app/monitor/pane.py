"""The customer level of the monitoring pane (docs/STEP5-PLAN.md §3.12, WP6): what the Dashboard's Phones card and its problems say, and the
line the suite's home dashboard shows (GET /v1/summary), from what the monitor stored (endpoint_status, system_status, instance_health and
the open problems), never from a read of the engine. Pure: no I/O and no clock (every function is given `now`); app/monitor/reads.py reads
the rows and routes/dashboard.py and routes/summary.py call these. CRITICAL (tests/check_critical.py): this is what customers are told about
their phones, so the pane, the alerts (WP7) and the PhotonConsole feed (WP10) agree (decision 10).

The words are the rules' own (rules.phone_verdict for each phone, the problems' words as the rules wrote them); this module chooses which
apply, and counts:
- `view`: whether the stored snapshot can be shown. `none` (the monitor has not read this phone system yet), `stale` (it has stopped
  reading it: older than SNAPSHOT_STALE_S), `engine_down` (the engine reports itself broken, or the organization's engine problem is open),
  `blind` (PhotonVox cannot read this phone system: its agent does not answer), or `ok`. Only `ok` shows phones as online or offline; the
  others say so in one sentence and the counts are not given (null, never 0).
- `phones`: the Phones card. A phone is an endpoint the rules monitor (rules.site_members: a user's extension or a door station that a
  fixed device has used, or that an admin marked "expected"). An extension no phone has used is "without a phone", never "offline"
  (decision 5): Hickory's "7 of 10" becomes "7 of 7 online · 3 extensions without a phone". The PhotonVox app and softphones never make
  a phone online (classify); app registrations are counted on their own. Phones the rules hold unknown (the engine restarted or is
  reconnecting phones, PhotonVox is checking whether the site or the engine is the cause, or a read is missing) are "being checked", with
  the rules' words for why (§3.1: "The phone engine restarted; phones are reconnecting."), never offline and never counted as down.
- `troubles`: the organization's open customer problems at the person's sites (and those with no site: the engine, the carrier), the
  most urgent first. Staff problems never reach this module.
- `org_line` and `across`: /v1/summary's line for one organization (with its sites) and across every organization a person reaches.

Hooks (§3.13): GDMS reaches `phone_verdict` with Step 4 (`gdms` is None here, and the route's `sources.gdms` says only whether Photon's
GDMS account is connected); A1's app devices are `Endpoint.app_devices`, never a desk phone.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Collection, Dict, List, Mapping, Optional, Sequence, Tuple

from app.monitor import rules
from app.monitor.rules import WORKING, Endpoint, Problem

# A snapshot older than this is not shown (decision 9: while it is stale the pane says so). The rules' own staleness (STALE_AFTER_S, about
# four missed reads) plus the slowest `live` cadence an instance may set: the monitor writes `system_status.live_at` on every read, good or
# not, so a fresh snapshot is never older than one round.
SNAPSHOT_STALE_S = rules.STALE_AFTER_S + rules.LIVE_EVERY_MAX_S
VIEWS = ("ok", "none", "stale", "engine_down", "blind")
NONE_WORDS = "Live phone status isn't available yet."
STALE_WORDS = "Live phone status isn't available right now."
BLIND_WORDS = "We can't see this phone system right now."
NEVER_WORDS = "Expected, but no phone has connected to it yet."
NOT_MONITORED = "phones not monitored yet"          # /v1/summary before the monitor has read the phone system
SUMMARY_MAX = 120                                   # the summary contract's maxLength
# Where the profile does not ping, presence is "registered" (decision 4): the card says once that a pulled cable shows only as the
# registration expires (the tail of rules.phone_verdict's words for working_unverified; tests/unit/test_monitor_pane.py keeps them level).
UNVERIFIED_WORDS = "This engine doesn't ping phones, so a pulled cable shows only when the registration expires."
SOME_UNVERIFIED_WORDS = "This engine doesn't ping some of these phones, so a pulled cable there shows only when the registration expires."
# Why phones read unknown, the engine's own word first (rules.HOLD_REASONS), then PhotonVox's silence; and the summary's few words for it.
CHECKING_ORDER = {"engine": 0, "held": 1, "stale": 2, "blind": 3}
CHECKING_SHORT = {"restarted": "the phone engine restarted", "engine": "the phone engine is reconnecting phones"}

# The kinds that make an organization's line `down` (its calls or 911 are affected); the others need a look (`attention`).
DOWN_KINDS = frozenset({"site_offline", "engine_down", "trunk_trouble", "emergency_route_down"})
# The most urgent first: 911 before anything, then what affects everyone, then sites, then phones and the rest.
URGENCY = {"emergency_call": 0, "emergency_route_down": 0, "engine_down": 1, "trunk_trouble": 1, "site_offline": 2}
SEVERITY_RANK = {"error": 0, "warning": 1}
# A few words for the summary line, which has room for one sentence.
SHORT = {"engine_down": "Photon's phone engine isn't working right", "emergency_route_down": "911 calls will not go through right now",
         "trunk_trouble": "outside calls are not getting through", "emergency_call": "911 was called",
         "emergency_address_invalid": "a 911 address needs fixing"}
# A 933 call (the 911 address check, made after every change to production) opens an emergency_call too (collector.emergency_want). It is
# shown, never told as "911 was called", and needs no one's attention (§3.7: "Only 911; 933 is shown with no email").
ADDRESS_CHECK = "933 was called (the 911 address check)"


@dataclass(frozen=True)
class Stored:
    """What the monitor stored for one phone system, as app/monitor/reads.py reads it."""
    endpoints: Tuple[Endpoint, ...] = ()
    live_at: Optional[datetime] = None          # system_status.live_at: its latest `live` read, good or not; None: never read
    live_ok: bool = False
    failing_since: Optional[datetime] = None    # the first failed `live` read of the run in progress (system_status.rules_state)
    instance: str = "unknown"                   # instance_health.state (rules.INSTANCE_STATES)
    instance_since: Optional[datetime] = None
    sites: Mapping[str, str] = field(default_factory=dict)      # site id -> the state the rules last gave it (instance_health.rules_state)
    problems: Tuple[Problem, ...] = ()          # the organization's open customer problems (cleared ones inside their hold too)
    restarted_at: Optional[datetime] = None     # FreeSWITCH's latest restart (instance_health.rules_state): §3.1's restart sentence for its grace


@dataclass(frozen=True)
class View:
    state: str                                  # one of VIEWS
    since: Optional[datetime] = None
    words: Optional[str] = None


def _age(now: datetime, t: datetime) -> float:
    return (now - t).total_seconds()


def _iso(t: Optional[datetime]) -> Optional[str]:
    return t.strftime("%Y-%m-%dT%H:%M:%SZ") if t else None


def _open(p: Problem) -> bool:
    """Open and not yet back to normal (a cleared problem waits out its hold before it closes)."""
    return p.cleared_at is None


def view(st: Stored, now: datetime) -> View:
    if st.live_at is None:
        return View("none", None, NONE_WORDS)
    if _age(now, st.live_at) > SNAPSHOT_STALE_S:
        return View("stale", st.live_at, STALE_WORDS)
    down = [p.since or p.opened_at for p in st.problems if p.kind == "engine_down" and p.audience == "customer" and _open(p)]
    if st.instance == "engine_down" or down:
        since = min(down + ([st.instance_since] if st.instance == "engine_down" and st.instance_since else []), default=None)
        return View("engine_down", since, rules.CUSTOMER_ENGINE_WORDS)
    if not st.live_ok and (st.instance in ("blind", "unknown")
                           or (st.failing_since is not None and _age(now, st.failing_since) >= rules.STALE_AFTER_S)):
        return View("blind", st.failing_since or st.instance_since, BLIND_WORDS)
    return View("ok")


def site_state(st: Stored, site_id: str, endpoints: Sequence[Endpoint]) -> str:
    """The state the rules last gave the site; one they have not judged yet reads from its phones alone."""
    return st.sites.get(site_id) or rules.site_verdict(endpoints, None).state


def _outage(st: Stored, site_id: str) -> Optional[Problem]:
    return next((p for p in st.problems if p.kind == "site_offline" and p.site_id == site_id and _open(p)), None)


def _own_problem(st: Stored, e: Endpoint) -> bool:
    return any(p.kind == "phone_offline" and p.subject == f"endpoint:{e.id}" for p in st.problems)


def _count(members: Sequence[Endpoint], shown: bool) -> Dict[str, Optional[int]]:
    def n(states: Collection[str]) -> Optional[int]:
        return sum(1 for e in members if e.state in states) if shown else None
    return {"online": n(WORKING), "offline": n(("offline",)), "unknown": n(("unknown",)), "total": len(members)}


def _site_words(state: str, outage: bool, c: Mapping[str, Optional[int]]) -> Tuple[str, str]:
    """(the summary's state, a few words) for one site whose snapshot can be shown. Its outage problem open is `down` whatever the rules'
    latest state (a problem is held while its site reads unknown)."""
    on, total = c["online"], c["total"]
    if outage or state == "outage":
        return "down", f"Lost its connection · {on} of {total} phones online"
    if state in ("some_offline", "phone_or_site"):
        return "attention", f"{on} of {total} phones online"
    if state == "unknown" and c["unknown"]:
        return "unknown", "Checking the phones"
    # the rules still hold the site (an engine event's grace) but every one of its phones reads again: what they read, never "checking"
    return ("attention" if c["offline"] else "ok"), f"{on} of {total} phones online"


def checking(st: Stored, members: Sequence[Endpoint], now: datetime, instance: str = "ok") -> Optional[Dict[str, Any]]:
    """Why phones read unknown, in the rules' words, when any do (None otherwise): within ENGINE_GRACE_S of FreeSWITCH restarting, §3.1's
    "The phone engine restarted; phones are reconnecting."; else the engine's own word first (rules.UNKNOWN_WORDS), then PhotonVox checking
    whether the site or the engine is the cause (HELD_WORDS), then a missing read, then PhotonVox unable to see. `since`: the restart, else
    the earliest of those phones."""
    held = [e for e in members if e.state == "unknown"]
    if not held:
        return None
    first = min(held, key=lambda e: CHECKING_ORDER.get(e.reason or "", len(CHECKING_ORDER)))
    restart = first.reason != "blind" and st.restarted_at is not None and _age(now, st.restarted_at) < rules.ENGINE_GRACE_S
    since = st.restarted_at if restart else min((e.state_since for e in held if e.reason == first.reason and e.state_since), default=None)
    return {"reason": "restarted" if restart else first.reason,
            "words": rules.RESTART_WORDS if restart else rules.phone_verdict(first, None, "unknown", instance).words, "since": _iso(since)}


def phones(st: Stored, sites: Sequence[Tuple[str, str]], now: datetime) -> Dict[str, Any]:
    """The Phones card for the sites given ((id, name): the one chosen, or every site the person may view, in order)."""
    v = view(st, now)
    shown = v.state == "ok"
    names = dict(sites)
    eps = [e for e in st.endpoints if e.site_id in names and e.state != "removed"]
    members = rules.site_members(eps)
    arg = "blind" if st.instance == "blind" else "ok"      # a blind instance whose phone system `live` still reads: its phones as read
    states = {sid: site_state(st, sid, [e for e in eps if e.site_id == sid]) if shown else "unknown" for sid in names}
    offline = []
    for e in sorted((e for e in members if e.state == "offline"), key=lambda e: (e.state_since or now, e.extension)) if shown else []:
        verdict = rules.phone_verdict(e, None, states[e.site_id], arg)
        offline.append({"id": e.id, "extension": e.extension, "name": e.name, "kind": e.kind, "site": e.site_id, "since": _iso(e.state_since),
                        "verdict": verdict.code, "tone": verdict.tone, "whose": verdict.whose,
                        "words": NEVER_WORDS if e.first_seen_at is None and verdict.code == "offline" else verdict.words,
                        # at a site whose outage is one problem, a phone that went with it is told by the site's sentence
                        "folded": states[e.site_id] == "outage" and not _own_problem(st, e)})
    rows = []
    for sid, name in sites:
        group = [e for e in members if e.site_id == sid]
        if not group:
            continue
        c = _count(group, shown)
        outage = _outage(st, sid) if shown else None
        summary, short = _site_words(states[sid], outage is not None, c) if shown else ("unknown", v.words or "")
        rows.append({"id": sid, "name": name, "state": states[sid], "outage": outage is not None or states[sid] == "outage", **c,
                     "since": _iso((outage.since or outage.opened_at) if outage else None),
                     "words": outage.words if outage is not None else short, "summary": summary, "short": short})
    c = _count(members, shown)
    unverified = sum(1 for e in members if e.state == "working_unverified") if shown else None
    return {
        "state": v.state, "words": v.words, "since": _iso(v.since), "as_of": _iso(st.live_at), "stale": v.state in ("none", "stale"),
        **c, "offline": offline,
        # phones the rules hold unknown: being checked, and why (never offline, never counted against the site)
        "checking": checking(st, members, now, arg) if shown else None,
        # registered on a profile that does not ping (decision 4): online, but a pulled cable shows only as the registration expires
        "unverified": unverified,
        "unverified_words": (UNVERIFIED_WORDS if unverified == c["online"] else SOME_UNVERIFIED_WORDS) if unverified else None,
        # extensions no phone has used (decision 5): not offline; one only the PhotonVox app or a softphone has used is among them
        "no_phone": sum(1 for e in eps if e.state == "never_seen" and not e.monitored),
        "app_only": sum(1 for e in eps if e.state == "never_seen" and not e.monitored and e.app_devices),
        "not_monitored": sum(1 for e in eps if not e.monitored and e.state != "never_seen"),
        "devices": sum(len(e.devices) for e in members if e.state in WORKING) if shown else None,
        "apps": sum(len(e.app_devices) for e in eps),
        "sites": rows,
    }


# ---- the problems (§3.7), worst first ----

def troubles(st: Stored, sites: Sequence[Tuple[str, str]], people: Optional[Mapping[str, str]] = None,
             meanwhile: Optional[Mapping[str, str]] = None) -> List[Dict[str, Any]]:
    """The organization's open customer problems at the sites given and those with no site (the engine's, the carrier's, 911's).
    `people`: person id -> name (who acknowledged). `meanwhile`: subject -> what callers get meanwhile ("calls go to voicemail")."""
    names, people, meanwhile = dict(sites), people or {}, meanwhile or {}
    mine = [p for p in st.problems if p.audience == "customer" and (p.site_id is None or p.site_id in names)]
    mine.sort(key=lambda p: (not _open(p), URGENCY.get(p.kind, 3), SEVERITY_RANK.get(p.severity, 2), p.since or p.opened_at, p.subject))
    return [{"id": p.id, "kind": p.kind, "severity": p.severity, "whose": p.whose, "words": p.words, "since": _iso(p.since or p.opened_at),
             "site": p.site_id, "site_name": names.get(p.site_id or ""), "cleared_at": _iso(p.cleared_at),
             "meanwhile": meanwhile.get(p.subject),
             "acknowledged": {"at": _iso(p.acknowledged_at), "by": people.get(p.acknowledged_by or ""), "note": p.note}
             if p.acknowledged_at else None} for p in mine]


SITE_VOICEMAIL = "Meanwhile, calls to these phones go to voicemail."
SITE_UNANSWERED = "Meanwhile, calls to these phones go unanswered."
PHONE_VOICEMAIL = "Meanwhile, calls to this phone go to voicemail."
PHONE_UNANSWERED = "Meanwhile, calls to this phone go unanswered."
# The PhotonVox app still connected on the extension, and the user's calls ring it (A1's `ring` is not "desk"): the extension is
# registered, so the site's `unreachable` does not apply; calls ring the app, then go to the user's voicemail when it is on.
PHONE_APP_VOICEMAIL = "Meanwhile, calls to this phone ring the PhotonVox app, then go to voicemail."
PHONE_APP = "Meanwhile, calls to this phone ring the PhotonVox app."
SITE_APP_VOICEMAIL = "Meanwhile, calls to these phones ring the PhotonVox app where it is connected, and otherwise go to voicemail."
SITE_APP_UNANSWERED = "Meanwhile, calls to these phones ring the PhotonVox app where it is connected, and otherwise go unanswered."


def routed_words(words: str, whole_site: bool) -> str:
    """What callers get while a phone (or a site's phones) is offline, where a call rule sends them: `words` is the rule's outcome as
    app/document/calls.py says it ("go to the General mailbox", "ring Pat", "end")."""
    what = "this phone" if not whole_site else "these phones"
    return f"Meanwhile, calls to {what} {words}." if words != "end" else f"Meanwhile, calls to {what} go unanswered."


def meanwhile(problems: Sequence[Problem], unreachable: Mapping[str, str], voicemail: Mapping[str, bool],
              apps: Optional[Mapping[str, str]] = None, routed: Optional[Mapping[str, str]] = None,
              site_routed: Optional[Mapping[str, str]] = None) -> Dict[str, str]:
    """subject -> what callers get while the phones are offline (§3.7's "what callers get meanwhile"), from the published document: the
    site's `unreachable` (voicemail or none) and, for one user's phone, that user's own voicemail (`voicemail`: extension -> on). `apps`:
    extension -> its site, for the users whose calls ring the PhotonVox app, connected now. A door station has no voicemail and no such
    line. `routed` (extension -> words) and `site_routed` (site -> words): where a call rule sends calls to an offline phone (the document's
    `calls.offline_by_extension`), which then says so in its words instead."""
    apps, routed, site_routed = apps or {}, routed or {}, site_routed or {}
    out = {}
    for p in problems:
        how = unreachable.get(p.site_id or "")
        if how is None:
            continue
        ext = str(p.data.get("extension"))
        if p.kind == "site_offline" and p.site_id in site_routed:
            out[p.subject] = routed_words(site_routed[str(p.site_id)], True)
        elif p.kind == "phone_offline" and ext in routed and ext not in apps:
            out[p.subject] = routed_words(routed[ext], False)
        elif p.kind == "site_offline":
            app = p.site_id in apps.values()
            out[p.subject] = ((SITE_APP_VOICEMAIL if app else SITE_VOICEMAIL) if how == "voicemail"
                              else SITE_APP_UNANSWERED if app else SITE_UNANSWERED)
        elif p.kind == "phone_offline" and ext in voicemail:
            if ext in apps:
                out[p.subject] = PHONE_APP_VOICEMAIL if voicemail[ext] else PHONE_APP
            else:
                out[p.subject] = PHONE_VOICEMAIL if how == "voicemail" and voicemail[ext] else PHONE_UNANSWERED
    return out


# ---- /v1/summary ----

@dataclass(frozen=True)
class Line:
    """One organization's line. `online`/`total`: the phones it counted (None: not monitored now, or not the person's to see)."""
    state: str
    summary: str
    sites: Tuple[Tuple[str, str, str], ...] = ()      # (site id, state, summary)
    online: Optional[int] = None
    total: Optional[int] = None
    viewer: bool = True


def address_check(p: Problem) -> bool:
    """A 933 call: the 911 address check, not a 911 call."""
    return p.kind == "emergency_call" and str((p.data or {}).get("dialed")) == "933"


def cut(text: str) -> str:
    return text if len(text) <= SUMMARY_MAX else text[:SUMMARY_MAX - 1].rstrip() + "…"


def org_line(base: Tuple[str, str], published: bool, viewer: bool, st: Stored, sites: Sequence[Tuple[str, str]], now: datetime) -> Line:
    """`base`: the phone system's own state and words (app/routes/summary.py `_line`). `viewer`: the person may view the phone system
    (vox.phone_system.view); `sites`: the sites they may view it at. A person who may not view it gets the phone system's state alone."""
    state, head = base
    if not published or not viewer:
        return Line(state, cut(head), viewer=viewer)
    v = view(st, now)
    attention = state == "attention"
    if v.state == "none":
        return Line(state, cut(f"{head} · {NOT_MONITORED}"))
    if v.state == "engine_down":
        return Line("down", cut(rules.CUSTOMER_ENGINE_WORDS))
    if v.state != "ok":
        why = "phone status isn't available right now" if v.state == "stale" else "we can't see the phones right now"
        return Line("attention" if attention else "unknown", cut(f"{head} · {why}"))
    card = phones(st, sites, now)
    names = dict(sites)
    live = [p for p in st.problems if p.audience == "customer" and _open(p) and (p.site_id is None or p.site_id in names)]
    kinds = {p.kind for p in live if not address_check(p)}
    on, total, unknown = card["online"], card["total"], card["unknown"]
    if not total:
        parts = ["No phones connected yet"]
    elif unknown == total:                      # not one phone known online: never "0 of N online", which reads as an outage
        parts = ["Checking the phone" if total == 1 else f"Checking all {total} phones"]
    elif unknown and not on:
        parts = [f"Checking {unknown} of {total} phones"]
    else:
        parts = [f"{on} of {total} phones online"] + ([f"{unknown} being checked"] if unknown else [])
    why = (card["checking"] or {}).get("reason")
    parts += [CHECKING_SHORT[why]] if why in CHECKING_SHORT else []
    parts += [f"{names[p.site_id]} lost its connection" for p in sorted(live, key=lambda p: (p.since or p.opened_at, p.subject))
              if p.kind == "site_offline" and p.site_id in names]
    parts += [SHORT[k] for k in SHORT if k in kinds]
    parts += [ADDRESS_CHECK] if any(address_check(p) for p in live) else []
    if attention:
        parts.append(head)
    site_lines = tuple((s["id"], s["summary"], cut(s["short"])) for s in card["sites"])
    if kinds & DOWN_KINDS or any(s[1] == "down" for s in site_lines):
        out = "down"
    elif kinds or card["offline"] or attention:
        out = "attention"
    elif unknown:                               # phones the rules hold unknown and nothing else wrong: the product cannot tell yet
        out = "unknown"
    else:
        out = "ok"
    return Line(out, cut(" · ".join(parts)), site_lines, on, total)


RANK = {"down": 0, "attention": 1, "ok": 2, "unknown": 3}


def across(lines: Sequence[Line], systems: int, orgs: int) -> Tuple[str, str]:
    """The line across every organization a person reaches (the demo organization is left out by the caller). `lines`: one per phone
    system; `systems` of them in `orgs` organizations."""
    if not orgs:
        return "unknown", "No organizations in PhotonVox"
    if systems == 0:
        return "unknown", f"No phone systems yet across {orgs} organization{'s' if orgs != 1 else ''}"
    where = f"across {orgs} organization{'s' if orgs != 1 else ''}"
    need = sum(1 for ln in lines if ln.state in ("down", "attention"))
    state = min((ln.state for ln in lines), key=lambda s: RANK[s])          # the worst; ok before unknown (one known is enough)
    counted = [ln for ln in lines if ln.total is not None]
    head = f"{need} of {systems} phone systems need attention" if need else None
    if counted:
        phones_part = f"{sum(ln.online or 0 for ln in counted)} of {sum(ln.total or 0 for ln in counted)} phones online {where}"
        return state, cut(" · ".join(x for x in (head, phones_part) if x))
    head = head or f"{systems} phone system{'s' if systems != 1 else ''} up to date"
    suffix = f" · {NOT_MONITORED}" if any(ln.viewer for ln in lines) else ""
    return state, cut(f"{head} {where}{suffix}")
