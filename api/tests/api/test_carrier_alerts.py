"""Staff are told, through the alerts' own sweep and outbox (app/monitor/outbox.py `_carrier`; docs/TELNYX.md), when Telnyx refuses PhotonVox's key and
when a number a published phone system uses for 911 is no longer registered. Driven like tests/api/test_alerts_sweep.py (the real monitor, a fake
clock, a capturing sender). It proves, for each of the two problems: it opens once, staff get one plain email (the organization and the number, never the
key or the street), the same state in every later minute sends nothing more, and it clears when the state recovers, with one "back to normal" email."""
from __future__ import annotations

import uuid
from datetime import timedelta

import pytest
from sqlalchemy import select, update

from app import crypto, alerts
from app.carrier.e911 import address_hash
from app.carrier.telnyx import REFUSED_KEY
from app.db import SystemSession
from app.models import CarrierConnection, EmergencyLocation, HeldNumber, MonitorProblem, PhoneSystem, PhoneSystemVersion, Tenant
from app.monitor import outbox as outbox_mod
from tests.api.test_alerts_sweep import Box, alerting, flush, mails  # noqa: F401
from tests.api.test_monitor_collector import at, counted, doc_a, engine_db, office, problems, rig  # noqa: F401

NUMBER = "+17245550100"               # the 911 number every site of the sample document names
STREET = {"street": "57 East Chestnut Street", "unit": "", "city": "Washington", "state": "PA", "zip": "15301"}
KEY = "KEY0123456789ABCDEF_not_in_any_email_0123456789"


def telnyx_key(last_error: str = REFUSED_KEY) -> None:
    with SystemSession() as s:
        s.add(CarrierConnection(provider="telnyx", api_key_sealed=crypto.seal(KEY), connection_id="1", profile_id="2", last_error=last_error))
        s.commit()


def set_key_error(last_error: str) -> None:
    with SystemSession() as s:
        s.execute(update(CarrierConnection).values(last_error=last_error))
        s.commit()


def staff_mails(**where):
    return [m for m in mails(**where) if m.audience == "staff"]


def registered(world, number=NUMBER, status="registered", tenant=None, **kw):
    """The organization's location at its main site and the number registered at it."""
    tenant = tenant or world.a
    with SystemSession() as s:
        site = uuid.UUID(world.a1 if tenant == world.a else world.b1)
        loc = s.execute(select(EmergencyLocation).where(EmergencyLocation.site_id == site, EmergencyLocation.key == "main")).scalar_one_or_none()
        if loc is None:
            loc = EmergencyLocation(tenant_id=uuid.UUID(tenant), site_id=site, key="main", address=dict(STREET), status="validated")
            s.add(loc)
            s.flush()
        s.add(HeldNumber(number=number, tenant_id=uuid.UUID(tenant), carrier="telnyx", state=kw.pop("state", "active"), provider_ref="9", e911_status=status,
                         e911_address_ref="addr", e911_location_id=loc.id, e911_address_hash=address_hash(STREET), **kw))
        s.commit()
        return loc.id


def set_number(**values) -> None:
    with SystemSession() as s:
        s.execute(update(HeldNumber).where(HeldNumber.number == NUMBER).values(**values))
        s.commit()


# ---- the key ----

def test_a_refused_key_is_one_staff_email_not_one_a_minute_and_clearing_it_is_one_more(alerting):
    o = alerting
    telnyx_key()
    o.run(0, 15)
    [p] = problems(kind="carrier_key_refused")
    assert (p.subject, p.audience, p.whose, p.severity, p.tenant_id, p.instance_id) == ("carrier:telnyx", "staff", "carrier", "error", None, None)
    assert p.words.startswith("Telnyx refused PhotonVox's key.") and KEY not in p.words
    sent = flush(o)
    assert len(sent) == 1 and sent[0][0] == "ops@photon.test" and sent[0][1] == "PhotonVox (staff): the platform: Telnyx refused PhotonVox's key"
    assert KEY not in sent[0][2] and "Telnyx refused PhotonVox's key." in sent[0][2]
    o.run(30, 900)                                                       # fifteen more minutes of the same state
    assert flush(o) == [] and len(staff_mails()) == 1 and len(problems(kind="carrier_key_refused")) == 1
    set_key_error("")                                                    # the worker's sweep cleared the sentence: Telnyx accepts the key again
    o.run(915, 1000)
    assert problems(kind="carrier_key_refused")[0].cleared_at is not None and flush(o) == []        # held for RECOVER_AFTER first
    o.run(1015, 1300)
    [p] = problems(open_only=False, kind="carrier_key_refused")
    assert p.closed_at is not None and p.close_reason == "recovered"
    back = flush(o)
    assert len(back) == 1 and back[0][1] == "PhotonVox (staff): the platform: back to normal" and "Back to normal:" in back[0][2]
    o.run(1315, 1700)
    assert flush(o) == [] and len(staff_mails()) == 2


def test_a_key_that_is_not_refused_or_a_connection_that_is_not_there_opens_nothing(alerting):
    o = alerting
    o.run(0, 30)                                                         # no connection at all
    telnyx_key(last_error="Telnyx is not answering right now. Try again in a minute.")          # unreachable is not refused
    o.run(45, 90)
    assert problems(kind="carrier_key_refused") == [] and staff_mails() == []


def test_a_key_refused_again_inside_the_hour_after_it_was_cleared_is_not_announced_twice_in_the_hour(alerting):
    o = alerting
    telnyx_key()
    o.run(0, 15)
    set_key_error("")
    o.run(30, 400)
    flush(o)
    assert len(staff_mails()) == 2
    set_key_error(REFUSED_KEY)
    o.run(415, 600)
    assert len(problems(kind="carrier_key_refused")) == 1 and len(staff_mails()) == 2             # the existing hold (alerts.REANNOUNCE_AFTER) applies


# ---- a lost 911 registration ----

def test_a_low_balance_is_one_staff_email_once_two_reads_say_so_and_one_more_when_it_is_refilled(alerting):
    """December audit OPS-10: Telnyx refills by itself, so under the setting the refill failed. A dip that is refilled in minutes is told to nobody."""
    o = alerting
    telnyx_key("")

    def kept(dollars, since, read):
        with SystemSession() as s:
            b = {"balance": dollars, "available_credit": dollars, "currency": "USD"}
            s.execute(update(CarrierConnection).values(last_balance={**b, **({"low_since": at(since).isoformat()} if since is not None else {})}, last_ok_at=at(read)))
            s.commit()
    kept("14.50", -10, -10)
    o.run(0, 60)
    assert problems(kind="carrier_balance_low") == []
    kept("9.05", -10, 290)
    o.run(300, 420)
    [p] = problems(kind="carrier_balance_low")
    assert (p.subject, p.audience, p.tenant_id, p.since) == ("balance:telnyx", "staff", None, at(-10))
    assert p.words.startswith("The balance at Telnyx is $9.05, under $15.00. Telnyx should have refilled it by itself before that") and "911 included" in p.words
    [(to, subject, _body)] = flush(o)
    assert (to, subject) == ("ops@photon.test", "PhotonVox (staff): the platform: the Telnyx balance is low")
    kept("8.00", -10, 590)
    o.run(600, 900)
    assert flush(o) == []                                                    # told once
    kept("28.00", None, 900)
    o.run(915, 1400)
    assert problems(kind="carrier_balance_low") == [] and [s for _t, s, _b in flush(o)] == ["PhotonVox (staff): the platform: back to normal"]


def test_a_number_a_published_phone_system_uses_for_911_that_stops_being_registered_is_one_email_naming_the_organization_and_the_number(alerting):
    o = alerting
    registered(o.world)
    o.run(0, 30)
    assert problems(kind="e911_lost") == [] and staff_mails() == []                              # registered: nothing to say
    set_number(e911_status="failed", e911_detail="Telnyx shows 911 turned off for this number.")      # lost
    o.run(45, 60)
    [p] = problems(kind="e911_lost")
    assert (p.subject, p.audience, p.whose, str(p.tenant_id), str(p.instance_id)) == (f"number:{NUMBER}", "staff", "carrier", o.world.a, str(o.i1.id))
    assert p.words == (f"Cedar Works: {NUMBER} is no longer registered for 911 (Telnyx does not show it registered), "
                       "and a published phone system uses it for 911 calls.")
    [m] = staff_mails()
    assert (m.event, m.status, m.exempt, m.tenant_id) == ("start", "queued", True, None)
    [(to, subject, body)] = flush(o)
    assert to == "ops@photon.test" and subject == "PhotonVox (staff): Cedar Works: a number's 911 registration is lost"
    assert "Cedar Works" in body and NUMBER in body and "Chestnut" not in body and KEY not in body and "…0100" not in body
    o.run(75, 1200)                                                      # the same state for twenty minutes
    assert flush(o) == [] and len(staff_mails()) == 1 and len(problems(kind="e911_lost")) == 1


def test_it_says_what_happened_to_a_number_telnyx_lost_or_whose_address_changed_and_one_state_change_to_another_sends_nothing_more(alerting):
    o = alerting
    loc = registered(o.world)
    set_number(e911_status="failed")
    o.run(0, 15)
    set_number(state="failed")                                           # then Telnyx no longer has the number at all
    o.run(30, 60)
    assert "(Telnyx no longer has the number)" in problems(kind="e911_lost")[0].words
    set_number(state="active")
    with SystemSession() as s:                                           # registered at an address the site no longer has: stale
        s.execute(update(HeldNumber).where(HeldNumber.number == NUMBER).values(e911_status="registered"))
        s.execute(update(EmergencyLocation).where(EmergencyLocation.id == loc).values(address={**STREET, "street": "1 Other Street"}))
        s.commit()
    o.run(75, 150)
    assert "(its site's 911 address changed after it was registered)" in problems(kind="e911_lost")[0].words
    assert len(staff_mails()) == 1


def test_a_lost_registration_clears_when_it_is_registered_again_and_staff_get_one_back_to_normal(alerting):
    o = alerting
    registered(o.world, status="failed")
    o.run(0, 15)
    flush(o)
    set_number(e911_status="provisioning")                               # registering again: still not good
    o.run(30, 400)
    assert problems(kind="e911_lost")[0].cleared_at is None and "(it is being registered again)" in problems(kind="e911_lost")[0].words
    set_number(e911_status="registered")
    o.run(415, 500)
    assert problems(kind="e911_lost")[0].cleared_at is not None and flush(o) == []            # good again, held RECOVER_AFTER before it closes
    o.run(515, 1000)
    [p] = problems(open_only=False, kind="e911_lost")
    assert p.closed_at is not None and p.close_reason == "recovered"
    [(to, subject, body)] = flush(o)
    assert subject == "PhotonVox (staff): Cedar Works: back to normal" and NUMBER in body and len(staff_mails()) == 2
    o.run(1015, 1300)
    assert flush(o) == [] and len(staff_mails()) == 2


def test_a_number_being_registered_for_the_first_time_or_not_used_for_911_is_no_alarm(alerting):
    o = alerting
    registered(o.world, status="provisioning")                           # a registration in progress, nothing open: not an alarm
    registered(o.world, number="+17245550199", status="failed")          # failed, but no published phone system uses it
    registered(o.world, number="+17245550198", status="none")            # never registered
    o.run(0, 60)
    assert problems(kind="e911_lost") == [] and staff_mails() == []


def test_a_users_caller_id_that_is_a_telnyx_number_counts_as_a_911_number_too(alerting):
    o = alerting
    registered(o.world, number="+17245550177", status="failed")
    with SystemSession() as s:
        ps = s.execute(select(PhoneSystem).where(PhoneSystem.tenant_id == uuid.UUID(o.world.a))).scalar_one()
        document = dict(doc_a(o.world))
        document["users"] = {**document["users"], "pastor": {**document["users"]["pastor"], "caller_id": "+17245550177"}}
        document["numbers"] = {**document.get("numbers", {}), "+17245550177": {"site": document["users"]["pastor"]["site"], "open": {"user": "pastor"}}}
        s.execute(update(PhoneSystemVersion).where(PhoneSystemVersion.phone_system_id == ps.id).values(document=document))
        s.commit()
    o.run(0, 30)
    assert [p.subject for p in problems(kind="e911_lost")] == ["number:+17245550177"]


@pytest.mark.parametrize("make", ["demo", "removed", "nobody"])
def test_the_demo_a_removed_organization_and_a_number_with_no_published_system_are_not_mailed(alerting, make):
    o = alerting
    registered(o.world, status="failed")
    with SystemSession() as s:
        if make == "demo":
            s.get(Tenant, uuid.UUID(o.world.a)).demo = True
        elif make == "removed":
            s.get(Tenant, uuid.UUID(o.world.a)).status = "removed"
        else:
            s.execute(update(PhoneSystem).where(PhoneSystem.tenant_id == uuid.UUID(o.world.a)).values(published_version=None))
        s.commit()
    o.run(0, 60)
    assert flush(o) == []
    assert (len(problems(kind="e911_lost")), [m.status for m in staff_mails()]) == ((0, []) if make != "demo" else (1, ["skipped"]))


def test_alerts_off_records_the_problem_and_sends_nothing_and_staff_without_an_address_are_not_mailed(alerting, monkeypatch):
    o = alerting
    registered(o.world, status="failed")
    monkeypatch.setattr(outbox_mod.settings, "ops_alert_email", "")
    o.run(0, 30)
    assert len(problems(kind="e911_lost")) == 1 and flush(o) == [] and [m.reason for m in staff_mails()] == [alerts.NO_STAFF]


def test_the_two_new_kinds_are_staffs_own_and_the_cycle_never_touches_them():
    from app.monitor import rules
    for kind in ("carrier_key_refused", "e911_lost"):
        assert (rules.KINDS[kind].audience, rules.KINDS[kind].whose) == ("staff", "carrier") and kind not in rules.CYCLE_KINDS
    assert "e911_lost" in alerts.EXEMPT_KINDS and "carrier_key_refused" not in alerts.EXEMPT_KINDS
