"""How long records of 911 and alert email are kept (app/retention.py, December audit VOX-A-11): nothing is deleted unless a setting names the kind, what
would go is shown to staff, and each kind is deleted at its own period and never the others."""
from __future__ import annotations

import io
import json
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select, update

from app import manage, retention
from app.config import settings
from app.db import SystemSession
from app.models import (AlertMail, AppDevice, AppDeviceEvent, AuditLog, MonitorProblem, PbxInstance, PhoneSystem, PhoneSystemVersion, PhoneUserLink)
from app.monitor.collector import Collector
from tests.api.conftest import auth

NOW = datetime(2032, 3, 31, 12, 0, tzinfo=timezone.utc)
OLD = NOW - timedelta(days=5 * 366)              # over five years ago
RECENT = NOW - timedelta(days=5 * 365 - 5)       # not quite
ALL = "911-calls 911-confirmations,911-mail, alert-mail"


@pytest.fixture()
def deletes(monkeypatch):
    return lambda kinds: monkeypatch.setattr(settings, "retention_delete", kinds)


def add(*rows):
    with SystemSession() as s:
        s.add_all(rows)
        s.commit()
        return [r.id for r in rows if hasattr(r, "id")]


def problem(world, kind="emergency_call", closed=OLD, **kw):
    return MonitorProblem(id=uuid.uuid4(), tenant_id=uuid.UUID(world.a), kind=kind, subject=f"call:{uuid.uuid4()}", severity="error", whose="site", audience="customer",
                          words="w", data=kw.pop("data", {"dialed": "911"}), since=closed or OLD, opened_at=closed or OLD, last_seen_at=closed or OLD,
                          cleared_at=closed, closed_at=closed, **kw)


def mail(world, at=OLD, **kw):
    return AlertMail(id=uuid.uuid4(), tenant_id=uuid.UUID(world.a), audience=kw.pop("audience", "partner"), event=kw.pop("event", "start"),
                     subject=kw.pop("subject", "S"), body="b", status=kw.pop("status", "sent"), created_at=at, **kw)


def told(world, type_, at=OLD, person=None, device=None, user="u-ann", **kw):
    return AppDeviceEvent(device_id=device or uuid.uuid4(), event_id=uuid.uuid4().hex[:20], tenant_id=uuid.UUID(world.a), person_id=person, user_key=user,
                          platform="android", type=type_, data=kw.pop("data", {}), at=at - timedelta(days=9999), received_at=at, **kw)


def left(model):
    with SystemSession() as s:
        return s.execute(select(model)).scalars().all()


def run(now=NOW):
    with SystemSession() as s:
        return retention.run(s, now)


def seen(client, key):
    return next(k for k in client.get("/platform/retention", headers=auth("staff")).json()["kinds"] if k["key"] == key)


def test_months_before_keeps_the_day_and_never_runs_into_the_next_month():
    at = lambda *d: datetime(*d, tzinfo=timezone.utc)  # noqa: E731
    assert retention.months_before(at(2032, 3, 31), 60) == at(2027, 3, 31)
    assert retention.months_before(at(2032, 2, 29), 60) == at(2027, 2, 28) and retention.months_before(at(2032, 1, 15), 18) == at(2030, 7, 15)
    assert retention.months_before(at(2032, 12, 31), 12) == at(2031, 12, 31)


def test_nothing_is_deleted_by_default_and_staff_see_what_would_be(client, world):
    add(problem(world), problem(world, "app_dialer_failed"), problem(world, "emergency_second_way"), told(world, "emergency_dial"), mail(world, subject="911 was called", exempt=True), mail(world, subject="A phone is offline"))
    assert settings.retention_delete == "" and run(datetime.now(timezone.utc)) == {} and run() == {}
    assert len(left(MonitorProblem)) == 3 and len(left(AlertMail)) == 2 and len(left(AppDeviceEvent)) == 1
    with SystemSession() as s:
        kinds = {k["key"]: k for k in retention.overview(s, NOW)}
        assert not s.execute(select(AuditLog).where(AuditLog.action == "retention.deleted")).all()
    assert {k: (v["stored"], v["due"], v["period"], v["deletes"]) for k, v in kinds.items()} == {
        "911-calls": (4, 4, "5 years", False), "911-confirmations": (0, 0, "5 years", False), "911-mail": (1, 1, "5 years", False), "alert-mail": (1, 1, "90 days", False)}
    assert sorted(x["what"] for x in kinds["911-calls"]["oldest"]) == ["911 was dialed", "911 was dialed in the app", "A carrier did not take a 911 call", "The app could not open the phone's dialer for 911"]
    assert kinds["911-mail"]["oldest"] == [{"since": OLD.isoformat(), "organization": "Cedar Works", "what": "911 was called"}]
    # Platform's page: the same, now; staff's alone
    assert seen(client, "911-calls")["stored"] == 4 and seen(client, "alert-mail")["period"] == "90 days"
    for who in ("a-owner", "tech", "stranger"):
        assert client.get("/platform/retention", headers=auth(who)).status_code == 403
    out = io.StringIO()
    assert manage.main(["retention"], io.StringIO(), out) == 0 and [k["key"] for k in json.loads(out.getvalue())] == [*kinds]


@pytest.mark.parametrize("kind,gone", [("911-calls", {"call", "dialer", "dial", "second"}), ("911-confirmations", {"notice"}), ("911-mail", {"mail911", "about911"}), ("alert-mail", {"mail"})])
def test_each_kind_goes_only_when_it_is_named_and_only_what_is_past_its_period(world, deletes, kind, gone):
    p911 = problem(world, closed=RECENT)
    old = {"call": problem(world), "dialer": problem(world, "app_dialer_failed"), "second": problem(world, "emergency_second_way"), "dial": told(world, "emergency_dial"),
           "notice": told(world, "emergency_notice", person=uuid.uuid4(), line_ended_at=OLD), "mail911": mail(world, exempt=True), "mail": mail(world),
           "about911": mail(world, problem_ids=[p911.id])}       # not marked `exempt`, but about a 911 call
    stays = [p911, problem(world, closed=None), problem(world, "site_offline", data={}),       # recent; still open; not of 911 (no period is set for it)
             told(world, "emergency_dial", at=RECENT), told(world, "emergency_notice", person=uuid.uuid4(), line_ended_at=RECENT),
             mail(world, RECENT, exempt=True), mail(world, NOW - timedelta(days=89)), mail(world, status="queued"), mail(world, status="queued", exempt=True)]
    keyed = {n: (r.device_id if isinstance(r, AppDeviceEvent) else r.id) for n, r in old.items()}
    kept = {r.device_id if isinstance(r, AppDeviceEvent) else r.id for r in stays}
    add(*old.values(), *stays)
    deletes(kind)
    assert run() == {kind: len(gone)}
    now_there = {r.id for r in left(MonitorProblem) + left(AlertMail)} | {r.device_id for r in left(AppDeviceEvent)}
    assert now_there == kept | {i for n, i in keyed.items() if n not in gone}
    with SystemSession() as s:
        [row] = s.execute(select(AuditLog).where(AuditLog.action == "retention.deleted")).scalars().all()
    assert (row.target_id, row.detail["count"], row.actor_label) == (kind, len(gone), "monitor")
    assert run() == {}                                                       # again: nothing more, and no second line in the audit log


def test_a_911_email_is_known_by_its_problem_even_when_both_go_in_one_pass(world, deletes):
    p = problem(world)
    pid = p.id
    add(p, mail(world, at=OLD + timedelta(days=1), problem_ids=[pid]))
    deletes("911-calls alert-mail")                                          # 911 email is not named: the email about the call that goes must stay
    assert run() == {"911-calls": 1} and len(left(AlertMail)) == 1
    assert run(NOW + timedelta(days=1)) == {} and len(left(AlertMail)) == 1             # nor the day after, when its problem is gone
    with SystemSession() as s:
        assert {k["key"]: k["stored"] for k in retention.overview(s, NOW)}["911-mail"] == 1


def test_the_periods_are_settings(world, deletes, monkeypatch):
    add(problem(world, closed=NOW - timedelta(days=600)), mail(world, NOW - timedelta(days=40)), mail(world, NOW - timedelta(days=600), exempt=True),
        told(world, "emergency_notice", person=uuid.uuid4(), line_ended_at=NOW - timedelta(days=600)))
    deletes(ALL)
    assert run() == {}
    monkeypatch.setattr(settings, "retention_911_months", 18)
    monkeypatch.setattr(settings, "retention_alert_mail_days", 30)
    with SystemSession() as s:
        assert [k["period"] for k in retention.overview(s, NOW)] == ["18 months", "5 years", "18 months", "30 days"]
    assert run() == {"911-calls": 1, "911-mail": 1, "alert-mail": 1}
    monkeypatch.setattr(settings, "retention_911_confirmation_months", 12)
    with SystemSession() as s:
        assert retention.overview(s, NOW)[1]["period"] == "1 year"
    assert run() == {"911-confirmations": 1}


def device(world, ps, person=None, user="u-ann", revoked=None):
    return AppDevice(id=uuid.uuid4(), tenant_id=uuid.UUID(world.a), phone_system_id=ps, user_key=user, person_id=person, enrolled_via="photonid" if person else "pairing",
                     pairing_code_id=None if person else uuid.uuid4(), public_key="k", key_sha256=uuid.uuid4().hex * 2, platform="android",
                     revoked_at=revoked, revoked_reason="signed_out" if revoked else "")


def test_a_confirmation_counts_from_the_day_its_person_was_found_without_the_line(world, deletes):
    """Signing one phone out is not the end: the period starts when nothing says that the person has the line, and stops counting when they have it again."""
    ann, ps, inst = world.pid("a-user"), uuid.uuid4(), PbxInstance(name="i", hostname="h", database_url_sealed="x")
    [iid] = add(inst)
    add(PhoneSystem(id=ps, tenant_id=uuid.UUID(world.a), instance_id=iid, domain_name="a.sip.test", domain_uuid=uuid.uuid4(), published_version=2,
                    draft={"users": {"u-ann": {}}}),
        PhoneSystemVersion(tenant_id=uuid.UUID(world.a), phone_system_id=ps, number=1, document={"users": {"u-gone": {}}}),
        PhoneSystemVersion(tenant_id=uuid.UUID(world.a), phone_system_id=ps, number=2, document={"users": {"u-ann": {}, "u-running": {}}}))
    d, paired = device(world, ps, ann, revoked=OLD), device(world, ps, user="u-gone")
    d_id, paired_id = add(d, paired)
    add(PhoneUserLink(phone_system_id=ps, user_key="u-ann", tenant_id=uuid.UUID(world.a), person_id=ann),
        told(world, "emergency_notice", person=ann, device=d_id),            # signed out long ago, still linked
        told(world, "emergency_notice", device=paired_id, user="u-gone"),    # paired and signed in; the user is only in an old version
        told(world, "emergency_notice", user="u-running"),                   # paired, signed out; the user is in the version that runs
        told(world, "emergency_notice", user="u-ann"),                       # ... in the draft
        told(world, "emergency_dial", person=ann, user="u-nobody", at=RECENT))         # not a confirmation: never marked

    def ended():
        with SystemSession() as s:
            return {r.user_key + ("" if r.person_id else "*"): r.line_ended_at for r in s.execute(select(AppDeviceEvent)).scalars()}
    deletes("911-confirmations")
    t0, t1, t2 = NOW, NOW + timedelta(days=1), NOW + timedelta(days=2)
    assert run(t0) == {} and set(ended().values()) == {None}
    with SystemSession() as s:                                               # the link ends, and the paired phone is signed out
        s.delete(s.get(PhoneUserLink, (ps, "u-ann")))
        s.execute(update(AppDevice).where(AppDevice.id == paired_id).values(revoked_at=t0, revoked_reason="revoked"))
        s.commit()
    assert run(t1) == {} and ended() == {"u-ann": t1, "u-gone*": t1, "u-running*": None, "u-ann*": None, "u-nobody": None}
    assert run(t2) == {} and ended()["u-ann"] == t1                          # it counts from the first look, not the last
    add(device(world, ps, ann))                                              # signed in again: the person has the line
    assert run(t2) == {} and ended()["u-ann"] is None and ended()["u-gone*"] == t1
    five_years = datetime(2037, 4, 1, 12, 0, tzinfo=timezone.utc)            # five years after t1, to the minute: not past it
    assert run(five_years) == {} and run(five_years + timedelta(minutes=1)) == {"911-confirmations": 1}
    assert set(ended()) == {"u-ann", "u-running*", "u-ann*", "u-nobody"}


def test_the_monitor_does_it_once_a_day_and_a_failure_stops_nothing_else(world, deletes, monkeypatch, caplog):
    add(problem(world))
    deletes("911-calls")
    now = [NOW]
    c = Collector(connect=lambda _i: None, clock=lambda: now[0])
    monkeypatch.setattr(retention, "mark_lines", lambda *_: (_ for _ in ()).throw(RuntimeError("no")))
    c.run_once()
    assert len(left(MonitorProblem)) == 1 and "clean-up of 911 records and alert email failed" in caplog.text
    monkeypatch.undo()
    monkeypatch.setattr(settings, "retention_delete", "911-calls")
    c.run_once()
    assert len(left(MonitorProblem)) == 1                                    # tomorrow
    now[0] += timedelta(days=1)
    c.run_once()
    assert left(MonitorProblem) == []
