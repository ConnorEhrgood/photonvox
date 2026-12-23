"""Photon staff are told, through the alerts' own sweep and outbox (app/monitor/outbox.py `_changes`), when a change did not go through: a publish
(and its put-back), a phone's enrollment, the pushes to an app gateway (December audit VOX-A-3: until then a log line and a status on a page).
Driven like tests/api/test_alerts_sweep.py (the real monitor, a fake clock, a capturing sender)."""
from __future__ import annotations

import uuid
from datetime import timedelta

from sqlalchemy import select, update

from app.config import settings
from app.db import SystemSession
from app.models import AppDevice, AppDeviceEvent, AuditLog, Enrollment, GatewayPush, MonitorProblem, PbxInstance, Phone, PhoneSystem, PhoneSystemVersion, Tenant
from app.monitor import outbox as outbox_mod
from app.phones import enroll
from tests.api.test_alerts_sweep import Box, alerting, flush, mails  # noqa: F401
from tests.api.test_monitor_collector import at, counted, doc_a, engine_db, office, problems, rig  # noqa: F401


def stuck(**kw):
    return problems(kind="change_stuck", **kw)


def failed_publish(o, error, put_back=None, number=9):
    with SystemSession() as s:
        s.add(PhoneSystemVersion(tenant_id=o.a.tenant_id, phone_system_id=o.a.id, number=number, document={}, state="failed", error=error, created_at=at(-30)))
        s.execute(update(PhoneSystem).where(PhoneSystem.id == o.a.id).values(status="failed", put_back=put_back))
        s.commit()


def test_a_failed_publish_is_one_staff_email_and_one_more_when_a_publish_goes_through(alerting):
    o = alerting
    o.run(0, 15)
    assert stuck() == []
    failed_publish(o, "publish failed: the engine did not take the change (Photon has been told); version 1 restored")
    o.run(30, 90)
    [p] = stuck()
    assert (p.subject, p.audience, str(p.tenant_id), p.since, p.data) == (f"publish:{o.a.id}", "staff", o.world.a, at(-30), {"version": 9, "put_back": False})
    assert p.words == "Cedar Works: version 9 did not go to the phones: publish failed: the engine did not take the change; version 1 restored."
    [(to, subject, body)] = flush(o)
    assert (to, subject) == ("ops@photon.test", "PhotonVox (staff): Cedar Works: a change did not go through") and p.words in body
    o.run(105, 400)
    assert flush(o) == [] and len(stuck()) == 1                              # told once, however long it lasts
    with SystemSession() as s:
        s.execute(update(PhoneSystem).where(PhoneSystem.id == o.a.id).values(status="ready"))
        s.commit()
    o.run(415, 900)
    assert stuck() == [] and [subject for _to, subject, _b in flush(o)] == ["PhotonVox (staff): Cedar Works: back to normal"]


def test_a_put_back_that_failed_says_the_engines_state_is_not_known(alerting):
    o = alerting
    failed_publish(o, "publish failed: the engine did not take the change (contact Photon); putting the previous version back failed too (contact Photon)",
                   {"version": 9, "since": at(-30).isoformat(), "tries": 1, "next_at": at(60).isoformat()})
    o.run(0, 60)
    [p] = stuck()
    assert p.data["put_back"] is True and "What the engine holds now is not known" in p.words and "contact Photon" not in p.words
    assert "putting the previous version back failed too. What the engine" in p.words


def test_what_a_good_publish_could_not_finish_is_told_too(alerting):
    o = alerting
    with SystemSession() as s:
        s.execute(update(PhoneSystemVersion).where(PhoneSystemVersion.phone_system_id == o.a.id, PhoneSystemVersion.number == o.a.published_version)
                  .values(note="911 registrations not updated (Photon has been told)"))
        s.commit()
    o.run(0, 60)
    [p] = stuck()
    assert p.words == f"Cedar Works: version {o.a.published_version} is on the phones, but not everything followed it: 911 registrations not updated. Publish again."


def test_a_change_that_waits_for_staffs_hold_is_told_to_staff_until_something_is_published(alerting, monkeypatch):
    """PUBLISH_HOLD: the customer read that the change is saved and waits; staff hear of it, because it may be one that cannot wait. The web app does not
    even send the publish, so a saved draft is enough."""
    o = alerting

    def refused(t):
        with SystemSession() as s:
            s.add(AuditLog(tenant_id=o.a.tenant_id, action="phone_system.publish_held", target_type="phone_system", target_id=str(o.a.id), at=at(t)))
            s.commit()

    def times(published=None, saved=None):
        with SystemSession() as s:
            if published is not None:
                s.execute(update(PhoneSystemVersion).where(PhoneSystemVersion.phone_system_id == o.a.id).values(published_at=at(published)))
            if saved is not None:
                s.execute(update(PhoneSystem).where(PhoneSystem.id == o.a.id).values(draft_updated_at=at(saved)))
            s.commit()
    times(published=-900, saved=-950)
    refused(-1000)                                                            # before the version that runs: it went out with that one
    monkeypatch.setattr(settings, "publish_hold", str(o.a.tenant_id))
    o.run(0, 60)
    assert stuck() == []
    times(saved=70)
    o.run(90, 200)
    [p] = stuck()
    assert (p.subject, p.audience, p.since) == (f"held:{o.a.id}", "staff", at(70))
    assert p.words.startswith("Cedar Works: a change is saved and waits, because staff hold") and "911 address" in p.words
    assert len(flush(o)) == 1
    times(published=210)                                                      # staff's publish on the approved evening, the hold still on
    o.run(300, 700)
    assert stuck() == []
    refused(710)                                                              # an undo, say: nothing is saved, somebody waits all the same
    o.run(720, 800)
    assert [p.since for p in stuck()] == [at(710)]
    monkeypatch.setattr(settings, "publish_hold", "")                         # the hold lifted: the customer can publish again
    o.run(900, 1300)
    assert stuck() == []


def test_a_demo_or_suspended_organizations_failures_open_nothing(alerting):
    o = alerting
    failed_publish(o, "not published: the organization is suspended or no longer served")
    with SystemSession() as s:
        s.execute(update(Tenant).where(Tenant.id == uuid.UUID(o.world.a)).values(status="suspended"))
        s.commit()
    o.run(0, 60)
    assert stuck() == []
    with SystemSession() as s:
        s.execute(update(Tenant).where(Tenant.id == uuid.UUID(o.world.a)).values(status="active", demo=True))
        s.commit()
    o.run(75, 135)
    assert stuck() == [] and flush(o) == []


def phone(o, mac, state="failed", **e):
    """A phone of Cedar Works with one enrollment."""
    with SystemSession() as s:
        p = Phone(tenant_id=o.a.tenant_id, site_id=uuid.UUID(o.world.a1), phone_system_id=o.a.id, mac=mac, serial="S" + mac[-6:], state=state)
        s.add(p)
        s.flush()
        s.add(Enrollment(tenant_id=o.a.tenant_id, phone_id=p.id, created_at=e.pop("created_at", at(-60)), **e))
        s.commit()
        return p.id


def test_an_enrollment_that_failed_for_photons_reasons_or_never_ends_is_told_and_the_customers_own_mistakes_are_not(alerting):
    o = alerting
    phone(o, "C074AD000001", state="failed", error_code="gdms_30010", error="The serial number does not match this MAC. Check both against the label and scan again.")
    signature = phone(o, "C074AD000002", state="failed", error_code="gdms_40003", error="GDMS refused PhotonVox's signature (contact Photon).")
    tries = phone(o, "C074AD000003", state="failed", attempts=enroll.MAX_ATTEMPTS, error_code="gdms_unreachable", error="PhotonVox could not reach GDMS after several tries.")
    removal = phone(o, "C074AD000004", state="ready", kind="remove", error_code="x", error="")
    with SystemSession() as s:
        s.execute(update(Enrollment).where(Enrollment.phone_id == removal).values(state="failed"))
        s.execute(update(Enrollment).where(Enrollment.phone_id.in_([signature, tries])).values(state="failed"))
        s.execute(update(Enrollment).where(Enrollment.error_code == "gdms_30010").values(state="failed"))
        s.commit()
    slow = phone(o, "C074AD000005", state="enrolling", created_at=at(-3000))
    o.run(0, 60)
    found = {p.subject.split(":")[1]: p.words for p in stuck()}
    assert found == {str(signature): "Cedar Works: Adding the phone C074AD000002 did not go through: GDMS refused PhotonVox's signature.",
                     str(tries): "Cedar Works: Adding the phone C074AD000003 did not go through: PhotonVox could not reach GDMS after several tries.",
                     str(removal): "Cedar Works: Removing the phone C074AD000004 did not go through: no reason was kept."}
    o.run(75, 690)                                                            # an hour after it was asked for, and still not done
    assert [p.words for p in stuck() if p.subject == f"enrollment:{slow}"] == [
        "Cedar Works: Adding the phone C074AD000005 did not go through: it has not finished and PhotonVox keeps trying."]
    with SystemSession() as s:                                                # tried again and done: the newest enrollment counts
        s.add(Enrollment(tenant_id=o.a.tenant_id, phone_id=signature, state="done", created_at=at(700)))
        s.commit()
    o.run(705, 1200)
    assert str(signature) not in {p.subject.split(":")[1] for p in stuck()}


def test_pushes_to_a_gateway_that_fail_for_ten_minutes_are_told_once_per_engine(alerting):
    o = alerting
    with SystemSession() as s:
        s.execute(update(PbxInstance).where(PbxInstance.id == o.a.instance_id).values(gateway={"admin_url": "https://x.test"}))
        name = s.execute(select(PbxInstance.name).where(PbxInstance.id == o.a.instance_id)).scalar_one()
        s.add(GatewayPush(phone_system_id=o.a.id, tenant_id=o.a.tenant_id, instance_id=o.a.instance_id, revision=2, pushed_revision=1, error="the gateway did not answer"))
        s.commit()
    o.run(0, 540)
    assert stuck() == []                                                      # a gateway restarted, or a link that dropped for a while
    o.run(555, 700)
    [p] = stuck()
    assert p.subject == f"gateway:{o.a.instance_id}" and p.words == (f"{name}: the app's gateway has not taken the latest changes of 1 phone system "
                                                                      "(a sign-out waits there too): the gateway did not answer.")
    with SystemSession() as s:
        s.execute(update(GatewayPush).values(error=""))
        s.commit()
    o.run(715, 780)
    assert stuck()[0].cleared_at is not None and o.outbox.failing == {}


def test_with_alerts_off_the_problem_is_still_opened_and_nothing_is_sent(alerting, monkeypatch):
    o = alerting
    monkeypatch.setattr(settings, "monitor_alerts", "off")
    failed_publish(o, "publish failed: x (contact Photon)")
    o.run(0, 60)
    assert len(stuck()) == 1 and flush(o) == []


# ---- 911 dialed in the app where the phone's own dialer did not open (app_dialer_failed; December audit APP-7) ----

def dial(o, event_id, received, outcome="dialer_failed", number="emergency", user_key="101", device=True, **more):
    with SystemSession() as s:
        d = AppDevice(id=uuid.uuid4(), tenant_id=o.a.tenant_id, phone_system_id=o.a.id, user_key=user_key, site_id=uuid.UUID(o.world.a1), person_id=uuid.uuid4(),
                      enrolled_via="photonid", public_key="k", key_sha256=uuid.uuid4().hex * 2, platform="android", model="Pixel 8")
        if device:
            s.add(d)
        s.add(AppDeviceEvent(device_id=d.id, event_id=event_id, tenant_id=o.a.tenant_id, user_key=user_key, platform="android", type="emergency_dial",
                             data={"number": number, "route": "handoff", "outcome": outcome, **more}, at=received, received_at=received))
        s.commit()
        return d.id


def test_a_dialer_that_did_not_open_for_911_is_told_to_staff_at_once_and_only_once(alerting):
    o = alerting
    key = next(iter(o_users(o)))
    o.run(0, 15)
    dial(o, "e0", at(20), outcome="dialer_opened")
    d = dial(o, "e1", at(20), user_key=key[0], fallback=True)
    o.run(30, 90)
    [p] = problems(kind="app_dialer_failed")
    assert (p.subject, p.audience, str(p.tenant_id), str(p.site_id)) == (f"dial:{d}:e1", "staff", o.world.a, o.world.a1)
    assert p.words == (f"911 was dialed in the PhotonVox app on {key[1]}'s phone (Pixel 8), and the phone's own dialer could not be opened. "
                       "PhotonVox placed the call instead. Ask whether it went through, and look at that phone.")
    [(to, subject, _body)] = flush(o)
    assert (to, subject) == ("ops@photon.test", "PhotonVox (staff): Cedar Works: a phone's dialer did not open for 911")
    assert [m.exempt for m in mails()] == [True]                               # 911: no ceiling holds it back
    o.run(105, 4500)
    assert problems(kind="app_dialer_failed") == [] and flush(o) == []         # an hour later it is put away, and there is no "back to normal"


def test_a_failed_911_dial_reported_while_the_monitor_was_stopped_is_told_when_it_runs_again(alerting):
    o = alerting
    o.run(0, 15)
    dial(o, "e1", at(20))
    dial(o, "e0", at(-90000))                                                  # more than a day old by then
    o.run(10800, 10890)                                                        # three hours later
    [(to, _subject, body)] = flush(o)
    assert to == "ops@photon.test" and "Check on the caller" in body
    o.run(10905, 11400)
    assert problems(kind="app_dialer_failed") == [] and flush(o) == []         # told once, then put away
    [p] = problems(kind="app_dialer_failed", open_only=False)
    assert p.subject.endswith(":e1")


def o_users(o):
    doc = doc_a(o.world)
    return [(k, f"{u['name']} ({u['extension']})") for k, u in doc["users"].items()]


def test_a_test_dial_a_device_since_gone_and_the_demo(alerting):
    o = alerting
    dial(o, "e1", at(0), number="test_933", user_key="u-gone", device=False)
    dial(o, "e2", at(0), number="test_number")
    o.run(15, 30)
    words = sorted(p.words.split(",")[0] for p in problems(kind="app_dialer_failed"))
    assert words == ["933 (the address test) was dialed in the PhotonVox app on u-gone's phone", "a test number was dialed in the PhotonVox app on 101's phone (Pixel 8)"]
    assert all(p.words.endswith("PhotonVox did not place the call either: the app said to call from another phone. Check on the caller, and look at that phone.")
               for p in problems(kind="app_dialer_failed"))                    # nobody got that call: the words say so
    with SystemSession() as s:
        s.execute(update(Tenant).where(Tenant.id == uuid.UUID(o.world.a)).values(demo=True))
        s.commit()
    dial(o, "e3", at(40))
    o.run(105, 120)
    assert not [p for p in problems(kind="app_dialer_failed") if p.subject.endswith(":e3")]
