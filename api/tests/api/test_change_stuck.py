"""Photon staff are told, through the alerts' own sweep and outbox (app/monitor/outbox.py `_changes`), when a change did not go through: a publish
(and its put-back), a phone's enrollment, the pushes to an app gateway (December audit VOX-A-3: until then a log line and a status on a page).
Driven like tests/api/test_alerts_sweep.py (the real monitor, a fake clock, a capturing sender)."""
from __future__ import annotations

import uuid
from datetime import timedelta

from sqlalchemy import select, update

from app.config import settings
from app.db import SystemSession
from app.models import Enrollment, GatewayPush, MonitorProblem, PbxInstance, Phone, PhoneSystem, PhoneSystemVersion, Tenant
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
