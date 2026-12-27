"""The worker and the open transfers (app/carrier/sweep.py `_transfers`, app/carrier/ports.py `read`), and what staff are told (app/monitor/outbox.py `_transfers`; docs/PORTING.md): when each is
read, how a number arrives (only one that is on Photon's account, in service and on our connection), what becomes of a canceled one, and the three alerts."""
from __future__ import annotations

import logging
import uuid
from datetime import timedelta

import pytest
from sqlalchemy import select, update

from app.carrier import ports, service, sweep
from app.config import settings
from app.db import SystemSession
from app.models import HeldNumber, MonitorProblem, PbxInstance, PhoneSystem, PhoneSystemVersion, PortRequest, utcnow
from app.monitor import outbox as outbox_mod
from tests.api.conftest import auth
from tests.api.test_alerts_sweep import alerting, flush  # noqa: F401
from tests.api.test_monitor_collector import at, counted, engine_db, office, rig  # noqa: F401
from tests.api.transfers import A, B, OTHER_AREA, STREET, again, api, audits, begin, cancel, confirms, held, look, numbers, on, orders, row, sent, submit, work  # noqa: F401 - fixtures
from tests.fake_telnyx import CONNECTION_ID, next_weekday


def ported(on, *numbers, day=None):
    for n in numbers:
        on.port_becomes(n, "ported", day=day or utcnow() - timedelta(minutes=20))


def puts(on):
    return [c for c in on.calls if c["method"] == "PATCH" and c["path"].startswith("/phone_numbers/")]


# ---- arriving ----

def test_a_number_is_ours_only_when_it_was_found_on_the_account_and_is_on_our_connection(client, world, on, caplog):
    t = sent(client, world)
    on.port_becomes(A, "activation-in-progress", day=utcnow())
    assert again(client, t)["state"] == "moving"
    on.put_number(A)                                                         # there, but Telnyx does not say yet that it moved
    assert again(client, t)["state"] == "moving" and held(A).state == "porting"
    ported(on, A)
    on.numbers[A]["connection_id"] = ""                                      # moved, and on no connection
    work(utcnow() + timedelta(minutes=3))
    h = held(A)
    assert (h.state, h.provider_ref, h.state_detail, h.e911_status, str(h.tenant_id)) == ("active", on.numbers[A]["id"], "", "none", world.a) and on.numbers[A]["connection_id"] == CONNECTION_ID
    r = look(client, t)                                                      # the order says ported, and the other number is not on the account yet
    assert held(B).state == "porting" and r["state"] == "moving" and {n["number"]: n["state"] for n in r["numbers"]} == {A: "done", B: "moving"} and row(t).closed_at is None
    [a] = audits("number.ported_in")
    assert (a.target_id, a.actor_label, str(a.tenant_id), a.detail) == (A, "PhotonVox", world.a, {"provider": "telnyx", "transfer": t["id"]})
    assert client.get(f"/tenants/{world.a}/transfers", headers=auth("a-owner")).json()[0]["state"] in ("done", "moving")
    on.put_number(B)
    writes = len(puts(on))
    work(utcnow() + timedelta(minutes=6))
    r = look(client, t)
    assert held(B).state == "active" and r["state"] == "done" and row(t).closed_at and len(puts(on)) == writes          # B was on our connection already
    assert row(t).account_number_sealed == row(t).pin_sealed == "" and len(audits("number.ported_in")) == 2
    n = len(on.calls)
    work(utcnow() + timedelta(hours=9))
    assert not [c for c in on.calls[n:] if "porting" in c["path"]]                                                       # over: read no more


@pytest.mark.parametrize("status", ["port-pending", "requirement-info-pending", "emergency-only", ""])
def test_a_number_that_is_on_the_account_but_not_in_service_is_not_here(client, world, on, status):
    t = sent(client, world, A)
    ported(on, A)
    on.put_number(A)["status"] = status
    assert again(client, t)["state"] == "moving" and held(A).state == "porting" and audits("number.ported_in") == []


def test_a_connection_that_telnyx_does_not_set_leaves_the_number_porting(client, world, on):
    t = sent(client, world, A)
    ported(on, A)
    n = on.put_number(A, connection_id="999")
    first = on._route
    on._route = lambda method, path, q, body: (200, {"data": {}}) if (method, path) == ("PATCH", f"/phone_numbers/{n['id']}") else first(method, path, q, body)
    assert again(client, t)["state"] == "moving" and held(A).state == "porting"
    on._route = first
    assert again(client, t)["state"] == "done" and held(A).state == "active"


def test_a_telnyx_that_stops_answering_halfway_keeps_what_arrived_and_goes_on_later(client, world, on):
    t = sent(client, world)
    ported(on, A, B)
    on.put_number(A)
    on.put_number(B)
    seen = []
    first = on._route

    def once(method, path, q, body):
        if (method, path) == ("GET", "/phone_numbers"):
            seen.append(q["filter[phone_number]"])
            if len(seen) == 2:
                return 500, {}
        return first(method, path, q, body)
    on._route = once
    work(utcnow() + timedelta(minutes=16))
    assert held(A).state == "active" and held(B).state == "porting" and look(client, t)["state"] == "moving"
    work(utcnow() + timedelta(minutes=19))                                   # the pause after an outage
    assert held(B).state == "porting"
    work(utcnow() + timedelta(minutes=22))
    assert held(B).state == "active" and look(client, t)["state"] == "done"


def test_a_number_whose_stock_row_is_gone_gets_it_back_when_it_arrives(client, world, on):
    t = sent(client, world, A)
    with SystemSession() as s:
        s.delete(s.get(HeldNumber, A))
        s.commit()
    ported(on, A)
    on.put_number(A)
    assert again(client, t)["state"] == "done"
    assert (held(A).state, held(A).carrier, str(held(A).tenant_id)) == ("active", "telnyx", world.a)


def test_one_order_moves_the_other_is_canceled_and_the_transfer_is_done(client, world, on):
    on.by_area = True
    t = sent(client, world, A, OTHER_AREA)
    on.port_becomes(OTHER_AREA, "cancelled")
    r = again(client, t)
    assert r["state"] == "waiting" and held(OTHER_AREA) is None and held(A).state == "porting"
    ported(on, A)
    on.put_number(A)
    r = again(client, t)
    assert r["state"] == "done" and {n["number"]: n["state"] for n in r["numbers"]} == {A: "done", OTHER_AREA: "canceled"}


# ---- canceled, and the phone system still names it ----

@pytest.fixture()
def published(client, world):
    """Cedar Works with a published phone system that names no number of a transfer; `name` puts some into it."""
    with SystemSession() as s:
        i = PbxInstance(name="colo-a", hostname="vox-a", database_url_sealed="x", own_gateways={"telnyx": str(uuid.uuid4())})
        s.add(i)
        s.flush()
        ps = PhoneSystem(tenant_id=uuid.UUID(world.a), instance_id=i.id, domain_name="cedar.test", domain_uuid=uuid.uuid4(), draft={"version": 1}, published_version=1, status="ready")
        s.add(ps)
        s.flush()
        s.add(PhoneSystemVersion(phone_system_id=ps.id, tenant_id=ps.tenant_id, number=1, document={"version": 1}, state="ready"))
        s.commit()

    def name(*numbers, live=True, draft=True):
        doc = {"version": 1, "numbers": {n: {"site": world.a1, "open": {"hangup": True}} for n in numbers}}
        with SystemSession() as s:
            if live:
                s.execute(update(PhoneSystemVersion).values(document=doc))
            if draft:
                s.execute(update(PhoneSystem).values(draft=doc))
            s.commit()
    return name


@pytest.mark.parametrize("live, draft", [(True, False), (False, True)])
def test_a_canceled_number_that_the_phone_system_names_stays_as_failed_with_what_to_do(client, world, on, published, live, draft):
    t = sent(client, world)
    published(A, live=live, draft=draft)
    on.port_becomes(A, "cancelled")
    assert again(client, t)["state"] == "canceled" and held(B) is None
    h = held(A)
    assert (h.state, h.state_detail) == ("failed", "The transfer was canceled. Take the number out of the phone system, then remove it here.")
    assert sorted(a.detail["named"] for a in audits("number.transfer_canceled")) == [False, True]
    d = client.delete(f"/platform/numbers/{A}?confirm=%2B{A[1:]}", headers=auth("staff"))
    assert d.status_code == 409 and d.json()["detail"]["code"] == "assigned"
    # asked for again for the same organization: the row it left is the one that is used; for another, it is held
    assert api(client, "post", json={"tenant_id": world.b, "numbers": [A]}).json()["detail"]["numbers"][0]["reason"] == "Photon holds this number already."
    assert api(client, "post", "/check", json={"numbers": [A]}).json()[0]["portable"] is True
    on.fail_next("POST /porting_orders", status=422, detail="no")
    assert api(client, "post", json={"tenant_id": world.a, "numbers": [A]}).status_code == 502 and held(A).state == "failed" and held(A).state_detail == h.state_detail
    assert begin(client, world, A)["state"] == "draft" and held(A).state == "porting" and held(A).state_detail == ""


def test_a_failed_number_of_an_order_is_not_free_for_a_transfer(client, world, on):
    with SystemSession() as s:
        s.add(HeldNumber(number=A, tenant_id=uuid.UUID(world.a), carrier="telnyx", state="failed"))
        s.commit()
    assert api(client, "post", json={"tenant_id": world.a, "numbers": [A]}).status_code == 422


def test_a_canceled_transfer_leaves_a_number_that_is_not_on_its_way_alone(client, world, on):
    t = sent(client, world, A)
    with SystemSession() as s:
        s.get(HeldNumber, A).state = "active"
        s.commit()
    on.port_becomes(A, "cancelled")
    assert again(client, t)["state"] == "canceled" and held(A).state == "active"


# ---- when each is read ----

def reads(on):
    return len([c for c in on.calls if (c["method"], c["path"]) == ("GET", "/porting_orders")])


def test_open_transfers_are_read_every_quarter_of_an_hour_and_every_two_minutes_around_the_move(client, world, on):
    t = sent(client, world)
    t0 = row(t).checked_at
    n = reads(on)

    def pass_at(delta):
        before = reads(on)
        work(t0 + delta)
        return reads(on) - before
    assert pass_at(timedelta(minutes=14)) == 0 and reads(on) == n
    day = t0 + timedelta(hours=10)
    on.port_becomes(A, "foc-date-confirmed", day=day)
    assert pass_at(timedelta(minutes=15)) == 1 and row(t).state == "confirmed"
    assert pass_at(timedelta(minutes=29)) == 0 and pass_at(timedelta(minutes=30)) == 1
    assert pass_at(timedelta(hours=8, minutes=58)) == 1 and pass_at(timedelta(hours=8, minutes=59, seconds=58)) == 0        # not yet an hour before
    assert pass_at(timedelta(hours=9)) == 1 and pass_at(timedelta(hours=9, minutes=1)) == 0 and pass_at(timedelta(hours=9, minutes=2)) == 1
    ported(on, A, day=day)
    assert pass_at(timedelta(hours=11)) == 1 and pass_at(timedelta(hours=11, minutes=2)) == 1                               # moved, and not here yet
    assert pass_at(timedelta(hours=34)) == 1 and pass_at(timedelta(hours=34, minutes=2)) == 0                               # a day later: like any other
    assert confirms(on) == [c for c in confirms(on)][:1]


def test_the_worker_goes_on_reading_them_when_the_page_is_switched_off(client, world, on, monkeypatch):
    t = sent(client, world, A)
    monkeypatch.setattr(settings, "number_transfers", False)
    ported(on, A)
    on.put_number(A)
    assert work(utcnow() + timedelta(minutes=16)) == 1 and held(A).state == "active" and row(t).state == "done"


def test_numbers_go_first_and_an_outage_or_a_refused_key_stops_the_pass(client, world, on, caplog):
    t, other = sent(client, world, A), sent(client, world, B)
    t0 = utcnow() + timedelta(minutes=16)
    on.fail_next("GET /porting_orders", status=503)
    assert work(t0) == 0 and reads_after(on, lambda: work(t0 + timedelta(minutes=4))) == 0                                   # one call, then five minutes of silence
    on.fail_next("GET /porting_orders", status=401, code="10009")
    n = reads(on)
    work(t0 + timedelta(minutes=6))
    assert reads(on) == n + 1
    with SystemSession() as s:
        assert service.connection(s).last_error.startswith("Telnyx refused PhotonVox's key")
    work(t0 + timedelta(minutes=7))
    assert reads(on) == n + 1                                                                                                # while the key is refused: nothing but the probe
    on.balance = {"balance": "50.00", "available_credit": "50.00", "currency": "USD"}
    work(t0 + timedelta(minutes=12))
    assert reads(on) == n + 3 and row(t).checked_at == row(other).checked_at
    on.fail_next("GET /balance", status=503)                                                                                 # the balance, asked first, says that Telnyx is down
    assert reads_after(on, lambda: work(t0 + timedelta(hours=3))) == 0


def reads_after(on, what):
    n = reads(on)
    what()
    return reads(on) - n


def test_a_refusal_about_one_transfer_waits_its_turn_and_is_told_on_its_page(client, world, on, caplog):
    t, other = sent(client, world, A), sent(client, world, B)
    t0 = utcnow() + timedelta(minutes=16)
    on.fail_next("GET /porting_orders", status=422, detail="not you")
    work(t0)
    errors = {look(client, x)["error"] for x in (t, other)}
    assert errors == {"", ports.UNREAD + "Telnyx refused it: not you"} and row(t).checked_at == row(other).checked_at == t0
    assert "transfer" in caplog.text and "carrier_error" in caplog.text
    work(t0 + timedelta(minutes=15))
    assert look(client, t)["error"] == look(client, other)["error"] == ""


def test_out_of_time_busy_or_a_bug_in_one_never_stop_the_worker(client, world, on, caplog, monkeypatch):
    t, other = sent(client, world, A), sent(client, world, B)
    t0 = utcnow() + timedelta(minutes=16)
    ticks = iter([0.0, 0.0, 0.0, 100.0, 100.0, 100.0])                     # the second transfer's turn is after the pass's time
    with SystemSession() as s:
        sweep.run(s, now=t0, clock=lambda: next(ticks, 100.0))
    assert [row(t).checked_at == t0, row(other).checked_at == t0].count(True) <= 1 and "out_of_time" in caplog.text
    with SystemSession() as s:
        s.execute(update(PortRequest).where(PortRequest.id == uuid.UUID(t["id"])).values(busy_until=t0 + timedelta(hours=2)))
        s.commit()
    first = ports.look

    def busy(s, conn, client_, rid, now):
        raise service.CarrierError(409, "busy", "x")
    monkeypatch.setattr(ports, "look", busy)
    work(t0 + timedelta(minutes=20))

    def bug(*_a):
        raise KeyError("Example Bakery LLC")
    monkeypatch.setattr(ports, "look", bug)
    work(t0 + timedelta(minutes=20))
    assert "KeyError" in caplog.text and "Example Bakery" not in caplog.text
    monkeypatch.setattr(ports, "look", first)
    work(t0 + timedelta(minutes=20))
    assert row(other).checked_at == t0 + timedelta(minutes=20) and row(t).checked_at != t0 + timedelta(minutes=20)          # (staff are working on the first)


# ---- the alerts ----

@pytest.fixture()
def staffs_problems(monkeypatch):
    """The monitor's look at the transfers at a given time -> the open problems, by kind."""
    o = outbox_mod.Outbox()

    def look_(now):
        o._transfers(now)
        with SystemSession() as s:
            return {p.kind: p for p in s.execute(select(MonitorProblem).where(MonitorProblem.closed_at.is_(None), MonitorProblem.cleared_at.is_(None))).scalars()}
    return look_


def test_a_refusal_is_an_alert_until_it_is_corrected(client, world, on, staffs_problems):
    t = sent(client, world)
    now = utcnow()
    assert staffs_problems(now) == {}
    on.port_becomes(A, "exception", [on.detail("ENTITY_NAME_MISMATCH", "The name does not match.", ("end_user.admin.entity_name",))])
    again(client, t)
    p = staffs_problems(now)["port_attention"]
    assert p.words == "Cedar Works: the transfer of 2 numbers needs attention: The name does not match. See Platform, Transfers. If nobody corrects it within 14 days, Telnyx ends it."
    assert (p.subject, p.audience, p.whose, p.severity, str(p.tenant_id), p.data) == (f"transfer:{t['id']}", "staff", "carrier", "warning", world.a, {"transfer": t["id"]})
    assert staffs_problems(now + timedelta(minutes=5)).keys() == {"port_attention"}                                          # one problem, not one a minute
    assert submit(client, t).status_code == 200
    assert staffs_problems(now + timedelta(minutes=6)) == {}
    on.port_becomes(A, "unheard-of")
    again(client, t)
    assert "needs attention: Telnyx shows a state PhotonVox doesn't know. See" in staffs_problems(now + timedelta(minutes=7))["port_attention"].words


def test_a_transfer_that_telnyx_ends_is_an_alert_and_one_that_we_cancel_is_not(client, world, on, staffs_problems):
    t, ours = sent(client, world, A), sent(client, world, B)
    on.port_becomes(A, "cancelled")
    again(client, t)
    cancel(client, ours)
    on.port_becomes(B, "cancelled")
    again(client, ours)
    now = utcnow()
    p = staffs_problems(now)
    assert list(p) == ["port_attention"] and p["port_attention"].words == ("Cedar Works: the transfer of 1 number was ended at Telnyx, and nobody here canceled it. The numbers stay with the "
                                                                          "old provider. See Platform, Transfers.")
    assert staffs_problems(now + timedelta(days=4)) == {}
    with SystemSession() as s:
        assert s.execute(select(MonitorProblem.close_reason)).scalar_one() == "transfer over"                                 # and no "back to normal" about it


def test_three_days_before_the_day_a_number_that_would_ring_nobody_is_an_alert_until_it_rings(client, world, on, published, staffs_problems):
    t = sent(client, world)
    day = next_weekday(6)
    on.port_becomes(A, "foc-date-confirmed", day=day)
    r = again(client, t)
    assert next(c for c in r["checklist"] if c["key"] == "rings") == {"key": "rings", "ok": False, "text": "(724) 555-0142 and 1 more aren't in the published phone system: calls to them would reach "
                                                                      "nobody.", "link": "numbers"}
    assert staffs_problems(day - timedelta(days=3, seconds=1)) == {}
    when = f"{day.astimezone(ports.rules.EASTERN):%A, %B} {day.day}"
    p = staffs_problems(day - timedelta(days=3))["port_not_ready"]
    assert p.words == (f"Cedar Works: 2 numbers move on {when}, and (724) 555-0142 and 1 more are not in the published phone system. Calls to them would reach nobody. Put them into the "
                       "phone system and publish.") and p.since == day - timedelta(days=3)
    published(A, B, live=False)                                                                                               # in the draft: that rings nobody yet
    assert "port_not_ready" in staffs_problems(day - timedelta(days=2))
    published(A)
    assert staffs_problems(day - timedelta(days=2))["port_not_ready"].words.endswith("(724) 555-0143 is not in the published phone system. Calls to it would reach nobody. Put it into the phone "
                                                                                     "system and publish.")
    published(A, B)
    assert staffs_problems(day - timedelta(days=1)) == {} and look(client, t)["checklist"][0]["ok"] is True
    with SystemSession() as s:
        s.execute(update(PbxInstance).values(own_gateways={}))
        s.commit()
    assert staffs_problems(day - timedelta(days=1))["port_not_ready"].words == (f"Cedar Works: 2 numbers move on {when}, and the engine has no Telnyx gateway. Calls to them would reach nobody "
                                                                                "(docs/TELNYX.md, Going live).")
    assert look(client, t)["checklist"][1] == {"key": "gateway", "ok": False, "text": "The engine has no Telnyx gateway yet, so calls from Telnyx would reach nobody.", "link": "upstreams"}


def test_a_number_that_moved_and_rings_nobody_is_still_an_alert_unless_it_is_somebody_elses_by_now(client, world, on, published, staffs_problems):
    t = sent(client, world, A)
    ported(on, A)
    on.put_number(A)
    assert again(client, t)["state"] == "done"
    p = staffs_problems(utcnow())
    assert list(p) == ["port_not_ready"] and "1 number was to move on" in p["port_not_ready"].words
    with SystemSession() as s:
        s.get(HeldNumber, A).tenant_id = uuid.UUID(world.b)
        s.commit()
    assert staffs_problems(utcnow()) == {}


def test_a_day_that_telnyx_confirms_without_naming_it_is_watched_and_never_shown(client, world, on, staffs_problems):
    t = sent(client, world, A)
    wished = row(t).day_wished
    on.port_becomes(A, "foc-date-confirmed")
    r = again(client, t)
    assert (r["state"], r["day"]["confirmed"], r["orders"][0]["confirmed"]) == ("confirmed", None, None)
    assert client.get(f"/tenants/{world.a}/transfers", headers=auth("a-owner")).json()[0]["day"] is None
    assert staffs_problems(wished - timedelta(days=3, seconds=1)) == {} and "1 number moves on" in staffs_problems(wished - timedelta(days=3))["port_not_ready"].words
    assert "port_late" in staffs_problems(wished + timedelta(hours=2))


def test_a_bug_about_a_transfer_never_keeps_back_the_other_alerts(alerting, caplog, monkeypatch):
    from tests.api.test_carrier_alerts import registered, set_number
    o = alerting
    monkeypatch.setattr(outbox_mod.Outbox, "_transfer", staticmethod(lambda *_a: 1 / 0))
    with SystemSession() as s:
        s.add(PortRequest(tenant_id=uuid.UUID(o.world.a), note="Example Bakery LLC"))
        s.commit()
    registered(o.world)
    set_number(e911_status="failed")
    o.run(0, 60)
    assert [x[1] for x in flush(o)] == ["PhotonVox (staff): Cedar Works: a number's 911 registration is lost"]
    assert "alerts: the transfers: ZeroDivisionError" in caplog.text


def test_two_hours_after_the_day_a_number_that_is_not_here_is_an_alert(client, world, on, published, staffs_problems):
    published(A, B)
    t = sent(client, world)
    day = utcnow() - timedelta(minutes=90)
    ported(on, A, day=day)
    on.put_number(A)
    again(client, t)
    assert staffs_problems(day + timedelta(hours=2, seconds=-1)) == {}
    p = staffs_problems(day + timedelta(hours=2))["port_late"]
    assert p.words.startswith("Cedar Works: (724) 555-0143 should have moved on ") and p.words.endswith("and Photon's Telnyx account doesn't have it in service yet. Call it from outside, and ask "
                                                                                                        "Telnyx's porting team.")
    on.put_number(B)
    again(client, t)
    assert staffs_problems(day + timedelta(hours=2, minutes=5)) == {}


def test_two_that_are_late(client, world, on, published, staffs_problems):
    published(A, B)
    t = sent(client, world)
    ported(on, A, day=utcnow() - timedelta(hours=3))
    again(client, t)
    assert "(724) 555-0142 and 1 more should have moved on" in (w := staffs_problems(utcnow())["port_late"].words) and "doesn't have them in service yet. Call one from outside" in w


def test_the_alert_is_one_email_to_photons_own_address_and_none_to_the_customer(alerting):
    """Through the alerts' own sweep and outbox, like Telnyx's other alerts."""
    from app.models import PortNumber, PortOrder
    o = alerting
    rid, oid = uuid.uuid4(), uuid.uuid4()
    with SystemSession() as s:
        s.add(PortRequest(id=rid, tenant_id=uuid.UUID(o.world.a), state="attention", holder={"name": "Example Bakery LLC", "address": {"street": STREET}}, submitted_at=at(-60)))
        s.add(PortOrder(id=oid, request_id=rid, ref="r", status="exception", problem_since=at(-30), problems=[{"code": "OTHER", "text": "Ask the old provider.", "fixes": [], "paper": None}]))
        s.add(PortNumber(request_id=rid, order_id=oid, number=A, state="attention"))
        s.commit()
    o.run(0, 60)
    [(to, subject, body)] = flush(o)
    assert (to, subject) == ("ops@photon.test", "PhotonVox (staff): Cedar Works: a transfer of numbers needs attention")
    assert "the transfer of 1 number needs attention: Ask the old provider." in body and "Example" not in body and STREET not in body
    o.run(75, 900)
    assert flush(o) == []
    with SystemSession() as s:
        s.execute(update(PortRequest).values(state="waiting"))
        s.commit()
    o.run(915, 1400)
    assert [x[1] for x in flush(o)] == ["PhotonVox (staff): Cedar Works: back to normal"]


def test_nothing_is_written_while_there_is_no_transfer(client, world, connected, staffs_problems):
    assert staffs_problems(utcnow()) == {} and work(utcnow()) == 0 and connected.calls == []
