"""The alerts' sweep and outbox (app/monitor/outbox.py; docs/STEP5-PLAN.md §3.7, WP7's done-when) in Postgres, driven by the real monitor
(the rig of tests/api/test_monitor_collector.py: a scripted vox-agent and a fake clock) with a capturing sender. It proves:
- a site outage is mailed once after the site's confirm time to the partner's contacts, and its recovery once it has closed;
- one email per person per sweep: a technician of two organizations on one broken engine gets one email for both;
- after a stop between recording and sending, a restarted monitor sends once;
- a failing sender is tried again with a growing wait, then marked failed, and never delays the collection;
- 911 (a call, and the emergency route down) is mailed at once to partners and staff; 933 never;
- the demo organization on a simulated engine is never mailed; a person whose access ended is not mailed;
- maintenance, a snooze and an acknowledgement hold partner email and never staff email;
- off records and sends nothing; staff sends partners' email to Photon staff only;
- each audience held by its own re-announcement rule only (Photon staff's recovery email never holds partners, nor an acknowledgement staff);
- an email about two organizations is not sent once access to one of them ended; switching alerts off (or to the shadow week) stops what
  is queued;
- the ceilings, counted from the outbox; a rejected 911 address (only one a site uses, and exempt like 911); the staff daily summary; the
  trunk card's "Photon was told at";
- `system_status.registrations` from each `live` read (the PhotonConsole feed's per-extension figures).
"""
from __future__ import annotations

import threading
import uuid
from datetime import timedelta
from typing import List

import pytest
from sqlalchemy import select, update

from app import alerts
from app.config import settings
from app.db import SystemSession
from app.models import (Access, AlertMail, AlertSetting, EmergencyLocation, EmergencyNumber, IntegrationToken, MonitorProblem, PbxInstance, PhoneSystem, Site,
                        SystemStatus, Tenant)
from app.monitor import outbox as outbox_mod
from app.routes import alerts as alert_routes
from tests.api.test_monitor_collector import (GATEWAYS, HTC, at, counted, doc_a, doc_b, engine_db, everyone_a, everyone_b, live,  # noqa: F401
                                              office, problems, record, reg, rig, status, system)


class Box:
    """The capturing sender: what was sent (to, subject, body); `fail` raises instead."""

    def __init__(self) -> None:
        self.sent: List[tuple] = []
        self.fail: BaseException | None = None

    def __call__(self, to: str, subject: str, body: str) -> str:
        if self.fail is not None:
            raise self.fail
        self.sent.append((to, subject, body))
        return f"pm-{len(self.sent)}"


@pytest.fixture()
def alerting(office, monkeypatch):
    """Cedar Works on engine-1 with alerts on, Photon staff's address set, and the outbox's sender capturing."""
    monkeypatch.setattr(settings, "monitor_alerts", "on")
    monkeypatch.setattr(settings, "ops_alert_email", "ops@photon.test")
    office.box = Box()
    office.outbox = outbox_mod.Outbox(clock=office.clock, deliver=office.box)
    office.outbox.digest_day = office.clock.t.astimezone(alerts.DIGEST_TZ).date().isoformat()     # today's summary: its own test
    office.mon.outbox = office.outbox
    return office


def flush(o) -> List[tuple]:
    """Send what is queued now; return what went out."""
    before = len(o.box.sent)
    o.outbox.send_due(o.clock.t)
    return o.box.sent[before:]


def mails(**where) -> List[AlertMail]:
    with SystemSession() as s:
        q = select(AlertMail).where(AlertMail.event != "digest").order_by(AlertMail.created_at, AlertMail.audience, AlertMail.to_address)
        for k, v in where.items():
            q = q.where(getattr(AlertMail, k) == v)
        return s.execute(q).scalars().all()


def outage(o, start=60, back=None):
    """Cedar Works' main office loses its connection at `start` (all three phones), and comes back at `back`."""
    def script(s):
        down = s >= start and (back is None or s < back)
        o.i1.fake.lives["cedar.vox.test"] = live(*(everyone_a(**{"101": None, "102": None, "103": None}) if down else everyone_a()))
    return script


def test_a_site_outage_is_mailed_once_after_the_confirm_time_and_its_recovery_once_it_closed(alerting):
    o = alerting
    script = outage(o, back=420)
    o.run(0, 345, script)
    assert problems(kind="site_offline") and mails() == []                 # shown since 75, not mailed: the confirm time runs from 60
    o.run(360, 360, script)
    [m] = mails()
    assert (m.audience, m.event, m.to_address, m.status, str(m.tenant_id), m.to_person_id) == (
        "partner", "start", "tech@example.com", "queued", o.world.a, o.world.pid("tech"))
    [(to, subject, body)] = flush(o)
    assert (to, subject) == ("tech@example.com", "PhotonVox: Cedar Works: a site's phones are offline")
    assert "Main office lost its connection: all 3 phones went offline together." in body and "Meanwhile, calls to these phones go to voicemail." in body
    assert "https://vox.photonind.com/org/" in body
    [p] = problems(kind="site_offline")
    assert (p.notified_at, p.staff_notified_at) == (at(360), None)         # staff are not told of a site outage
    with SystemSession() as s:
        assert s.get(AlertMail, m.id).status == "sent" and s.get(AlertMail, m.id).reference == "pm-1"
    o.run(375, 705, script)
    assert flush(o) == []                                                  # back at 420, closing after 5 minutes of good state
    o.run(720, 735, script)
    [(to, subject, body)] = flush(o)
    assert (to, subject) == ("tech@example.com", "PhotonVox: Cedar Works: back to normal") and "Back to normal:" in body
    [p] = problems(open_only=False, kind="site_offline")
    assert p.recovery_notified_at == at(720) and len(mails()) == 2


def test_one_email_per_person_per_sweep_across_organizations_on_one_broken_engine(alerting):
    o = alerting
    b = o.publish(o.world.b, o.i1, doc_b(o.world), "birch.vox.test")
    def script(s):
        broken = s >= 60
        o.i1.fake.answer = status("DOWN" if broken else "RUNNING")
        o.i1.fake.lives["cedar.vox.test"] = live(*([] if broken else everyone_a()))
        o.i1.fake.lives["birch.vox.test"] = live(*([] if broken else everyone_b()))
    o.run(0, 90, script)
    [staff] = mails()
    assert (staff.audience, staff.to_address, staff.tenant_id) == ("staff", "ops@photon.test", None)        # the platform row, at once
    assert "The engine reports itself broken" in staff.body and "engine engine-1" in staff.body
    o.run(105, 360, script)
    new = mails()[1:]
    # the partner's technician looks after both: one email for the two organizations (their own owners are not told while a partner is);
    # Photon staff get the copy of what customers were told, in one email too
    assert sorted((m.audience, m.to_address) for m in new) == [("partner", "tech@example.com"), ("staff", "ops@photon.test")]
    tech, copy = sorted(new, key=lambda m: m.audience)
    assert tech.tenant_id is None and len(tech.problem_ids) == 2 and tech.subject == ("PhotonVox: 2 organizations: Photon's phone engine "
                                                                                      "isn't working right and 1 more")
    assert "Cedar Works" in tech.body and "Birch Co" in tech.body and len(copy.problem_ids) == 2
    assert {str(p.tenant_id) for p in problems(kind="engine_down", audience="customer")} == {o.world.a, str(b.tenant_id)}


def test_after_a_stop_between_recording_and_sending_a_restarted_monitor_sends_once(alerting):
    o = alerting
    o.run(0, 360, outage(o))
    assert [m.status for m in mails()] == ["queued"]
    again = outbox_mod.Outbox(clock=o.clock, deliver=o.box)                 # a new process: nothing in memory
    assert again.send_due(o.clock.t) == 1 and again.send_due(o.clock.t) == 0 and o.outbox.send_due(o.clock.t) == 0
    assert len(o.box.sent) == 1


def test_a_failing_sender_is_tried_again_with_a_growing_wait_then_marked_failed(alerting):
    o = alerting
    o.run(0, 360, outage(o))
    o.box.fail = ConnectionError("no route")
    waits, t = [], o.clock.t
    for _ in range(alerts.TRIES_MAX):
        assert o.outbox.send_due(t) == 0
        [m] = mails()
        if m.status == "failed":
            break
        waits.append((m.next_at - t).total_seconds())
        assert o.outbox.send_due(m.next_at - timedelta(seconds=1)) == 0 and mails()[0].tries == len(waits)      # not before its time
        t = m.next_at
    [m] = mails()
    assert waits == [60, 120, 240, 480] and (m.status, m.tries, m.reason) == ("failed", 5, "Failed 5 times: ConnectionError")
    o.box.fail = None
    assert o.outbox.send_due(t + timedelta(days=1)) == 0                    # failed is final: the daily summary lists it


def test_911_email_outlasts_a_mail_service_that_is_down_for_hours(alerting, engine_db):
    """Reviewed 2026-12-23: after a quarter of an hour it was given up like any other."""
    o = alerting
    owner, _ = engine_db
    o.run(0, 15)
    record(owner, o.a, "102", "911", 20, 25)
    o.run(30, 60)
    o.box.fail = ConnectionError("no route")
    t = o.clock.t
    end = t + timedelta(hours=5)
    while t < end:
        assert o.outbox.send_due(t) == 0
        t = min(m.next_at for m in mails(status="queued"))
    o.box.fail = None
    assert o.outbox.send_due(end + timedelta(hours=1)) == 2 and {to for to, _s, _b in o.box.sent} == {"tech@example.com", "ops@photon.test"}
    assert sum(alerts.retry_wait(n) for n in range(1, alerts.TRIES_911)) == pytest.approx(86400, rel=0.1)


def test_a_sender_that_hangs_never_delays_the_collection(alerting):
    o = alerting
    gate, entered = threading.Event(), threading.Event()

    def hangs(to, subject, body):
        entered.set()
        gate.wait(60)
        return "late"
    stuck = outbox_mod.Outbox(clock=o.clock, deliver=hangs)
    stuck.digest_day = o.outbox.digest_day
    o.mon.outbox = stuck
    o.run(0, 360, outage(o))
    stuck.active.set()
    stop = stuck.start()
    try:
        assert entered.wait(10)                                             # the sender is stuck in the mail service ...
        o.run(375, 600, outage(o, back=420))                                # ... and the monitor reads on
        with SystemSession() as s:
            assert s.execute(select(SystemStatus.live_at)).scalar() == at(600)
        assert problems(kind="site_offline")[0].cleared_at == at(420)
        assert not gate.is_set() and [m.status for m in mails()] == ["queued"]
    finally:
        gate.set()
        stop.set()
        stuck.thread.join(10)
    assert [m.status for m in mails()] == ["sent"]


def test_911_is_mailed_at_once_to_partners_and_staff_and_933_never(alerting, engine_db):
    o = alerting
    owner, _ = engine_db
    o.run(0, 15)
    record(owner, o.a, "102", "911", 20, 25)                                # a call shorter than a read: opened and closed at once
    record(owner, o.a, "200", "933", 21, 30)
    with SystemSession() as s:                                              # nothing holds 911: a snooze, the ceilings
        s.add(AlertSetting(tenant_id=uuid.UUID(o.world.a), sites={o.world.a1: {"snoozed_until": at(3600).isoformat()}}))
        for n in range(alerts.PER_DAY):
            s.add(AlertMail(audience="partner", event="start", to_person_id=o.world.pid("tech"), to_address="tech@example.com",
                            status="sent", created_at=at(0)))
        s.commit()
    o.run(30, 60)
    sent = mails(event="start", exempt=True)
    assert sorted((m.audience, m.to_address, m.status) for m in sent) == [("partner", "tech@example.com", "queued"),
                                                                          ("staff", "ops@photon.test", "queued")]
    out = flush(o)
    assert {subject for _to, subject, _b in out} == {"PhotonVox: Cedar Works: 911 was called", "PhotonVox (staff): Cedar Works: 911 was called"}
    assert all("911 was called from Olive Office (102) at Main office." in body for _t, _s, body in out)
    assert all("Kari" not in body for _t, _s, body in out)
    [call] = [p for p in problems(open_only=False, kind="emergency_call") if p.data["dialed"] == "911"]
    [check] = [p for p in problems(open_only=False, kind="emergency_call") if p.data["dialed"] == "933"]
    assert call.notified_at and call.staff_notified_at and check.notified_at is None and check.staff_notified_at is None


def test_the_911_route_down_is_mailed_at_once_and_outside_calls_after_five_minutes_and_the_trunk_card_says_when_photon_was_told(alerting):
    o = alerting
    down = [{"gateway": HTC, "profile": "external", "state": "FAIL_WAIT", "status": "DOWN"}]
    def script(s):
        o.i1.fake.lives["cedar.vox.test"] = live(*everyone_a(), gateways=down if s >= 60 else GATEWAYS)
    o.run(0, 75, script)
    kinds = {p.kind for p in problems()}
    assert kinds == {"emergency_route_down", "trunk_trouble", "upstream_down"}
    partner, staff = mails(audience="partner"), mails(audience="staff")
    assert [(m.to_address, m.exempt) for m in partner] == [("tech@example.com", True)]           # 911 first, at once
    assert "911 calls will not go through right now" in partner[0].body and "Use a mobile phone for 911" in partner[0].body
    assert [m.to_address for m in staff] == ["ops@photon.test"] and len(staff[0].problem_ids) == 3     # one email: all three
    assert alert_routes.trunk_told(uuid.UUID(o.world.a)) is None            # recorded, not yet sent: "Photon is checking."
    flush(o)
    assert alert_routes.trunk_told(uuid.UUID(o.world.a)) == at(75)
    o.run(90, 360, script)
    [later] = mails(audience="partner")[1:]
    assert "outside calls are not getting through" in later.subject and not later.exempt


def test_the_demo_organization_on_a_simulated_engine_is_never_mailed(rig, monkeypatch):
    monkeypatch.setattr(settings, "monitor_alerts", "on")
    monkeypatch.setattr(settings, "ops_alert_email", "ops@photon.test")
    w = rig.world
    with SystemSession() as s:
        s.execute(update(Tenant).where(Tenant.id == uuid.UUID(w.a)).values(demo=True))
        s.commit()
    sim = rig.instance("staging-sim", simulated=True)
    rig.publish(w.a, sim, doc_a(w), "demo.vox.test")
    box = Box()
    rig.mon.outbox = outbox_mod.Outbox(clock=rig.clock, deliver=box)
    def script(s):
        sim.fake.lives["demo.vox.test"] = live(*(everyone_a(**{"101": None, "102": None, "103": None}) if s >= 60 else everyone_a()))
    rig.run(0, 420, script)
    assert problems(kind="site_offline")
    rows = mails()
    assert rows and {(m.status, m.reason) for m in rows} == {("skipped", alerts.DEMO)}
    rig.mon.outbox.send_due(rig.clock.t)
    assert box.sent == []


def test_a_person_whose_access_ended_after_the_email_was_made_is_not_mailed(alerting):
    o = alerting
    o.run(0, 360, outage(o))
    with SystemSession() as s:
        s.execute(update(Access).where(Access.person_id == o.world.pid("tech"), Access.tenant_id == uuid.UUID(o.world.a))
                  .values(expires_at=at(0)))
        s.commit()
    assert flush(o) == []
    [m] = mails()
    assert (m.status, m.reason) == ("skipped", outbox_mod.GONE)


def test_maintenance_holds_partner_email_and_never_staffs(alerting):
    o = alerting
    with SystemSession() as s:
        s.execute(update(PbxInstance).where(PbxInstance.id == o.i1.id).values(maintenance_until=at(600)))
        s.commit()
    def script(s):
        broken = s >= 60
        o.i1.fake.answer = status("DOWN" if broken else "RUNNING")
        o.i1.fake.lives["cedar.vox.test"] = live(*([] if broken else everyone_a()))
    o.run(0, 585, script)
    assert {(m.audience, m.to_address) for m in mails()} == {("staff", "ops@photon.test")}     # the platform row and the copy
    assert len(mails(audience="staff")) == 2
    o.run(600, 615, script)
    assert [m.to_address for m in mails(audience="partner")] == ["tech@example.com"]          # the window ended: told


def test_a_snooze_and_an_acknowledgement_hold_partner_email_and_an_acknowledged_problem_coming_back_is_not_announced(alerting):
    o = alerting
    with SystemSession() as s:
        s.add(AlertSetting(tenant_id=uuid.UUID(o.world.a), sites={o.world.a1: {"confirm_min": 1, "snoozed_until": at(600).isoformat()}}))
        s.commit()
    o.run(0, 585, outage(o))
    assert mails() == []
    with SystemSession() as s:
        [p] = s.execute(select(MonitorProblem).where(MonitorProblem.kind == "site_offline")).scalars().all()
        p.acknowledged_at, p.acknowledged_by, p.note = at(590), o.world.pid("a-admin"), "ISP ticket 123"
        s.commit()
    o.run(600, 630, outage(o))
    assert mails() == []                                                   # the snooze ended, but it is acknowledged
    o.run(645, 990, outage(o, back=645))                                   # back at 645, closed at 945
    assert problems(open_only=False, kind="site_offline")[0].close_reason == "recovered" and mails() == []
    o.run(1005, 1200, outage(o, start=1005))                               # down again 1 minute later: not announced within the hour
    assert len(problems(kind="site_offline")) == 1 and mails() == []


def test_off_records_and_sends_nothing(alerting, monkeypatch):
    o = alerting
    monkeypatch.setattr(settings, "monitor_alerts", "off")
    o.run(0, 360, outage(o))
    [m] = mails()
    assert (m.status, m.reason, m.to_address) == ("skipped", alerts.OFF, "tech@example.com") and m.body and flush(o) == []
    assert problems(kind="site_offline")[0].notified_at == at(360)         # recorded: switching on later does not mail it late


def test_staff_mode_sends_partners_email_to_staff_only(alerting, monkeypatch):
    o = alerting
    monkeypatch.setattr(settings, "monitor_alerts", "staff")
    script = outage(o, back=420)
    o.run(0, 360, script)
    assert sorted((m.audience, m.to_address, m.status, m.reason) for m in mails()) == [
        ("partner", "tech@example.com", "skipped", alerts.STAFF_MODE), ("staff", "ops@photon.test", "queued", None)]
    [(to, subject, body)] = flush(o)
    assert to == "ops@photon.test" and subject == "PhotonVox: Cedar Works: a site's phones are offline"
    assert body.startswith("Shadow copy (MONITOR_ALERTS=staff): with alerts on, this email would have gone to Tech <tech@example.com>.")
    o.run(375, 735, script)                                                # back at 420, closed at 720: its end, shadowed too
    [(to, subject, body)] = flush(o)
    assert (to, subject) == ("ops@photon.test", "PhotonVox: Cedar Works: back to normal") and body.startswith("Shadow copy")


def test_a_problem_whose_start_was_not_emailed_gets_no_recovery_email_when_alerts_are_switched_on_meanwhile(alerting, monkeypatch):
    o = alerting
    monkeypatch.setattr(settings, "monitor_alerts", "off")
    script = outage(o, back=420)
    o.run(0, 360, script)
    monkeypatch.setattr(settings, "monitor_alerts", "on")
    o.run(375, 735, script)
    assert [(m.event, m.status, m.reason) for m in mails()] == [("start", "skipped", alerts.OFF), ("recovery", "skipped", alerts.NOT_STARTED)]
    assert flush(o) == [] and problems(open_only=False, kind="site_offline")[0].recovery_notified_at == at(720)


def test_the_ceilings_are_counted_from_the_outbox(alerting):
    o = alerting
    with SystemSession() as s:
        for n in range(alerts.PER_HOUR):
            s.add(AlertMail(audience="partner", event="start", to_person_id=o.world.pid("tech"), to_address="tech@example.com", status="sent",
                            created_at=at(-n)))
        s.commit()
    o.run(0, 360, outage(o))
    [m] = mails()[alerts.PER_HOUR:]
    assert (m.status, m.reason) == ("skipped", alerts.CEILING_PERSON)


def test_a_rejected_911_address_is_a_problem_mailed_at_once_and_entering_it_again_closes_it_without_email(alerting):
    o = alerting
    with SystemSession() as s:
        loc = EmergencyLocation(tenant_id=uuid.UUID(o.world.a), site_id=uuid.UUID(o.world.a1), key="main", status="rejected",
                                note="No such street in the 911 database", address={"street": "1 Mill Road", "city": "Asheville", "state": "NC",
                                                                                    "zip": "28801"})
        s.add(loc)
        s.commit()
        lid = loc.id
    with SystemSession() as s:                                              # exempt, as 911 is: a snooze, the ceilings
        s.add(AlertSetting(tenant_id=uuid.UUID(o.world.a), sites={o.world.a1: {"snoozed_until": at(3600).isoformat()}}))
        for n in range(alerts.PER_DAY):
            s.add(AlertMail(tenant_id=uuid.UUID(o.world.a), audience="partner", event="start", to_person_id=o.world.pid("tech"),
                            to_address="tech@example.com", status="sent", created_at=at(-60)))
        s.commit()
    o.run(0, 15)
    [p] = problems(kind="emergency_address_invalid")
    assert (p.subject, p.audience, str(p.site_id), str(p.instance_id)) == (f"location:{lid}", "customer", o.world.a1, str(o.i1.id))
    assert p.words == "Photon could not validate Main office's 911 address: No such street in the 911 database. Enter it again in PhotonVox (Sites)."
    told = [m for m in mails() if m.status != "sent"]
    assert sorted((m.audience, m.to_address, m.status, m.exempt) for m in told) == [("partner", "tech@example.com", "queued", True),
                                                                                  ("staff", "ops@photon.test", "queued", True)]
    with SystemSession() as s:
        s.execute(update(EmergencyLocation).where(EmergencyLocation.id == lid).values(status="pending"))
        s.commit()
    o.run(75, 450)
    [p] = problems(open_only=False, kind="emergency_address_invalid")
    assert (p.cleared_at, p.closed_at, p.close_reason) == (at(75), at(375), "recovered")
    assert len([m for m in mails() if m.status != "sent"]) == 2                                             # no "back to normal"


def test_a_rejected_address_is_a_problem_only_while_a_site_uses_it(alerting):
    """The address a site's published document uses, or its draft (an address being moved to): not one left under a key nothing uses,
    nor a removed site's, which nobody would ever enter again."""
    o = alerting
    w = o.world
    where = {"street": "9 Elm Street", "city": "Asheville", "state": "NC", "zip": "28801"}
    with SystemSession() as s:
        s.add(EmergencyLocation(tenant_id=uuid.UUID(w.a), site_id=uuid.UUID(w.a1), key="main", status="validated", address=where))
        s.add(EmergencyLocation(tenant_id=uuid.UUID(w.a), site_id=uuid.UUID(w.a1), key="old-hq", status="rejected", note="No such street",
                                address=where))
        s.add(EmergencyLocation(tenant_id=uuid.UUID(w.a), site_id=uuid.UUID(w.a2), key="main", status="rejected", address=where))
        s.execute(update(Site).where(Site.id == uuid.UUID(w.a2)).values(status="removed"))
        s.commit()
    o.run(0, 45)
    assert problems(kind="emergency_address_invalid") == [] and mails() == []
    # the draft moves the main office to "new-hq", which Photon rejects: the customer is told (the published version still uses "main")
    with SystemSession() as s:
        ps = s.execute(select(PhoneSystem).where(PhoneSystem.tenant_id == uuid.UUID(w.a))).scalar_one()
        draft = doc_a(w)
        draft["sites"][w.a1]["emergency_location"] = "new-hq"
        ps.draft = draft
        new = EmergencyLocation(tenant_id=uuid.UUID(w.a), site_id=uuid.UUID(w.a1), key="new-hq", status="rejected", address=where)
        s.add(new)
        s.commit()
        lid = new.id
    o.run(60, 75)
    [p] = problems(kind="emergency_address_invalid")
    assert p.subject == f"location:{lid}" and {m.audience for m in mails()} == {"partner", "staff"}
    # the draft goes back to "main": the rejected "new-hq" is used by nothing, and the problem clears
    with SystemSession() as s:
        s.execute(update(PhoneSystem).where(PhoneSystem.tenant_id == uuid.UUID(w.a)).values(draft=doc_a(w)))
        s.commit()
    o.run(120, 120)
    assert problems(kind="emergency_address_invalid")[0].cleared_at == at(120)


def gateways(o, *down):
    """The HTC gateway down during each (start, end) span, else up."""
    fail = [{"gateway": HTC, "profile": "external", "state": "FAIL_WAIT", "status": "DOWN"}]

    def script(s):
        o.i1.fake.lives["cedar.vox.test"] = live(*everyone_a(), gateways=fail if any(a <= s < b for a, b in down) else GATEWAYS)
    return script


def problem_mails(kind, **where) -> List[AlertMail]:
    ids = {p.id for p in problems(open_only=False, kind=kind)}
    return [m for m in mails(**where) if ids & set(m.problem_ids)]


def test_a_partner_is_not_held_by_photon_staffs_recovery_email_of_a_blip_they_never_heard_of(alerting):
    """Outside calls fail for a minute (Photon staff are told at once, and of its end; the partners never: it ended before their five
    minutes), then fail again for good: the partners' first email about it goes after their five minutes, not an hour later."""
    o = alerting
    script = gateways(o, (60, 120), (480, 10_000))
    o.run(0, 465, script)
    [first] = problems(open_only=False, kind="trunk_trouble")
    assert (first.close_reason, first.notified_at, first.staff_recovery_notified_at) == ("recovered", None, at(420))
    assert problem_mails("trunk_trouble", audience="partner") == []
    o.run(480, 765, script)
    assert problem_mails("trunk_trouble", audience="partner") == []                     # the second's five minutes run from 480
    o.run(780, 780, script)
    [m] = problem_mails("trunk_trouble", audience="partner")
    assert (m.to_address, m.event, m.status) == ("tech@example.com", "start", "queued") and "outside calls are not getting through" in m.subject
    # Photon staff heard of the first and of its end an hour ago at most: the second is not announced to them again within that hour
    # (911's route is, at once, always)
    again = [m for m in mails(audience="staff") if m.created_at >= at(480)]
    assert [sorted(p.kind for p in problems(open_only=False) if p.id in m.problem_ids) for m in again] == [["emergency_route_down"]]


def test_an_acknowledged_outside_calls_problem_coming_back_reaches_photon_staff_at_once(alerting, monkeypatch):
    """Alerts off on deploy day: outside calls fail, the customer acknowledges it ("carrier ticket 123"), it ends; alerts are switched on,
    and it fails again within the hour. Photon staff are told at once (nobody emailed them the first, and an acknowledgement is the
    organization's, never staff's); the partners wait out the hour after the acknowledged one closed."""
    o = alerting
    monkeypatch.setattr(settings, "monitor_alerts", "off")
    script = gateways(o, (60, 120), (480, 10_000))
    o.run(0, 75, script)
    with SystemSession() as s:
        s.execute(update(MonitorProblem).where(MonitorProblem.kind == "trunk_trouble").values(
            acknowledged_at=at(80), acknowledged_by=o.world.pid("a-admin"), note="carrier ticket 123"))
        s.commit()
    o.run(90, 435, script)
    [first] = problems(open_only=False, kind="trunk_trouble")
    assert first.closed_at == at(420) and first.staff_recovery_notified_at == at(420)        # recorded, not sent: its start never was
    assert {m.status for m in mails()} == {"skipped"}
    monkeypatch.setattr(settings, "monitor_alerts", "on")
    o.run(450, 495, script)
    [second] = problems(kind="trunk_trouble")
    assert (second.since, second.staff_notified_at) == (at(480), at(495))                    # on opening, after the second read
    [m] = [m for m in mails(audience="staff") if second.id in m.problem_ids]
    assert (m.to_address, m.status) == ("ops@photon.test", "queued")
    o.run(510, 900, script)
    assert problem_mails("trunk_trouble", audience="partner", status="queued") == []        # acknowledged and closed at 420: until 4020


def test_an_email_about_two_organizations_is_not_sent_once_access_to_one_of_them_ended(alerting):
    o = alerting
    o.publish(o.world.b, o.i1, doc_b(o.world), "birch.vox.test")

    def script(s):
        broken = s >= 60
        o.i1.fake.answer = status("DOWN" if broken else "RUNNING")
        o.i1.fake.lives["cedar.vox.test"] = live(*([] if broken else everyone_a()))
        o.i1.fake.lives["birch.vox.test"] = live(*([] if broken else everyone_b()))
    o.run(0, 360, script)
    [tech] = mails(audience="partner")
    assert tech.tenant_id is None and "Cedar Works" in tech.body and "Birch Co" in tech.body
    with SystemSession() as s:                                            # Cedar Works ends the technician's access before it is sent
        s.execute(update(Access).where(Access.person_id == o.world.pid("tech"), Access.tenant_id == uuid.UUID(o.world.a))
                  .values(expires_at=o.clock.t))
        s.commit()
    assert [to for to, _s, _b in flush(o)] == ["ops@photon.test"] * len(mails(audience="staff", status="sent"))
    [tech] = mails(audience="partner")
    assert (tech.status, tech.reason) == ("skipped", outbox_mod.GONE)


def test_switching_alerts_off_or_to_the_shadow_week_stops_what_is_queued(alerting, monkeypatch):
    o = alerting
    o.run(0, 75, gateways(o, (60, 10_000)))                                # 911's route at once: one email to the partner, one to staff
    assert sorted((m.audience, m.status) for m in mails()) == [("partner", "queued"), ("staff", "queued")]
    monkeypatch.setattr(settings, "monitor_alerts", "staff")               # the shadow week: staff's still goes, the partner's does not
    assert [to for to, _s, _b in flush(o)] == ["ops@photon.test"]
    assert sorted((m.audience, m.status, m.reason) for m in mails()) == [("partner", "skipped", outbox_mod.SHADOWED), ("staff", "sent", None)]
    monkeypatch.setattr(settings, "monitor_alerts", "on")
    o.run(90, 360, gateways(o, (60, 10_000)))                              # outside calls, five minutes on: queued, and a retry waiting
    queued = mails(status="queued")
    assert queued
    with SystemSession() as s:
        s.execute(update(AlertMail).where(AlertMail.id == queued[0].id).values(next_at=at(3600), tries=1))
        s.commit()
    monkeypatch.setattr(settings, "monitor_alerts", "off")                 # the way back: nothing more goes, the retry included
    assert flush(o) == [] and mails(status="queued") == []
    assert {m.reason for m in mails() if m.id in {q.id for q in queued}} == {alerts.OFF}


def test_the_shadow_week_sends_911_to_the_address_the_organization_set_and_off_sends_nothing(alerting, engine_db, monkeypatch):
    """December audit VOX-B-3: in the shadow week a 911 call reached Photon staff only."""
    o = alerting
    owner, _ = engine_db
    monkeypatch.setattr(settings, "monitor_alerts", "staff")
    with SystemSession() as s:
        s.add(AlertSetting(tenant_id=uuid.UUID(o.world.a), sites={}, extra_emails=["office@church.test"]))
        s.commit()
    o.run(0, 15)
    record(owner, o.a, "102", "911", 20, 25, billsec=0, cause="NORMAL_TEMPORARY_FAILURE")
    o.run(30, 60)
    [(to, subject, body)] = [x for x in flush(o) if x[0] != "ops@photon.test"]
    assert (to, subject) == ("office@church.test", "PhotonVox: Cedar Works: 911 was called")
    assert "Olive Office (102) at Main office. The call did not connect." in body and "What to do: 911 was dialed. Check on the caller." in body
    record(owner, o.a, "101", "911", 80, 85)
    o.run(75, 120)
    assert mails(status="queued", audience="partner")
    monkeypatch.setattr(settings, "monitor_alerts", "off")                 # switched off before it went: it does not go
    assert flush(o) == [] and not mails(status="queued")
    record(owner, o.a, "200", "911", 130, 135)
    o.run(135, 240)
    assert flush(o) == [] and {m.reason for m in mails(status="skipped", to_address="office@church.test")} == {alerts.OFF}


def test_the_staff_daily_summary_is_made_once_a_day(alerting, monkeypatch):
    o = alerting
    o.outbox.digest_day = None
    with SystemSession() as s:
        s.add(EmergencyNumber(number="+17245550100", tenant_id=uuid.UUID(o.world.a), carrier="htc", status="requested"))
        s.add(AlertMail(audience="partner", event="start", to_address="gone@example.com", subject="PhotonVox: x", status="failed",
                        reason="Failed 5 times: ConnectError", created_at=at(-60)))
        s.commit()
    o.i1.fake.lives["cedar.vox.test"] = live(*everyone_a(**{"200": reg("200", "Acme Phone 9")}))
    o.run(0, 30)
    with SystemSession() as s:
        [d] = s.execute(select(AlertMail).where(AlertMail.event == "digest")).scalars().all()
    assert (d.audience, d.status, d.to_address) == ("staff", "queued", "ops@photon.test")
    assert "• Cedar Works: +17245550100 (requested)" in d.body and "• Acme Phone 9: 1 phone" in d.body and "gone@example.com" in d.body
    o.run(45, 600)
    with SystemSession() as s:
        assert len(s.execute(select(AlertMail).where(AlertMail.event == "digest")).scalars().all()) == 1
    # a new day, nothing to report: recorded, not sent
    with SystemSession() as s:
        s.execute(update(EmergencyNumber).values(status="confirmed"))
        s.execute(update(AlertMail).where(AlertMail.status == "failed").values(created_at=at(-3 * 86400)))
        s.commit()
    o.i1.fake.lives["cedar.vox.test"] = live(*everyone_a())
    o.run(86400, 86400)
    with SystemSession() as s:
        rows = s.execute(select(AlertMail).where(AlertMail.event == "digest").order_by(AlertMail.created_at)).scalars().all()
    assert [(r.status, r.reason) for r in rows][1:] == [("skipped", alerts.NOTHING)]


def test_the_daily_summary_tells_of_tokens_that_end_or_are_not_used_once_each(alerting, monkeypatch):
    """December audit VOX-A-13. Told is told only when the summary goes out, and a token somebody uses again is forgotten."""
    o, day = alerting, 86400
    o.outbox.digest_day = None

    def token(hint, org=None, ends=300, used=0.0, **kw):
        t = IntegrationToken(tenant_id=uuid.UUID(org or o.world.a), scope="vox:entry", label="PhotonEntry", token_hash=uuid.uuid4().hex, hint=hint, created_at=at(-200 * day),
                             last_used_at=at(used * day), expires_at=None if ends is None else at(ends * day), **kw)
        return t
    demo = uuid.uuid4()
    with SystemSession() as s:
        s.add(Tenant(id=demo, name="Demo", demo=True))
        s.add_all([token("fine"), token("soon", ends=20), token("idle", used=-100, ends=None), token("gone", ends=5, revoked_at=at(0)), token("demo", org=str(demo), ends=5)])
        s.commit()

    def digest():
        with SystemSession() as s:
            d = s.execute(select(AlertMail).where(AlertMail.event == "digest").order_by(AlertMail.created_at.desc()).limit(1)).scalar_one()
            return d.status, d.body, {t.hint: t.staff_told for t in s.execute(select(IntegrationToken)).scalars()}
    monkeypatch.setattr(settings, "ops_alert_email", "")                     # nobody to tell: not told
    o.run(0, 30)
    status_, body, told = digest()
    assert status_ == "skipped" and "Connection tokens of other products to look at: 3\n" in body and set(told.values()) == {""}
    monkeypatch.setattr(settings, "ops_alert_email", "ops@photon.test")
    o.run(day, day)
    status_, body, told = digest()
    assert status_ == "queued" and "• Cedar Works: PhotonEntry …soon: ends on" in body and "• Cedar Works: PhotonEntry …idle: not used since" in body
    assert "Made before tokens had an end date, and still working: 1." in body and not any(h in body for h in ("…fine", "…gone"))
    assert "• Demo: PhotonEntry …demo: ends on" in body                      # the demonstration's connections end too, and would do so in front of a customer
    assert told == {"fine": "", "soon": "ending:30", "idle": "unused:1", "gone": "", "demo": "ending:7"}
    with SystemSession() as s:                                               # the idle one is used again: forgotten, and heard of anew another time
        s.execute(update(IntegrationToken).where(IntegrationToken.hint == "idle").values(last_used_at=at(2 * day)))
        s.commit()
    o.run(2 * day, 2 * day)
    status_, body, told = digest()
    assert status_ == "skipped" and "…soon" in body and "…idle" not in body and told["idle"] == ""       # listed, and no reason to send again
    o.run(14 * day, 14 * day)
    assert digest()[0] == "queued" and digest()[2]["soon"] == "ending:7"
    o.run(21 * day, 21 * day)
    assert digest()[0] == "queued" and "…soon ended on" in digest()[1] and digest()[2]["soon"] == "ended"


def test_each_live_read_stores_the_registration_figures_by_photonconsoles_rule(office):
    o = office
    soft = reg("101", "Zoiper rv2.10.20.2", ping="unreachable", profile="internal")
    def script(s):
        o.i1.fake.lives["cedar.vox.test"] = live(*everyone_a(), soft) if s < 30 else RuntimeError("down")
    o.run(0, 15, script)
    figures = system(o.a).registrations
    assert figures["101"] == {"registered": True, "fixed": 1, "soft": 1, "app": 0}
    assert figures["150"] == {"registered": True, "fixed": 1, "soft": 0, "app": 0} and set(figures) == {"101", "102", "103", "200", "150"}
    o.run(30, 30, script)
    assert system(o.a).registrations is None                               # that read failed: not known


def test_a_failing_sweep_is_logged_and_never_stops_the_collection(alerting, monkeypatch, caplog):
    o = alerting

    def boom(now):
        raise RuntimeError("the database refused it")
    monkeypatch.setattr(o.outbox, "sweep", boom)
    o.run(0, 30)
    assert system(o.a).live_at == at(30) and "alerts: the sweep failed" in caplog.text
    assert o.outbox.maybe_sweep(at(32)) == 0                               # within 5 s of the last: not again


def test_the_per_phone_alert_in_open_hours_only_waits_for_the_site_to_open(rig, monkeypatch):
    """Cedar Works' main office is open on Tuesdays only (10:00 Monday in New York here): a pulled cable is shown and not mailed until the
    site would be open, or the switch is turned off."""
    monkeypatch.setattr(settings, "monitor_alerts", "on")
    monkeypatch.setattr(settings, "ops_alert_email", "ops@photon.test")
    w = rig.world
    document = doc_a(w)
    document["sites"][w.a1]["hours"] = "office"
    document["hours"] = {"office": {"week": {"tue": ["08:00-17:00"]}, "holidays": "us-federal"}}
    rig.i1 = rig.instance("engine-1")
    rig.a = rig.publish(w.a, rig.i1, document, "cedar.vox.test")
    box = Box()
    rig.mon.outbox = outbox_mod.Outbox(clock=rig.clock, deliver=box)
    rig.mon.outbox.digest_day = rig.clock.t.astimezone(alerts.DIGEST_TZ).date().isoformat()
    with SystemSession() as s:
        s.add(AlertSetting(tenant_id=uuid.UUID(w.a), sites={w.a1: {"phone_offline_min": 5, "open_hours_only": True}}))
        s.commit()

    def script(s):
        rig.i1.fake.lives["cedar.vox.test"] = live(*everyone_a(**({"101": None} if s >= 60 else {})), *([reg("101", ping="unreachable")] if s == 60 else []))
    rig.run(0, 450, script)
    assert problems(kind="phone_offline") and mails() == []               # closed now: shown, not mailed
    with SystemSession() as s:
        s.execute(update(AlertSetting).where(AlertSetting.tenant_id == uuid.UUID(w.a)).values(sites={w.a1: {"phone_offline_min": 5}}))
        s.commit()
    rig.run(465, 465, script)
    [m] = mails()
    assert (m.to_address, m.subject) == ("tech@example.com", "PhotonVox: Cedar Works: a phone is offline")
    assert "What to do: Check the phone's network cable and power." in m.body
