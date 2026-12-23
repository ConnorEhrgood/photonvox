"""The worker's carrier sweep (app/carrier/sweep.py; docs/TELNYX.md): an order or a 911 registration left waiting is read back and settled, a registered number is
read again once an hour, 30 minutes without progress is a failure with words, at most 50 a pass, and a Telnyx outage changes nothing. It never writes to Telnyx."""
import itertools
import logging
from datetime import timedelta

import pytest
from sqlalchemy import select

from app import worker
from app.carrier import service, sweep
from app.db import SystemSession
from app.models import AuditLog, CarrierConnection, HeldNumber, utcnow
from tests.api.test_carrier_numbers import make_location, make_number, register
from tests.api.conftest import auth

N, N2 = "+17243504845", "+17243504846"


def run(factory=None, now=None):
    with SystemSession() as s:
        return sweep.run(s, factory=factory, now=now)


def row(number=N):
    with SystemSession() as s:
        return s.get(HeldNumber, number)


def audits(*actions):
    with SystemSession() as s:
        return [a for a in s.execute(select(AuditLog).order_by(AuditLog.id)).scalars() if a.action in actions]


def test_without_a_connection_or_a_waiting_number_it_does_nothing(client, world, telnyx):
    assert run() == 0
    make_number(telnyx, N, world.a)                              # a quiet number: nothing waits
    assert run() == 0 and telnyx.calls == []


@pytest.fixture()
def office(world, connected):
    loc = make_location(world)
    make_number(connected, N, world.a)
    return loc


def test_an_order_left_ordering_is_finished_when_telnyx_has_the_number(client, world, connected):
    connected.offer(N)
    connected.order_pending_reads = 4
    assert client.post("/platform/numbers/order", headers=auth("staff"), json={"number": N, "tenant_id": world.a, "expect_monthly_cents": 100, "expect_upfront_cents": 100}).status_code == 202
    writes = len(connected.writes)
    assert run() == 1
    n = row()
    assert (n.state, n.provider_ref) == ("active", connected.numbers[N]["id"]) and len(connected.writes) == writes          # it only reads
    assert [a.action for a in audits("number.ordered")] == ["number.ordered"] and audits("number.ordered")[0].actor_label == "PhotonVox"
    assert run() == 0


def test_an_order_telnyx_failed_is_failed_by_the_sweep(client, world, connected):
    connected.offer(N)
    connected.order_pending_reads = 4
    client.post("/platform/numbers/order", headers=auth("staff"), json={"number": N, "tenant_id": world.a, "expect_monthly_cents": 100, "expect_upfront_cents": 100})
    connected.order_outcome = "failure"
    assert run() == 1 and row().state == "failed" and row().tenant_id is None


def test_an_order_telnyx_finishes_after_it_was_given_up_on_is_found_within_a_day(client, world, connected):
    """December audit VOX-A-8: a failed row was read again only when it had an id, so a late number was billed and shown as failed."""
    connected.offer(N)
    connected.order_pending_reads = 10_000
    client.post("/platform/numbers/order", headers=auth("staff"), json={"number": N, "expect_monthly_cents": 100, "expect_upfront_cents": 100})
    t0 = utcnow()
    assert run(now=t0 + timedelta(minutes=31)) == 1 and row().state == "failed" and row().provider_ref == ""
    assert run(now=t0 + timedelta(minutes=32)) == 0 and row().state == "failed"                             # looked for once an hour, not every minute
    calls = len(connected.calls)
    assert run(now=t0 + timedelta(minutes=33)) == 0 and len(connected.calls) == calls
    connected.order_pending_reads = 0
    connected.put_number(N)                                                                                    # Telnyx finished it on its own side
    assert run(now=t0 + timedelta(hours=2)) == 1
    n = row()
    assert (n.state, n.state_detail, n.tenant_id, n.provider_ref) == ("active", "", None, connected.numbers[N]["id"])
    with SystemSession() as s:                                                                               # a day later nobody looks any more
        s.get(HeldNumber, N).state, s.get(HeldNumber, N).provider_ref = "failed", ""
        s.commit()
    calls = len(connected.calls)
    assert run(now=t0 + timedelta(hours=25)) == 0 and [c["path"] for c in connected.calls[calls:]] == ["/balance"]


def test_an_order_that_does_not_finish_in_half_an_hour_is_failed_in_words(client, world, connected):
    connected.offer(N)
    connected.order_pending_reads = 10_000
    client.post("/platform/numbers/order", headers=auth("staff"), json={"number": N, "expect_monthly_cents": 100, "expect_upfront_cents": 100})
    assert run(now=utcnow() + timedelta(minutes=29)) == 0 and row().state == "ordering"
    assert run(now=utcnow() + timedelta(minutes=31)) == 1
    assert (row().state, row().state_detail) == ("failed", "Telnyx did not finish in time; check in Telnyx.")


def test_a_registration_in_progress_becomes_registered_when_telnyx_says_active(client, world, office, connected):
    connected.async_emergency = True
    assert register(client, office).status_code == 202
    assert run() == 0 and row().e911_status == "provisioning"           # first read: still provisioning
    assert run() == 1 and row().e911_status == "registered"
    assert [a.action for a in audits("number.e911_registered")] == ["number.e911_registered"]


def test_a_registration_telnyx_fails_to_provision_is_failed(client, world, office, connected):
    connected.async_emergency, connected.emergency_outcome = True, "provisioning-failed"
    register(client, office)
    run()
    assert run() == 1 and row().e911_status == "failed" and [a.action for a in audits("number.e911_failed")] == ["number.e911_failed"]


def test_a_registration_that_does_not_finish_in_half_an_hour_is_failed_in_words(client, world, office, connected):
    connected.async_emergency, connected.emergency_reads_until_active = True, 10_000
    register(client, office)
    assert run(now=utcnow() + timedelta(minutes=10)) == 0 and row().e911_status == "provisioning"
    assert run(now=utcnow() + timedelta(minutes=31)) == 1
    assert (row().e911_status, row().e911_detail) == ("failed", "Telnyx did not finish in time; check in Telnyx.")


def test_a_registered_number_is_read_again_once_an_hour_and_a_lost_registration_is_noticed(client, world, office, connected):
    register(client, office)
    calls = len(connected.calls)
    assert run() == 0 and len(connected.calls) == calls                 # read a moment ago: not again yet
    connected.numbers[N].update(emergency_enabled=False, emergency_status="disabled", emergency_address_id="")
    assert run(now=utcnow() + timedelta(minutes=61)) == 1
    assert row().e911_status == "failed" and [a.action for a in audits("number.e911_lost")] == ["number.e911_lost"]
    assert audits("number.e911_lost")[0].actor_label == "PhotonVox"


def test_a_registered_number_still_registered_is_read_and_stays(client, world, office, connected):
    register(client, office)
    before = row().e911_at
    assert run(now=utcnow() + timedelta(minutes=61)) == 0 and row().e911_status == "registered" and row().e911_at >= before


def test_a_registered_number_that_was_never_confirmed_by_a_read_is_read(client, world, office, connected):
    register(client, office)
    with SystemSession() as s:
        s.get(HeldNumber, N).e911_at = None
        s.commit()
    assert run() == 0 and row().e911_at is not None


def test_at_most_fifty_numbers_a_pass_and_the_registered_ones_only_with_room_left(client, world, connected):
    for i in range(55):
        make_number(connected, f"+1724355{i:04d}", None, state="ordering", provider_ref="")
    with SystemSession() as s:
        assert len(sweep._due(s, utcnow())) == 50
    run()
    with SystemSession() as s:
        assert sum(n.state == "active" for n in s.execute(select(HeldNumber)).scalars()) == 50


def test_a_telnyx_outage_leaves_every_row_as_it_was_and_the_job_does_not_raise(client, world, office, connected, caplog):
    connected.async_emergency = True
    register(client, office)
    for _ in range(3):
        connected.fail_next("GET /phone_numbers", status=503)
    with caplog.at_level(logging.WARNING, logger="photonvox.carrier"):
        assert run() == 0
    assert row().e911_status == "provisioning" and any("carrier_unreachable" in r.message for r in caplog.records)
    assert "KEY" not in caplog.text


def test_the_worker_runs_the_sweep_every_minute(world, monkeypatch):
    seen = []
    monkeypatch.setattr(worker.carrier_sweep, "run", lambda db: seen.append(1) or 0)
    state = {}
    worker.engine_jobs(state, 0.0)
    worker.engine_jobs(state, worker.CARRIER_SWEEP_EVERY_S - 1)
    worker.engine_jobs(state, worker.CARRIER_SWEEP_EVERY_S)
    assert len(seen) == 2


# ---- a Telnyx that is down or has refused the key ----

def three_waiting(world, connected):
    for number in (N, N2, "+17243504847"):
        make_number(connected, number, None, state="ordering", provider_ref="")
    connected.order_pending_reads = 10_000


def test_the_pass_stops_at_the_first_answer_that_says_telnyx_is_down(client, world, connected):
    three_waiting(world, connected)
    for _ in range(40):
        connected.fail_next("GET /phone_numbers", status=503)
    assert run() == 0
    asked = {c["query"].get("filter[phone_number]") for c in connected.calls if c["path"] == "/phone_numbers"}
    assert len(asked) == 1 and len(connected.calls) == 1                  # one number, asked once (the sweep never retries inside a pass): not 3 rows' worth


def test_a_refused_key_stops_the_pass_and_the_next_ones_make_no_call_until_a_check_proves_a_key(client, world, connected):
    three_waiting(world, connected)
    connected.fail_next("GET /phone_numbers", status=401, code="10009")
    assert run() == 0
    assert len(connected.calls) == 1
    with SystemSession() as s:
        assert s.execute(select(CarrierConnection)).scalar_one().last_error == sweep.REFUSED_KEY
    assert run() == 0 and run() == 0 and len(connected.calls) == 1        # no call goes out with a key Telnyx has refused
    assert client.post("/platform/carriers/telnyx/check", headers=auth("staff")).status_code == 200      # a key proved again: the error is cleared
    calls = len(connected.calls)
    assert run() == 3 and len(connected.calls) > calls                    # the sweep reads again (the three orders are on the account)


def test_a_pass_is_bounded_by_the_clock(client, world, connected, caplog):
    three_waiting(world, connected)
    ticks = itertools.chain([0, 0, 0], itertools.count(100, 100))          # the first row is begun in time, and its call goes out; every look after it is 100 s later
    with SystemSession() as s:
        with caplog.at_level(logging.WARNING, logger="photonvox.carrier"):
            sweep.run(s, clock=lambda: next(ticks))
    asked = {c["query"].get("filter[phone_number]") for c in connected.calls if c["path"] == "/phone_numbers"}
    assert len(asked) == 1 and "out of time" in caplog.text


def test_no_call_starts_after_the_time_limit_even_inside_a_row(client, world, office, connected, caplog):
    """A registered number is read in three calls; Telnyx's slow first answer leaves no time for the others, and the pass ends."""
    now = [0.0]
    register(client, office)
    with SystemSession() as s:
        s.get(HeldNumber, N).e911_at = utcnow() - timedelta(hours=2)
        s.commit()
    connected.hooks["GET /phone_numbers"] = lambda: now.__setitem__(0, 50.0)         # the first answer takes the pass past its 45 s
    calls = len(connected.calls)
    with SystemSession() as s:
        with caplog.at_level(logging.WARNING, logger="photonvox.carrier"):
            assert sweep.run(s, clock=lambda: now[0]) == 0
    assert [c["path"] for c in connected.calls[calls:]] == ["/phone_numbers"] and "out_of_time" in caplog.text
    assert row().e911_status == "registered" and row().state == "active"


def test_the_sweeps_client_asks_each_call_once_with_a_short_timeout(client, world, connected):
    three_waiting(world, connected)
    seen = []

    def factory(key):
        c = connected.client(key)
        seen.append(c)
        return c
    run(factory)
    assert seen and (seen[0].retries, seen[0].timeout_s) == (0, 8.0)
    make_number(connected, "+17243504848", None, state="ordering", provider_ref="")
    connected.fail_next("GET /phone_numbers", status=503)
    calls = len(connected.calls)
    assert run() == 0
    assert [c["path"] for c in connected.calls[calls:]] == ["/phone_numbers"]                       # asked once: no retry inside the pass


def test_after_telnyx_did_not_answer_the_next_passes_do_nothing_for_five_minutes(client, world, connected):
    three_waiting(world, connected)
    connected.fail_next("GET /phone_numbers", status=503)
    assert run() == 0
    calls = len(connected.calls)
    assert run() == 0 and run(now=utcnow() + timedelta(minutes=4)) == 0 and len(connected.calls) == calls         # paused
    run(now=utcnow() + timedelta(minutes=6))
    assert len(connected.calls) > calls                                                                          # asking again


def test_while_the_key_is_refused_the_sweep_probes_the_key_at_most_every_five_minutes_and_goes_on_when_it_is_accepted(client, world, connected, caplog):
    three_waiting(world, connected)
    connected.fail_next("GET /phone_numbers", status=401, code="10009")
    assert run() == 0 and len(connected.calls) == 1
    assert run(now=utcnow() + timedelta(minutes=4)) == 0 and len(connected.calls) == 1             # the refusal just seen is the latest proof
    with caplog.at_level(logging.WARNING, logger="photonvox.carrier"):
        connected.fail_next("GET /balance", status=401, code="10009")
        assert run(now=utcnow() + timedelta(minutes=6)) == 0
    assert [c["path"] for c in connected.calls] == ["/phone_numbers", "/balance"] and "key refused" in caplog.text
    with SystemSession() as s:
        assert s.execute(select(CarrierConnection)).scalar_one().last_error == sweep.REFUSED_KEY
    assert run(now=utcnow() + timedelta(minutes=7)) == 0 and len(connected.calls) == 2              # probed a minute ago
    connected.fail_next("GET /balance", status=503)
    assert run(now=utcnow() + timedelta(minutes=12)) == 0 and "the key probe failed: no answer" in caplog.text and len(connected.calls) == 3
    connected.fail_next("GET /balance", status=403, title="No")
    assert run(now=utcnow() + timedelta(minutes=18)) == 0 and "the key probe failed: refused" in caplog.text and len(connected.calls) == 4
    with SystemSession() as s:
        assert s.execute(select(CarrierConnection)).scalar_one().last_error == sweep.REFUSED_KEY
    assert run(now=utcnow() + timedelta(minutes=24)) == 3                                          # Telnyx accepts the key again: cleared, and the pass goes on
    with SystemSession() as s:
        c = s.execute(select(CarrierConnection)).scalar_one()
        assert c.last_error == "" and c.last_balance["currency"] == "USD" and c.last_ok_at is not None


def test_a_row_that_fails_any_other_way_is_logged_by_type_only_and_the_rest_go_on(client, world, connected, caplog, monkeypatch):
    three_waiting(world, connected)
    real = service.refresh

    def refresh(s, who, number, *a, **k):
        if number == N:
            raise RuntimeError("secret address 57 East Chestnut")
        return real(s, who, number, *a, **k)
    monkeypatch.setattr(service, "refresh", refresh)
    with caplog.at_level(logging.WARNING, logger="photonvox.carrier"):
        assert run() == 2
    assert "RuntimeError" in caplog.text and "secret" not in caplog.text and "Chestnut" not in caplog.text
    assert sorted(n.state for n in [row(N), row(N2), row("+17243504847")]) == ["active", "active", "ordering"]


def test_a_refusal_about_one_row_still_ages_a_waiting_order_and_backs_off_a_registered_one(client, world, office, connected):
    # an order waiting more than half an hour, and a refusal (a 4xx that is not about the key) every time it is read: it fails by age
    register(client, office)
    make_number(connected, N2, None, state="ordering", provider_ref="", ordered_at=utcnow() - timedelta(minutes=40))
    connected.fail_next("GET /phone_numbers", status=422, title="Bad number")
    with SystemSession() as s:
        s.get(HeldNumber, N).e911_at = None                    # the registered number is not due in this pass
        s.get(HeldNumber, N).checked_at = utcnow()
        s.commit()
    assert run() == 1 and row(N2).state == "failed" and row(N2).state_detail == "Telnyx did not finish in time; check in Telnyx."
    # a registered number whose read is refused is marked read: it waits its hour, not every minute
    with SystemSession() as s:
        s.get(HeldNumber, N).e911_at = utcnow() - timedelta(hours=2)
        s.get(HeldNumber, N).checked_at = None
        s.commit()
    connected.fail_next("GET /phone_numbers", status=422, title="Bad number")
    assert run() == 0 and row(N).checked_at is not None and row(N).e911_status == "registered"
    calls = len(connected.calls)
    assert run() == 0 and len(connected.calls) == calls


# ---- a number marked failed heals ----

def test_a_failed_number_that_telnyx_has_again_is_healed_hourly_and_audited(client, world, office, connected):
    with SystemSession() as s:
        s.get(HeldNumber, N).state = "failed"
        s.get(HeldNumber, N).state_detail = "Telnyx no longer has this number."
        s.commit()
    assert run() == 1 and row().state == "active" and row().state_detail == ""
    assert [(a.detail["from"], a.detail["to"]) for a in audits("number.recovered")] == [("failed", "active")]


def test_a_failed_number_is_read_again_only_once_an_hour(client, world, office, connected):
    gone = connected.numbers.pop(N)
    with SystemSession() as s:
        s.get(HeldNumber, N).state = "failed"
        s.commit()
    assert run() == 0 and row().checked_at is not None
    calls = len(connected.calls)
    assert run() == 0 and len(connected.calls) == calls                   # read a moment ago
    connected.numbers[N] = gone
    assert run(now=utcnow() + timedelta(minutes=61)) == 1 and row().state == "active"


def test_a_registration_marked_failed_is_healed_when_telnyx_has_it_active(client, world, office, connected):
    connected.async_emergency, connected.emergency_outcome = True, "provisioning-failed"
    register(client, office)
    run()
    run()
    assert row().e911_status == "failed"
    connected.numbers[N].update(emergency_enabled=True, emergency_address_id=row().e911_address_ref, emergency_status="active")
    assert run(now=utcnow() + timedelta(minutes=61)) == 1 and row().e911_status == "registered"
    got = audits("number.e911_registered")
    assert [(a.detail["from"], a.detail["to"]) for a in got] == [("failed", "registered")]


def test_a_failed_order_with_no_telnyx_id_is_never_read(client, world, connected):
    make_number(connected, N, None, state="failed", provider_ref="")
    assert run() == 0 and connected.calls == []


def test_a_refusal_that_is_about_one_row_does_not_stop_the_pass(client, world, connected):
    three_waiting(world, connected)
    connected.fail_next("GET /phone_numbers", status=422, title="Bad number")      # Telnyx's answer about one number: the next rows still wait their turn
    assert run() == 2
    assert sorted(n.state for n in [row(N), row(N2), row("+17243504847")]) == ["active", "active", "ordering"]


# ---- the prepaid balance (December audit OPS-10) ----

def connection():
    with SystemSession() as s:
        return s.execute(select(CarrierConnection)).scalar_one()


def usd(x):
    return {"balance": x, "available_credit": x, "currency": "USD"}


def test_the_balance_is_read_once_an_hour_and_every_five_minutes_while_it_is_low(client, world, connected):
    t0 = connection().last_ok_at
    at = lambda m: t0 + timedelta(minutes=m)  # noqa: E731
    reads = lambda: [(c["method"], c["path"]) for c in connected.calls]  # noqa: E731
    run(now=at(59))
    assert reads() == []
    connected.balance = usd("22.10")
    run(now=at(60))
    assert reads() == [("GET", "/balance")] and connection().last_balance == usd("22.10") and connection().last_ok_at == at(60)
    connected.balance = usd("14.20")
    run(now=at(119))
    run(now=at(120))
    assert len(reads()) == 2 and connection().last_balance == {**usd("14.20"), "low_since": at(120).isoformat()}
    run(now=at(124))
    assert len(reads()) == 2
    run(now=at(125))                                             # low: looked at again soon
    assert len(reads()) == 3 and connection().last_balance["low_since"] == at(120).isoformat()
    connected.balance = usd("24.20")                             # refilled
    run(now=at(130))
    run(now=at(140))
    assert len(reads()) == 4 and connection().last_balance == usd("24.20") and connected.writes == []


def test_a_balance_that_can_not_be_read_is_asked_for_again_after_five_minutes_and_the_key_or_an_outage_is_kept(client, world, connected, caplog):
    t = connection().last_ok_at + timedelta(hours=2)
    at = lambda m: t + timedelta(minutes=m)  # noqa: E731
    connected.fail_next("GET /balance", status=403, title="No")             # about this call only
    run(now=t)
    run(now=at(4))
    assert len(connected.calls) == 1 and connection().last_error == "" and "the balance: carrier_error" in caplog.text
    connected.fail_next("GET /balance", status=503)
    run(now=at(5))
    assert len(connected.calls) == 2 and connection().last_error.startswith("Telnyx is not answering") and sweep._state["paused_until"] == at(10)
    connected.fail_next("GET /balance", status=401, code="10009")
    run(now=at(10))
    assert connection().last_error == sweep.REFUSED_KEY and len(connected.calls) == 3
    run(now=at(14))
    assert len(connected.calls) == 3                                        # a refused key: the probe's own five minutes
    run(now=at(15))
    assert connection().last_error == "" and connection().last_balance == usd("50.00")


def test_the_balance_is_read_after_the_numbers_and_not_at_all_when_telnyx_is_down_or_the_alert_is_off(client, world, connected, monkeypatch):
    three_waiting(world, connected)
    later = utcnow() + timedelta(hours=2)
    connected.fail_next("GET /phone_numbers", status=503)
    run(now=later)
    assert [c["path"] for c in connected.calls] == ["/phone_numbers"]
    sweep.reset()
    run(now=later)
    assert connected.calls[1]["path"] == "/phone_numbers" and connected.calls[-1]["path"] == "/balance"
    from app.config import settings
    monkeypatch.setattr(settings, "carrier_low_balance", 0)
    calls = len(connected.calls)
    sweep.reset()
    run(now=later + timedelta(hours=9))
    assert "/balance" not in [c["path"] for c in connected.calls[calls:]]
