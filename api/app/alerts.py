"""Monitoring alerts by email (docs/STEP5-PLAN.md §3.7, WP7): which problems are mailed, when, to whom, and in what words. Pure: no I/O and
no clock (every function is given `now`). app/monitor/outbox.py reads the rows, calls these after each of the monitor's passes, records the
emails (alert_mail) and the problems' notices before anything is sent, then sends them apart from the collection. CRITICAL
(tests/check_critical.py): this decides who is told that their phones, their outside calls or 911 are not working.

The model is photonboard's alerts.py (BUILD-GUIDE §3):
- **When** (`due`). A problem is announced once it has lasted its hold, measured from its own start (`since`): a site outage after the site's
  confirm time (SITE_CONFIRM_MIN, 1-15 minutes per site), the per-phone alert only where a site switched it on (PHONE_OFFLINE_RANGE, off by
  default, optionally in the site's open hours only), engine and carrier problems after NOTIFY_AFTER to partners and at once to Photon
  staff, PhotonVox unable to see an engine after BLIND_AFTER_S (staff only). A problem back to normal before its hold (a blip) is never
  mailed. Its recovery is mailed once it has closed as recovered (RECOVER_AFTER of good state, which the rules wait out), and only to an
  audience told of its start; a problem folded into a site's or the engine's problem, removed, renumbered or no longer monitored gets none.
  A problem that comes back within REANNOUNCE_AFTER of an audience's recovery email (or, for partners, of an acknowledged one closing)
  waits until that hour has passed for that audience: a link that drops for six minutes at a time is not an email every six minutes. An
  audience never told of the earlier problem is not held by it (telling them is not a re-announcement).
- **Holds for partners only**: an acknowledgement ("ISP ticket 123"), a snooze of the site's alerts, the engine's maintenance window. Staff
  email is never held by them.
- **911 is exempt from every hold, ceiling, snooze, acknowledgement and maintenance window** (EXEMPT_KINDS): a 911 call (933, the address
  check, is shown and never mailed), 911 calls unable to go through (the emergency route down) and a rejected 911 address are mailed at
  once to partners and staff, a call also when it has already ended. A 911 email is never described as a Kari's Law notification.
- **Who** (`recipients`): the organization's partner contacts (owners and admins through the partner grant) whose access reaches the
  problem's site and has not ended; if there are none, its own owners and admins; plus up to EXTRA_EMAILS_MAX extra addresses; minus those
  who opted out. Photon staff's copy goes to OPS_ALERT_EMAIL. Worked out when the email is made, so a person whose access ended is not mailed.
- **How many** (`mails`): one email per person per sweep, covering everything due for them (ten customers on one failed engine make one
  email); a recovery only to an audience whose start email went out (`World.started`: not when alerts were off, nobody was told, or a
  ceiling held it back); ceilings of PER_HOUR and PER_DAY per person and ALL_PER_HOUR for the installation (the last email before a person's ceiling says
  so), 911 exempt; nothing external for the demo organization or a simulated engine; and the mode: `off` records every email as not sent,
  `staff` sends partners' email to Photon staff only (one copy of each distinct email, saying who would have received it: the shadow week),
  `on` sends. One exception in the shadow week: an organization's 911 email goes to the extra addresses it has set (Settings, Alerts), so
  a 911 call never waits for the trial to end (December audit VOX-B-3); with no address set nobody new is mailed.
- **Words** (`compose`): plain sentences: which organization and site, since when, whose problem it is, what callers get meanwhile, what to
  do, and a link to the pane. Outside numbers show their last four digits only.
- The staff daily summary (`summary`, ARCHITECTURE §11a): unconfirmed 911 numbers, unrecognized User-Agents, emails that failed.
"""
from __future__ import annotations

import re
import uuid
from dataclasses import dataclass, field, replace
from datetime import date, datetime, time, timedelta
from typing import AbstractSet, Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple
from zoneinfo import ZoneInfo

from app import access
from app.access import Grant
from app.engine.fusionpbx import US_FEDERAL
from app.monitor.rules import (BLIND_AFTER_S, EXTRA_EMAILS_MAX, NOTIFY_AFTER, PER_DAY, PER_HOUR, ALL_PER_HOUR, PHONE_OFFLINE_RANGE,
                               REANNOUNCE_AFTER, SITE_CONFIRM_MIN, SITE_CONFIRM_RANGE)

MODES = ("off", "staff", "on")
MAIL_AUDIENCES = ("partner", "staff")            # alert_mail.audience (migration 0016 checks it)
MAIL_EVENTS = ("start", "recovery", "digest")
MAIL_STATUSES = ("queued", "sent", "skipped", "failed")
VIEW = "vox.phone_system.view"                   # who may see the pane: who is told (today the owners and admins)
# 911: no hold, ceiling, snooze, acknowledgement, maintenance window or re-announcement rule
EXEMPT_KINDS = frozenset({"emergency_call", "emergency_route_down", "emergency_address_invalid", "e911_lost", "app_dialer_failed", "emergency_read_differs",
                          "emergency_second_way"})
NO_RECOVERY = frozenset({"emergency_call", "emergency_address_invalid", "app_dialer_failed", "emergency_second_way"})      # a call that ended, an address entered again: no "back to normal"
# Customer problems Photon staff are copied on, at once: what affects every call (the engine, outside calls), 911, a rejected address.
STAFF_COPY = frozenset({"engine_down", "trunk_trouble", "emergency_route_down", "emergency_call", "emergency_address_invalid"})
# Staff's own problems that name a carrier number in full (an email to Photon staff; a customer's email shows the last four digits only).
NUMBERS_SHOWN = frozenset({"e911_lost", "port_not_ready", "port_late"})
RECOVERED = "recovered"                          # rules.track's close reason after RECOVER_AFTER of good state
SNOOZE_MAX = timedelta(days=7)                   # a site's alerts are snoozed for a week at most: never forever by mistake
RETRY_FIRST_S, RETRY_MAX_S, TRIES_MAX = 60, 3600, 5      # emergency._retry's growing wait, at most 5 tries (a quarter of an hour), then failed
TRIES_911 = 28                                   # 911 email is tried for about a day: a mail service that is down for an hour must not lose it
RECOVERY_LOOKBACK = timedelta(days=1)            # a recovery not recorded within a day (the monitor stopped) is not sent late
EMERGENCY_LOOKBACK = timedelta(hours=1)          # a 911 call's problem closed this recently and never announced is still mailed
DIGEST_TZ = ZoneInfo("America/New_York")         # the staff daily summary, after DIGEST_HOUR there
DIGEST_HOUR = 8
SUBJECT_MAX = 200

OFF = "Alerts are off on this server (MONITOR_ALERTS=off): recorded, not sent."
STAFF_MODE = "Shadow week (MONITOR_ALERTS=staff): a copy went to Photon staff instead."
DEMO = "The demo organization: never emailed."
SIMULATED = "A simulated engine: never emailed."
NOBODY = "Nobody to tell: no partner or organization owner or admin with an email address, and no extra address."
NO_STAFF = "OPS_ALERT_EMAIL is not set: nobody at Photon to tell."
CEILING_PERSON = f"Held back: this address's ceiling ({PER_HOUR} an hour, {PER_DAY} a day)."
CEILING_ALL = f"Held back: the installation's ceiling ({ALL_PER_HOUR} an hour)."
LAST = (f"This is the last alert email you will get for a while: at most {PER_HOUR} an hour and {PER_DAY} a day are sent to one address "
        "(911 alerts always are). PhotonVox's pane keeps showing every problem.")
NOTHING = "Nothing to report."
NOT_STARTED = "Its start was not emailed, so its end is not either."

# A few words for a subject line, by kind (the problem's own words are in the body).
HEADLINE = {
    "site_offline": "a site's phones are offline", "phone_offline": "a phone is offline", "engine_down": "Photon's phone engine isn't working right",
    "trunk_trouble": "outside calls are not getting through", "emergency_route_down": "911 calls will not go through",
    "emergency_call": "911 was called", "emergency_address_invalid": "a 911 address needs fixing", "upstream_down": "a carrier gateway is down",
    "engine_restarted": "an engine restarted", "monitoring_blind": "PhotonVox can't see an engine", "registrations_drop": "registrations fell",
    "fraud_breaker": "the fraud breaker tripped", "carrier_key_refused": "Telnyx refused PhotonVox's key",
    "e911_lost": "a number's 911 registration is lost", "change_stuck": "a change did not go through",
    "app_dialer_failed": "a phone's dialer did not open for 911", "emergency_read_differs": "a way to dial 911 needs a look",
    "carrier_balance_low": "the Telnyx balance is low", "emergency_second_way": "a carrier did not take a 911 call",
    "port_attention": "a transfer of numbers needs attention", "port_not_ready": "numbers that move soon would ring nobody",
    "port_late": "numbers that should have moved aren't here",
}
WHOSE = {"phone": "the phone (its cable or power)", "site": "the site (its internet or power)", "photon": "Photon's",
         "carrier": "the carrier's (Photon is on it)", "config": "a setting in PhotonVox"}
TODO = {
    "site_offline": "Check the site's internet connection and power. The phones reconnect by themselves once it is back.",
    "phone_offline": "Check the phone's network cable and power.",
    "engine_down": "Nothing to do: Photon is on it.",
    "trunk_trouble": "Nothing to do: Photon is working on it with the carrier. Calls inside the organization still work.",
    "emergency_route_down": "Use a mobile phone for 911 until this clears. Photon is on it.",
    "emergency_call": "911 was dialed. Check on the caller.",         # never whether help is coming: nothing here can know that
    "emergency_address_invalid": "Enter the site's 911 address again in PhotonVox (Sites).",
}
TODO_PHONE = {"site": "Check the site's internet and power, then the phone's cable and power.",
              "never": "Connect a phone to this extension, or mark it \"not monitored\" in PhotonVox.",
              "engine": "Restart the phone if it has not reconnected; Photon is checking."}
# The kinds in the order an email lists them: 911 first, then what affects everyone, then sites, then phones and the rest (pane.URGENCY).
ORDER = {"emergency_call": 0, "emergency_second_way": 0, "emergency_route_down": 0, "engine_down": 1, "trunk_trouble": 1, "site_offline": 2}


# ---- what alerts read of a problem ----

@dataclass(frozen=True)
class Item:
    """One `problem` row as alerts see it."""
    id: str
    kind: str
    subject: str
    audience: str                      # customer | staff (the problem's)
    whose: str
    words: str
    opened_at: datetime
    since: Optional[datetime] = None
    tenant_id: Optional[str] = None
    site_id: Optional[str] = None
    instance_id: Optional[str] = None
    data: Mapping[str, Any] = field(default_factory=dict)
    cleared_at: Optional[datetime] = None
    closed_at: Optional[datetime] = None
    close_reason: Optional[str] = None
    notified_at: Optional[datetime] = None
    recovery_notified_at: Optional[datetime] = None
    staff_notified_at: Optional[datetime] = None
    staff_recovery_notified_at: Optional[datetime] = None
    acknowledged_at: Optional[datetime] = None

    @property
    def start(self) -> datetime:
        return self.since or self.opened_at


def exempt(it: Item) -> bool:
    """911: exempt from every hold and ceiling."""
    return it.kind in EXEMPT_KINDS


def direct(r: "Recipient", it: Item) -> bool:
    """Whether the shadow week sends this to the organization itself: its 911 email, to an address it has set (never to a person whose only
    link is their access)."""
    return r.extra and exempt(it)


def address_check(it: Item) -> bool:
    """A 933 call (the 911 address check): shown, never mailed (§3.7)."""
    return it.kind == "emergency_call" and str((it.data or {}).get("dialed")) == "933"


def notice(it: Item, audience: str, event: str) -> Optional[datetime]:
    """When this audience was told of this event (None: not yet)."""
    if audience == "staff":
        return it.staff_notified_at if event == "start" else it.staff_recovery_notified_at
    return it.notified_at if event == "start" else it.recovery_notified_at


NOTICE_COLUMNS = {("partner", "start"): "notified_at", ("partner", "recovery"): "recovery_notified_at",
                  ("staff", "start"): "staff_notified_at", ("staff", "recovery"): "staff_recovery_notified_at"}


def audiences(it: Item) -> Tuple[str, ...]:
    """Who hears of this problem: the organization's contacts (customer problems) and Photon staff (their own problems, and the customer
    problems in STAFF_COPY)."""
    out = ("partner",) if it.audience == "customer" else ()
    return out + (("staff",) if it.audience == "staff" or it.kind in STAFF_COPY else ())


# ---- an organization's settings (alert_setting) ----

def _clamp(v: Any, low: int, high: int) -> Optional[int]:
    return min(high, max(low, v)) if isinstance(v, int) and not isinstance(v, bool) else None


def _time(v: Any) -> Optional[datetime]:
    try:
        t = datetime.fromisoformat(v) if isinstance(v, str) else None
    except ValueError:
        return None
    return t if t is not None and t.tzinfo is not None else None


@dataclass(frozen=True)
class SiteSetting:
    """A site's alert settings: the confirm time for a site outage, the per-phone alert (None: off), open hours only, a snooze."""
    confirm_min: int = SITE_CONFIRM_MIN
    phone_offline_min: Optional[int] = None
    open_hours_only: bool = False
    snoozed_until: Optional[datetime] = None

    @classmethod
    def from_json(cls, d: Any) -> "SiteSetting":
        """Lenient: what cannot be read is its default, and every number is held to its range (the route refuses what is out of range)."""
        if not isinstance(d, Mapping):
            return cls()
        return cls(_clamp(d.get("confirm_min"), *SITE_CONFIRM_RANGE) or SITE_CONFIRM_MIN, _clamp(d.get("phone_offline_min"), *PHONE_OFFLINE_RANGE),
                   d.get("open_hours_only") is True, _time(d.get("snoozed_until")))

    def to_json(self) -> Dict[str, Any]:
        return {"confirm_min": self.confirm_min, "phone_offline_min": self.phone_offline_min, "open_hours_only": self.open_hours_only,
                "snoozed_until": self.snoozed_until.isoformat() if self.snoozed_until else None}


@dataclass(frozen=True)
class Context:
    """What `due` needs besides the problems: each site's settings (a site with none has the defaults), each instance's maintenance window,
    whether each site is open now (a site not listed is), and the (audience, kind, subject) triples whose start is held until a time
    (`held_until`)."""
    sites: Mapping[str, SiteSetting] = field(default_factory=dict)
    maintenance: Mapping[str, datetime] = field(default_factory=dict)
    open_now: Mapping[str, bool] = field(default_factory=dict)
    held: Mapping[Tuple[str, str, str], datetime] = field(default_factory=dict)
    phone_or_site: bool = False        # settings.alert_phone_or_site


@dataclass(frozen=True)
class Due:
    item: Item
    audience: str                      # partner | staff
    event: str                         # start | recovery


def held_until(recent: Iterable[Item], went: Optional[AbstractSet[Tuple[str, str]]] = None) -> Dict[Tuple[str, str, str], datetime]:
    """(audience, kind, subject) -> until when a problem of that kind and subject coming back is not announced to that audience again:
    REANNOUNCE_AFTER after that audience's own recovery email, and for partners also after an acknowledged one closed (an acknowledgement
    stops re-announcements to the organization's contacts, never Photon staff's). Each audience by its own notices only: a partner never
    told of the earlier problem is not held by staff's recovery email, nor staff by the organization's. `recent`: problems closed lately.
    `went`: the (problem id, audience) pairs whose recovery email went out (queued, sent or failed; in the shadow week, its shadow copy), so a
    recovery recorded as not sent (alerts off, nobody to tell, its start never emailed) holds nothing; None: every recorded notice counts."""
    out: Dict[Tuple[str, str, str], datetime] = {}
    for it in recent:
        for audience in MAIL_AUDIENCES:
            back = notice(it, audience, "recovery")
            times = [back] if back is not None and (went is None or (it.id, audience) in went) else []
            if audience == "partner" and it.acknowledged_at is not None and it.closed_at is not None:
                times.append(it.closed_at)
            if times:
                key, until = (audience, it.kind, it.subject), max(times) + REANNOUNCE_AFTER
                out[key] = max(out.get(key, until), until)
    return out


def _hold(it: Item, audience: str, ctx: Context) -> Optional[timedelta]:
    """How long the problem must have lasted before this audience hears of it; None: this audience is not mailed it (the per-phone alert
    switched off)."""
    if audience == "staff":
        return timedelta(seconds=BLIND_AFTER_S) if it.kind == "monitoring_blind" else timedelta(0)
    site = ctx.sites.get(it.site_id or "", SiteSetting())
    if it.kind == "site_offline":
        return timedelta(minutes=site.confirm_min)
    if it.kind == "phone_offline":
        if ctx.phone_or_site and (it.data or {}).get("cause") == "site":
            return timedelta(minutes=site.confirm_min)
        return timedelta(minutes=site.phone_offline_min) if site.phone_offline_min is not None else None
    if it.kind in ("engine_down", "trunk_trouble"):
        return NOTIFY_AFTER
    return timedelta(0)


def _partner_held(it: Item, ctx: Context, now: datetime) -> bool:
    """Partners only: an acknowledgement, the site's snooze, the engine's maintenance window, the per-phone alert outside open hours."""
    site = ctx.sites.get(it.site_id or "", SiteSetting())
    if it.acknowledged_at is not None or (site.snoozed_until is not None and site.snoozed_until > now):
        return True
    until = ctx.maintenance.get(it.instance_id or "")
    if until is not None and until > now:
        return True
    phone_alert = it.kind == "phone_offline" and not (ctx.phone_or_site and (it.data or {}).get("cause") == "site")
    return phone_alert and site.open_hours_only and not ctx.open_now.get(it.site_id or "", True)


def _start_due(it: Item, audience: str, ctx: Context, now: datetime) -> bool:
    if address_check(it):
        return False
    if exempt(it):
        return it.kind == "emergency_call" or (it.closed_at is None and it.cleared_at is None)   # a 911 call is mailed even once it ended
    if it.closed_at is not None or it.cleared_at is not None:
        return False                                                  # back to normal before it was announced: a blip
    hold = _hold(it, audience, ctx)
    if hold is None or now - it.start < hold:
        return False
    if audience == "partner" and _partner_held(it, ctx, now):
        return False
    until = ctx.held.get((audience, it.kind, it.subject))
    return until is None or until <= now


def _recovery_due(it: Item, audience: str) -> bool:
    return (it.kind not in NO_RECOVERY and notice(it, audience, "start") is not None and notice(it, audience, "recovery") is None
            and it.closed_at is not None and it.close_reason == RECOVERED)


def due(items: Iterable[Item], ctx: Context, now: datetime) -> List[Due]:
    """What to announce now: each problem's start and recovery, for each audience that hears of it, once."""
    out: List[Due] = []
    for it in items:
        for audience in audiences(it):
            if notice(it, audience, "start") is None:
                if _start_due(it, audience, ctx, now):
                    out.append(Due(it, audience, "start"))
            elif _recovery_due(it, audience):
                out.append(Due(it, audience, "recovery"))
    return out


# ---- open hours (the per-phone alert's "open hours only") ----

def _holiday(day: date) -> bool:
    """A US federal holiday as the engine's time conditions say it (app/engine/fusionpbx.py US_FEDERAL; FreeSWITCH's wday: 1 is Sunday)."""
    wday = day.isoweekday() % 7 + 1
    for _name, rule in US_FEDERAL:
        low, _, high = rule["mday"].partition("-")
        if (int(rule["mon"]) == day.month and int(low) <= day.day <= int(high or low)
                and ("wday" not in rule or int(rule["wday"]) == wday)):
            return True
    return False


DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")


def is_open(hours: Optional[Mapping[str, Any]], tz: str, now: datetime) -> bool:
    """Whether a site is open now by its hours (the document's `hours[...]`: {week: {mon: ["08:00-17:00"]}, holidays}); a site with no
    hours is always open, and a timezone that cannot be read is UTC."""
    if not hours:
        return True
    try:
        local = now.astimezone(ZoneInfo(tz))
    except (KeyError, ValueError):
        local = now
    if hours.get("holidays") == "us-federal" and _holiday(local.date()):
        return False
    hhmm = local.strftime("%H:%M")
    for span in (hours.get("week") or {}).get(DAYS[local.weekday()], []):
        start, _, end = span.partition("-")
        if start <= hhmm < end:
            return True
    return False


# ---- who is told ----

@dataclass(frozen=True)
class Member:
    """A person with access to the organization (the directory copy): their grant there, and whether they may be mailed at all."""
    person_id: str
    name: str
    email: str
    active: bool
    grant: Grant


@dataclass(frozen=True)
class Recipient:
    key: str                           # the person's id, or "address:<the extra address>"
    address: str
    person_id: Optional[str] = None
    name: str = ""
    extra: bool = False                # the organization has set this address (a person's own address too, when it is one of the extra ones)


def recipients(members: Iterable[Member], site_id: Optional[str], extra_emails: Sequence[str], optouts: Sequence[str], now: datetime,
               removed: bool = False) -> Tuple[str, List[Recipient]]:
    """(where they came from: partner | organization | extra | none, who) for one organization's problem at `site_id` (None: no site, such as
    the engine or outside calls). Partner contacts whose access reaches the site and has not ended; otherwise the organization's own; plus
    the extra addresses; minus those who opted out. An organization the directory removed is told nothing."""
    if removed:
        return "none", []
    site = uuid.UUID(site_id) if site_id else None
    out = set(optouts)
    able = [m for m in members if m.active and m.email and m.person_id not in out and access.allowed(m.grant, VIEW, now, site)]
    partner = [m for m in able if m.grant.source == "partner"]
    chosen = partner or [m for m in able if m.grant.source != "partner"]
    asked = {a.lower() for a in extra_emails[:EXTRA_EMAILS_MAX]}
    people = [Recipient(m.person_id, m.email, m.person_id, m.name, m.email.lower() in asked) for m in sorted(chosen, key=lambda m: (m.name.lower(), m.person_id))]
    seen = {r.address.lower() for r in people}
    extra = []
    for a in extra_emails[:EXTRA_EMAILS_MAX]:
        if a.lower() not in seen:
            seen.add(a.lower())
            extra.append(Recipient(f"address:{a.lower()}", a, extra=True))
    source = ("partner" if partner else "organization") if people else "extra" if extra else "none"
    return source, people + extra


def ceiling(hour: int, day: int, all_hour: int, person: bool) -> Tuple[Optional[str], bool]:
    """(why it is held back, or None; whether it is the last one before a ceiling) for an email that is not exempt, from what was sent in
    the last hour and day to this address (`person`: a partner's address; Photon staff's has only the installation's ceiling) and by the
    installation in the last hour. The installation's is looked at first, so a refusal there costs nobody their own."""
    if all_hour >= ALL_PER_HOUR:
        return CEILING_ALL, False
    if person and (hour >= PER_HOUR or day >= PER_DAY):
        return CEILING_PERSON, False
    return None, person and (hour + 1 >= PER_HOUR or day + 1 >= PER_DAY)


def retry_wait(tries: int) -> int:
    """Seconds before the next try after `tries` failed ones: 60, 120, 240, 480, … up to an hour."""
    return min(RETRY_MAX_S, RETRY_FIRST_S * 2 ** max(0, tries - 1))


# ---- the words ----

_CTRL = re.compile(r"[\x00-\x1f\x7f]+")
_DIGITS = re.compile(r"\+?\d[\d\s().-]{5,}\d")


def clean(text: Any, limit: int = 500) -> str:
    """One line of printable text, cut to `limit`."""
    return _CTRL.sub(" ", str(text or "")).strip()[:limit]


def mask_numbers(text: str) -> str:
    """Outside numbers show their last four digits only: any run of seven digits or more (with the usual separators)."""
    def last4(m: "re.Match[str]") -> str:
        digits = re.sub(r"\D", "", m.group(0))
        return "…" + digits[-4:] if len(digits) >= 7 else m.group(0)
    return _DIGITS.sub(last4, text)


def when(t: datetime, tz: str) -> str:
    """"3:02 a.m. EST, Mon Dec 14" in the site's timezone (UTC if it cannot be read)."""
    try:
        local = t.astimezone(ZoneInfo(tz))
    except (KeyError, ValueError):
        local = t.astimezone(ZoneInfo("UTC"))
    hour = local.hour % 12 or 12
    return f"{hour}:{local.minute:02d} {'a.m.' if local.hour < 12 else 'p.m.'} {local.tzname()}, {local.strftime('%a %b')} {local.day}"


@dataclass(frozen=True)
class Org:
    """What an email says of an organization."""
    name: str
    slug: str = ""
    tz: str = "America/New_York"       # its main site's timezone (a problem with no site is told in it)
    demo: bool = False
    removed: bool = False


@dataclass(frozen=True)
class Part:
    """One problem's part of an email."""
    due: Due
    org: Optional[Org] = None          # None: a platform problem (no organization)
    site_name: Optional[str] = None
    tz: Optional[str] = None           # the site's timezone
    meanwhile: Optional[str] = None
    instance: Optional[str] = None     # the engine's name (staff)

    @property
    def zone(self) -> str:
        return self.tz or (self.org.tz if self.org else "America/New_York")


def _todo(it: Item) -> Optional[str]:
    if it.kind == "phone_offline":
        return TODO_PHONE.get(str((it.data or {}).get("cause")), TODO["phone_offline"])
    return TODO.get(it.kind)


def _words(it: Item, staff: bool) -> str:
    """A problem's words for an email: outside numbers cut to their last four digits, except in the few staff problems that name a number."""
    words = clean(it.words)
    return words if staff and it.kind in NUMBERS_SHOWN else mask_numbers(words)


def _sort(parts: Sequence[Part]) -> List[Part]:
    return sorted(parts, key=lambda p: (p.due.event != "start", ORDER.get(p.due.item.kind, 3), p.due.item.start, p.due.item.subject))


def _where(p: Part, staff: bool) -> str:
    bits = [p.org.name if p.org else "Photon's platform"] + ([p.site_name] if p.site_name else [])
    if staff and p.instance:
        bits.append(f"engine {p.instance}")
    return " · ".join(clean(b, 120) for b in bits)


def compose(audience: str, parts: Sequence[Part], link: str, last: bool = False, shadow_of: Sequence[str] = ()) -> Tuple[str, str]:
    """(subject, body) of one email: every start first (911 first), then every recovery. `shadow_of`: the people a shadow copy would have
    gone to (MONITOR_ALERTS=staff)."""
    staff = audience == "staff"
    parts = _sort(parts)
    starts = [p for p in parts if p.due.event == "start"]
    back = [p for p in parts if p.due.event == "recovery"]
    orgs = sorted({p.org.name for p in parts if p.org})
    head = (HEADLINE[starts[0].due.item.kind] + (f" and {len(starts) - 1} more" if len(starts) > 1 else "")) if starts else (
        "back to normal" if len(back) == 1 else f"{len(back)} problems back to normal")
    who = orgs[0] if len(orgs) == 1 else f"{len(orgs)} organizations" if orgs else "the platform"
    subject = clean(f"PhotonVox{' (staff)' if staff else ''}: {who}: {head}", SUBJECT_MAX)
    lines: List[str] = []
    if shadow_of:
        lines += ["Shadow copy (MONITOR_ALERTS=staff): with alerts on, this email would have gone to " + ", ".join(clean(s, 200) for s in shadow_of)
                  + ".", ""]
    if starts:
        lines += ["New:"] if back else []
        for p in starts:
            it = p.due.item
            lines += [f"• {_where(p, staff)}", f"  {_words(it, staff)}",
                      f"  Since {when(it.start, p.zone)}. Whose problem: {WHOSE.get(it.whose, it.whose)}."]
            lines += [f"  {clean(p.meanwhile)}"] if p.meanwhile else []
            todo = None if staff else _todo(it)
            lines += [f"  What to do: {todo}"] if todo else []
            lines.append("")
    if back:
        lines.append("Back to normal:")
        for p in back:
            it = p.due.item
            ended = it.closed_at or it.cleared_at or it.start
            lines += [f"• {_where(p, staff)}", f"  {_words(it, staff)}",
                      f"  From {when(it.start, p.zone)} to {when(ended, p.zone)}.", ""]
    lines.append(f"See it in PhotonVox: {link}")
    if last:
        lines += ["", LAST]
    lines += ["", "Sent to Photon staff (OPS_ALERT_EMAIL)." if staff else
              f"You get these emails because you look after {who} in PhotonVox. To change what is sent, or to stop them: Settings, Alerts."]
    return subject, "\n".join(lines) + "\n"


# ---- the emails of one sweep ----

@dataclass(frozen=True)
class Mail:
    """One alert_mail row."""
    audience: str
    event: str
    problem_ids: Tuple[str, ...]
    status: str                        # queued | skipped
    subject: str = ""
    body: str = ""
    to_address: str = ""
    to_person_id: Optional[str] = None
    tenant_id: Optional[str] = None
    exempt: bool = False
    reason: Optional[str] = None


@dataclass
class Counts:
    """What was queued or sent in the last hour and day (not exempt), per recipient key, and by the installation in the last hour. `mails`
    adds what it queues as it goes."""
    hour: Dict[str, int] = field(default_factory=dict)
    day: Dict[str, int] = field(default_factory=dict)
    all_hour: int = 0

    def add(self, key: str) -> None:
        self.hour[key] = self.hour.get(key, 0) + 1
        self.day[key] = self.day.get(key, 0) + 1
        self.all_hour += 1


@dataclass(frozen=True)
class World:
    """What `mails` reads besides the dues: the organizations, the engines (name, simulated), the sites (name, timezone), what callers get
    meanwhile (by problem subject), each (organization, site) pair's recipients (`recipients`), Photon staff's address, the mode, and the
    links."""
    orgs: Mapping[str, Org] = field(default_factory=dict)
    instances: Mapping[str, Tuple[str, bool]] = field(default_factory=dict)
    sites: Mapping[str, Tuple[str, str]] = field(default_factory=dict)
    meanwhile: Mapping[str, str] = field(default_factory=dict)
    people: Mapping[Tuple[str, Optional[str]], Sequence[Recipient]] = field(default_factory=dict)
    staff_address: str = ""
    mode: str = "off"
    web_url: str = "https://vox.photonind.com"
    # (problem id, audience) whose start email went out (queued, sent or failed; in the shadow week, its shadow copy): a recovery is mailed
    # only after one (§3.7). None: not looked at (every recorded start counts).
    started: Optional[AbstractSet[Tuple[str, str]]] = None


def _part(d: Due, w: World) -> Part:
    it = d.item
    site = w.sites.get(it.site_id or "")
    inst = w.instances.get(it.instance_id or "")
    return Part(d, w.orgs.get(it.tenant_id or ""), site[0] if site else None, site[1] if site else None, w.meanwhile.get(it.subject),
                inst[0] if inst else None)


def _never(d: Due, w: World) -> Optional[str]:
    """Why this is never emailed outside Photon's own test: the demo organization, or a simulated engine."""
    org = w.orgs.get(d.item.tenant_id or "")
    if org is not None and org.demo:
        return DEMO
    inst = w.instances.get(d.item.instance_id or "")
    return SIMULATED if inst is not None and inst[1] else None


def _link(w: World, parts: Sequence[Part], staff: bool) -> str:
    base = w.web_url.rstrip("/")
    slugs = {p.org.slug for p in parts if p.org}
    if staff:
        return f"{base}/platform"
    return f"{base}/org/{next(iter(slugs))}/" if len(slugs) == 1 and next(iter(slugs)) else f"{base}/"


def _ids(dues: Sequence[Due]) -> Tuple[str, ...]:
    return tuple(sorted({d.item.id for d in dues}))


def _event(dues: Sequence[Due]) -> str:
    return "start" if any(d.event == "start" for d in dues) else "recovery"


def _one_tenant(dues: Sequence[Due]) -> Optional[str]:
    tenants = {d.item.tenant_id for d in dues}
    return next(iter(tenants)) if len(tenants) == 1 else None


def mails(dues: Sequence[Due], w: World, counts: Counts) -> List[Mail]:
    """Every email of one sweep: one per person (and per extra address, and one to Photon staff), covering what is due for them, with its
    status: queued, or skipped with the reason (the mode, the demo organization, a simulated engine, nobody to tell, a ceiling)."""
    out: List[Mail] = []
    never: Dict[Tuple[Optional[str], str, str], List[Due]] = {}
    partner: Dict[str, Tuple[Recipient, List[Due]]] = {}
    nobody: Dict[Optional[str], List[Due]] = {}
    staff: List[Due] = []
    for d in dues:
        why = _never(d, w)
        if why is None and d.event == "recovery" and w.started is not None and (d.item.id, d.audience) not in w.started:
            why = NOT_STARTED                  # recorded, never sent: alerts were off, nobody was told, or a ceiling held it back
        if why is not None:
            # Photon staff's email is staff's (migration 0016): recorded with no organization, as their other rows are, so it is never in
            # an organization's recent-alerts list
            never.setdefault((d.item.tenant_id if d.audience == "partner" else None, d.audience, why), []).append(d)
        elif d.audience == "staff":
            staff.append(d)
        else:
            people = w.people.get((d.item.tenant_id or "", d.item.site_id), ())
            for r in people:
                partner.setdefault(r.key, (r, []))[1].append(d)
            if not people:
                nobody.setdefault(d.item.tenant_id, []).append(d)
    for (tenant, audience, why), group in sorted(never.items(), key=lambda kv: (str(kv[0][0]), kv[0][1])):
        out.append(Mail(audience, _event(group), _ids(group), "skipped", tenant_id=tenant, reason=why))
    for tenant, group in sorted(nobody.items(), key=lambda kv: str(kv[0])):
        out.append(Mail("partner", _event(group), _ids(group), "skipped", tenant_id=tenant, reason=NOBODY))

    def queue(m: Mail, key: Optional[str]) -> Mail:
        """The mode and the ceilings."""
        if w.mode == "off":
            return replace(m, status="skipped", reason=OFF)
        if m.exempt:
            return m
        why, _last = ceiling(counts.hour.get(key or "", 0), counts.day.get(key or "", 0), counts.all_hour, key is not None)
        if why is not None:
            return replace(m, status="skipped", reason=why)
        counts.add(key or "staff")
        return m

    shadows: Dict[Tuple[str, str], Tuple[List[str], List[Due]]] = {}
    for key, (r, group) in sorted(partner.items(), key=lambda kv: (kv[1][0].name.lower(), kv[1][0].address.lower())):
        if w.mode == "staff" and any(direct(r, d.item) for d in group):
            now911 = [d for d in group if direct(r, d.item)]
            parts = [_part(d, w) for d in now911]
            subject, body = compose("partner", parts, _link(w, parts, False))
            out.append(Mail("partner", _event(now911), _ids(now911), "queued", subject, body, r.address, None, _one_tenant(now911), True))
            group = [d for d in group if not direct(r, d.item)]
            if not group:
                continue
        parts = [_part(d, w) for d in group]
        hot = any(exempt(d.item) for d in group)
        last = not hot and w.mode == "on" and ceiling(counts.hour.get(key, 0), counts.day.get(key, 0), counts.all_hour, True) == (None, True)
        subject, body = compose("partner", parts, _link(w, parts, False), last)
        m = Mail("partner", _event(group), _ids(group), "queued", subject, body, r.address, r.person_id, _one_tenant(group), hot)
        if w.mode == "staff":
            shadows.setdefault((subject, body), ([], group))[0].append(f"{r.name} <{r.address}>" if r.name else r.address)
            out.append(replace(m, status="skipped", reason=STAFF_MODE))
        else:
            out.append(queue(m, key))
    for (_subject, _body), (who, group) in shadows.items():
        parts = [_part(d, w) for d in group]
        subject, body = compose("partner", parts, _link(w, parts, False), shadow_of=who)
        # a shadow copy goes to Photon staff: it is staff's email (the organization's own, skipped above, says who it was for)
        m = Mail("staff", _event(group), _ids(group), "queued", subject, body, w.staff_address, exempt=any(exempt(d.item) for d in group))
        out.append(queue(m, None) if w.staff_address else replace(m, status="skipped", reason=NO_STAFF))
    if staff:
        parts = [_part(d, w) for d in staff]
        subject, body = compose("staff", parts, _link(w, parts, True))
        m = Mail("staff", _event(staff), _ids(staff), "queued", subject, body, w.staff_address, exempt=any(exempt(d.item) for d in staff))
        out.append(queue(m, None) if w.staff_address else replace(m, status="skipped", reason=NO_STAFF))
    return out


# ---- the staff daily summary (ARCHITECTURE §11a) ----

def digest_due(now: datetime, last: Optional[datetime]) -> bool:
    """Once a day, after DIGEST_HOUR in DIGEST_TZ: due when today's has not been made."""
    local = now.astimezone(DIGEST_TZ)
    cutoff = datetime.combine(local.date(), time(DIGEST_HOUR), DIGEST_TZ)
    return local >= cutoff and (last is None or last < cutoff)


def summary(numbers: Sequence[Tuple[str, str, str]], agents: Sequence[Tuple[str, int]], failed: Sequence[Tuple[datetime, str, str, str]],
            now: datetime, unchecked: Sequence[Tuple[str, int]] = (), unsent: int = 0, tokens: Sequence[Tuple[str, str]] = (), tokens_new: bool = False,
            unending: int = 0) -> Tuple[str, str, bool]:
    """(subject, body, anything to report) of the staff daily summary: numbers whose 911 address the carrier has not confirmed
    (organization, number, unconfirmed | requested), User-Agents no table recognizes (with how many phones send them: the vendor list grows
    from evidence, decision 6), and alert emails that failed in the last day (when, to, subject, why). And how many numbers of which
    organizations PhotonVox never compares with the carrier (`unchecked`): said each day, no reason to send by itself. `unsent`: requests to the
    carrier that wait because no address to send them to is set. `tokens`: other products' connection tokens that end, have ended or are not used
    (organization, words: app/token_age.py), a reason to send only when one is new to staff (`tokens_new`); `unending`: how many have no end date."""
    lines = [f"PhotonVox daily summary, {when(now, 'America/New_York')}.", ""]
    lines.append(f"911 numbers not confirmed by the carrier: {len(numbers)}")
    lines += [f"• {clean(org, 120)}: {num} ({state})" for org, num, state in numbers]
    if unsent:
        lines.append(f"911 address requests NOT sent, because HTC_E911_EMAIL is not set on this server: {unsent}. Send them by hand (Platform).")
    if unchecked:
        lines += ["", "911 numbers PhotonVox does not check with the carrier (taken over in place; Photon keeps them with the carrier by hand):"]
        lines += [f"• {clean(org, 120)}: {n}" for org, n in unchecked]
    lines += ["", f"Phones whose User-Agent is not recognized: {len(agents)}"]
    lines += [f"• {clean(ua, 120) or '(empty)'}: {n} phone{'s' if n != 1 else ''}" for ua, n in agents]
    lines += ["", f"Alert emails that failed in the last day: {len(failed)}"]
    lines += [f"• {when(at, 'America/New_York')} to {clean(to, 120) or '(nobody)'}: {clean(subj, 200)} ({clean(why, 200)})"
              for at, to, subj, why in failed]
    if tokens or unending:
        lines += ["", f"Connection tokens of other products to look at: {len(tokens)}"] + [f"• {clean(org, 120)}: {clean(what, 200)}" for org, what in tokens]
        if unending:
            lines.append(f"Made before tokens had an end date, and still working: {unending}. A new token in their place ends after a year.")
    anything = bool(numbers or agents or failed or unsent or tokens_new)
    head = f"{len(numbers)} unconfirmed 911 number{'s' if len(numbers) != 1 else ''}" if numbers else "the daily summary"
    return clean(f"PhotonVox (staff): {head}", SUBJECT_MAX), "\n".join(lines) + "\n", anything
