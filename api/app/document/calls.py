"""How long a person's phones ring and where an unanswered call goes: the one place that decides it (docs/CALL-HANDLING-PLAN.md). CRITICAL module
(100% branch coverage).

`effective_calls` is the only function that resolves the document's call rules. The compiler (`plan_calls`), the validator (app/document/validate.py),
the live sentences the web app shows (`sentence`) and the monitor's "meanwhile" wording (`offline_words`) all read it, so the words can never disagree
with the rows and no screen re-implements inheritance.

Most specific wins, field by field: the person's own rules, then their site's (`Site.call_rules`), then the organization's (`PhoneSystem.call_rules`),
then what FusionPBX does with nothing set (ring 30 seconds, then the person's own voicemail when their box is on, else the call ends).
- `busy` and `offline` fall back, at each layer, to that layer's `no_answer`: one setting covers a busy line, Do Not Disturb and a phone that is off.
- A site that says `unreachable: none` hangs up calls to its offline phones, over the organization's `no_answer` and under a rule of the site's or the person's.
- An outcome that comes from the site or the organization and points back at the person (themselves, or a ring group they are in) does not apply to them:
  "everyone's calls go to the receptionist" does not send the receptionist's own back to her. The same outcome set on the person is an error (validate.py).
- Doors have no rules at all, and so never inherit.
- A safety line (a user named for what it is: the Elevator, an alarm) never inherits the site's or the organization's rules: it keeps its own ring time
  and what it does when nobody answers until someone sets rules on that person. (An analog adapter by phone model is not visible to the document.)
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, List, Mapping, Optional, Tuple

from app.document.model import CallRules, Outcome, PhoneSystem, ToGroup, ToHangup, ToMenu, ToUser, ToVoicemail, User
from app.phones.rules import SAFETY_NAME

BUILT_IN_RING = 30          # FusionPBX's `call_timeout` as PhotonVox writes it
KINDS = ("no_answer", "busy", "offline")
LONG_CHAIN_SECONDS = 60     # a caller waiting longer than this through a chain of rules is told so in the sentence


@dataclass(frozen=True)
class Choice:
    """One resolved setting. `outcome` None: nothing sets it (what FusionPBX does). `source`: "user", "site", "organization", or "site-unreachable" (the
    site's `unreachable: none`, an older setting); `path`: where in the document it is set."""
    outcome: Optional[Outcome] = None
    source: Optional[str] = None
    path: Optional[str] = None


@dataclass(frozen=True)
class Effective:
    ring_seconds: int
    ring_source: Optional[str]
    ring_path: Optional[str]
    no_answer: Choice
    busy: Choice
    offline: Choice

    def choice(self, kind: str) -> Choice:
        return getattr(self, kind)


def _layers(doc: PhoneSystem, uid: str) -> List[Tuple[str, str, Optional[CallRules]]]:
    u = doc.users[uid]
    site = doc.sites.get(u.site)
    safety = is_safety(doc, uid)
    return [("user", f"users.{uid}.call_rules", u.call_rules),
            ("site", f"sites.{u.site}.call_rules", None if safety or not site else site.call_rules),
            ("organization", "call_rules", None if safety else doc.call_rules)]


def points_at(doc: PhoneSystem, uid: str, o: Outcome) -> bool:
    """Whether the outcome would bring the call back to this person: their own extension, or a ring group they are a member of."""
    if isinstance(o, ToUser):
        return o.user == uid
    return isinstance(o, ToGroup) and o.group in doc.groups and uid in doc.groups[o.group].members


def _pick(doc: PhoneSystem, uid: str, kind: str) -> Choice:
    site = doc.sites.get(doc.users[uid].site)
    for source, path, rules in _layers(doc, uid):
        for field in dict.fromkeys((kind, "no_answer")) if rules is not None else ():
            o = getattr(rules, field)
            # An outcome that is not the person's own and leads back to them does not apply to them (the layer's next word, then the next layer, is asked).
            if o is not None and not (source != "user" and points_at(doc, uid, o)):
                return Choice(o, source, f"{path}.{field}")
        if kind == "offline" and source == "site" and site is not None and site.unreachable == "none":
            return Choice(ToHangup(hangup=True), "site-unreachable", f"sites.{doc.users[uid].site}.unreachable")
    return Choice()


def effective_calls(doc: PhoneSystem, uid: str, built_in: int = BUILT_IN_RING) -> Effective:
    """What happens to a call to this person's extension when nobody answers, from the document alone (see the module's rules). `uid` must be a user.
    `built_in`: the ring time when nothing sets one (FusionPBX's 30, or what a phone system taken over in place has on that extension: 120 on an elevator)."""
    ring_seconds, ring_source, ring_path = built_in, None, None
    for source, path, rules in _layers(doc, uid):
        if rules is not None and rules.ring_seconds is not None:
            ring_seconds, ring_source, ring_path = rules.ring_seconds, source, f"{path}.ring_seconds"
            break
    return Effective(ring_seconds, ring_source, ring_path, *(_pick(doc, uid, k) for k in KINDS))


# ---- the compiler's part ----

def dest(doc: PhoneSystem, o: Outcome) -> str:
    """An outcome as the engine plan names it (the compiler's destinations), or "hangup". Built only from the document's own keys."""
    if isinstance(o, ToHangup):
        return "hangup"
    if isinstance(o, ToUser):
        # A rule that rings someone who is not there is a problem the page shows (it stops publishing); reading the plan must not fail on it.
        return f"extension:{doc.users[o.user].extension}" if o.user in doc.users else "hangup"
    if isinstance(o, ToGroup):
        return f"ring_group:{o.group}"
    if isinstance(o, ToMenu):
        return f"ivr:{o.menu}"
    return f"voicemail:{doc.users[o.voicemail].extension}" if o.voicemail in doc.users else f"voicemail_box:{o.voicemail}"


def _is_built_in(doc: PhoneSystem, uid: str, kind: str, o: Outcome) -> bool:
    """Whether the outcome is what FusionPBX already does for this kind: the person's own voicemail, when their box is on (and, for a phone that is off,
    when the site sends calls to voicemail), so nothing needs writing."""
    u = doc.users[uid]
    return (isinstance(o, ToVoicemail) and o.voicemail == uid and u.voicemail
            and (kind != "offline" or doc.sites[u.site].unreachable == "voicemail"))


def plan_calls(doc: PhoneSystem, uid: str) -> Dict[str, Any]:
    """The `calls` key of this person's extension in the engine plan: only what differs from FusionPBX's own behavior (so a document that says nothing
    compiles to the plan it always did), with an explicit value always present (a ring time of 30 is written when someone sets it)."""
    e = effective_calls(doc, uid)
    out: Dict[str, Any] = {}
    if e.ring_source is not None:
        out["ring_seconds"] = e.ring_seconds
    above: Optional[Effective] = None
    for kind in KINDS:
        c = e.choice(kind)
        if c.outcome is None or c.source == "site-unreachable":
            continue
        if _is_built_in(doc, uid, kind, c.outcome):
            # "Their own voicemail" is nothing to write, unless the person chose it over a setting from their site or the organization: then it is written,
            # so on a phone system taken over in place it also replaces a forward someone set by hand (and clearing it puts that back).
            if c.source != "user":
                continue
            if above is None:
                above = effective_calls(doc.model_copy(update={"users": {**doc.users, uid: doc.users[uid].model_copy(update={"call_rules": None})}}), uid)
            if above.choice(kind).outcome is None:
                continue
        out[kind] = dest(doc, c.outcome)
    return out


# ---- words ----

def _box_words(doc: PhoneSystem, key: str) -> str:
    if key in doc.users:
        return f"{doc.users[key].name}’s voicemail"
    if key not in doc.boxes:          # a draft may hold a rule whose box was removed (a problem the page shows; the sentence must still be said)
        return "a voicemail box that is not there"
    name = doc.boxes[key].name
    return f"the {name}" if any(w in name.lower() for w in ("mailbox", "voicemail")) else f"the {name} mailbox"


def outcome_words(doc: PhoneSystem, o: Optional[Outcome], uid: str) -> str:
    """An outcome in plain words, as it would follow "then": "go to the General mailbox", "ring Pat", "the call ends". None: what FusionPBX does."""
    if o is None:
        return "go to voicemail" if doc.users[uid].voicemail else "end"
    if isinstance(o, ToHangup):
        return "end"
    if isinstance(o, ToUser):
        return f"ring {doc.users[o.user].name}" if o.user in doc.users else "ring someone who is not there"
    if isinstance(o, ToGroup):
        return f"ring the group “{o.group}”"
    if isinstance(o, ToMenu):
        return f"go to the menu “{o.menu}”"
    return f"go to {_box_words(doc, o.voicemail)}"


def _after(doc: PhoneSystem, o: Optional[Outcome], uid: str, ring: int, seen: Tuple[str, ...], built_ins: Mapping[str, int]) -> Tuple[str, int]:
    """What comes after `ring` seconds of ringing when the call goes to `o` ("then go to ..."), and the seconds a caller can wait in all (the ring times
    along the chain). `built_ins`: the ring time each person has when nothing sets one (user key -> seconds; FusionPBX's 30 for a key it does not name)."""
    if isinstance(o, ToUser) and o.user in doc.users and o.user not in seen and len(seen) < 4:
        rest, more = _then(doc, o.user, "no_answer", seen + (o.user,), built_ins)
        return f"then ring {doc.users[o.user].name} for up to {effective_calls(doc, o.user, built_ins.get(o.user, BUILT_IN_RING)).ring_seconds} seconds, {rest}", ring + more
    if isinstance(o, ToGroup) and o.group in doc.groups:
        g = doc.groups[o.group]
        return f"then ring the group “{o.group}” for up to {g.ring_seconds} seconds", ring + g.ring_seconds
    words = outcome_words(doc, o, uid)
    return ("then " + words if words != "end" else "then the call ends"), ring


def _then(doc: PhoneSystem, uid: str, kind: str, seen: Tuple[str, ...], built_ins: Mapping[str, int]) -> Tuple[str, int]:
    """The clause after this person's ring time, and the seconds a caller can wait in all."""
    e = effective_calls(doc, uid, built_ins.get(uid, BUILT_IN_RING))
    return _after(doc, e.choice(kind).outcome, uid, e.ring_seconds, seen, built_ins)


def sentence(doc: PhoneSystem, uid: str, built_in: int = BUILT_IN_RING, built_ins: Optional[Mapping[str, int]] = None) -> Dict[str, Any]:
    """The live sentence under a person's call settings, from the same resolution the phones are built from: what a caller meets, the seconds they can
    wait in all, and a warning when that is long. For a busy line and a phone that is off, a second sentence only when they differ.
    `built_in` is this person's ring time when nothing sets one, `built_ins` the same for the people a rule chains to."""
    e = effective_calls(doc, uid, built_in)
    if e.no_answer.outcome is None and not doc.users[uid].voicemail:
        main, total = f"No voicemail. Calls end after {e.ring_seconds} seconds.", e.ring_seconds
    else:
        then, total = _then(doc, uid, "no_answer", (uid,), {**(built_ins or {}), uid: built_in})
        main = f"Calls ring here for {e.ring_seconds} seconds, {then}."
    out = [main]
    for kind, words in (("busy", "If the line is busy or on Do Not Disturb"), ("offline", "If the phone has been disconnected for a while")):
        c = e.choice(kind)
        if c.outcome != e.no_answer.outcome or (kind == "offline" and c.source == "site-unreachable"):
            what = outcome_words(doc, c.outcome, uid)
            out.append(f"{words}, {'the call ends' if what == 'end' else 'calls ' + what}.")
    warning = f"A caller can wait up to {total} seconds before this ends." if total > LONG_CHAIN_SECONDS else ""
    return {"text": " ".join(out), "seconds": total, "warning": warning}


def offline_words(doc: PhoneSystem, uid: str) -> Optional[str]:
    """Where calls go while this person's phone is offline, as the monitor says it ("go to the General mailbox"), when a rule sets it; None when it is
    what it always was (the site's `unreachable` and the person's own voicemail) and the monitor's own words stand."""
    c = effective_calls(doc, uid).offline
    return None if c.outcome is None or c.source == "site-unreachable" else outcome_words(doc, c.outcome, uid)


def offline_by_extension(doc: PhoneSystem) -> Tuple[Dict[str, str], Dict[str, str]]:
    """The monitor's words for phones that are off where a rule says where their calls go: extension -> words, and site -> words when every person at the
    site has the same ones (a site's outage tells what callers get at all its phones)."""
    by_ext = {u.extension: w for uid, u in doc.users.items() if (w := offline_words(doc, uid))}
    sites: Dict[str, str] = {}
    for sid in doc.sites:
        found = {offline_words(doc, uid) for uid, u in doc.users.items() if u.site == sid}
        if len(found) == 1 and None not in found:
            sites[sid] = next(iter(found)) or ""
    return by_ext, sites


def _shown(c: Choice) -> Optional[Dict[str, Any]]:
    return None if c.outcome is None else {"outcome": c.outcome.model_dump(mode="json"), "source": c.source, "path": c.path}


def is_safety(doc: PhoneSystem, uid: str) -> bool:
    """A user named for what it is (the Elevator, an alarm): it never takes the site's or the organization's rules (see `_layers`)."""
    return bool(SAFETY_NAME.search(doc.users[uid].name))


def document_view(doc: PhoneSystem, uid: str, built_in: int = BUILT_IN_RING, built_ins: Optional[Mapping[str, int]] = None) -> Dict[str, Any]:
    """One person's resolved call settings for the web app: each setting, where it comes from, the sentence, whether this is a safety line, and what they
    would have with no settings of their own (`inherited`: the ring time and where unanswered calls go, from the site, the organization or the phones'
    own: what "Use the organization setting" means on this person)."""
    e = effective_calls(doc, uid, built_in)
    bare = doc.model_copy(update={"users": {**doc.users, uid: doc.users[uid].model_copy(update={"call_rules": None})}})
    i = effective_calls(bare, uid, built_in)
    return {"ring_seconds": e.ring_seconds, "ring_source": e.ring_source, "no_answer": _shown(e.no_answer), "busy": _shown(e.busy),
            "offline": _shown(e.offline), "sentence": sentence(doc, uid, built_in, built_ins), "safety": is_safety(doc, uid),
            "inherited": {"ring_seconds": i.ring_seconds, "ring_source": i.ring_source, "no_answer": _shown(i.no_answer)}}


# ---- the organization's and a site's default, as the screens say it ----

PROBE = "(someone)"          # the key of the person the layer's sentence is made for: not a key a document can hold


def layer_view(doc: PhoneSystem, site: Optional[str] = None) -> Dict[str, Any]:
    """The default set on the organization (`site` None) or on one site, said for a person who has no settings of their own: the sentence, the resolved ring
    time and where unanswered calls go (and where each comes from), and who follows it, who has their own, and which safety lines keep what they have.
    The sentence is made by the same resolver for a made-up person (a person with a voicemail box and nothing of their own, at that site; for the
    organization, at no site, so no site's rules count), so it can never say something the phones would not do."""
    probe = doc.model_copy(update={"users": {**doc.users, PROBE: User.model_construct(name="Someone", site=site or "", extension="100", voicemail=True, call_rules=None)}})
    e = effective_calls(probe, PROBE)
    text = sentence(probe, PROBE)
    main = text["text"].replace("Calls ring here for", "Calls ring for", 1)
    if e.no_answer.outcome is None:
        main = main.replace("then go to voicemail", "then go to their own voicemail", 1)
    follow: List[str] = []
    own: List[str] = []
    keep: List[str] = []
    for uid, u in sorted(doc.users.items()):
        if site is not None and u.site != site:
            continue
        if is_safety(doc, uid):
            keep.append(uid)
        elif u.call_rules is not None and any(getattr(u.call_rules, f) is not None for f in ("ring_seconds",) + KINDS):
            own.append(uid)
        else:
            follow.append(uid)
    # What the same person would have with nothing set at this level: the setting this one's "same as ..." choice stands for.
    bare = doc.model_copy(update={"call_rules": None}) if site is None else doc.model_copy(update={"sites": {**doc.sites, site: doc.sites[site].model_copy(update={"call_rules": None})}})
    i = effective_calls(bare.model_copy(update={"users": {**bare.users, PROBE: probe.users[PROBE]}}), PROBE)
    return {"sentence": {**text, "text": main}, "ring_seconds": e.ring_seconds, "ring_source": e.ring_source, "no_answer": _shown(e.no_answer),
            "inherited": {"ring_seconds": i.ring_seconds, "ring_source": i.ring_source, "no_answer": _shown(i.no_answer)},
            "follow": follow, "own": own, "keep": keep,
            "sites": [] if site is not None else [k for k, s in sorted(doc.sites.items()) if s.call_rules is not None]}
