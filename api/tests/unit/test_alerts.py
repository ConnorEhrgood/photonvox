"""app/alerts.py (docs/STEP5-PLAN.md §3.7, WP7's done-when): the unit tables. When a problem is mailed (the confirm window, the per-phone
alert, engine and carrier holds, a blip never), recovery only after a start notice, a re-announcement within the hour held back, the
ceilings with the "last email" line, 911 exempt from everything, demo and simulated never mailed, maintenance and snooze holding partner
mail and not staff mail, a technician limited to some sites told only of theirs, a person who has left told nothing, the modes (off records,
staff sends to staff only), one email per person per sweep, and the words."""
from __future__ import annotations

import uuid
from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest

from app import alerts
from app.access import Entry, Grant
from app.alerts import (Context, Counts, Due, Item, Member, Org, Recipient, SiteSetting, World, ceiling, due, held_until, is_open,
                        mails, recipients)
from app.monitor.rules import (ALL_PER_HOUR, BLIND_AFTER_S, NOTIFY_AFTER, PER_DAY, PER_HOUR, REANNOUNCE_AFTER, SITE_CONFIRM_MIN,
                               SITE_WORDS, PHONE_WORDS)

T0 = datetime(2026, 12, 14, 15, 0, tzinfo=timezone.utc)          # 10:00 a.m. in New York, a Monday
ORG, ORG2 = str(uuid.uuid4()), str(uuid.uuid4())
S1, S2 = str(uuid.uuid4()), str(uuid.uuid4())
INST = str(uuid.uuid4())


def at(m: float) -> datetime:
    return T0 + timedelta(minutes=m)


def it(kind="site_offline", m=0, **kw) -> Item:
    """A problem opened at minute `m` (its since too)."""
    audience = kw.pop("audience", "staff" if kind in ("upstream_down", "engine_restarted", "monitoring_blind", "registrations_drop") else "customer")
    base = dict(id=kw.pop("id", str(uuid.uuid4())), kind=kind, subject=kw.pop("subject", f"{kind}:x"), audience=audience,
                whose=kw.pop("whose", "site"), words=kw.pop("words", SITE_WORDS["site"].format(name="Main office", who="all 3 phones")),
                opened_at=at(m), since=at(m), tenant_id=ORG if audience == "customer" else None, site_id=S1, instance_id=INST)
    base.update(kw)
    return Item(**base)


def starts(items, ctx=Context(), m=0):
    return [(d.item.kind, d.audience, d.event) for d in due(items, ctx, at(m))]


# ---- who hears of what, and when ----

@pytest.mark.parametrize("kind, audience, heard", [
    ("site_offline", "customer", ("partner",)), ("phone_offline", "customer", ("partner",)),
    ("engine_down", "customer", ("partner", "staff")), ("engine_down", "staff", ("staff",)),
    ("trunk_trouble", "customer", ("partner", "staff")), ("emergency_route_down", "customer", ("partner", "staff")),
    ("emergency_call", "customer", ("partner", "staff")), ("emergency_address_invalid", "customer", ("partner", "staff")),
    ("upstream_down", "staff", ("staff",)), ("monitoring_blind", "staff", ("staff",)), ("engine_restarted", "staff", ("staff",)),
    ("registrations_drop", "staff", ("staff",)),
])
def test_who_hears_of_each_kind(kind, audience, heard):
    assert alerts.audiences(it(kind, audience=audience)) == heard


def test_a_site_outage_waits_for_the_sites_confirm_time_and_a_blip_is_never_mailed():
    p = it("site_offline")
    assert starts([p], m=SITE_CONFIRM_MIN - 0.01) == []
    assert starts([p], m=SITE_CONFIRM_MIN) == [("site_offline", "partner", "start")]
    for confirm in (1, 15):
        ctx = Context(sites={S1: SiteSetting(confirm_min=confirm)})
        assert starts([p], ctx, m=confirm - 0.01) == [] and starts([p], ctx, m=confirm) != []
    # a 60 s blip: back to normal before its confirm time, then closed: shown, never mailed
    blip = replace(p, cleared_at=at(1))
    assert starts([blip], m=5) == [] and starts([replace(blip, closed_at=at(6), close_reason="recovered")], m=6) == []


def test_the_hold_runs_from_the_troubles_own_start_not_from_when_the_row_opened():
    p = replace(it("site_offline", m=3), since=at(0))
    assert starts([p], m=5) == [("site_offline", "partner", "start")]


def test_the_per_phone_alert_is_off_by_default_and_counts_from_since_where_a_site_switched_it_on():
    p = it("phone_offline", whose="phone", data={"extension": "101", "cause": "phone"})
    assert starts([p], m=1440) == []                                       # off by default
    ctx = Context(sites={S1: SiteSetting(phone_offline_min=30)})
    assert starts([p], ctx, m=29.9) == [] and starts([p], ctx, m=30) == [("phone_offline", "partner", "start")]
    # open hours only: outside them it waits; inside them it goes
    shut = Context(sites={S1: SiteSetting(phone_offline_min=5, open_hours_only=True)}, open_now={S1: False})
    assert starts([p], shut, m=60) == [] and starts([p], replace(shut, open_now={S1: True}), m=60) != []
    assert starts([p], replace(shut, open_now={}), m=60) != []           # a site with no hours is always open


def test_a_phone_that_dropped_alone_at_its_site_is_mailed_on_the_confirm_time_only_where_that_was_decided():
    p = it("phone_offline", whose="site", words=PHONE_WORDS["site"].format(name="Pat", ext="101"), data={"extension": "101", "cause": "site"})
    assert starts([p], m=60) == []                                         # as STEP5-PLAN §3.7 says: the per-phone alert only
    ctx = Context(phone_or_site=True, sites={S1: SiteSetting(open_hours_only=True)}, open_now={S1: False})
    assert starts([p], ctx, m=4.9) == [] and starts([p], ctx, m=5) == [("phone_offline", "partner", "start")]   # as a site: hours never hold it
    assert starts([replace(p, data={"cause": "phone"})], ctx, m=60) == []


def test_engine_and_carrier_problems_reach_staff_at_once_and_partners_after_five_minutes():
    for kind in ("engine_down", "trunk_trouble"):
        p = it(kind, whose="photon")
        assert starts([p], m=0) == [(kind, "staff", "start")]
        assert starts([p], m=NOTIFY_AFTER.total_seconds() / 60) == [(kind, "partner", "start"), (kind, "staff", "start")]
    staff_row = it("engine_down", audience="staff", subject=f"instance:{INST}")
    assert starts([staff_row]) == [("engine_down", "staff", "start")]
    assert starts([it("upstream_down")]) == [("upstream_down", "staff", "start")]
    blind = it("monitoring_blind")
    assert starts([blind], m=BLIND_AFTER_S / 60 - 0.01) == [] and starts([blind], m=BLIND_AFTER_S / 60) == [("monitoring_blind", "staff", "start")]
    assert starts([it("emergency_address_invalid", whose="config")]) == [("emergency_address_invalid", "partner", "start"),
                                                                         ("emergency_address_invalid", "staff", "start")]
    assert starts([it("fraud_breaker", whose="carrier")]) == [("fraud_breaker", "partner", "start")]      # reserved: no hold of its own


def test_each_audience_is_told_once_and_recovery_only_after_its_start_notice():
    p = it("trunk_trouble", whose="carrier")
    told = replace(p, staff_notified_at=at(0))
    assert starts([told], m=5) == [("trunk_trouble", "partner", "start")]
    both = replace(told, notified_at=at(5))
    assert starts([both], m=6) == []
    back = replace(both, cleared_at=at(10), closed_at=at(15), close_reason="recovered")
    assert starts([back], m=15) == [("trunk_trouble", "partner", "recovery"), ("trunk_trouble", "staff", "recovery")]
    assert starts([replace(back, recovery_notified_at=at(15), staff_recovery_notified_at=at(15))], m=16) == []
    # a blip whose staff were told at once but partners never: only staff hear it is over
    short = replace(told, cleared_at=at(2), closed_at=at(7), close_reason="recovered")
    assert starts([short], m=7) == [("trunk_trouble", "staff", "recovery")]
    # not recovered (folded into the site's or the engine's problem, removed, renumbered, not monitored): no recovery email
    for reason in ("folded into the site's problem", "folded into the engine's problem", "removed", "extension changed", "not monitored"):
        assert starts([replace(back, close_reason=reason)], m=15) == []
    # still open, or only cleared (waiting out RECOVER_AFTER): no recovery yet
    assert starts([replace(both, cleared_at=at(10))], m=12) == []


def test_a_problem_coming_back_within_the_hour_after_its_recovery_email_is_not_announced_again():
    old = replace(it("site_offline", m=0, subject="site:a"), notified_at=at(5), cleared_at=at(10), closed_at=at(15), close_reason="recovered",
                  recovery_notified_at=at(15))
    again = it("site_offline", m=20, subject="site:a")
    ctx = Context(held=held_until([old]))
    assert ctx.held == {("partner", "site_offline", "site:a"): at(15) + REANNOUNCE_AFTER}
    assert starts([again], ctx, m=30) == []                                # flapping: the same story, no second email
    assert starts([again], ctx, m=75) == [("site_offline", "partner", "start")]     # still going an hour after: told
    # an acknowledged problem that closed holds its successor the same way (an acknowledgement stops re-announcements)
    acked = replace(old, notified_at=None, recovery_notified_at=None, acknowledged_at=at(2))
    assert held_until([acked]) == {("partner", "site_offline", "site:a"): at(15) + REANNOUNCE_AFTER}
    assert held_until([replace(old, recovery_notified_at=None)]) == {}     # never told it ended: nothing to hold
    # the latest of two closed ones holds
    two = held_until([old, replace(old, recovery_notified_at=at(40))])
    assert two[("partner", "site_offline", "site:a")] == at(40) + REANNOUNCE_AFTER
    assert held_until([replace(old, recovery_notified_at=at(40)), old]) == two
    # a recovery recorded but never emailed (alerts off, nobody to tell, its start not emailed) holds nothing: nobody heard the story
    assert held_until([old], went=set()) == {} and held_until([old], went={(old.id, "partner")}) == ctx.held


def test_each_audience_is_held_only_by_what_it_was_told():
    """Outside calls (a kind Photon staff are copied on): the re-announcement hold is each audience's own, and an acknowledgement holds the
    organization's contacts only."""
    trunk = it("trunk_trouble", whose="carrier", subject="trunk:x", site_id=None)
    # the partner acknowledged A (staff were told at once; partners never, the acknowledgement held it); A closes at 30, B comes at 40
    a = replace(trunk, staff_notified_at=at(0), acknowledged_at=at(1), cleared_at=at(25), closed_at=at(30), close_reason="recovered")
    b = it("trunk_trouble", m=40, whose="carrier", subject="trunk:x", site_id=None)
    ctx = Context(held=held_until([a]))
    assert ctx.held == {("partner", "trunk_trouble", "trunk:x"): at(90)}
    assert starts([b], ctx, m=40) == [("trunk_trouble", "staff", "start")]                 # Photon staff at once: never held by a customer
    assert starts([b], ctx, m=89) == [("trunk_trouble", "staff", "start")]                 # the partners wait out the hour after A closed
    assert starts([b], ctx, m=90) == [("trunk_trouble", "partner", "start"), ("trunk_trouble", "staff", "start")]
    # staff's own recovery email of A holds staff's start of B the same hour (the re-announcement rule), and still not the partners' longer
    told = replace(a, staff_recovery_notified_at=at(30))
    assert held_until([told]) == {("partner", "trunk_trouble", "trunk:x"): at(90), ("staff", "trunk_trouble", "trunk:x"): at(90)}
    assert held_until([told], went={(a.id, "partner")}) == {("partner", "trunk_trouble", "trunk:x"): at(90)}     # staff's never went
    # a 3-minute blip that only staff heard of (start at once, end at 8): the partners' first email about B, at 20, is not held by it
    blip = replace(trunk, staff_notified_at=at(0), cleared_at=at(3), closed_at=at(8), close_reason="recovered", staff_recovery_notified_at=at(8))
    b2 = it("trunk_trouble", m=20, whose="carrier", subject="trunk:x", site_id=None)
    ctx2 = Context(held=held_until([blip]))
    assert ctx2.held == {("staff", "trunk_trouble", "trunk:x"): at(68)}
    assert starts([b2], ctx2, m=25) == [("trunk_trouble", "partner", "start")]             # NOTIFY_AFTER, as if A2 had never been
    assert starts([b2], ctx2, m=68) == [("trunk_trouble", "partner", "start"), ("trunk_trouble", "staff", "start")]


def test_an_acknowledgement_a_snooze_and_maintenance_hold_partner_mail_and_never_staff_mail():
    p = it("engine_down", whose="photon")
    for ctx, held in ((Context(), replace(p, acknowledged_at=at(1))),
                      (Context(sites={S1: SiteSetting(snoozed_until=at(60))}), p),
                      (Context(maintenance={INST: at(60)}), p)):
        assert starts([held], ctx, m=5) == [("engine_down", "staff", "start")]
    assert starts([p], Context(sites={S1: SiteSetting(snoozed_until=at(4))}, maintenance={INST: at(4)}), m=5) == [
        ("engine_down", "partner", "start"), ("engine_down", "staff", "start")]          # both ended: told
    site = it("site_offline")
    assert starts([site], Context(sites={S1: SiteSetting(snoozed_until=at(60))}), m=10) == []
    assert starts([replace(site, site_id=S2)], Context(sites={S1: SiteSetting(snoozed_until=at(60))}), m=10) != []   # another site's snooze


def test_911_is_exempt_from_every_hold_and_933_is_never_mailed():
    call = it("emergency_call", whose="site", words="911 was called from Pat Pastor (101) at Main office.", data={"dialed": "911"})
    held = {(aud, kind, call.subject): at(60) for aud in ("partner", "staff") for kind in alerts.EXEMPT_KINDS}
    ctx = Context(sites={S1: SiteSetting(snoozed_until=at(60))}, maintenance={INST: at(60)}, held=held)
    for p in (call, replace(call, acknowledged_at=at(0)), replace(call, cleared_at=at(0), closed_at=at(0), close_reason="call ended")):
        assert starts([p], ctx, m=0) == [("emergency_call", "partner", "start"), ("emergency_call", "staff", "start")]
    assert starts([replace(call, data={"dialed": "933"})], ctx) == []
    assert starts([replace(call, notified_at=at(0), staff_notified_at=at(0), closed_at=at(1), close_reason="recovered")], m=1) == []   # no recovery
    route = it("emergency_route_down", whose="carrier")
    assert starts([route], ctx, m=0) == [("emergency_route_down", "partner", "start"), ("emergency_route_down", "staff", "start")]
    assert starts([replace(route, cleared_at=at(1))], ctx, m=1) == []      # back before it was told: nothing to say
    back = replace(route, notified_at=at(0), staff_notified_at=at(0), cleared_at=at(1), closed_at=at(6), close_reason="recovered")
    assert starts([back], m=6) == [("emergency_route_down", "partner", "recovery"), ("emergency_route_down", "staff", "recovery")]
    address = replace(it("emergency_address_invalid"), notified_at=at(0), staff_notified_at=at(0), closed_at=at(6), close_reason="recovered")
    assert starts([address], m=6) == []                                    # an address entered again: no "back to normal"
    # a rejected 911 address: at once through a snooze (offered on a site outage), a maintenance window, an acknowledgement and the hold of
    # an acknowledged one that closed; once it is entered again (cleared), nothing more
    rejected = replace(it("emergency_address_invalid", whose="config", subject=call.subject), acknowledged_at=at(0))
    assert starts([rejected], ctx, m=0) == [("emergency_address_invalid", "partner", "start"), ("emergency_address_invalid", "staff", "start")]
    assert starts([replace(rejected, cleared_at=at(1))], ctx, m=1) == []


# ---- settings ----

def test_a_sites_settings_are_read_leniently_and_held_to_their_ranges():
    assert SiteSetting.from_json(None) == SiteSetting() == SiteSetting.from_json({"confirm_min": "7", "phone_offline_min": True})
    s = SiteSetting.from_json({"confirm_min": 99, "phone_offline_min": 2, "open_hours_only": True, "snoozed_until": at(30).isoformat()})
    assert (s.confirm_min, s.phone_offline_min, s.open_hours_only, s.snoozed_until) == (15, 5, True, at(30))
    assert SiteSetting.from_json({"confirm_min": 0}).confirm_min == 1                 # held to the range, never 0
    assert SiteSetting.from_json({"phone_offline_min": 5000}).phone_offline_min == 1440
    for bad in ("not a time", "2026-12-14T15:00:00", 5):
        assert SiteSetting.from_json({"snoozed_until": bad}).snoozed_until is None
    assert SiteSetting.from_json(s.to_json()) == s and SiteSetting().to_json()["snoozed_until"] is None


def test_open_hours_follow_the_documents_week_and_us_federal_holidays():
    week = {"week": {"mon": ["08:00-12:00", "13:00-17:00"], "thu": ["08:00-17:00"]}, "holidays": "us-federal"}
    ny = "America/New_York"
    assert is_open(None, ny, T0) and is_open({}, ny, T0)
    assert is_open(week, ny, T0)                                          # Monday 10:00
    assert not is_open(week, ny, T0 + timedelta(hours=2, minutes=30))     # 12:30: lunch
    assert not is_open(week, ny, T0 + timedelta(hours=7))                 # 17:00: closed (the end is not open)
    assert not is_open(week, ny, T0 + timedelta(days=1))                  # Tuesday: not listed
    thanksgiving = datetime(2026, 11, 26, 15, 0, tzinfo=timezone.utc)    # Thursday 10:00, the fourth Thursday of November
    assert not is_open(week, ny, thanksgiving) and is_open({**week, "holidays": "none"}, ny, thanksgiving)
    assert is_open(week, ny, datetime(2026, 11, 19, 15, 0, tzinfo=timezone.utc))          # the Thursday before
    mlk = datetime(2027, 1, 18, 15, 0, tzinfo=timezone.utc)              # the third Monday of January
    assert not is_open(week, ny, mlk) and is_open(week, ny, mlk - timedelta(days=7))
    assert not is_open(week, ny, datetime(2026, 12, 25, 15, 0, tzinfo=timezone.utc))      # Christmas, a fixed date (a Friday here)
    assert is_open({"week": {"mon": ["15:00-16:00"]}}, "Not/AZone", T0)  # a timezone that cannot be read: UTC (15:00 Monday)


# ---- who is told ----

def member(pid, role="admin", source="direct", sites=None, email=None, active=True, expires=None, others=()):
    g = Grant(role, sites is None, frozenset(uuid.UUID(s) for s in sites or ()), source, expires, tuple(others))
    return Member(pid, pid.title(), email if email is not None else f"{pid}@example.com", active, g)


def told(members, site=S1, extra=(), optouts=(), removed=False):
    source, people = recipients(members, site, list(extra), list(optouts), T0, removed)
    return source, [r.address for r in people]


def test_the_partners_contacts_are_told_and_otherwise_the_organizations_owners_and_admins():
    people = [member("owner", "owner"), member("admin"), member("user", "user"), member("tech", source="partner"),
              member("techuser", "user", source="partner")]
    assert told(people) == ("partner", ["tech@example.com"])
    assert told(people[:3]) == ("organization", ["admin@example.com", "owner@example.com"])
    assert told(people, optouts=["tech"]) == ("organization", ["admin@example.com", "owner@example.com"])    # the partner opted out
    assert told([member("user", "user")]) == ("none", [])
    assert told([member("user", "user")], extra=["Desk@Example.com"]) == ("extra", ["Desk@Example.com"])
    # extra addresses, each once, never one a person already gets, at most five
    extra = ["tech@example.com", "a@x.io", "A@X.io", "b@x.io", "c@x.io", "d@x.io", "e@x.io"]
    assert told(people, extra=extra) == ("partner", ["tech@example.com", "a@x.io", "b@x.io", "c@x.io"])
    assert told(people, removed=True) == ("none", [])


def test_an_extra_address_that_is_also_a_persons_still_gets_911_in_the_shadow_week():
    """The church office's own admin sets their own address: it is listed once, as the person, and 911 must not wait for the trial to end."""
    _source, people = recipients([member("office"), member("tech")], S1, ["Office@Example.com", "desk@x.io"], [], T0)
    assert [(r.address, r.person_id, r.extra) for r in people] == [("office@example.com", "office", True), ("tech@example.com", "tech", False), ("desk@x.io", None, True)]
    call, site = it("emergency_call", whose="site", words="911 was called from Pat Pastor (101) at Main office.", data={"dialed": "911"}), it("site_offline")
    out = mails(dues((call, "partner", "start"), (site, "partner", "start")), world("staff", people={(ORG, S1): people}), Counts())
    assert sorted((m.to_address, m.to_person_id, m.problem_ids) for m in out if m.audience == "partner" and m.status == "queued") == [
        ("desk@x.io", None, (call.id,)), ("office@example.com", None, (call.id,))]
    assert ("office@example.com", (site.id,), "skipped") in [(m.to_address, m.problem_ids, m.status) for m in out]          # the rest is still shadowed


def test_a_technician_limited_to_some_sites_is_told_only_of_theirs_and_of_what_has_no_site():
    tech1 = member("tech1", source="partner", sites=[S1])
    tech2 = member("tech2", source="partner", sites=[S2])
    assert told([tech1, tech2], S1) == ("partner", ["tech1@example.com"])
    assert told([tech1, tech2], S2) == ("partner", ["tech2@example.com"])
    assert told([tech1, tech2], None) == ("partner", ["tech1@example.com", "tech2@example.com"])      # the engine, outside calls
    # a site-limited admin who is a whole-organization user: told only where they are admin
    mixed = member("mixed", "admin", sites=[S1], others=(Entry("user", True),))
    assert told([mixed], S1)[1] == ["mixed@example.com"] and told([mixed], S2) == ("none", [])


def test_a_person_who_has_left_or_has_no_address_is_told_nothing():
    gone = member("gone", source="partner", expires=T0 - timedelta(seconds=1))
    assert told([gone, member("off", source="partner", active=False), member("blank", source="partner", email="")]) == ("none", [])
    assert told([member("soon", source="partner", expires=T0 + timedelta(hours=1))]) == ("partner", ["soon@example.com"])


# ---- how many: the ceilings ----

def test_the_ceilings_say_when_the_next_email_is_the_last():
    assert ceiling(0, 0, 0, True) == (None, False)
    assert ceiling(PER_HOUR - 1, 0, 0, True) == (None, True)              # the sixth this hour: the last
    assert ceiling(0, PER_DAY - 1, 0, True) == (None, True)
    assert ceiling(PER_HOUR, 0, 0, True) == (alerts.CEILING_PERSON, False)
    assert ceiling(0, PER_DAY, 0, True) == (alerts.CEILING_PERSON, False)
    assert ceiling(PER_HOUR, PER_DAY, 0, False) == (None, False)          # Photon staff's address: the installation's ceiling only
    assert ceiling(0, 0, ALL_PER_HOUR, True) == (alerts.CEILING_ALL, False)
    assert ceiling(PER_HOUR, 0, ALL_PER_HOUR, True) == (alerts.CEILING_ALL, False)     # the installation's first


def test_a_failed_email_waits_longer_each_time():
    assert [alerts.retry_wait(n) for n in range(0, 9)] == [60, 60, 120, 240, 480, 960, 1920, 3600, 3600]


# ---- the emails of one sweep ----

def world(mode="on", people=None, **kw):
    a = Recipient("tech", "tech@example.com", "tech", "Tom Tech")
    b = Recipient("owner", "owner@example.com", "owner", "Ada Owner")
    base = dict(orgs={ORG: Org("Cedar Works", "cedar-works"), ORG2: Org("Birch Co", "birch-co")},
                instances={INST: ("live-a", False)}, sites={S1: ("Main office", "America/New_York"), S2: ("Shop", "America/Chicago")},
                meanwhile={}, people=people if people is not None else {(ORG, S1): [a], (ORG, None): [a, b], (ORG2, S2): [a]},
                staff_address="ops@photon.test", mode=mode)
    base.update(kw)
    return World(**base)


def dues(*pairs):
    return [Due(i, aud, ev) for i, aud, ev in pairs]


def test_one_email_per_person_per_sweep_covering_every_organization():
    site = it("site_offline")
    other = it("site_offline", tenant_id=ORG2, site_id=S2, subject="site:b", words="Shop lost its connection.")
    engine = it("engine_down", site_id=None, whose="photon", subject="engine:x", words="Photon's phone engine isn't working right. Photon is on it.")
    out = mails(dues((site, "partner", "start"), (other, "partner", "start"), (engine, "partner", "start"), (engine, "staff", "start")),
                world(), Counts())
    by = {(m.audience, m.to_address): m for m in out}
    assert sorted(by) == [("partner", "owner@example.com"), ("partner", "tech@example.com"), ("staff", "ops@photon.test")]
    tech = by[("partner", "tech@example.com")]
    assert (tech.status, tech.tenant_id, tech.event, len(tech.problem_ids)) == ("queued", None, "start", 3)   # two organizations: one email
    assert tech.subject == "PhotonVox: 2 organizations: Photon's phone engine isn't working right and 2 more"
    assert "Cedar Works · Main office" in tech.body and "Birch Co · Shop" in tech.body and tech.body.index("engine") < tech.body.index("Main office")
    owner = by[("partner", "owner@example.com")]
    assert (owner.tenant_id, owner.problem_ids, owner.to_person_id) == (ORG, (engine.id,), "owner")
    assert "https://vox.photonind.com/org/cedar-works/" in owner.body and "https://vox.photonind.com/\n" in tech.body
    staff = by[("staff", "ops@photon.test")]
    assert staff.subject.startswith("PhotonVox (staff): Cedar Works:") and "engine live-a" in staff.body and "/platform" in staff.body
    assert "What to do" not in staff.body


def test_off_records_every_email_and_sends_none():
    site = it("site_offline")
    out = mails(dues((site, "partner", "start")), world("off"), Counts())
    assert [(m.status, m.reason, m.to_address) for m in out] == [("skipped", alerts.OFF, "tech@example.com")]
    assert out[0].subject and out[0].body            # what would have been sent, kept to look at


def test_staff_mode_sends_to_staff_only_one_copy_of_each_email_saying_who_it_was_for():
    a = Recipient("tech", "tech@example.com", "tech", "Tom Tech")
    b = Recipient("x", "desk@example.com")
    site = it("site_offline")
    out = mails(dues((site, "partner", "start"), (it("upstream_down"), "staff", "start")),
                world("staff", people={(ORG, S1): [a, b]}), Counts())
    partner = [m for m in out if m.audience == "partner"]
    assert [(m.to_address, m.status, m.reason) for m in partner] == [("desk@example.com", "skipped", alerts.STAFF_MODE),
                                                                     ("tech@example.com", "skipped", alerts.STAFF_MODE)]
    staff = [m for m in out if m.audience == "staff"]
    assert [m.to_address for m in staff] == ["ops@photon.test", "ops@photon.test"] and all(m.status == "queued" for m in staff)
    shadow = next(m for m in staff if site.id in m.problem_ids)
    assert shadow.body.startswith("Shadow copy (MONITOR_ALERTS=staff): with alerts on, this email would have gone to desk@example.com, "
                                  "Tom Tech <tech@example.com>.")
    # without Photon staff's address nothing leaves, and the rows say why
    out = mails(dues((site, "partner", "start"), (it("upstream_down"), "staff", "start")), world("staff", staff_address=""), Counts())
    assert {(m.audience, m.status, m.reason) for m in out} == {("partner", "skipped", alerts.STAFF_MODE), ("staff", "skipped", alerts.NO_STAFF)}


def test_demo_and_simulated_are_never_mailed_and_nobody_to_tell_is_recorded():
    demo = replace(world(), orgs={ORG: Org("Demo", "demo", demo=True)})
    out = mails(dues((it("site_offline"), "partner", "start"), (it("engine_down"), "staff", "start")), demo, Counts())
    assert {(m.audience, m.status, m.reason) for m in out} == {("partner", "skipped", alerts.DEMO), ("staff", "skipped", alerts.DEMO)}
    # the organization's row is in its recent-alerts list; Photon staff's is staff's (no organization), as their other rows are
    assert {(m.audience, m.tenant_id) for m in out} == {("partner", ORG), ("staff", None)}
    sim = replace(world(), instances={INST: ("demo-sim", True)})
    out = mails(dues((it("site_offline"), "partner", "start"), (it("upstream_down"), "staff", "start")), sim, Counts())
    assert {(m.audience, m.status, m.reason) for m in out} == {("partner", "skipped", alerts.SIMULATED), ("staff", "skipped", alerts.SIMULATED)}
    out = mails(dues((it("site_offline"), "partner", "start")), world(people={}), Counts())
    assert [(m.status, m.reason, m.tenant_id, m.to_address) for m in out] == [("skipped", alerts.NOBODY, ORG, "")]
    out = mails(dues((it("upstream_down"), "staff", "start")), world(staff_address=""), Counts())
    assert [(m.status, m.reason) for m in out] == [("skipped", alerts.NO_STAFF)]


def test_the_ceilings_hold_back_email_say_so_in_the_last_one_and_never_hold_911():
    site = it("site_offline")
    c = Counts(hour={"tech": PER_HOUR - 1}, day={"tech": 3})
    [m] = mails(dues((site, "partner", "start")), world(), c)
    assert m.status == "queued" and alerts.LAST in m.body and c.hour["tech"] == PER_HOUR and c.all_hour == 1
    [m] = mails(dues((site, "partner", "start")), world(), c)
    assert (m.status, m.reason) == ("skipped", alerts.CEILING_PERSON)
    call = it("emergency_call", whose="site", words="911 was called from Pat Pastor (101) at Main office.", data={"dialed": "911"})
    full = Counts(hour={"tech": 99}, day={"tech": 99}, all_hour=999)
    out = mails(dues((call, "partner", "start"), (call, "staff", "start")), world(), full)
    assert {(m.audience, m.status, m.exempt) for m in out} == {("partner", "queued", True), ("staff", "queued", True)}
    assert all(alerts.LAST not in m.body for m in out)
    address = it("emergency_address_invalid", whose="config", words="Photon could not validate Main office's 911 address.")
    out = mails(dues((address, "partner", "start"), (address, "staff", "start")), world(), full)
    assert {(m.audience, m.status, m.exempt) for m in out} == {("partner", "queued", True), ("staff", "queued", True)}
    [m] = mails(dues((it("upstream_down"), "staff", "start")), world(), Counts(all_hour=ALL_PER_HOUR))
    assert (m.status, m.reason) == ("skipped", alerts.CEILING_ALL)
    [m] = mails(dues((it("upstream_down"), "staff", "start")), world(), Counts(hour={"staff": 99}, day={"staff": 99}))
    assert m.status == "queued"                                             # staff's address has no per-person ceiling


def test_the_911_email_says_to_check_on_the_caller_and_never_that_help_is_coming():
    """December audit VOX-B-3: it said "Emergency services answered the call", also after a call that failed."""
    call = it("emergency_call", whose="site", words="911 was called from Pat Pastor (101) at Main office.", data={"dialed": "911"})
    [m] = mails(dues((call, "partner", "start")), world(), Counts())
    assert m.subject == "PhotonVox: Cedar Works: 911 was called" and "What to do: 911 was dialed. Check on the caller.\n" in m.body
    assert "answered" not in m.body and "Emergency services" not in m.body


def test_the_shadow_week_sends_911_email_to_the_addresses_the_organization_set_and_nothing_else():
    call = it("emergency_call", whose="site", words="911 was called from Pat Pastor (101) at Main office.", data={"dialed": "911"})
    site = it("site_offline")
    person = Recipient("tech", "tech@example.com", "tech", "Tom Tech")
    desk = Recipient("address:office@church.test", "office@church.test", extra=True)
    w = world("staff", people={(ORG, S1): [person, desk]})
    out = mails(dues((call, "partner", "start"), (site, "partner", "start"), (call, "staff", "start")), w, Counts())
    [direct] = [m for m in out if m.to_address == "office@church.test" and m.status == "queued"]
    assert (direct.audience, direct.exempt, direct.to_person_id, direct.tenant_id, direct.problem_ids) == ("partner", True, None, ORG, (call.id,))
    assert "911 was dialed. Check on the caller." in direct.body and "lost its connection" not in direct.body and "Shadow copy" not in direct.body
    held = [m for m in out if m.audience == "partner" and m.status == "skipped"]
    assert sorted((m.to_address, m.reason, len(m.problem_ids)) for m in held) == [
        ("office@church.test", alerts.STAFF_MODE, 1), ("tech@example.com", alerts.STAFF_MODE, 2)]          # the site outage waits; a person's 911 copy too
    assert all(m.to_address == "ops@photon.test" for m in out if m.status == "queued" and m is not direct)
    only = mails(dues((call, "partner", "start")), world("staff", people={(ORG, S1): [desk]}), Counts())
    assert [(m.to_address, m.status) for m in only] == [("office@church.test", "queued")]                    # nothing left to shadow
    # with no address set nobody new is mailed, and alerts off stay off, an address set or not
    none = mails(dues((call, "partner", "start")), world("staff", people={(ORG, S1): [person]}), Counts())
    assert [(m.to_address, m.status) for m in none] == [("tech@example.com", "skipped"), ("ops@photon.test", "queued")]
    off = mails(dues((call, "partner", "start"), (site, "partner", "start")), replace(w, mode="off"), Counts())
    assert {(m.status, m.reason) for m in off} == {("skipped", alerts.OFF)}


def test_a_recovery_email_and_the_words_of_each_part():
    back = replace(it("site_offline"), notified_at=at(5), cleared_at=at(20), closed_at=at(25), close_reason="recovered")
    [m] = mails(dues((back, "partner", "recovery")), world(), Counts())
    assert (m.event, m.subject) == ("recovery", "PhotonVox: Cedar Works: back to normal")
    assert "Back to normal:" in m.body and "From 10:00 a.m. EST, Mon Dec 14 to 10:25 a.m. EST, Mon Dec 14." in m.body
    two = mails(dues((back, "partner", "recovery"), (replace(back, id="b2", subject="s2"), "partner", "recovery")), world(), Counts())
    assert two[0].subject == "PhotonVox: Cedar Works: 2 problems back to normal"
    mixed = mails(dues((back, "partner", "recovery"), (it("site_offline", subject="s3"), "partner", "start")), world(), Counts())[0]
    assert mixed.event == "start" and mixed.body.startswith("New:\n") and mixed.body.index("New:") < mixed.body.index("Back to normal:")


def test_the_words_say_where_since_when_whose_what_callers_get_and_what_to_do_and_hide_outside_numbers():
    site = it("site_offline")
    w = world(meanwhile={site.subject: "Meanwhile, calls to these phones go to voicemail."})
    [m] = mails(dues((site, "partner", "start")), w, Counts())
    assert m.body.splitlines()[:6] == [
        "• Cedar Works · Main office",
        "  Main office lost its connection: all 3 phones went offline together. Usually the site's internet or power.",
        "  Since 10:00 a.m. EST, Mon Dec 14. Whose problem: the site (its internet or power).",
        "  Meanwhile, calls to these phones go to voicemail.",
        "  What to do: Check the site's internet connection and power. The phones reconnect by themselves once it is back.",
        ""]
    assert m.body.rstrip().endswith("To change what is sent, or to stop them: Settings, Alerts.")
    shop = replace(site, site_id=S2, words="Call +1 (724) 555-0123 or 101; 4125550000 too")
    [m] = mails(dues((shop, "partner", "start")), world(people={(ORG, S2): [Recipient("t", "t@x.io")]}), Counts())
    assert "Call …0123 or 101; …0000 too" in m.body and "Since 9:00 a.m. CST" in m.body
    for cause, todo in (("phone", alerts.TODO["phone_offline"]), ("site", alerts.TODO_PHONE["site"]), ("never", alerts.TODO_PHONE["never"]),
                        ("engine", alerts.TODO_PHONE["engine"]), ("other", alerts.TODO["phone_offline"])):
        phone = it("phone_offline", whose="phone", words="Pat Pastor (101) is offline.", data={"extension": "101", "cause": cause})
        [m] = mails(dues((phone, "partner", "start")), world(), Counts())
        assert f"What to do: {todo}" in m.body and m.subject == "PhotonVox: Cedar Works: a phone is offline"
    # a platform problem (no organization, no site), told to staff
    up = it("upstream_down", site_id=None, whose="carrier", words="The carrier gateway htc is down (FAIL_WAIT).")
    [m] = mails(dues((up, "staff", "start")), world(sites={}), Counts())
    assert m.subject == "PhotonVox (staff): the platform: a carrier gateway is down" and "• Photon's platform · engine live-a" in m.body
    lone = replace(up, instance_id=None)
    [m] = mails(dues((lone, "staff", "start")), world(instances={}), Counts())
    assert "• Photon's platform\n" in m.body and "Since 10:00 a.m. EST" in m.body     # no organization: New York's time


def test_when_reads_any_timezone_and_falls_back_to_utc():
    assert alerts.when(T0, "America/Los_Angeles") == "7:00 a.m. PST, Mon Dec 14"
    assert alerts.when(T0 + timedelta(hours=-15), "UTC") == "12:00 a.m. UTC, Mon Dec 14"
    assert alerts.when(T0 + timedelta(hours=-3), "UTC") == "12:00 p.m. UTC, Mon Dec 14"
    assert alerts.when(T0, "Nowhere/Here") == "3:00 p.m. UTC, Mon Dec 14"
    assert alerts.clean("a\nb\x07c ", 3) == "a b" and alerts.mask_numbers("ext 1234567") == "ext …4567"
    assert alerts.mask_numbers("call 12-34") == "call 12-34"


# ---- the staff daily summary ----

def test_the_daily_summary_is_made_once_a_day_after_eight_in_new_york():
    eight = datetime(2026, 12, 14, 13, 0, tzinfo=timezone.utc)            # 8:00 a.m. EST
    assert not alerts.digest_due(eight - timedelta(seconds=1), None)
    assert alerts.digest_due(eight, None) and alerts.digest_due(eight + timedelta(hours=10), eight - timedelta(hours=1))
    assert not alerts.digest_due(eight + timedelta(hours=1), eight)
    assert alerts.digest_due(eight + timedelta(days=1), eight)


def test_the_daily_summary_lists_unconfirmed_911_numbers_unrecognized_phones_and_failed_email():
    subject, body, anything = alerts.summary([("Cedar Works", "+17245550100", "requested"), ("Birch Co", "+17245550111", "unconfirmed")],
                                             [("Acme Phone 9", 3), ("", 1)], [(T0, "tech@example.com", "PhotonVox: x", "Failed 5 times: HTTPError")], T0)
    assert anything and subject == "PhotonVox (staff): 2 unconfirmed 911 numbers"
    assert "• Cedar Works: +17245550100 (requested)" in body and "• Acme Phone 9: 3 phones" in body and "• (empty): 1 phone" in body
    assert "• 10:00 a.m. EST, Mon Dec 14 to tech@example.com: PhotonVox: x (Failed 5 times: HTTPError)" in body
    subject, body, anything = alerts.summary([("Cedar Works", "+17245550100", "requested")], [], [(T0, "", "s", "")], T0)
    assert subject == "PhotonVox (staff): 1 unconfirmed 911 number" and "to (nobody)" in body
    subject, _body, anything = alerts.summary([], [], [], T0)
    assert not anything and subject == "PhotonVox (staff): the daily summary"
    # Numbers taken over in place are named each day the summary goes, and are no reason to send it by themselves (December audit VOX-A-1).
    _subject, body, anything = alerts.summary([], [], [], T0, [("Hickory Church", 4)])
    assert not anything and "911 numbers PhotonVox does not check with the carrier" in body and "• Hickory Church: 4\n" in body
    _subject, body, anything = alerts.summary([], [], [], T0, unsent=2)
    assert anything and "911 address requests NOT sent, because HTC_E911_EMAIL is not set on this server: 2." in body
    # Other products' tokens (December audit VOX-A-13): a reason to send only when there is something new.
    _subject, body, anything = alerts.summary([], [], [], T0, tokens=[("Cedar Works", "PhotonEntry …Zx9q: ends on Jan 4, 2027")], unending=2)
    assert not anything and "to look at: 1\n• Cedar Works: PhotonEntry …Zx9q: ends on Jan 4, 2027\nMade before tokens had an end date, and still working: 2." in body
    assert "had an end date" not in alerts.summary([], [], [], T0, tokens=[("Cedar Works", "x")])[1]
    assert alerts.summary([], [], [], T0, tokens_new=True)[2] and "Connection tokens" not in alerts.summary([], [], [], T0)[1]


# ---- the mail module: the alert stream, and the development sink ----

def test_alert_email_goes_on_its_own_stream_and_a_mail_sink_writes_files(monkeypatch, tmp_path):
    from app import mail
    from app.config import settings
    sent = {}

    class R:
        def raise_for_status(self):
            pass

        def json(self):
            return {"MessageID": "m-2"}

    monkeypatch.setattr(settings, "postmark_token", "tok")
    monkeypatch.setattr(settings, "alert_mail_stream", "alerts")
    monkeypatch.setattr(mail.httpx, "post", lambda url, **kw: sent.update(kw) or R())
    assert mail.alert("ops@photon.test", "PhotonVox: x\ny", "Body") == "m-2"
    assert sent["json"]["MessageStream"] == "alerts" and sent["json"]["Subject"] == "PhotonVox: x y" and sent["json"]["TrackOpens"] is False
    assert mail.send("a@b.c", "s", "b") == "m-2" and sent["json"]["MessageStream"] == "outbound"
    monkeypatch.setattr(settings, "mail_sink", f"file:{tmp_path}/sink")
    ref = mail.alert("ops@photon.test", "Subject", "Body")
    [f] = list((tmp_path / "sink").iterdir())
    assert ref == f"file:{f.name}" and f.read_text() == "To: ops@photon.test\nSubject: Subject\nX-PM-Message-Stream: alerts\n\nBody"


def test_the_monitors_registration_figures_follow_photonconsoles_rule():
    """collector.registrations (system_status.registrations, WP10's source) against contract/console-feed/figures.py's `registration` on
    the same registrations: every class, reachable or not."""
    import importlib.util
    import pathlib
    from app.monitor import collector, rules
    from app.monitor.classify import MonitorSettings
    spec = importlib.util.spec_from_file_location("figures_for_alerts", pathlib.Path(__file__).resolve().parents[3] / "contract/console-feed/figures.py")
    figures = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(figures)
    regs = [{"extension": "101", "agent": "Grandstream GXP2170 1.0.11.23", "reachable": True, "profile": "internal"},
            {"extension": "101", "agent": "Zoiper rv2.10.20.2", "reachable": False, "profile": "internal"},
            {"extension": "102", "agent": "Zoiper rv2.10.20.2", "reachable": True, "profile": "internal"},
            {"extension": "103", "agent": "PhotonVox-Gateway/0.4.0 device=6a9e2f14", "reachable": True, "profile": "apps"},
            {"extension": "150", "agent": "Grandstream GDS3710 1.0.11.13", "reachable": False, "profile": "internal"},
            {"extension": "160", "agent": "Acme Phone 9", "reachable": True, "profile": "internal"},
            {"extension": "", "agent": "x", "reachable": True}]
    system = rules.System("ps", "t", (rules.EndpointSpec("e", "ps", "t", "door", "gate", "150", "Gate", "s"),))
    settings_ = MonitorSettings.from_json({"app_profiles": ["apps"]})
    got = collector.registrations({"registrations": regs}, settings_, system)
    from app.monitor.classify import classify_registration
    for ext, row in got.items():
        mine = [{"class": classify_registration(r, settings_, {"150"}), "status": "Registered(UDP)", "ping": "Reachable" if r["reachable"] else "Unreachable"}
                for r in regs if r["extension"] == ext]
        registered, counts = figures.registration(mine)
        assert row == {"registered": registered, **counts}, ext
    assert got["101"] == {"registered": True, "fixed": 1, "soft": 1, "app": 0} and got["103"]["app"] == 1 and got["150"]["registered"] is False
    assert set(got) == {"101", "102", "103", "150", "160"} and collector.registrations({}, settings_, system) == {}


def test_the_outboxs_vocabularies_are_the_migrations():
    import pathlib
    import runpy
    mig = runpy.run_path(str(pathlib.Path(__file__).resolve().parents[2] / "alembic/versions/0016_alerts.py"))
    assert (mig["EVENTS"], mig["STATUSES"], mig["AUDIENCES"]) == (alerts.MAIL_EVENTS, alerts.MAIL_STATUSES, alerts.MAIL_AUDIENCES)
    assert mig["down_revision"] == "0015"


def test_a_recovery_is_mailed_only_to_an_audience_whose_start_email_went_out():
    back = replace(it("trunk_trouble", whose="carrier"), notified_at=at(5), staff_notified_at=at(0), cleared_at=at(20), closed_at=at(25),
                   close_reason="recovered")
    pairs = dues((back, "partner", "recovery"), (back, "staff", "recovery"))
    out = mails(pairs, world(started={(back.id, "staff")}), Counts())
    assert sorted((m.audience, m.status, m.reason) for m in out) == [("partner", "skipped", alerts.NOT_STARTED), ("staff", "queued", None)]
    out = mails(pairs, world(started=set()), Counts())
    assert sorted((m.audience, m.status, m.reason, m.tenant_id) for m in out) == [("partner", "skipped", alerts.NOT_STARTED, ORG),
                                                                                  ("staff", "skipped", alerts.NOT_STARTED, None)]
    assert all(m.status == "queued" for m in mails(pairs, world(), Counts()))            # not looked at: every recorded start counts
