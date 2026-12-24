"""The extension and phone level of the monitoring pane (docs/STEP5-PLAN.md §3.12, WP8): the Phones page's rows, one per extension (each
user's and each door station's in the published document), and one extension's page, from what the monitor stored and Step 4's phone
records; never from a read of the engine (Check now is the one read, and it changes nothing stored). Pure: no I/O and no clock (every
function is given `now`); app/routes/extensions.py reads the rows and calls these. CRITICAL (tests/check_critical.py): this is what an admin
is told of each phone and what they may do about it.

- **The phone level is an extension until Step 4's GDMS data is wired** (decision 12): its devices as the engine listed them at the
  monitor's last read, their history (status_event), its problems and what may be done. Step 4's phones (per MAC, with GDMS's own status)
  are listed on their user's extension.
- **Two sources** (§3.6): the verdict is rules.phone_verdict's, given GDMS's view of the extension's phones (`grandstream`) when Photon's
  GDMS account is connected and one of them was read within GDMS_STALE_S and at least GDMS_SETTLE_S after the engine last saw the
  extension change (a read from before the change says nothing of now); the engine's alone otherwise. A site in outage stays the site's:
  GDMS's "online" never turns it into a setup problem per phone. "Not connected yet" is neutral, never a failure.
- **The PhotonVox app beside the desk phone** (§3.13): every device on the extension is listed with its class (desk phone, door station,
  softphone, the PhotonVox app, an unrecognized device). The app and softphones never make an extension online (classify, rules.observe).
- **Actions** (rules.actions_for): what is safe without GDMS is available (Check now, the expectation, acknowledging a problem, where calls
  go); rebooting, re-provisioning, factory reset and moving a phone are listed disabled with their reason.
- **Rows worst first** (VERDICT_ORDER, then the tone): offline, then a setup problem, being checked, working, an extension set to "not
  monitored" that is not working (neutral, never red: it never raises a problem), app only, no phone yet.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from typing import Any, Collection, Dict, FrozenSet, List, Mapping, Optional, Sequence, Tuple

from app.monitor import pane, providers, rules
from app.monitor.classify import Device, MonitorSettings, describe
from app.monitor.pane import Stored, View
from app.monitor.rules import Endpoint, EndpointSpec, Verdict

# GDMS's status of a phone older than this is not known (three of Step 4's reads of a settled phone: app/phones/enroll.py SETTLED_S;
# tests/unit/test_monitor_phone_level.py keeps them level). The verdict is then the engine's alone.
GDMS_STALE_S = 900
# A GDMS reading decides only when it was taken this long after the engine last saw the extension change (its endpoint's state_since): GDMS
# notices a phone going or coming by its own heartbeat, so a read soon after the change may still say what was true before it. Two of
# Step 4's reads of a settled phone. An estimate until GDMS's own detection time is measured (STEP5-PLAN §5).
GDMS_SETTLE_S = 600
EVENTS_MAX = 50                    # an extension's page shows its last 50 state changes
CHECKS_PER_MINUTE = 6              # Check now, per organization (§3.12)

# The worst first: offline (the phone, or its site), a setup problem, being checked, working, then an extension set to "not monitored" that
# is not working (NOT_MONITORED_ORDER), only the app or a softphone, no phone yet.
VERDICT_ORDER = {"offline": 0, "site_offline": 0, "config_problem": 1, "unknown": 2, "working": 3, "app_only": 5, "no_phone": 6, "removed": 7}
NOT_MONITORED_ORDER = 4
TONE_ORDER = {"error": 0, "warning": 1, "info": 2, "neutral": 3, "good": 4}
CLASS_NAMES = {"app": "PhotonVox app", "door": "Door station", "desk": "Desk phone", "soft": "Softphone", "unknown": "Unrecognized device"}
PING_WORDS = {"reachable": "Answers pings", "unreachable": "Not answering pings", "other": "Not pinged"}
NOT_PINGED = "Registered (this engine doesn't ping it)"

# The Grandstream column: GDMS's view of the extension's phones (Step 4), each state with its tone and words.
GDMS_COLUMN: Dict[str, Tuple[str, str]] = {
    "not_connected": ("neutral", "Not connected yet"),        # Photon's GDMS account is not connected: never a failure
    "no_phone": ("neutral", "No phone added"),                # connected, but no phone was added on this extension
    "adding": ("info", "Being added"),
    "removing": ("info", "Being removed"),
    "failed": ("error", "Not added"),
    "online": ("good", "Online"),
    "abnormal": ("warning", "Abnormal"),
    "offline": ("error", "Offline"),
    "missing": ("warning", "Not found in GDMS"),
    "unknown": ("neutral", "Status not known yet"),
    "earlier": ("neutral", "Not checked since the change"),   # read recently, but before the engine saw the extension change (GDMS_SETTLE_S)
    "stale": ("neutral", "Not checked recently"),
}
SEEN = ("online", "abnormal", "offline")      # GDMS's words that reach the verdict, the best first (one phone online is enough for calls)

ENGINE_WORDS = {"working": "Registered", "working_unverified": "Registered", "never_seen": "No phone registered", "unknown": "Being checked"}
OFFLINE_ENGINE_WORDS = {"unreachable": "Not answering pings", "absent": "No phone registered"}

NO_PHONE_WORDS = "No phone has connected to this extension yet."      # rules.phone_verdict's for an extension no phone has used
EXPECT_WORDS = {"yes": "Expected: monitored even before a phone connects to it.", "no": "Not monitored: it never raises a problem."}
AUTO_ON = "Monitored, since a phone has connected to it."
AUTO_OFF = "Monitored once a phone connects to it."

STATE_WORDS = {"working": "Working", "working_unverified": "Registered (not pinged)", "never_seen": "No phone connected",
               "removed": "Removed from the phone system"}
REASON_WORDS = {"unreachable": "Offline: not answering pings", "absent": "Offline: not registered",
                "engine": "Being checked: the phone engine is reconnecting phones",
                "held": "Being checked: is it the site or the phone system?", "stale": "Being checked: no fresh read",
                "blind": "Not visible: PhotonVox can't see the phone system"}
RENUMBERED = "extension changed"     # rules.step's detail for a renumbered extension

# Where calls go while the phone is offline (the site's `unreachable`, the user's voicemail, the PhotonVox app): pane.meanwhile's rules, said
# for the phone's page whether or not it is offline now (tests/unit/test_monitor_phone_level.py holds the two level).
CALLS_VOICEMAIL = "While this phone is offline, calls to it go to voicemail."
CALLS_UNANSWERED = "While this phone is offline, calls to it go unanswered."
CALLS_APP_VOICEMAIL = "While this phone is offline, calls to it ring the PhotonVox app, then go to voicemail."
CALLS_APP = "While this phone is offline, calls to it ring the PhotonVox app."

CHECK_WORDS = {"up": "Connected now: registered and answering pings.",
               "up_unverified": "Registered now. This engine doesn't ping it, so this can't tell whether it is still plugged in.",
               "unreachable": "Registered, but not answering pings now: the phone, its network cable or its power.",
               "absent": "No phone is registered on this extension now."}
CHECK_APP_ONLY = "Only the PhotonVox app is connected now; no phone is registered on this extension."
CHECK_SOFT_ONLY = "Only a softphone is connected now; no phone is registered on this extension."
CHECK_APP_TOO = " The PhotonVox app is connected too."
CHECK_FAILED = "The phone system did not answer. Try again in a minute."


def _iso(t: Optional[datetime]) -> Optional[str]:
    return t.strftime("%Y-%m-%dT%H:%M:%SZ") if t else None


def _age(now: datetime, t: datetime) -> float:
    return (now - t).total_seconds()


# ---- what one request knows ----

@dataclass(frozen=True)
class Level:
    """The phone system's stored snapshot and whether it can be shown, Photon's GDMS account, and the instance's pinging profiles."""
    st: Stored
    now: datetime
    view: View
    endpoints: Mapping[str, Endpoint]          # by id, those not removed
    gdms: bool = False                         # Photon's GDMS account is connected (Step 4)
    pinging: FrozenSet[str] = frozenset()

    @classmethod
    def of(cls, st: Stored, now: datetime, gdms: bool = False, pinging: Collection[str] = ()) -> "Level":
        return cls(st, now, pane.view(st, now), {e.id: e for e in st.endpoints if e.state != "removed"}, gdms, frozenset(pinging))

    def endpoint(self, spec: EndpointSpec) -> Optional[Endpoint]:
        """The stored endpoint (None: the monitor has not listed it yet, which it does within one read of a published version)."""
        return self.endpoints.get(spec.id)

    def site(self, site_id: str) -> str:
        return pane.site_state(self.st, site_id, [e for e in self.endpoints.values() if e.site_id == site_id])

    @property
    def instance(self) -> str:
        """phone_verdict's instance: a blind instance whose phone system `live` still reads shows its phones as read (pane.phones)."""
        return "blind" if self.st.instance == "blind" else "ok"


# ---- the devices on an extension ----

def device_name(d: Device) -> str:
    """What a device is called: "Grandstream GXP2170", "Zoiper", "PhotonVox app"; an unrecognized one by its (scrubbed) User-Agent."""
    if d.cls == "app":
        return CLASS_NAMES["app"]
    if d.cls == "soft":
        return d.model or d.vendor or CLASS_NAMES["soft"]
    if d.vendor:
        return " ".join(x for x in (d.vendor, d.model) if x)
    return d.ua or CLASS_NAMES.get(d.cls, CLASS_NAMES["unknown"])


def ping_words(d: Device, pinging: Collection[str]) -> Optional[str]:
    """Whether it answers FreeSWITCH's pings, where the engine pings its profile (decision 4); None from an agent that says nothing."""
    if d.profile not in pinging:
        return NOT_PINGED
    if d.ping is not None:
        return PING_WORDS.get(d.ping, PING_WORDS["other"])
    if d.reachable is None:
        return None
    return PING_WORDS["reachable" if d.reachable else "unreachable"]


def device_json(d: Device, pinging: Collection[str]) -> Dict[str, Any]:
    """One device for the extension's page: its class, name, model and firmware, profile, ping and registration expiry. Never an address
    (classify.scrub); the User-Agent only for a device no table recognizes, to tell what it is."""
    return {"class": d.cls, "name": device_name(d), "vendor": d.vendor, "model": d.model, "firmware": d.firmware, "profile": d.profile or None,
            "ping": ping_words(d, pinging), "expires_s": d.expires_s, **({"ua": d.ua} if d.cls == "unknown" else {})}


# ---- Grandstream's view (Step 4's phones) ----

@dataclass(frozen=True)
class DeskPhone:
    """One of Step 4's phones (app/models.py Phone) as this level reads it: never its address."""
    id: str
    user_key: Optional[str]
    site_id: str
    mac: str
    model: str = ""
    state: str = "ready"                       # enrolling | ready | failed | removing
    status: str = "unknown"                    # GDMS's: online | offline | abnormal | missing | unknown
    firmware: str = ""
    checked_at: Optional[datetime] = None
    adopted: bool = False
    error: str = ""
    vendor: str = "grandstream"                # whose phone: a Yealink's settings are PhotonVox's own files (docs/YEALINK.md), GDMS has never heard of it
    seen_at: Optional[datetime] = None         # a Yealink: when it last fetched them


def phones_for(spec: EndpointSpec, phones: Sequence[DeskPhone]) -> List[DeskPhone]:
    """The phones added on this extension: a user's (by the user's key, which a renumbering keeps) at the extension's own site, as Step 4
    adds them (app/phones/rules.py: a phone goes on a user at the same site). One left at another site after its user moved is not the
    extension's: the Phones page and the extension's page agree, and it stays in Step 4's list at its own site. A door station is never one."""
    return [p for p in phones if spec.kind == "user" and p.user_key == spec.doc_key and p.site_id == spec.site_id]


def grandstream(phones: Sequence[DeskPhone], connected: bool, now: datetime,
                after: Optional[datetime] = None) -> Tuple[Optional[str], Dict[str, Any]]:
    """(the verdict's GDMS input, the Grandstream column {state, tone, words, since, phones}). The input is GDMS's own word (online,
    abnormal, offline) for a ready phone read within GDMS_STALE_S and, given `after` (settled_after: when a reading can say anything of
    the extension's present state), at or after it; the best of them. Else None, and the verdict is the engine's alone: a reading only
    from before `after` is "earlier", with when it was taken."""
    def column(state: str, since: Optional[datetime] = None) -> Dict[str, Any]:
        tone, words = GDMS_COLUMN[state]
        return {"state": state, "tone": tone, "words": words, "since": _iso(since), "phones": len(phones)}
    if not connected:
        return None, column("not_connected")
    if not phones:
        return None, column("no_phone")
    ready = [p for p in phones if p.state == "ready"]
    if not ready:
        states = {p.state for p in phones}
        return None, column("failed" if "failed" in states else "adding" if "enrolling" in states else "removing")
    fresh = [p for p in ready if p.checked_at is not None and _age(now, p.checked_at) <= GDMS_STALE_S]
    current = [p for p in fresh if after is None or p.checked_at >= after]
    seen = {p.status for p in current}
    for s in SEEN:
        if s in seen:
            return s, column(s)
    if "missing" in {p.status for p in fresh}:
        return None, column("missing")
    if current or any(p.checked_at is None for p in ready):
        return None, column("unknown")
    if fresh:
        return None, column("earlier", max(p.checked_at for p in fresh))
    return None, column("stale", max(p.checked_at for p in ready if p.checked_at is not None))


# The same column for an extension that has only Yealink phones: whether each has fetched its settings. It never reaches the verdict: a phone looks for them
# once a night, so this says nothing of whether it works now (the engine does).
YEALINK_COLUMN: Dict[str, Tuple[str, str]] = {
    "adding": GDMS_COLUMN["adding"], "removing": GDMS_COLUMN["removing"], "failed": GDMS_COLUMN["failed"],
    "waiting": ("info", "Waiting for the phone"),             # added, and it has not fetched its settings yet
    "set_up": ("good", "Set up"),
    "quiet": ("warning", "Not seen for days"),                # it looks every night: it is unplugged, or it gets its settings somewhere else
}
YEALINK_QUIET_S = 3 * 86400


def yealink(phones: Sequence[DeskPhone], now: datetime) -> Dict[str, Any]:
    """The column {state, tone, words, since, phones} of an extension's Yealink phones: the one that needs somebody first."""
    def state(p: DeskPhone) -> str:
        if p.state != "ready":
            return {"failed": "failed", "enrolling": "adding"}.get(p.state, "removing")
        if p.seen_at is None:
            return "waiting"
        return "quiet" if _age(now, p.seen_at) > YEALINK_QUIET_S else "set_up"
    states = {state(p) for p in phones}
    first = next(s for s in ("failed", "quiet", "waiting", "adding", "removing", "set_up") if s in states)
    tone, words = YEALINK_COLUMN[first]
    seen = [p.seen_at for p in phones if p.seen_at is not None]
    return {"state": first, "tone": tone, "words": words, "since": _iso(max(seen)) if seen else None, "phones": len(phones), "vendor": "yealink"}


def managed(phones: Sequence[DeskPhone], connected: bool, now: datetime, after: Optional[datetime] = None) -> Tuple[Optional[str], Dict[str, Any]]:
    """`grandstream` for an extension with any of GDMS's phones or none at all; `yealink`, and nothing for the verdict, for one that has only Yealink's."""
    theirs = [p for p in phones if p.vendor == "yealink"]
    if theirs and len(theirs) == len(phones):
        return None, yealink(theirs, now)
    return grandstream([p for p in phones if p.vendor != "yealink"], connected, now, after)


def settled_after(e: Optional[Endpoint]) -> Optional[datetime]:
    """The earliest time a GDMS reading says anything of the extension now: GDMS_SETTLE_S after the engine last saw a phone on it come or
    go. None, and any recent reading counts, where the engine has never seen a phone on it: its state changed only on paper (listed, or
    marked expected), and GDMS's "online" for a phone that has never signed in is the setup problem this level exists to find."""
    if e is None or e.state_since is None or e.first_seen_at is None:
        return None
    return e.state_since + timedelta(seconds=GDMS_SETTLE_S)


def desk_phone_json(p: DeskPhone, connected: bool, now: datetime, after: Optional[datetime] = None) -> Dict[str, Any]:
    """One of Step 4's phones on the extension's page, its words as the Grandstream column says them (a reading from before the change is
    "earlier"; its time is `checked_at`)."""
    _g, c = managed([p], connected, now, after)
    out = {"id": p.id, "mac": p.mac, "model": p.model, "state": p.state, "status": p.status, "firmware": p.firmware or None,
           "checked_at": _iso(p.checked_at), "adopted": p.adopted, "error": p.error or None, "words": c["words"], "tone": c["tone"]}
    return out if p.vendor != "yealink" else {**out, "vendor": p.vendor, "checked_at": _iso(p.seen_at)}


# ---- the verdict and the two source columns ----

def verdict(lv: Level, e: Optional[Endpoint], gdms: Optional[str]) -> Verdict:
    """rules.phone_verdict's, where the snapshot can be shown; else the one sentence the pane says (pane.view). `gdms` is grandstream()'s
    input, already limited to readings taken after the change (settled_after). A site in outage is the site's whatever GDMS says (§3.1:
    one outage, never a setup problem per phone). An extension set to "not monitored" that is not working reads neutral, never red."""
    v = lv.view
    if v.state in ("none", "stale"):
        return Verdict("unknown", "neutral", None, v.words or pane.NONE_WORDS, since=v.since)
    if e is None:
        return Verdict("unknown", "neutral", None, pane.NONE_WORDS)
    if v.state == "blind":
        return Verdict("unknown", "neutral", "photon", pane.BLIND_WORDS, since=v.since)
    if v.state == "engine_down":
        return replace(rules.phone_verdict(e, gdms, "unknown", "engine_down"), since=v.since)
    site = lv.site(e.site_id)
    out = rules.phone_verdict(e, None if site == "outage" and gdms in ("online", "abnormal") else gdms, site, lv.instance)
    if out.code == "offline" and e.state == "offline" and e.first_seen_at is None:    # no phone has ever connected
        if not e.monitored:                     # expected once, then set back: what it is now, as an extension never expected reads
            return Verdict("no_phone", "neutral", None, NO_PHONE_WORDS)
        out = replace(out, words=pane.NEVER_WORDS)
    if unmonitored(e) and out.code != "working":
        out = replace(out, tone="neutral")
    return out


def unmonitored(e: Optional[Endpoint]) -> bool:
    """Listed, set to "not monitored" (or no longer expected) and used before: it never raises a problem, so it is never shown as one."""
    return e is not None and not e.monitored and e.state not in ("never_seen", "removed")


def verdict_json(v: Verdict) -> Dict[str, Any]:
    return {"code": v.code, "tone": v.tone, "whose": v.whose, "words": v.words, "since": _iso(v.since), "action": v.action}


def engine_column(lv: Level, e: Optional[Endpoint]) -> Dict[str, Any]:
    """The phone system's view: registered (True, False, or None while not known), in words, with the devices it listed (the PhotonVox
    app beside the desk phone). Nothing while the snapshot can't be shown."""
    if lv.view.state != "ok" or e is None:
        return {"registered": None, "words": None, "devices": []}
    words = OFFLINE_ENGINE_WORDS[e.reason or "absent"] if e.state == "offline" else ENGINE_WORDS[e.state]
    return {"registered": providers.registered(e), "words": words,
            "devices": [{"class": d.cls, "name": device_name(d)} for d in e.devices + e.app_devices]}


def row(lv: Level, spec: EndpointSpec, phones: Sequence[DeskPhone], expect: str = "auto", site_name: Optional[str] = None) -> Dict[str, Any]:
    """One extension on the Phones page: its verdict and the two sources, the phone system and whoever manages its phones (Grandstream's GDMS; for a Yealink,
    PhotonVox's own files)."""
    e = lv.endpoint(spec)
    gdms, column = managed(phones, lv.gdms, lv.now, settled_after(e))
    return {"id": spec.id, "extension": spec.extension, "name": spec.name, "kind": spec.kind, "site": spec.site_id, "site_name": site_name,
            "state": e.state if e else None, "monitored": e.monitored if e else expect == "yes", "expect": expect, "listed": e is not None,
            "verdict": verdict_json(verdict(lv, e, gdms)), "engine": engine_column(lv, e), "gdms": column}


def _ext_key(extension: str) -> Tuple[int, str]:
    return len(extension), extension


def rows(lv: Level, specs: Sequence[EndpointSpec], phones: Sequence[DeskPhone], expects: Mapping[str, str],
         sites: Mapping[str, str]) -> List[Dict[str, Any]]:
    """Every extension at the sites given (id -> name), the worst first, then by extension."""
    out = [row(lv, s, phones_for(s, phones), expects.get(s.id, "auto"), sites[s.site_id]) for s in specs if s.site_id in sites]
    out.sort(key=lambda r: (rank(r), TONE_ORDER[r["verdict"]["tone"]], _ext_key(r["extension"])))
    return out


def rank(r: Mapping[str, Any]) -> int:
    """Where a row sorts: its verdict's VERDICT_ORDER, or NOT_MONITORED_ORDER for an extension not monitored that is not working (after
    the working rows, so the top of the page is what the Dashboard's line counts)."""
    v = r["verdict"]["code"]
    if r["listed"] and not r["monitored"] and r["state"] not in ("never_seen", "removed") and v not in ("working", "no_phone"):
        return NOT_MONITORED_ORDER
    return VERDICT_ORDER[v]


SUMMARY_KEYS = ("state", "words", "since", "as_of", "online", "total", "unknown", "no_phone", "app_only", "not_monitored", "apps",
                "checking", "unverified_words")


def summary(card: Mapping[str, Any]) -> Dict[str, Any]:
    """The Phones page's line from the Dashboard's card (pane.phones): the same counts, so the two pages agree."""
    return {k: card[k] for k in SUMMARY_KEYS} | {"offline": len(card["offline"]) if card["online"] is not None else None}


# ---- one extension's page ----

@dataclass(frozen=True)
class Expectation:
    """endpoint_setting's expectation of the extension (decision 5), with who set it."""
    value: str = "auto"
    set_by: Optional[str] = None               # their name
    set_at: Optional[datetime] = None


def expectation_json(x: Expectation, e: Optional[Endpoint]) -> Dict[str, Any]:
    """The expectation in words, and whether it makes the extension monitored (rules.step's rule: expected, or automatic once a fixed
    device has connected; so the page says it at once, before the monitor's next read applies it)."""
    monitored = x.value == "yes" or (x.value == "auto" and e is not None and e.first_seen_at is not None)
    words = EXPECT_WORDS.get(x.value) or (AUTO_ON if monitored else AUTO_OFF)
    return {"value": x.value, "set_by": x.set_by, "set_at": _iso(x.set_at), "monitored": monitored, "words": words,
            "choices": list(rules.EXPECT)}


def offline_calls(kind: str, unreachable: str, voicemail: bool, ring: str, e: Optional[Endpoint], routed: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """Where calls to a user's extension go while its phone is offline (§3.12's action): the PhotonVox app where it is connected and rings
    (the user's `ring` is not desk), then the user's voicemail; else the site's `unreachable` (voicemail or none) with the user's own
    voicemail. A door station takes no calls: None. `routed`: where a call rule sends calls to this phone while it is off, in words (the document's
    `calls.offline_words`), which then says so (the app still rings first where it is connected)."""
    if kind == "door":
        return None
    if routed and not (e is not None and e.app_devices and ring != "desk"):
        words = f"While this phone is offline, calls to it {routed}." if routed != "end" else CALLS_UNANSWERED
    elif e is not None and e.app_devices and ring != "desk":
        words = CALLS_APP_VOICEMAIL if voicemail else CALLS_APP
    else:
        words = CALLS_VOICEMAIL if unreachable == "voicemail" and voicemail else CALLS_UNANSWERED
    return {"setting": unreachable, "voicemail": voicemail, "words": words}


def mine(st: Stored, spec: EndpointSpec) -> Tuple[rules.Problem, ...]:
    """The problems the extension's page shows: its own (its endpoint's) and its site's outage, which tells it while it is folded in."""
    return tuple(p for p in st.problems if p.subject == f"endpoint:{spec.id}" or (p.kind == "site_offline" and p.site_id == spec.site_id))


def capabilities_at(can: Any) -> FrozenSet[str]:
    """The capabilities rules.actions_for asks for, those the person holds at the extension's site (`can(capability) -> bool`)."""
    return frozenset(c for _key, _label, c in rules.ACTIONS if can(c))


def detail(lv: Level, spec: EndpointSpec, phones: Sequence[DeskPhone], expect: Expectation, capabilities: Collection[str],
           open_problem: bool) -> Dict[str, Any]:
    """The extension's page: its row, then since when, its devices (desk phones, softphones and the PhotonVox app, each with its class),
    Step 4's phones on it, the expectation and what the person may do (rules.actions_for: only what their capabilities allow)."""
    e = lv.endpoint(spec)
    shown = lv.view.state == "ok" and e is not None
    out = row(lv, spec, phones, expect.value)
    out.update({
        "reason": e.reason if e else None, "state_since": _iso(e.state_since) if e else None,
        "first_seen_at": _iso(e.first_seen_at) if e else None, "last_seen_at": _iso(e.last_seen_at) if e else None,
        "devices": [device_json(d, lv.pinging) for d in e.devices] if shown else [],
        "app_devices": [device_json(d, lv.pinging) for d in e.app_devices] if shown else [],
        "phones": [desk_phone_json(p, lv.gdms, lv.now, settled_after(e)) for p in phones],
        "expect": expectation_json(expect, e),
        "actions": rules.actions_for(e or Endpoint.new(spec), capabilities, open_problem),
        "as_of": _iso(lv.st.live_at),
    })
    return out


def event_words(to_state: str, detail: Optional[str]) -> str:
    if detail == RENUMBERED:
        return "Extension changed: waiting for a phone"
    if to_state in ("offline", "unknown"):
        return REASON_WORDS.get(detail or "", "Offline" if to_state == "offline" else "Being checked")
    return STATE_WORDS.get(to_state, to_state)


def event_json(at: datetime, from_state: Optional[str], to_state: str, detail: Optional[str]) -> Dict[str, Any]:
    """One state change of the extension (status_event), in words."""
    return {"at": _iso(at), "from": from_state, "to": to_state, "words": event_words(to_state, detail)}


# ---- Check now: one `live` read, nothing stored ----

def check(answer: Mapping[str, Any], spec: EndpointSpec, doors: Collection[str], settings: MonitorSettings, now: datetime) -> Dict[str, Any]:
    """What the engine says of the extension now, from one `live` answer: its devices (classed as the monitor classes them) and, in words,
    whether a phone is connected. It changes nothing stored: the pane follows at the monitor's next read."""
    regs = [r for r in answer.get("registrations") or [] if isinstance(r, Mapping) and str(r.get("extension") or "") == spec.extension]
    devices = [describe(r, settings, doors) for r in regs]
    obs = rules.observe(devices, settings.pinging_profiles, any(d.ping is not None for d in devices))
    if obs.kind != "absent":
        words = CHECK_WORDS[obs.kind] + (CHECK_APP_TOO if obs.app_devices else "")
    elif obs.app_devices:
        words = CHECK_APP_ONLY
    elif obs.devices:
        words = CHECK_SOFT_ONLY
    else:
        words = CHECK_WORDS["absent"]
    return {"at": _iso(now), "ok": True, "registered": obs.good, "state": obs.kind, "words": words, "error": None,
            "devices": [device_json(d, settings.pinging_profiles) for d in devices]}


def check_failed(error: str, now: datetime) -> Dict[str, Any]:
    """The read failed: said so, with the failure's type name only (never its message, which may hold the agent's address)."""
    return {"at": _iso(now), "ok": False, "registered": None, "state": None, "words": CHECK_FAILED, "error": error, "devices": []}
