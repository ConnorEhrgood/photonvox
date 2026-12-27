"""Moving numbers in (docs/PORTING.md): what the independent review of 2026-12-27 found, each as it could happen at Telnyx, between two people or in the worker."""
from __future__ import annotations

import io
import json
import uuid
from datetime import timedelta

import pytest
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError

from app import manage
from app.carrier import ports, sweep
from app.db import SystemSession
from app.models import HeldNumber, MonitorProblem, PortNumber, PortOrder, PortRequest, utcnow
from tests.api.conftest import auth
from tests.api.test_alerts_sweep import alerting, flush  # noqa: F401 - fixtures
from tests.api.test_monitor_collector import at, counted, engine_db, office, rig  # noqa: F401 - fixtures
from tests.api.test_phone_system import MAIN, agent, built, connect, eng, run  # noqa: F401 - fixtures
from tests.api.test_publish_carrier import N2, go_telnyx, publish, register
from tests.api.test_transfers_gate import draft, rings, save, shown_by
from tests.api.test_transfers_worker import ported, published, staffs_problems  # noqa: F401 - fixtures
from tests.api.transfers import A, ACCOUNT, B, PIN, again, api, begin, cancel, held, look, on, orders, put_paper, ready, row, sent, signed, submit, work  # noqa: F401 - fixtures
from tests.fake_telnyx import next_weekday


def answers(on, change):
    """Telnyx's answers as `change(method, path, query, status, answer)` leaves them; it gives (status, answer), or None for the answer as it is."""
    first = on._route

    def route(method, path, q, body):
        status, answer = first(method, path, q, body)
        return change(method, path, q, status, answer) or (status, answer)
    on._route = route


# ---- a number that Telnyx lists though another provider has it ----

@pytest.mark.parametrize("status", ["port-pending", "port-failed"])
def test_check_again_never_makes_a_canceled_number_ours_while_telnyx_only_lists_it(client, world, built, on, status):
    """By its description Telnyx can show a number on the account whose move is under way or has failed. "Check again" in Number stock took that for ours: then the number could be what
    calls show, though the old provider still has it."""
    go_telnyx(world, on)
    register(client, MAIN)
    register(client, N2)
    t = begin(client, world, A)
    save(client, built, rings(draft(client, built), A))
    assert cancel(client, t).json()["state"] == "canceled" and held(A).state == "failed"
    on.put_number(A)["status"] = status
    r = client.post(f"/platform/numbers/{A}/refresh", headers=auth("staff"))
    assert r.status_code == 200 and r.json()["state"] == "failed" and held(A).provider_ref == "" and "The transfer was canceled" in held(A).state_detail
    save(client, built, shown_by(draft(client, built), "caller id of a site"))
    assert publish(client, built).status_code == 422
    on.numbers[A]["status"] = "active"                                                                # it is here after all
    assert client.post(f"/platform/numbers/{A}/refresh", headers=auth("staff")).json()["state"] == "active"


@pytest.mark.parametrize("status", ["port-pending", "port-failed", "ported-out"])
def test_a_number_another_provider_has_is_not_taken_from_the_account_into_the_stock(client, world, on, status):
    on.put_number(A)["status"] = status
    r = client.post("/platform/numbers/order", headers=auth("staff"), json={"number": A, "tenant_id": world.a, "expect_monthly_cents": 100, "expect_upfront_cents": 100, "adopt": True})
    assert (r.status_code, r.json()["detail"]["code"]) == (409, "not_in_service") and held(A) is None
    with pytest.raises(SystemExit, match="another provider has it"):
        manage.main(["carrier-number-adopt", "telnyx", A], out=io.StringIO(), telnyx_client=on.factory())
    assert held(A) is None


# ---- Telnyx's list ----

@pytest.mark.parametrize("canceled_last", [True, False])
def test_a_number_in_a_canceled_order_and_in_a_live_one_is_on_its_way(client, world, on, canceled_last):
    """Telnyx's porting team ends an order and makes another for the same number: the list names the number twice, in no order that anybody promised."""
    t = sent(client, world, A)
    ended = {**json.loads(json.dumps(on.port(A))), "id": on._uuid(), "status": {"value": "cancelled", "details": []}}
    on.port_orders = {**on.port_orders, ended["id"]: ended} if canceled_last else {ended["id"]: ended, **on.port_orders}
    r = again(client, t)
    assert (r["state"], [n["state"] for n in r["numbers"]], len(r["orders"])) == ("waiting", ["waiting"], 2) and held(A).state == "porting" and row(t).pin_sealed
    ported(on, A)
    on.port_orders[ended["id"]]["status"]["value"] = "cancelled"
    on.port_orders[orders(t)[0].ref if orders(t)[0].ref != ended["id"] else orders(t)[1].ref]["status"]["value"] = "ported"
    on.put_number(A)
    assert again(client, t)["state"] == "done" and held(A).state == "active"


def test_an_order_that_a_list_names_twice_is_one(client, world, on):
    t = sent(client, world)
    on.split(B)
    answers(on, lambda method, path, q, status, answer: (status, {**answer, "data": answer["data"] * 2}) if (method, path) == ("GET", "/porting_orders") else None)
    assert len(again(client, t)["orders"]) == 2


def test_a_draft_that_was_sent_without_an_answer_and_is_gone_is_not_called_canceled(client, world, on):
    """The sending may have worked: the numbers stay on their way, the details stay, and somebody asks Telnyx."""
    t = ready(client, world, A)
    ref = orders(t)[0].ref
    on.fail_next(f"POST /porting_orders/{ref}/actions/confirm", status=500)
    assert submit(client, t).json()["error"] == ports.UNSURE_SENT
    on.port_orders.pop(ref)
    r = again(client, t)
    assert r["state"] == "attention" and held(A).state == "porting" and row(t).pin_sealed
    assert cancel(client, t).json()["state"] == "canceled" and held(A) is None                             # and when Telnyx says that it has none, it can be given up


# ---- a conversation that can't be read ----

def without_comments(on):
    answers(on, lambda method, path, *_a: (503, {}) if method == "GET" and path.endswith("/comments") else None)


def test_comments_that_can_not_be_read_hold_up_neither_sending_nor_canceling(client, world, on):
    """Canceling is possible until 48 hours before the move: it can't wait for a conversation."""
    without_comments(on)
    t = sent(client, world, A)
    assert again(client, t)["error"] == "" and cancel(client, t).json()["state"] == "canceling"


# ---- the worker ----

def test_a_telnyx_that_does_not_answer_about_transfers_never_keeps_the_numbers_from_being_read(client, world, built, on):
    """911 registrations are read by the same sweep: only the transfers wait their five minutes."""
    go_telnyx(world, on)
    t = sent(client, world, A)
    register(client, MAIN)
    answers(on, lambda method, path, *_a: (503, {}) if (method, path) == ("GET", "/porting_orders") else None)
    t0 = utcnow() + timedelta(minutes=16)
    asked = lambda: len([c for c in on.calls if c["path"] == "/porting_orders"])       # noqa: E731
    work(t0)
    n = asked()
    with SystemSession() as s:
        s.execute(update(HeldNumber).where(HeldNumber.number == MAIN).values(e911_status="provisioning"))
        s.commit()
    work(t0 + timedelta(minutes=1))
    assert held(MAIN).e911_status == "registered" and asked() == n and row(t).state == "waiting"
    work(t0 + timedelta(minutes=5))
    assert asked() == n + 1


def test_one_transfer_that_telnyx_never_answers_about_does_not_keep_the_others_from_being_read(client, world, on):
    broken, other = sent(client, world, A), sent(client, world, B)
    answers(on, lambda method, path, q, *_a: (500, {}) if (method, path) == ("GET", "/porting_orders") and q["filter[customer_reference]"] == f"photonvox:{broken['id']}" else None)
    ported(on, B)
    on.put_number(B)
    t0 = utcnow() + timedelta(minutes=16)
    work(t0)
    assert held(B).state == "porting"                                                                 # the broken one was first, and the pass stopped there
    work(t0 + timedelta(minutes=5))
    assert held(B).state == "active" and row(other).state == "done" and row(broken).state == "waiting"


def test_whoever_took_too_long_never_frees_what_somebody_else_holds_by_now(client, world, on):
    t = sent(client, world, A)
    rid = uuid.UUID(t["id"])
    with SystemSession() as slow, SystemSession() as next_:
        first = ports.working(slow, rid)
        first.__enter__()
        slow.execute(update(PortRequest).where(PortRequest.id == rid).values(busy_until=utcnow() - timedelta(seconds=1)))         # five minutes later
        slow.commit()
        second = ports.working(next_, rid)
        second.__enter__()
        first.__exit__(None, None, None)
        assert row(t).busy_until is not None
        second.__exit__(None, None, None)
    assert row(t).busy_until is None


# ---- canceling ----

def test_canceling_what_is_left_never_calls_a_number_canceled_that_has_arrived(client, world, on):
    on.left_out = {B}
    t = begin(client, world)
    ported(on, A)                                                                                    # sent in Telnyx's portal
    on.put_number(A)
    assert {n["number"]: n["state"] for n in again(client, t)["numbers"]} == {A: "done", B: "draft"}
    r = cancel(client, t).json()
    assert (r["state"], {n["number"]: n["state"] for n in r["numbers"]}) == ("done", {A: "done", B: "canceled"}) and held(A).state == "active" and held(B) is None


def test_a_transfer_that_is_over_is_never_sent_or_read_again(client, world, on):
    """From a page that was open since before, or by the worker in the same minute. Its account number is deleted here: sent again, Telnyx would have been told that there is none."""
    t = sent(client, world, A)
    on.port_becomes(A, "cancelled")
    assert again(client, t)["state"] == "canceled"
    on.port_becomes(A, "exception", [on.detail("OTHER")])                                             # its porting team opened it again
    n = len(on.calls)
    r = submit(client, t)
    assert (r.status_code, r.json()["detail"]["code"]) == (409, "not_now") and len(on.calls) == n and on.port(A)["end_user"]["admin"]["account_number"] == ACCOUNT
    with SystemSession() as s:
        assert ports.look(s, ports.service.connection(s), on.client(), uuid.UUID(t["id"]), utcnow()) == (False, "")
    assert len(on.calls) == n and row(t).state == "canceled"


# ---- what is saved ----

def test_an_account_number_or_a_pin_that_was_corrected_stays_hidden_in_telnyxs_words(client, world, on):
    t = sent(client, world, A)
    o = on.port_becomes(A, "exception", [on.detail("PASSCODE_PIN_INVALID", f"The PIN {PIN} is wrong.", ("end_user.admin.pin_passcode",))])
    on.telnyx_says(o, f"They say that PIN {PIN} is wrong for {ACCOUNT}. Is it 5822?")
    again(client, t)
    r = api(client, "patch", f"/{t['id']}", json={"holder": {"pin": "5822", "account_number": "ACCT-55551234"}}).json()
    for r in (r, again(client, t)):
        assert r["orders"][0]["problems"][0]["text"] == "The PIN … is wrong."
    assert [c["text"] for c in r["comments"]] == ["They say that PIN … is wrong for …. Is it …?"]
    kept = row(t)
    assert len(kept.replaced_sealed) == 2 and PIN not in str((kept.replaced_sealed, kept.comments)) and ACCOUNT not in str((kept.replaced_sealed, kept.comments))
    assert cancel(client, t).status_code == 200
    on.port_becomes(A, "cancelled")
    assert again(client, t)["state"] == "canceled" and row(t).replaced_sealed == []


def test_a_record_without_an_address_leaves_the_typed_one(client, world, on):
    t = ready(client, world, A)
    api(client, "post", f"/{t['id']}/record", json={"customer_agreed": True})
    on.record_done(next(iter(on.records)), result={"carrier_name": "Old Co", "admin": {"name": "EXAMPLE BAKERY", "account_number": ACCOUNT}, "address": None, "associated_phone_numbers": None})
    assert again(client, t)["record"]["state"] == "got"
    r = api(client, "patch", f"/{t['id']}", json={"from_record": True}).json()
    assert (r["holder"]["name"], r["holder"]["address"]["street"], r["missing"]) == ("EXAMPLE BAKERY", "1 Example St", []) and on.port(A)["end_user"]["location"]["locality"] == "Washington"


def test_a_part_of_the_address_leaves_its_other_parts(client, world, on):
    t = ready(client, world, A)
    r = api(client, "patch", f"/{t['id']}", json={"holder": {"address": {"street": "2 New St"}}}).json()
    assert r["holder"]["address"] == {"street": "2 New St", "unit": "", "city": "Washington", "state": "PA", "zip": "15301"}
    assert on.port(A)["end_user"]["location"]["street_address"] == "2 New St" and on.port(A)["end_user"]["location"]["postal_code"] == "15301"


def test_a_day_that_did_not_reach_telnyx_can_be_saved_again(client, world, on):
    """The same day once more was "nothing new", so the page said "not at Telnyx yet" for good."""
    t = sent(client, world, A)
    day = api(client, "get", f"/{t['id']}/days").json()[3]["from"]
    on.fail_next(f"PATCH /porting_orders/{orders(t)[0].ref}", status=503)
    assert api(client, "patch", f"/{t['id']}", json={"day": day}).json()["error"] == ports.UNSAVED + ports.DAY_AGAIN
    on.port_becomes(A, "foc-date-confirmed", day=next_weekday(12))                                    # and an old wish never goes along with something else: this one has its day
    again(client, t)
    n = len(on.calls)
    assert api(client, "patch", f"/{t['id']}", json={"note": "Call on Monday"}).status_code == 200 and len(on.calls) == n
    r = api(client, "patch", f"/{t['id']}", json={"day": day}).json()
    assert r["error"] == "" and ports.telnyx_ports.moment(on.port(A)["activation_settings"]["foc_datetime_requested"]) == ports.telnyx_ports.moment(day)


def test_a_detail_that_did_not_reach_telnyx_can_be_saved_again(client, world, on):
    t = ready(client, world, A)
    on.fail_next(f"PATCH /porting_orders/{orders(t)[0].ref}", status=503)
    assert api(client, "patch", f"/{t['id']}", json={"holder": {"name": "New Name"}}).json()["error"].startswith(ports.UNSAVED)
    assert api(client, "patch", f"/{t['id']}", json={"holder": {"name": "New Name"}}).json()["error"] == "" and on.port(A)["end_user"]["admin"]["entity_name"] == "New Name"


def test_a_transfer_is_on_record_as_sent_before_telnyx_is_asked(client, world, on, staffs_problems):
    """Should the API die while Telnyx answers: it is known who sent it and when, and that Telnyx ends it later is told."""
    t = ready(client, world, A)
    ref = orders(t)[0].ref

    class Killed(BaseException):
        pass

    def die():
        on._route("POST", f"/porting_orders/{ref}/actions/confirm", {}, None)
        raise Killed
    on.hooks[f"POST /porting_orders/{ref}/actions/confirm"] = die
    with pytest.raises(Killed), SystemSession() as s:
        ports.send(s, ports.Actor(None, "Staff"), uuid.UUID(t["id"]), 1)
    assert again(client, t)["state"] == "waiting" and row(t).submitted_at is not None and row(t).submitted_by_label == "Staff"
    on.port_becomes(A, "cancelled")
    again(client, t)
    assert "nobody here canceled it" in staffs_problems(utcnow())["port_attention"].words
    other = ready(client, world, B)                                                                  # and one that Telnyx refused was never sent
    on.fail_next(f"POST /porting_orders/{orders(other)[0].ref}/actions/confirm", status=422, detail="no")
    assert submit(client, other).status_code == 409 and row(other).submitted_at is None and row(other).submitted_by_label == ""
    assert submit(client, other).status_code == 200                                                    # one that was sent and refused stays sent, whatever becomes of the next try
    first = row(other).submitted_at
    on.port_becomes(B, "exception", [on.detail("OTHER")])
    on.fail_next(f"POST /porting_orders/{orders(other)[0].ref}/actions/confirm", status=422, detail="no")
    assert submit(client, other).status_code == 409 and row(other).submitted_at == first


# ---- what staff are told ----

def test_a_part_that_telnyx_ends_is_told_while_the_rest_goes_on(client, world, on, staffs_problems):
    """Else the transfer is "done" one day, the customer ends the old service, and the number that never moved is lost."""
    t = sent(client, world)
    on.split(B)
    on.port_becomes(B, "cancelled")
    assert again(client, t)["state"] == "waiting"
    assert staffs_problems(utcnow())["port_attention"].words.startswith("Cedar Works: the transfer of 1 of 2 numbers was ended at Telnyx, and nobody here canceled it. The numbers stay with")


def late(o, **order):
    rid, oid = uuid.uuid4(), uuid.uuid4()
    with SystemSession() as s:
        s.add(HeldNumber(number=A, tenant_id=uuid.UUID(o.world.a), carrier="telnyx", state="porting"))
        s.add(PortRequest(id=rid, tenant_id=uuid.UUID(o.world.a), state="moving", submitted_at=at(-90000)))
        s.add(PortOrder(id=oid, request_id=rid, ref="r", status="activation-in-progress", day_confirmed=at(-3 * 3600)))
        s.add(PortNumber(request_id=rid, order_id=oid, number=A, state="moving"))
        s.commit()


@pytest.mark.parametrize("state, status, told", [("attention", "exception", ["needs attention"]), ("canceled", "cancelled", ["needs attention"]), ("confirmed", "foc-date-confirmed", ["back to normal"])])
def test_a_move_that_failed_on_its_day_is_never_called_back_to_normal(alerting, state, status, told):
    """The old provider objects while the numbers move: the day is gone, and with it "it is late". That is no good news."""
    o = alerting
    late(o)
    o.run(0, 60)
    assert ["numbers that" in x[1] for x in flush(o)] == [True]
    with SystemSession() as s:
        s.execute(update(PortRequest).values(state=state, closed_at=at(61) if state == "canceled" else None))
        s.execute(update(PortOrder).values(status=status, day_confirmed=at(20 * 86400) if state == "confirmed" else None))
        if state == "canceled":
            s.execute(update(PortNumber).values(state="canceled", open=False))
        s.commit()
    o.run(75, 900)
    said = [x[1] for x in flush(o)]
    assert len(said) == len(told) and all(w in s for w, s in zip(told, said)), said
    with SystemSession() as s:
        if state != "confirmed":
            assert {p.close_reason for p in s.execute(select(MonitorProblem).where(MonitorProblem.kind.in_(("port_late", "port_not_ready")))).scalars()} == {"transfer over"}


# ---- what the page needs (the review of the pages, the same day) ----

def letter_line(t):
    return next(c for c in t["checklist"] if c["key"] == "letter")


def test_the_letter_is_judged_only_while_something_waits_for_us(client, world, on):
    """A corrected name, sent again with the same letter: "it must be signed again" stood there until the end, and no letter could be uploaded any more."""
    t = sent(client, world, A)
    on.port_becomes(A, "exception", [on.detail("ENTITY_NAME_MISMATCH")])
    again(client, t)
    assert letter_line(look(client, t))["text"].startswith("The letter is 2 days old. It must be sent before")
    r = api(client, "patch", f"/{t['id']}", json={"holder": {"name": "New Name"}}).json()
    assert letter_line(r)["ok"] is False and "was changed after the letter" in letter_line(r)["text"]
    assert letter_line(submit(client, t).json()) == {"key": "letter", "ok": True, "text": "The letter was 2 days old when the transfer was sent.", "link": None}


def test_a_letter_signed_after_the_first_sending_has_its_age_on_the_day_of_the_last(client, world, on):
    t = sent(client, world, A)
    with SystemSession() as s:
        s.execute(update(PortRequest).values(submitted_at=utcnow() - timedelta(days=20)))
        s.commit()
    on.port_becomes(A, "exception", [on.detail("INVALID_OR_MISSING_LOA", paper="loa")])
    again(client, t)
    assert put_paper(client, t, "letter", signed_on=signed(1)).status_code == 200
    assert letter_line(submit(client, t).json())["text"] == "The letter was 1 day old when the transfer was sent."


def test_a_cancel_whose_answer_was_lost_is_not_called_unsure_once_telnyx_shows_it(client, world, on):
    t = sent(client, world, A)
    on.fail_next(f"POST /porting_orders/{orders(t)[0].ref}/actions/cancel", status=503, applied=True)
    r = cancel(client, t).json()
    assert (r["state"], r["error"]) == ("canceling", "")


def test_the_list_says_the_day_of_the_part_that_has_one_how_many_stay_and_the_problems_code(client, world, on):
    t = sent(client, world)
    on.split(B)
    day = utcnow() + timedelta(days=5)
    on.port_becomes(A, "foc-date-confirmed", day=day)
    on.port_becomes(B, "exception", [on.detail("ENTITY_NAME_MISMATCH", "The name does not match.")])
    line = lambda: api(client, "get").json()[0]       # noqa: E731
    again(client, t)
    assert (line()["state"], line()["code"], line()["day"][:10], line()["canceled"]) == ("attention", "ENTITY_NAME_MISMATCH", day.isoformat()[:10], 0)
    assert look(client, t)["day"]["confirmed"] is None                                                # (the transfer's own: once every part has its day)
    on.port_becomes(B, "cancelled")
    ported(on, A, day=day)
    on.put_number(A)
    again(client, t)
    assert (line()["state"], line()["code"], line()["text"], line()["count"], line()["canceled"], line()["day"][:10]) == ("done", None, None, 2, 1, day.isoformat()[:10])


@pytest.mark.parametrize("applied", [True, False])
def test_a_new_day_whose_answer_was_lost_is_told_once_telnyx_shows_it(client, world, on, applied):
    """Under way, a new day that Telnyx took without answering: "Saved here, but not at Telnyx yet" stayed for good, and choosing the day again asked nothing."""
    t = sent(client, world, A)
    day = next(d["from"] for d in api(client, "get", f"/{t['id']}/days").json() if d["from"] != t["day"]["wished"])
    on.fail_next(f"PATCH /porting_orders/{orders(t)[0].ref}", status=503, applied=applied)
    assert api(client, "patch", f"/{t['id']}", json={"day": day}).json()["error"] == ports.UNSAVED + ports.DAY_AGAIN
    again(client, t)
    r = look(client, t)
    assert (r["error"] == "", row(t).untold) == (applied, not applied) and r["day"]["wished"] == day


def test_the_first_day_can_be_asked_for_again_when_the_old_provider_confirmed_another(client, world, on):
    t = sent(client, world, A)
    first = look(client, t)["day"]["wished"]
    on.port_becomes(A, "foc-date-confirmed", day=next_weekday(12))
    again(client, t)
    n = len(on.calls)
    r = api(client, "patch", f"/{t['id']}", json={"day": first})
    assert r.status_code == 200 and [c["body"] for c in on.calls[n:] if c["method"] == "PATCH"] == [{"activation_settings": {"foc_datetime_requested": first}}]


def test_what_did_not_reach_telnyx_says_when_it_is_told_and_any_save_tells_it(client, world, on):
    t = ready(client, world, A)
    on.fail_next(f"PATCH /porting_orders/{orders(t)[0].ref}", status=503)
    r = api(client, "patch", f"/{t['id']}", json={"holder": {"name": "New Name"}}).json()
    assert r["error"] == ("Saved here, but not at Telnyx yet: Telnyx is not answering right now. It is told with the next save, and before the letter is made or anything is sent.")
    assert api(client, "patch", f"/{t['id']}", json={"note": "Call on Monday"}).json()["error"] == "" and on.port(A)["end_user"]["admin"]["entity_name"] == "New Name"
    on.fail_next(f"PATCH /porting_orders/{orders(t)[0].ref}", status=422, detail="The name is " + "very " * 60 + "long")
    said = api(client, "patch", f"/{t['id']}", json={"holder": {"name": "Another"}}).json()["error"]
    assert said.startswith(ports.UNSAVED + "Telnyx refused it: The name is very") and said.endswith(" very…")


def test_a_save_over_what_somebody_else_saved_meanwhile_is_refused_when_the_page_says_what_it_saw(client, world, on):
    t = ready(client, world, A)
    seen = look(client, t)["version"]
    assert again(client, t)["version"] == seen                                                        # a look at Telnyx is nobody's change
    other = api(client, "patch", f"/{t['id']}", json={"holder": {"pin": "9876"}, "based_on": seen}).json()
    assert other["version"] != seen and "9876" not in str(other)
    n = len(on.calls)
    r = api(client, "patch", f"/{t['id']}", json={"holder": {"address": {"street": "2 New St"}}, "based_on": seen})
    assert (r.status_code, r.json()["detail"]["code"]) == (409, "changed_meanwhile") and len(on.calls) == n and look(client, t)["holder"]["address"]["street"] == "1 Example St"
    assert api(client, "patch", f"/{t['id']}", json={"holder": {"name": "New Name"}}).status_code == 200                                    # a page that doesn't say: as before


# ---- what an exception says ----

def test_an_exception_of_the_database_names_no_name_and_no_address(client, world, on):
    """Its text is logged, and it used to have every value of the statement in it."""
    t = ready(client, world, A)
    with SystemSession() as s, pytest.raises(IntegrityError) as e:
        s.execute(update(PortRequest).where(PortRequest.id == uuid.UUID(t["id"])).values(holder={"name": "Example Bakery LLC"}, state="nonsense"))
    assert "ck_port_request_state" in str(e.value) and "Example Bakery" not in str(e.value)


def test_the_worker_forgets_whom_telnyx_did_not_answer_about():
    sweep._unanswered[uuid.uuid4()] = utcnow()
    sweep.reset()
    assert sweep._unanswered == {} and sweep._state["transfers_paused_until"] is None
