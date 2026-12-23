"""Platform's Telnyx routes (app/routes/carriers.py, app/carrier/service.py) on the database, against the fake Telnyx (tests/fake_telnyx.py): who may call them,
the connection's status, the search, ordering a number (spend: once, at the price quoted, and never twice), and the numbers table's additive fields. The
911 registration, release and the numbers' own routes are in test_carrier_numbers.py."""
import json
import uuid

import pytest
from sqlalchemy import select

from app.db import SystemSession
from app.models import AuditLog, CarrierConnection, HeldNumber
from tests.api.conftest import auth
from tests.fake_telnyx import CONNECTION_ID, DEFAULT_KEY

N = "+17245550123"
ORDER = {"number": N, "expect_monthly_cents": 100, "expect_upfront_cents": 100}


def audits(*actions):
    with SystemSession() as s:
        return [a for a in s.execute(select(AuditLog).order_by(AuditLog.id)).scalars() if not actions or a.action in actions]


def row(number=N):
    with SystemSession() as s:
        return s.get(HeldNumber, number)


def connection():
    with SystemSession() as s:
        return s.execute(select(CarrierConnection)).scalar_one()


def staff(client, method, path, **kw):
    return getattr(client, method)(path, headers=auth("staff"), **kw)


# ---- who ----

ROUTES = [("get", "/platform/carriers", None), ("post", "/platform/carriers/telnyx/check", None),
          ("get", "/platform/carriers/telnyx/numbers/search?state=PA", None), ("post", "/platform/numbers/order", ORDER),
          ("get", f"/platform/numbers/{N}/e911/locations", None), ("post", f"/platform/numbers/{N}/e911", {"location_id": str(uuid.uuid4())}),
          ("delete", f"/platform/numbers/{N}/e911?confirm=%2B17245550123", None), ("post", f"/platform/numbers/{N}/refresh", None)]


@pytest.mark.parametrize("method,path,body", ROUTES)
def test_only_photon_staff_may_use_the_carrier_routes(client, world, connected, method, path, body):
    for who in ("a-owner", "tech", "stranger"):
        r = getattr(client, method)(path, headers=auth(who), **({"json": body} if body is not None else {}))
        assert r.status_code == 403, (who, r.text)
    assert getattr(client, method)(path, **({"json": body} if body is not None else {})).status_code in (401, 403)


# ---- the connection ----

def test_without_a_connection_the_page_says_so_and_every_call_is_refused_plainly(client, world, telnyx):
    got = staff(client, "get", "/platform/carriers").json()
    assert got[0]["provider"] == "telnyx" and got[0]["connected"] is False and got[0]["balance"] is None and got[0]["instances"] == []
    for method, path, body in (("post", "/platform/carriers/telnyx/check", None), ("get", "/platform/carriers/telnyx/numbers/search?state=PA", None),
                               ("post", "/platform/numbers/order", ORDER)):
        r = staff(client, method, path, **({"json": body} if body is not None else {}))
        assert r.status_code == 409 and r.json()["detail"]["code"] == "carrier_not_connected", path
        assert "manage carrier-set telnyx" in r.json()["detail"]["detail"]
    assert telnyx.calls == []


def test_the_status_shows_the_connection_the_balance_the_numbers_and_each_engines_gateway_and_never_the_key(client, world, connected, built_instances):
    with SystemSession() as s:
        s.add(HeldNumber(number=N, carrier="telnyx", state="active", provider_ref="1", e911_status="registered"))
        s.add(HeldNumber(number="+17245550124", carrier="telnyx", state="ordering"))
        s.add(HeldNumber(number="+17245550100", carrier="htc"))
        s.commit()
    r = staff(client, "get", "/platform/carriers")
    assert r.status_code == 200
    got = r.json()[0]
    assert got["connected"] and got["connection_id"] == CONNECTION_ID and got["profile_name"] == "photonvox-live-a" and got["gateway_key"] == "telnyx"
    assert got["engine"] == {"address": "192.234.34.66", "port": 5080} and got["numbers"] == {"active": 1, "ordering": 1, "e911_registered": 1}
    assert got["instances"] == [{"name": "live-a", "gateway_present": True}, {"name": "staging", "gateway_present": False}, {"name": "up", "gateway_present": True}]
    assert got["balance"] is None and got["checked_at"] and got["low_balance_cents"] == 1500 and got["last_error"] == ""
    assert DEFAULT_KEY not in r.text and "sealed" not in r.text and telnyx_calls(connected) == 0       # a page load spends no request


def telnyx_calls(fake):
    return len(fake.calls)


@pytest.fixture()
def built_instances():
    from app import crypto
    from app.models import PbxInstance
    with SystemSession() as s:
        for name, own, ups in (("live-a", {"telnyx": "30b9acea-fc2f-5621-bef1-a22cd9b70c0a"}, []), ("staging", {"htc": str(uuid.uuid4())}, []),
                               ("up", {}, [{"key": "telnyx", "proxy": "x", "addresses": ["198.51.100.0/28"]}])):
            s.add(PbxInstance(name=name, hostname=name, database_url_sealed=crypto.seal("postgresql+psycopg://x"), own_gateways=own, upstreams=ups))
        s.commit()


def test_check_reads_the_balance_and_keeps_it(client, world, connected):
    connected.balance = {"balance": "12.34", "available_credit": "12.34", "currency": "USD"}
    r = staff(client, "post", "/platform/carriers/telnyx/check")
    assert r.status_code == 200 and r.json()["balance"] == {"balance": "12.34", "available_credit": "12.34", "currency": "USD"}
    assert connection().last_balance["low_since"]                       # under CARRIER_LOW_BALANCE: kept for the alert, not shown
    assert r.json()["checked_at"] and r.json()["last_error"] == ""
    assert [(c["method"], c["path"]) for c in connected.calls] == [("GET", "/balance")]
    assert [a.action for a in audits("carrier.checked")] == ["carrier.checked"] and DEFAULT_KEY not in json.dumps([a.detail for a in audits()])


def test_a_key_telnyx_refuses_is_a_plain_502_and_kept_on_the_page(client, world, connected):
    connected.key = "KEY_rotated_at_telnyx_0123456789"          # Telnyx no longer accepts the key PhotonVox holds
    r = staff(client, "post", "/platform/carriers/telnyx/check")
    assert r.status_code == 502 and r.json()["detail"] == {"code": "carrier_refused", "detail": "Telnyx refused PhotonVox's key. Photon has been told."}
    assert connection().last_error == "Telnyx refused PhotonVox's key. Photon has been told."
    assert staff(client, "get", "/platform/carriers").json()[0]["last_error"].startswith("Telnyx refused")


def test_telnyx_not_answering_is_a_502_unreachable_after_three_tries(client, world, connected):
    for _ in range(3):
        connected.fail_next("GET /balance", status=503)
    r = staff(client, "post", "/platform/carriers/telnyx/check")
    assert r.status_code == 502 and r.json()["detail"]["code"] == "carrier_unreachable" and "Try again in a minute" in r.json()["detail"]["detail"]
    assert len(connected.calls) == 3 and connection().last_error.startswith("Telnyx is not answering")
    ok = staff(client, "post", "/platform/carriers/telnyx/check")           # and a later good read clears it
    assert ok.status_code == 200 and ok.json()["last_error"] == ""


def test_another_telnyx_refusal_is_a_502_with_its_plain_sentence_and_does_not_mark_the_connection(client, world, connected):
    connected.fail_next("GET /balance", status=422, title="Account not active")
    r = staff(client, "post", "/platform/carriers/telnyx/check")
    assert r.status_code == 502 and r.json()["detail"] == {"code": "carrier_error", "detail": "Telnyx refused it: Account not active"}
    assert connection().last_error == ""


# ---- search ----

def test_a_search_needs_a_filter_and_checks_each_one(client, world, connected):
    assert staff(client, "get", "/platform/carriers/telnyx/numbers/search").json()["detail"]["code"] == "need_a_filter"
    assert staff(client, "get", "/platform/carriers/telnyx/numbers/search?city=%20%20").status_code == 422
    for bad in ("state=pa", "state=PAA", "state=PA&area_code=124", "state=PA&area_code=72", "state=PA&type=other", "state=PA&limit=0", "state=PA&limit=51",
                f"state=PA&city={'x' * 61}"):
        assert staff(client, "get", f"/platform/carriers/telnyx/numbers/search?{bad}").status_code == 422, bad
    assert connected.calls == []


def test_a_search_lists_the_numbers_for_sale_with_their_prices(client, world, connected):
    connected.offer(N, "1.00", "1.00")
    connected.offer("+17245550124", "0.995", "2.5")
    connected.offer("+14125550100", city="Pittsburgh")
    r = staff(client, "get", "/platform/carriers/telnyx/numbers/search?state=PA&area_code=724&city=Washington&type=local&limit=10")
    assert r.status_code == 200 and r.json()["searched_at"]
    assert r.json()["results"] == [
        {"number": N, "type": "local", "city": "Washington", "state": "PA", "monthly_cents": 100, "upfront_cents": 100, "currency": "USD", "e911_capable": None},
        {"number": "+17245550124", "type": "local", "city": "Washington", "state": "PA", "monthly_cents": 100, "upfront_cents": 250, "currency": "USD",
         "e911_capable": None}]
    assert connected.calls[0]["query"]["filter[national_destination_code]"] == "724" and connected.writes == []
    assert [a for a in audits() if a.action.startswith(("number.", "carrier."))] == []           # a search spends nothing and leaves no record


def test_a_search_while_telnyx_is_down_is_a_502(client, world, connected):
    for _ in range(3):
        connected.fail_next("GET /available_phone_numbers", status=500)
    assert staff(client, "get", "/platform/carriers/telnyx/numbers/search?state=PA").json()["detail"]["code"] == "carrier_unreachable"


# ---- ordering ----

def test_an_order_buys_the_number_puts_it_on_the_connection_assigns_it_and_records_who_and_what_it_cost(client, world, connected):
    connected.offer(N)
    r = staff(client, "post", "/platform/numbers/order", json={**ORDER, "tenant_id": world.a, "note": "front desk"})
    assert r.status_code == 201, r.text
    assert r.json() == {"number": N, "state": "active", "tenant_id": world.a, "monthly_cents": 100, "upfront_cents": 100, "adopted": False}
    n = row()
    assert (n.carrier, n.state, n.note, str(n.tenant_id), n.monthly_cents, n.upfront_cents) == ("telnyx", "active", "front desk", world.a, 100, 100)
    assert n.provider_ref and n.provider_order_ref and n.ordered_by_label == "Staff" and n.ordered_at is not None
    assert connected.numbers[N]["connection_id"] == CONNECTION_ID
    order = connected.posts("/number_orders")[0]["body"]
    assert order == {"phone_numbers": [{"phone_number": N}], "connection_id": CONNECTION_ID, "customer_reference": f"photonvox:{N}"}
    got = audits("number.order_requested", "number.ordered", "number.assigned")
    assert [a.action for a in got] == ["number.order_requested", "number.ordered", "number.assigned"]
    assert all(a.actor_source == "platform" and a.actor_label == "Staff" and str(a.tenant_id) == world.a for a in got)
    assert got[0].detail == {"provider": "telnyx", "monthly_cents": 100, "upfront_cents": 100} and DEFAULT_KEY not in json.dumps([a.detail for a in audits()])


def test_an_order_for_the_stock_has_no_organization(client, world, connected):
    connected.offer(N)
    r = staff(client, "post", "/platform/numbers/order", json=ORDER)
    assert r.status_code == 201 and r.json()["tenant_id"] is None and row().tenant_id is None
    assert [a.action for a in audits("number.assigned")] == []


def test_the_same_order_twice_never_buys_a_second_number(client, world, connected):
    connected.offer(N)
    assert staff(client, "post", "/platform/numbers/order", json=ORDER).status_code == 201
    again = staff(client, "post", "/platform/numbers/order", json=ORDER)
    assert again.status_code == 200 and again.json()["state"] == "active"
    assert len(connected.posts("/number_orders")) == 1
    assert [a.action for a in audits("number.order_requested")] == ["number.order_requested"]


def test_a_number_the_account_already_has_is_adopted_and_nothing_is_ordered(client, world, connected):
    connected.put_number("+17243504845")
    r = staff(client, "post", "/platform/numbers/order", json={"number": "+17243504845", "expect_monthly_cents": 0, "expect_upfront_cents": 0, "adopt": True})
    assert r.status_code == 201 and r.json()["adopted"] is True and r.json()["state"] == "active" and r.json()["monthly_cents"] is None
    assert connected.writes == [] and row("+17243504845").provider_ref == connected.numbers["+17243504845"]["id"]
    assert audits("number.ordered")[0].detail == {"provider": "telnyx", "adopted": True}


def test_an_adopted_number_with_no_connection_is_put_on_ours(client, world, connected):
    connected.put_number("+17243504845", "")
    assert staff(client, "post", "/platform/numbers/order", json={"number": "+17243504845", "expect_monthly_cents": 0, "expect_upfront_cents": 0, "adopt": True}).status_code == 201
    assert [w["method"] for w in connected.writes] == ["PATCH"] and connected.numbers["+17243504845"]["connection_id"] == CONNECTION_ID


def test_a_number_live_on_another_connection_is_never_moved_by_adopting_it(client, world, connected):
    connected.put_number("+17243504845", "1111")
    r = staff(client, "post", "/platform/numbers/order", json={"number": "+17243504845", "expect_monthly_cents": 0, "expect_upfront_cents": 0, "adopt": True})
    assert r.status_code == 409 and r.json()["detail"]["code"] == "on_other_connection" and r.json()["detail"]["detail"].startswith("That number is in use on another Telnyx connection.")
    assert connected.writes == [] and connected.numbers["+17243504845"]["connection_id"] == "1111" and row("+17243504845") is None


def test_an_order_at_a_price_other_than_the_one_quoted_is_refused_with_the_new_price(client, world, connected):
    connected.offer(N, "1.50", "1.00")
    r = staff(client, "post", "/platform/numbers/order", json=ORDER)
    assert r.status_code == 409 and r.json()["detail"]["code"] == "price_changed"
    assert r.json()["detail"]["monthly_cents"] == 150 and r.json()["detail"]["upfront_cents"] == 100 and "$1.00 once and $1.50 a month" in r.json()["detail"]["detail"]
    assert connected.writes == [] and row() is None


def test_a_number_that_is_not_for_sale_any_more_is_refused(client, world, connected):
    r = staff(client, "post", "/platform/numbers/order", json=ORDER)
    assert r.status_code == 409 and r.json()["detail"] == {"code": "not_available", "detail": "That number was just taken. Search again."}
    assert connected.writes == []


def test_a_number_held_with_another_carrier_is_not_ordered(client, world, connected):
    with SystemSession() as s:
        s.add(HeldNumber(number=N, carrier="htc"))
        s.commit()
    r = staff(client, "post", "/platform/numbers/order", json=ORDER)
    assert r.status_code == 409 and r.json()["detail"]["code"] == "held_elsewhere" and connected.calls == []


def test_an_order_names_a_real_number_and_a_real_organization(client, world, connected):
    assert staff(client, "post", "/platform/numbers/order", json={**ORDER, "number": "7245550123"}).json()["detail"]["code"] == "bad_number"
    r = staff(client, "post", "/platform/numbers/order", json={**ORDER, "tenant_id": str(uuid.uuid4())})
    assert r.status_code == 404 and r.json()["detail"]["code"] == "no_organization" and connected.calls == []
    assert staff(client, "post", "/platform/numbers/order", json={"number": N}).status_code == 422          # the price quoted is required
    assert staff(client, "post", "/platform/numbers/order", json={**ORDER, "expect_upfront_cents": -1}).status_code == 422


def test_an_order_telnyx_fails_leaves_a_failed_row_and_no_organization(client, world, connected):
    connected.offer(N)
    connected.order_outcome = "failure"
    r = staff(client, "post", "/platform/numbers/order", json={**ORDER, "tenant_id": world.a})
    assert r.status_code == 409 and r.json()["detail"]["code"] == "order_failed" and r.json()["detail"]["detail"] == "Telnyx did not complete the order."
    n = row()
    assert (n.state, n.tenant_id, n.state_detail) == ("failed", None, "Telnyx did not complete the order.")
    assert [a.action for a in audits("number.order_failed")] == ["number.order_failed"] and str(audits("number.order_failed")[0].tenant_id) == world.a
    again = staff(client, "post", "/platform/numbers/order", json=ORDER)         # a retry meets the row: no second order, and the way out is said
    assert again.status_code == 409 and again.json()["detail"] == {"code": "held_failed", "detail": "The last order failed: give it back, then order again."}
    assert len(connected.posts("/number_orders")) == 1


def test_an_order_telnyx_refuses_is_failed_and_says_why(client, world, connected):
    connected.offer(N)
    connected.fail_next("POST /number_orders", status=422, title="Insufficient balance")
    r = staff(client, "post", "/platform/numbers/order", json=ORDER)
    assert r.status_code == 409 and r.json()["detail"] == {"code": "order_failed", "detail": "Telnyx refused it: Insufficient balance"}
    assert row().state == "failed" and row().state_detail == "Telnyx refused it: Insufficient balance"


def test_a_key_telnyx_refuses_at_the_order_is_a_502_and_the_row_is_failed(client, world, connected):
    connected.offer(N)
    connected.fail_next("POST /number_orders", status=401, code="10009")
    r = staff(client, "post", "/platform/numbers/order", json=ORDER)
    assert r.status_code == 502 and r.json()["detail"]["code"] == "carrier_refused" and row().state == "failed"
    assert connection().last_error.startswith("Telnyx refused")


def test_telnyx_failing_while_the_number_is_looked_up_is_a_502_and_nothing_is_kept(client, world, connected):
    for _ in range(3):
        connected.fail_next("GET /phone_numbers", status=502)
    assert staff(client, "post", "/platform/numbers/order", json=ORDER).json()["detail"]["code"] == "carrier_unreachable"
    assert row() is None


def test_an_order_whose_answer_is_lost_stays_ordering_and_is_never_placed_twice(client, world, connected):
    connected.offer(N)
    connected.instant_orders = True
    connected.fail_next("POST /number_orders", status=None, applied=True)         # Telnyx took the order; the answer never came
    r = staff(client, "post", "/platform/numbers/order", json=ORDER)
    assert r.status_code == 202 and r.json()["state"] == "ordering" and row().state == "ordering" and row().provider_order_ref == ""
    assert len(connected.posts("/number_orders")) == 1
    again = staff(client, "post", "/platform/numbers/order", json=ORDER)
    assert again.status_code == 200 and again.json()["state"] == "ordering" and len(connected.posts("/number_orders")) == 1
    r = staff(client, "post", f"/platform/numbers/{N}/refresh")                  # the number is on the account: the order is found out
    assert r.status_code == 200 and r.json()["state"] == "active" and row().provider_ref == connected.numbers[N]["id"]


def test_an_order_that_telnyx_has_not_finished_is_202_and_the_refresh_finishes_it(client, world, connected):
    connected.offer(N)
    connected.order_pending_reads = 4                                           # the four looks right after the order all say pending
    r = staff(client, "post", "/platform/numbers/order", json={**ORDER, "tenant_id": world.a})
    assert r.status_code == 202 and r.json()["state"] == "ordering" and row().state == "ordering"
    assert row().provider_order_ref and N not in connected.numbers
    assert [a.action for a in audits("number.ordered")] == []
    r = staff(client, "post", f"/platform/numbers/{N}/refresh")
    assert r.status_code == 200 and r.json()["state"] == "active" and str(row().tenant_id) == world.a
    assert [a.action for a in audits("number.ordered", "number.assigned")] == ["number.ordered", "number.assigned"]


def test_telnyx_going_quiet_while_an_order_is_looked_at_leaves_it_ordering(client, world, connected):
    connected.offer(N)
    for _ in range(3):
        connected.fail_next("GET /number_orders/*", status=500)
    r = staff(client, "post", "/platform/numbers/order", json=ORDER)
    assert r.status_code == 202 and row().state == "ordering" and row().provider_order_ref


def test_a_failure_found_at_the_looks_is_a_409_with_the_reason(client, world, connected):
    connected.offer(N)
    connected.order_outcome = "failure"
    connected.order_pending_reads = 1
    r = staff(client, "post", "/platform/numbers/order", json=ORDER)
    assert r.status_code == 409 and r.json()["detail"]["code"] == "order_failed"


def test_the_number_the_order_made_is_moved_to_our_connection_when_telnyx_put_it_elsewhere(client, world, connected):
    connected.offer(N)
    real = connected._read_order

    def other_connection(oid):
        out = real(oid)
        connected.numbers[N]["connection_id"] = "1111"
        return out
    connected._read_order = other_connection
    assert staff(client, "post", "/platform/numbers/order", json=ORDER).status_code == 201
    assert connected.numbers[N]["connection_id"] == CONNECTION_ID and [w["method"] for w in connected.writes] == ["POST", "PATCH"]


# ---- the numbers table ----

def test_the_numbers_table_keeps_its_keys_and_adds_the_carriers_state_prices_and_911(client, world, connected):
    connected.offer(N)
    staff(client, "post", "/platform/numbers/order", json={**ORDER, "tenant_id": world.a})
    with SystemSession() as s:
        s.add(HeldNumber(number="+17245550100", carrier="htc", note="church", tenant_id=uuid.UUID(world.a)))
        s.commit()
    rows = {r["number"]: r for r in staff(client, "get", "/platform/numbers").json()}
    telnyx_row, htc = rows[N], rows["+17245550100"]
    assert {"number", "tenant_id", "organization", "carrier", "note"} <= set(telnyx_row)
    assert telnyx_row["organization"] == "Cedar Works" and telnyx_row["state"] == "active" and telnyx_row["provider"] == "telnyx"
    assert (telnyx_row["monthly_cents"], telnyx_row["upfront_cents"]) == (100, 100) and telnyx_row["ordered_at"]
    assert telnyx_row["e911"] == {"status": "none", "detail": "", "location_id": None, "address_line": None, "at": None}
    assert htc["provider"] is None and htc["e911"] is None and htc["state"] == "active" and htc["note"] == "church"
    assert "provider_ref" not in json.dumps(rows)


def test_an_adopted_number_can_be_assigned_in_the_same_request(client, world, connected):
    connected.put_number("+17243504845")
    r = staff(client, "post", "/platform/numbers/order", json={"number": "+17243504845", "tenant_id": world.a, "expect_monthly_cents": 0, "expect_upfront_cents": 0, "adopt": True})
    assert r.status_code == 201 and r.json()["tenant_id"] == world.a
    assert [a.action for a in audits("number.ordered", "number.assigned")] == ["number.ordered", "number.assigned"]


def test_an_order_telnyx_calls_done_before_the_number_shows_on_the_account_stays_ordering(client, world, connected):
    connected.offer(N)
    connected._read_order = lambda oid: (200, {"data": {"id": oid, "status": "success"}})          # done, but the number is not on the account yet
    r = staff(client, "post", "/platform/numbers/order", json=ORDER)
    assert r.status_code == 202 and row().state == "ordering" and row().provider_order_ref
    assert [a.action for a in audits("number.ordered")] == []


def test_two_requests_for_one_number_at_once_order_it_once(client, world, connected):
    connected.offer(N)

    def the_other_request_gets_in_first():
        with SystemSession() as s:
            s.add(HeldNumber(number=N, carrier="telnyx", state="ordering", note="the other"))
            s.commit()
    connected.hooks["GET /available_phone_numbers"] = the_other_request_gets_in_first
    r = staff(client, "post", "/platform/numbers/order", json=ORDER)
    assert r.status_code == 200 and r.json()["state"] == "ordering" and connected.posts("/number_orders") == []
    assert row().note == "the other"


def test_a_number_the_account_already_has_is_not_taken_by_an_order_without_adopt(client, world, connected):
    connected.put_number("+17243504845")
    body = {"number": "+17243504845", "expect_monthly_cents": 0, "expect_upfront_cents": 0}
    r = staff(client, "post", "/platform/numbers/order", json=body)
    assert r.status_code == 409 and r.json()["detail"]["code"] == "already_on_account" and connected.writes == []
    with SystemSession() as s:
        assert s.get(HeldNumber, "+17243504845") is None
    assert staff(client, "post", "/platform/numbers/order", json={**body, "adopt": False}).status_code == 409
    assert staff(client, "post", "/platform/numbers/order", json={**body, "adopt": True}).status_code == 201


def test_a_failed_order_is_given_back_and_then_ordered_again(client, world, connected):
    connected.offer(N)
    connected.order_outcome = "failure"
    assert staff(client, "post", "/platform/numbers/order", json=ORDER).status_code == 409
    assert staff(client, "post", "/platform/numbers/order", json=ORDER).json()["detail"]["code"] == "held_failed"
    assert staff(client, "delete", f"/platform/numbers/{N}?confirm=%2B17245550123").status_code == 204
    connected.order_outcome = "success"
    assert staff(client, "post", "/platform/numbers/order", json=ORDER).status_code == 201
