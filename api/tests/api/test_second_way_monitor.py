"""What the monitor and the pages say when a 911 call went the second way (docs/911-SECOND-WAY-OUT.md, part 2), with the rig of test_monitor_collector.py: a
scripted vox-agent, a fake clock, call records written as rows. No call is made anywhere."""
from __future__ import annotations

import uuid

import pytest
from sqlalchemy import select, update

from app.db import SystemSession
from app.models import EmergencyLocation, HeldNumber, MonitorProblem
from app.monitor import collector
from tests.api.test_alerts_sweep import alerting, flush, mails  # noqa: F401
from tests.api.test_carrier_alerts import STREET, registered, set_key_error  # noqa: F401
from tests.api.test_monitor_collector import (HTC, at, counted, doc_a, emergency_legs, engine_db, epoch, everyone_a, live, office, problems,  # noqa: F401
                                              record, rig, status)
from tests.api.conftest import auth

SECOND = "+17245550190"
TELNYX = "30b9acea-fc2f-5621-bef1-a22cd9b70c0a"
UP = {"state": "NOREG", "status": "UP"}
GATEWAYS = [{"gateway": HTC, "profile": "htc", **UP}, {"gateway": TELNYX, "profile": "external", **UP}]


def with_second(w, leads=False):
    d = doc_a(w)
    d["sites"][w.a1]["emergency_backup"] = {"carrier": "telnyx", "number": SECOND, "leads": leads}
    d["sites"][w.a2]["emergency_number"] = "+17245550111"
    d["numbers"] = {n: {"site": w.a1, "open": {"user": "pastor"}} for n in ("+17245550100", SECOND)} | {"+17245550111": {"site": w.a2, "open": {"user": "annex"}}}
    return d


@pytest.fixture()
def two(alerting, engine_db):
    """Cedar Works, whose main office has a second way out through Telnyx; the annex has none."""
    o = alerting
    from app.models import PbxInstance, PhoneSystemVersion
    with SystemSession() as s:
        s.execute(update(PhoneSystemVersion).where(PhoneSystemVersion.phone_system_id == o.a.id).values(document=with_second(o.world)))
        s.execute(update(PbxInstance).where(PbxInstance.id == o.i1.id).values(own_gateways={"htc": HTC, "telnyx": TELNYX}))
        s.commit()
    o.i1.own_gateways = {"htc": HTC, "telnyx": TELNYX}
    o.owner = engine_db[0]
    o.i1.fake.lives["cedar.vox.test"] = live(*everyone_a(), gateways=GATEWAYS)
    o.i1.fake.answer = status(gateways=GATEWAYS)
    return o


def legs(call, profile, ext="101", dest="911", created=20):
    a, b = emergency_legs(call, ext, dest, epoch(created))[:2]
    return [{**a, "profile": "internal"}, {**b, "direction": "outbound", "profile": profile}]


def went(o, to, ext="101", dest="911", start=20, end=50, **kw):
    record(o.owner, o.a, ext, dest, start, end, **kw)
    from sqlalchemy import text
    with o.owner.begin() as c:
        c.execute(text("update v_xml_cdr set last_app = 'bridge', last_arg = :a where start_epoch = :s and last_arg is null"),
                  {"a": f"sofia/gateway/{to}/{dest[-3:]}", "s": epoch(start)})


def staff(o):
    return [(s, b) for to, s, b in flush(o) if to == "ops@photon.test"]


def test_a_call_seen_on_its_second_way_is_told_to_staff_at_once_and_says_how_it_ended(two):
    o, call = two, str(uuid.uuid4())

    def script(s):
        on = legs(call, "htc") if s == 30 else legs(call, "external") if 45 <= s < 90 else []
        o.i1.fake.lives["cedar.vox.test"] = live(*everyone_a(), channels=on, gateways=GATEWAYS)
    o.run(0, 30, script)
    assert problems(kind="emergency_second_way") == [] and "way" not in problems(kind="emergency_call")[0].data
    flush(o)                                                                   # (the 911 call's own email, as for every one)
    o.run(45, 45, script)
    [p] = problems(kind="emergency_second_way")
    assert (p.audience, p.whose, p.severity, p.subject, str(p.tenant_id), str(p.site_id), p.opened_at) == ("staff", "carrier", "error", f"second:{call}", o.world.a, o.world.a1, at(45))
    assert p.words == ("911 was called from Pat Pastor (101) at Main office, and Hickory Telephone did not take the call. It went out the second way, through Telnyx; whether it is "
                       "answered shows when it ends. Find out what is wrong with Hickory Telephone now: until then 911 there depends on Telnyx alone.")
    [(subject, body)] = staff(o)                                                # within the same pass
    assert subject == "PhotonVox (staff): Cedar Works: a carrier did not take a 911 call" and "through Telnyx" in body
    [c] = problems(kind="emergency_call")
    assert c.data["way"] == "second" and c.words == ("911 was called from Pat Pastor (101) at Main office. The first carrier did not take the call, so it went out the second way.")
    o.run(60, 75, script)
    went(o, TELNYX, end=88, uid=call)
    o.run(90, 200, script)
    [p] = problems(kind="emergency_second_way")
    assert "It went out the second way, through Telnyx, and was answered." in p.words and p.data["result"] == "answered"
    [c] = problems(kind="emergency_call", open_only=False)
    assert c.words == "911 was called from Pat Pastor (101) at Main office. The first carrier did not take the call; it went out the second way and was answered."
    assert staff(o) == []                                                       # told once
    o.run(3600, 3700, script)
    assert problems(kind="emergency_second_way") == [] and problems(kind="emergency_second_way", open_only=False)[0].close_reason == "call ended"
    o.run(3715, 4300, script)
    assert staff(o) == [] and len(problems(kind="emergency_second_way", open_only=False)) == 1        # no "back to normal", and never opened again


def test_a_call_neither_carrier_took_is_said_in_true_words_and_told_once_more(two):
    o, call = two, str(uuid.uuid4())
    o.i1.fake.lives["cedar.vox.test"] = live(*everyone_a(), channels=legs(call, "external"), gateways=GATEWAYS)
    o.run(30, 30)
    flush(o)
    o.i1.fake.lives["cedar.vox.test"] = live(*everyone_a(), gateways=GATEWAYS)
    went(o, TELNYX, uid=call, billsec=0, cause="NORMAL_TEMPORARY_FAILURE")
    o.run(45, 105)
    p = next(p for p in problems(kind="emergency_second_way") if p.subject == f"neither:{call}")
    assert p.words == ("911 was called from Pat Pastor (101) at Main office, and neither Hickory Telephone nor Telnyx took the call: nobody answered it. Call there now. Until this is "
                       "put right, 911 from there may not go through: tell them to use a cell phone.")
    [(_s, body)] = staff(o)
    assert "neither Hickory Telephone nor Telnyx took the call" in body
    [c] = problems(kind="emergency_call", open_only=False)
    assert c.words == "911 was called from Pat Pastor (101) at Main office. Neither the first carrier nor the second took the call: nobody answered it."


def test_a_call_found_only_in_its_record_is_told_with_its_end(two):
    o = two
    o.run(0, 0)
    went(o, TELNYX, ext="101", start=5, end=9, billsec=0, cause="ORIGINATOR_CANCEL")
    went(o, TELNYX, ext="102", start=6, end=9, dest="933")
    went(o, HTC, ext="103", start=7, end=9)
    went(o, HTC, ext="200", start=8, end=9, billsec=0, cause="NORMAL_TEMPORARY_FAILURE")          # the annex: it has one way, and nothing new is said of it
    o.run(60, 75)
    found = {p.data["extension"]: p.words for p in problems(kind="emergency_second_way")}
    assert set(found) == {"101", "102"}
    assert "The caller hung up before Telnyx answered: check on them." in found["101"] and found["102"].endswith("depends on Telnyx alone. (933 is the 911 address check.)")
    calls = {p.data["extension"]: p.words for p in problems(kind="emergency_call", open_only=False)}
    assert calls["101"].endswith("The first carrier did not take the call. The caller hung up before anybody answered the second way.")
    assert calls["103"].endswith("The call was answered.") and calls["200"].endswith("The call did not connect.")
    told = [b for _s, b in staff(o)]
    assert any("933 was called" in b for b in told)                              # a 933 that a carrier did not take is staff's news too


def test_with_the_order_turned_around_the_second_is_the_other_one(two):
    o = two
    from app.models import PhoneSystemVersion
    with SystemSession() as s:
        s.execute(update(PhoneSystemVersion).values(document=with_second(o.world, leads=True)))
        s.commit()
    o.mon.docs.clear()
    o.run(0, 0)
    went(o, TELNYX, ext="102", start=5, end=9)
    went(o, HTC, ext="101", start=6, end=9)
    o.run(60, 60)
    [p] = problems(kind="emergency_second_way")
    assert p.data["extension"] == "101" and "Telnyx did not take the call. It went out the second way, through Hickory Telephone" in p.words


def test_a_call_is_judged_by_the_order_that_held_when_it_began(two):
    """The evening a second way is set up, and the day before a number moves: 933 through the first carrier, the order turned around, published, 933 again.
    The first call went where it should have, and no email may say that a carrier did not take it."""
    o = two
    from app.models import PhoneSystem, PhoneSystemVersion

    def publish(number, when, leads):
        with SystemSession() as s:
            s.execute(update(PhoneSystemVersion).where(PhoneSystemVersion.phone_system_id == o.a.id).values(state="superseded"))
            s.add(PhoneSystemVersion(tenant_id=o.a.tenant_id, phone_system_id=o.a.id, number=number, state="ready", published_at=at(when), document=with_second(o.world, leads=leads)))
            s.execute(update(PhoneSystem).where(PhoneSystem.id == o.a.id).values(published_version=number))
            s.commit()
    o.run(0, 0)
    went(o, HTC, ext="101", start=5, end=9, dest="933")                          # HTC first, and it took the call
    publish(2, 20, True)
    went(o, TELNYX, ext="102", start=25, end=29, dest="933")                     # Telnyx first now, and it took the call
    o.run(60, 75)
    assert problems(kind="emergency_second_way") == []
    assert all("way" not in p.data and "The call was answered." in p.words for p in problems(kind="emergency_call", open_only=False))
    went(o, HTC, ext="103", start=80, end=84)                                    # and this one Telnyx did not take
    o.i1.fake.lives["cedar.vox.test"] = live(*everyone_a(), channels=legs("c9", "htc", created=10), gateways=GATEWAYS)       # still up, from before the change
    o.run(90, 130)
    [p] = problems(kind="emergency_second_way")
    assert p.data["extension"] == "103" and "Telnyx did not take the call. It went out the second way, through Hickory Telephone" in p.words
    publish(3, 140, False)                                                        # turned back: what was told stays told, and nothing new is
    o.run(150, 200)
    assert [p.data["extension"] for p in problems(kind="emergency_second_way")] == ["103"]


def test_two_gateways_on_one_profile_are_told_apart_by_the_record_only(two):
    o = two
    same = [{**g, "profile": "external"} for g in GATEWAYS]
    o.i1.fake.lives["cedar.vox.test"] = live(*everyone_a(), channels=legs("c1", "external"), gateways=same)
    o.run(30, 30)
    assert problems(kind="emergency_second_way") == [] and problems(kind="emergency_call")[0].words == "911 was called from Pat Pastor (101) at Main office."


def test_the_first_carrier_down_is_told_only_for_the_phones_with_no_way_left(two):
    o = two
    down = [{**GATEWAYS[0], "reach": "down", "checked_by": "probe"}, GATEWAYS[1]]
    o.i1.fake.lives["cedar.vox.test"] = live(*everyone_a(), gateways=down)
    o.run(0, 30)
    [p] = problems(kind="emergency_route_down")
    assert p.words == ("911 calls from Annex will not go through right now: Photon's emergency carrier line is down. Photon is on it. Use a mobile phone for 911 there until this clears.")
    o.i1.fake.lives["cedar.vox.test"] = live(*everyone_a(), gateways=[down[0], {**GATEWAYS[1], "status": "DOWN"}])
    o.run(45, 75)
    [p] = problems(kind="emergency_route_down")
    assert p.words == collector.rules.EMERGENCY_WORDS                             # both down: everybody's
    [t] = [p for p in problems(kind="upstream_down") if p.subject.endswith(":telnyx")]
    assert t.words == "The carrier gateway telnyx is down (NOREG). 911's second way out goes through it at 1 organization."


def test_a_lost_registration_of_the_second_way_is_told_like_the_firsts(two):
    o = two
    registered(o.world, number=SECOND)
    o.run(0, 30)
    assert problems(kind="e911_lost") == []
    with SystemSession() as s:
        s.execute(update(HeldNumber).where(HeldNumber.number == SECOND).values(e911_status="failed"))
        s.commit()
    o.run(45, 75)
    [p] = problems(kind="e911_lost")
    assert p.words == (f"Cedar Works: {SECOND} is no longer registered for 911 (Telnyx does not show it registered), and it is the second way out for 911 in a published phone "
                       "system: should the first carrier not take a 911 call, the 911 center would not see the right address.")
    with SystemSession() as s:                                                    # the site's address changed in place: the same
        s.execute(update(HeldNumber).where(HeldNumber.number == SECOND).values(e911_status="registered"))
        s.execute(update(EmergencyLocation).values(address={**STREET, "street": "1 Other Street"}))
        s.commit()
    o.run(90, 160)
    assert "its site's 911 address changed after it was registered" in problems(kind="e911_lost")[0].words


def test_a_phone_system_without_one_is_read_as_before(alerting, engine_db):
    """The call records' two extra columns are asked for only where some phone has a second way: an engine whose login may not read them is not asked."""
    from sqlalchemy import text
    o = alerting
    with engine_db[0].begin() as c:
        c.execute(text("alter table v_xml_cdr rename column last_arg to last_arg_gone"))
    try:
        record(engine_db[0], o.a, "102", "911", 5, 9)
        o.run(0, 60)
        assert [p.words for p in problems(kind="emergency_call", open_only=False)] == ["911 was called from Olive Office (102) at Main office. The call was answered."]
    finally:
        with engine_db[0].begin() as c:
            c.execute(text("alter table v_xml_cdr rename column last_arg_gone to last_arg"))
