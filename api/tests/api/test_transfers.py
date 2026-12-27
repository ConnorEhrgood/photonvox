"""Moving numbers in from another provider (docs/PORTING.md; app/carrier/ports.py, app/routes/transfers.py), from the check to the sending and the canceling: who may, what is refused before
Telnyx is asked, that nothing is ever sent twice, several orders of one transfer, and that nobody reads the account number, the PIN or another organization's numbers."""
from __future__ import annotations

import json
import logging
import threading
import uuid
from datetime import timedelta

import pytest
from sqlalchemy import select, update

from app import crypto
from app.carrier import port_rules, port_views, ports, service
from app.config import settings
from app.db import SystemSession
from app.models import CarrierConnection, HeldNumber, PbxInstance, PhoneSystem, PortDocument, PortNumber, PortOrder, PortRequest, Tenant, utcnow
from app.routes.transfers import ChangeIn
from tests.api.conftest import auth
from tests.api.transfers import (A, ACCOUNT, B, BASE, HOLDER, NAME, OTHER_AREA, PDF, PIN, PRIVATE, SECRETS, again, api, audits, begin, cancel, confirms, documents, held, look, numbers,
                                 on, orders, pia, put_paper, ready, row, rows, sent, signed, submit, work)  # noqa: F401 - fixtures
from tests.fake_telnyx import CONNECTION_ID, FakeTelnyx, next_weekday


def refused(r, status, code):
    assert (r.status_code, r.json()["detail"]["code"]) == (status, code), r.text
    return r.json()["detail"]


# ---- the switch, and who ----

ROUTES = [("get", ""), ("post", "/check"), ("post", ""), ("get", "/{id}"), ("patch", "/{id}"), ("post", "/{id}/record"), ("get", "/{id}/letter"), ("put", "/{id}/papers/letter"),
          ("get", "/{id}/papers/letter"), ("get", "/{id}/days"), ("post", "/{id}/submit"), ("post", "/{id}/cancel"), ("post", "/{id}/comments"), ("post", "/{id}/refresh")]


def test_switched_off_there_is_nothing_and_nobody_but_staff_learns_that(client, world, connected):
    assert settings.number_transfers is False
    for method, path in ROUTES:
        path = path.format(id=uuid.uuid4())
        assert refused(api(client, method, path), 404, "off")
        assert api(client, method, path, who="a-owner").status_code == 403 and getattr(client, method)(BASE + path).status_code == 401
    assert client.get(f"/tenants/{world.a}/transfers", headers=auth("a-owner")).status_code == 404
    me = client.get("/me", headers=auth("staff")).json()
    assert "features" not in me and "features" not in client.get("/me", headers=auth("a-owner")).json()["tenants"][0]
    assert connected.calls == []


def test_the_web_app_learns_from_me_that_it_is_on(client, world, on):
    assert client.get("/me", headers=auth("staff")).json()["features"] == ["number_transfers"]
    owner = client.get("/me", headers=auth("a-owner")).json()
    assert "features" not in owner and owner["tenants"][0]["features"] == ["number_transfers"]          # (the first is Platform's, which is not theirs)


def test_every_route_is_photon_staffs_and_only_an_administrator_sends_or_cancels(client, world, on, pia):
    for method, path in ROUTES:
        assert api(client, method, path.format(id=uuid.uuid4()), who="tech").status_code == 403
    t = ready(client, world, A, who="pia")                                         # staff prepare all of it
    for what in ("submit", "cancel"):
        d = refused(api(client, "post", f"/{t['id']}/{what}?confirm=1", who="pia"), 403, "platform_administrators_only")
        assert d["detail"] == "Only a platform administrator can send or cancel a transfer. Ask one to do it. Nothing was changed."
    assert confirms(on) == [] and orders(t)[0].status == "draft"
    can = look(client, t, who="pia")["can"]
    assert (can["submit"], can["cancel"], can["edit"]) == (False, False, True) and "administrator" in can["why_not_submit"] and "administrator" in can["why_not_cancel"]
    assert look(client, t)["can"] == {"edit": True, "edit_day": True, "submit": True, "cancel": True, "why_not_submit": "", "why_not_cancel": ""}


def test_a_transfer_that_is_not_there(client, world, on):
    for method, path in ROUTES[3:]:
        body = {"json": {"customer_agreed": True, "text": "x"}} if method == "post" else {"json": {}} if method == "patch" else {"content": PDF, "params": {"signed_on": signed().isoformat()}} if method == "put" else {}
        assert refused(api(client, method, path.format(id=uuid.uuid4()), **body), 404, "no_transfer")


# ---- the check ----

def test_the_check_says_for_each_number_whether_it_can_be_moved_and_why_not(client, world, on):
    client.put("/platform/numbers/+17245550100", headers=auth("staff"), json={"tenant_id": world.a})           # Hickory's
    on.unportable, on.unanswered = {"+17245550199": "No coverage in this area"}, {"+17245550198"}
    typed = ["(724) 555-0142", "724.555.0142", "+18005550100", "+14165550100", "+18765550100", "+19005550100", "911", "+17245550100", "1 724 555 0199", "+17245550198"]
    r = api(client, "post", "/check", json={"numbers": typed})
    assert r.status_code == 200
    said = [(x["number"], x["portable"], x["reason"]) for x in r.json()]
    us = "Only US local numbers can be moved in here."
    assert said == [
        (A, True, ""), (A, False, "This number is in the list twice."), ("+18005550100", False, "Toll-free numbers can't be moved in here yet: they move in another way."),
        ("+14165550100", False, us), ("+18765550100", False, us), ("+19005550100", False, us), ("911", False, "This isn't a phone number of ten digits."),
        ("+17245550100", False, "Photon holds this number already."), ("+17245550199", False, "Telnyx: No coverage in this area"),
        ("+17245550198", False, "Telnyx: it said nothing about this number")]
    [call] = on.calls
    assert call["body"] == {"phone_numbers": [A, "+17245550199", "+17245550198"]}                              # only what Telnyx has to answer
    assert rows(PortRequest) == []


def test_a_check_of_nothing_telnyx_has_to_answer_asks_it_nothing(client, world, on):
    assert api(client, "post", "/check", json={"numbers": ["+18005550100"]}).json()[0]["portable"] is False and on.calls == []
    assert api(client, "post", "/check", json={"numbers": []}).status_code == 422
    assert api(client, "post", "/check", json={"numbers": [A] * 51}).status_code == 422
    on.fail_next("POST /portability_checks", status=503)
    assert refused(api(client, "post", "/check", json={"numbers": [A]}), 502, "carrier_unreachable")


# ---- starting ----

def test_starting_makes_a_draft_there_and_the_numbers_porting_here(client, world, on):
    t = begin(client, world, "(724) 555-0142", B)
    assert (t["state"], t["organization"], t["created_by"], t["error"], [n["state"] for n in t["numbers"]]) == ("draft", "Cedar Works", "Staff", "", ["draft", "draft"])
    [o] = on.port_orders.values()
    assert o["customer_reference"] == f"photonvox:{t['id']}" and o["phone_number_configuration"]["connection_id"] == CONNECTION_ID
    assert {n["number"]: n["order_id"] for n in t["numbers"]} == {A: t["orders"][0]["id"], B: t["orders"][0]["id"]} and t["orders"][0]["count"] == 2
    for n in (A, B):
        h = held(n)
        assert (h.state, h.carrier, str(h.tenant_id), h.provider_ref, h.e911_status) == ("porting", "telnyx", world.a, "", "none")
    assert (utcnow().date() - row(t).created_at.date()).days <= 1 and t["ends_on"] == (port_rules.today(row(t).created_at) + timedelta(days=30)).isoformat()
    [a] = audits("transfer.started")
    assert a.detail == {"numbers": 2} and str(a.tenant_id) == world.a and a.actor_label == "Staff"
    assert api(client, "get").json()[0]["id"] == t["id"]


@pytest.mark.parametrize("carrier", ["htc", "telnyx", "voipms"])
def test_a_number_photon_holds_with_any_carrier_is_refused_before_telnyx_is_asked(client, world, on, carrier):
    with SystemSession() as s:
        s.add(HeldNumber(number=A, tenant_id=uuid.UUID(world.b), carrier=carrier))
        s.commit()
    d = refused(api(client, "post", json={"tenant_id": world.a, "numbers": [A, B]}), 422, "bad_numbers")
    assert d["numbers"] == [{"number": A, "reason": "Photon holds this number already."}]
    assert on.calls == [] and rows(PortRequest) == [] and held(B) is None and str(held(A).tenant_id) == world.b


def test_a_number_in_another_open_transfer_toll_free_foreign_or_twice_is_refused_before_telnyx_is_asked(client, world, on):
    begin(client, world, A)
    on.calls.clear()
    d = refused(api(client, "post", json={"tenant_id": world.b, "numbers": [A, "+18885550100", "+16045550100", B, B, "12"]}), 422, "bad_numbers")
    assert {x["number"]: x["reason"].split(":")[0] for x in d["numbers"]} == {
        A: "This number is in another transfer already.", "+18885550100": "Toll-free numbers can't be moved in here yet", "+16045550100": "Only US local numbers can be moved in here.",
        B: "This number is in the list twice.", "12": "This isn't a phone number of ten digits."}
    assert on.calls == [] and len(rows(PortRequest)) == 1 and held(B) is None


def test_a_number_telnyx_can_not_move_starts_nothing(client, world, on):
    on.unportable = {B: "The number is with a carrier we have no agreement with"}
    d = refused(api(client, "post", json={"tenant_id": world.a, "numbers": [A, B]}), 409, "not_portable")
    assert d["numbers"] == [{"number": B, "reason": "Telnyx: The number is with a carrier we have no agreement with"}]
    assert rows(PortRequest) == [] and held(A) is None and on.port_orders == {}
    on.unportable = {B: ""}
    assert refused(api(client, "post", json={"tenant_id": world.a, "numbers": [B]}), 409, "not_portable")["numbers"][0]["reason"] == "Telnyx: this number can not be moved"
    on.fail_next("POST /portability_checks", status=401, code="10009")
    assert refused(api(client, "post", json={"tenant_id": world.a, "numbers": [A]}), 502, "carrier_refused")["detail"].startswith("Nothing was started. Telnyx refused PhotonVox's key")


def test_never_a_demo_a_simulated_engine_or_an_organization_that_is_not_active(client, world, on):
    def tried():
        return api(client, "post", json={"tenant_id": world.a, "numbers": [A]})
    with SystemSession() as s:
        s.execute(update(Tenant).where(Tenant.id == uuid.UUID(world.a)).values(demo=True))
        s.commit()
    refused(tried(), 409, "demo_never_transferred")
    with SystemSession() as s:
        s.execute(update(Tenant).where(Tenant.id == uuid.UUID(world.a)).values(demo=False))
        i = PbxInstance(name="sim", hostname="sim", database_url_sealed="x", simulated=True)
        s.add(i)
        s.flush()
        s.add(PhoneSystem(tenant_id=uuid.UUID(world.a), instance_id=i.id, domain_name="d", domain_uuid=uuid.uuid4(), draft={"version": 1}))
        s.commit()
    refused(tried(), 409, "demo_never_transferred")
    with SystemSession() as s:
        s.execute(update(PbxInstance).values(simulated=False))
        s.execute(update(Tenant).where(Tenant.id == uuid.UUID(world.a)).values(status="suspended"))
        s.commit()
    refused(tried(), 409, "organization_not_active")
    refused(api(client, "post", json={"tenant_id": str(uuid.uuid4()), "numbers": [A]}), 404, "no_organization")
    assert on.calls == [] and rows(PortRequest) == [] and held(A) is None


def test_without_a_connection_to_telnyx_nothing_can_be_started(client, world, telnyx, monkeypatch):
    monkeypatch.setattr(settings, "number_transfers", True)
    assert refused(api(client, "post", json={"tenant_id": world.a, "numbers": [A]}), 409, "carrier_not_connected")
    assert api(client, "get").json() == []


def test_a_draft_that_telnyx_refuses_leaves_nothing_behind(client, world, on):
    on.fail_next("POST /porting_orders", status=409, code="10038", detail="The account is not in a valid billing state")
    d = refused(api(client, "post", json={"tenant_id": world.a, "numbers": [A, B]}), 502, "carrier_error")
    assert d["detail"] == "Nothing was started. Telnyx refused it: The account is not in a valid billing state"
    assert rows(PortRequest) == rows(PortNumber) == [] and held(A) is None and [a.action for a in audits("transfer.")] == ["transfer.started", "transfer.not_started"]
    assert begin(client, world, A, B)["state"] == "draft"


# ---- never twice: the answers that were lost ----

def test_a_lost_answer_to_the_order_is_looked_up_by_our_reference_and_never_asked_for_again(client, world, on):
    on.fail_next("POST /porting_orders", applied=True)
    t = begin(client, world)
    assert t["orders"] == [] and t["error"] == ports.LOST and t["state"] == "draft" and [m["what"] for m in t["missing"]][0] == "orders"
    assert held(A).state == "porting" and t["can"]["submit"] is False
    refused(submit(client, t), 409, "missing")                                   # ... which looks first, and finds it
    t = look(client, t)
    assert len(t["orders"]) == 1 and t["error"] == "" and {n["order_id"] for n in t["numbers"]} == {t["orders"][0]["id"]}
    assert len(on.posts("/porting_orders")) == 1


def test_the_worker_finds_it_too_and_an_order_that_was_never_made_can_be_canceled_here(client, world, on):
    on.fail_next("POST /porting_orders", status=502)
    t = begin(client, world)
    for path in ("/days", "/letter"):
        refused(api(client, "get", f"/{t['id']}{path}"), 409, "not_there_yet")
    refused(put_paper(client, t, "bill"), 409, "not_there_yet")
    refused(api(client, "post", f"/{t['id']}/comments", json={"text": "hello"}), 409, "not_there_yet")
    refused(api(client, "patch", f"/{t['id']}", json={"day": next_weekday(20).isoformat()}), 409, "not_there_yet")
    r = api(client, "patch", f"/{t['id']}", json={"holder": {"name": NAME}})     # kept here meanwhile
    assert r.status_code == 200 and r.json()["error"] == ports.LOST and r.json()["holder"]["name"] == NAME
    work(utcnow() + timedelta(minutes=1))
    assert look(client, t)["error"] == ports.NONE_THERE and look(client, t)["state"] == "draft"
    assert cancel(client, t).json()["state"] == "canceled" and held(A) is None
    assert len(on.posts("/porting_orders")) == 1 and on.port_orders == {}
    refused(cancel(client, t), 409, "not_now")


def test_a_lost_answer_to_the_sending_is_read_back_and_never_sent_again(client, world, on):
    t = ready(client, world)
    on.fail_next(f"POST /porting_orders/{orders(t)[0].ref}/actions/confirm", applied=True)
    r = submit(client, t)
    assert r.status_code == 200 and (r.json()["state"], r.json()["error"]) == ("waiting", "") and r.json()["submitted_at"]
    refused(submit(client, t), 409, "nothing_to_send")
    assert len(confirms(on)) == 1


def test_sent_or_not_nobody_knows_then_the_page_says_so_and_telnyx_is_asked_first(client, world, on):
    t = ready(client, world)
    ref = orders(t)[0].ref
    on.fail_next(f"POST /porting_orders/{ref}/actions/confirm", status=504)        # lost before it was done
    r = submit(client, t).json()
    assert (r["state"], r["error"]) == ("draft", ports.UNSURE_SENT) and orders(t)[0].sent_at is not None
    on.port(A)["status"]["value"] = "submitted"                                    # ... and then it was there after all
    refused(submit(client, t), 409, "nothing_to_send")
    assert len(confirms(on)) == 1 and look(client, t)["state"] == "waiting" and look(client, t)["error"] == ""


def test_an_answer_that_can_not_be_read_after_the_sending_is_unsure_too(client, world, on):
    t = ready(client, world)
    on.hooks[f"POST /porting_orders/{orders(t)[0].ref}/actions/confirm"] = lambda: [on.fail_next("GET /porting_orders", status=500), on.fail_next("GET /porting_orders", status=500)]
    r = submit(client, t)
    assert r.status_code == 200 and r.json()["error"] == ports.UNSURE_SENT
    assert again(client, t)["state"] == "waiting" and look(client, t)["error"] == ""


def test_two_administrators_at_the_same_moment_send_it_once(client, world, on):
    t = ready(client, world)
    answers = {}

    def other():
        answers["other"] = submit(client, t)
    on.hooks["GET /porting_orders"] = lambda: (threading.Thread(target=other).run())                # while the first one asks Telnyx how it stands
    assert submit(client, t).status_code == 200
    refused(answers["other"], 409, "busy")
    assert len(confirms(on)) == 1


def test_two_transfers_of_the_same_number_at_the_same_moment(client, world, on):
    seen = {}
    on.hooks["POST /portability_checks"] = lambda: seen.update(r=api(client, "post", json={"tenant_id": world.b, "numbers": [B]}))
    refused(api(client, "post", json={"tenant_id": world.a, "numbers": [A, B]}), 409, "numbers_taken")
    assert seen["r"].status_code == 201 and len(rows(PortRequest)) == 1 and held(A) is None and str(held(B).tenant_id) == world.b and len(on.posts("/porting_orders")) == 1


def test_a_person_waits_a_moment_while_the_worker_has_it(client, world, on, monkeypatch):
    t = begin(client, world)
    with SystemSession() as s:
        s.execute(update(PortRequest).values(busy_until=utcnow() + timedelta(minutes=4)))
        s.commit()

    def done(_s):                                                                  # the worker is through with it while we wait
        with SystemSession() as s:
            s.execute(update(PortRequest).values(busy_until=None))
            s.commit()
    monkeypatch.setattr(ports.time, "sleep", done)
    monkeypatch.setattr(ports, "WAIT_S", 5.0)
    assert again(client, t)["state"] == "draft" and row(t).busy_until is None


def test_a_transfer_left_busy_is_free_again_after_five_minutes(client, world, on):
    t = begin(client, world)
    with SystemSession() as s:
        s.execute(update(PortRequest).values(busy_until=utcnow() + timedelta(minutes=4)))
        s.commit()
    refused(api(client, "post", f"/{t['id']}/refresh"), 409, "busy")
    with SystemSession() as s:
        s.execute(update(PortRequest).values(busy_until=utcnow() - timedelta(seconds=1)))
        s.commit()
    assert again(client, t)["state"] == "draft" and row(t).busy_until is None


# ---- the details ----

def test_the_details_go_to_telnyx_whole_since_it_empties_what_a_group_leaves_out(client, world, on):
    t = ready(client, world)
    r = api(client, "patch", f"/{t['id']}", json={"holder": {"name": "Example Bakery Inc"}}).json()
    o = on.port(A)
    assert o["end_user"]["admin"] == {"entity_name": "Example Bakery Inc", "auth_person_name": "Pat Example", "billing_phone_number": A, "account_number": ACCOUNT, "pin_passcode": PIN,
                                      "tax_identifier": None, "business_identifier": None}
    assert o["end_user"]["location"] == {"street_address": "1 Example St", "extended_address": None, "locality": "Washington", "administrative_area": "PA", "postal_code": "15301", "country_code": "US"}
    assert all(o["documents"].values()) and o["phone_number_configuration"]["connection_id"] == CONNECTION_ID and o["misc"] == {"type": "full", "remaining_numbers_action": None, "new_billing_phone_number": None}
    assert r["holder"]["name"] == "Example Bakery Inc" and r["error"] == ""
    assert [c["key"] for c in r["checklist"] if not c["ok"]].count("letter") == 1 and "changed after the letter" in next(c["text"] for c in r["checklist"] if c["key"] == "letter")
    changed = audits("transfer.changed")
    assert [a.detail["fields"] for a in changed] == [["account_number", "address", "billing_number", "day", "name", "pin", "scope", "signer"], ["name"]]


def test_what_somebody_types_is_taken_as_people_write_it(client, world, on):
    t = begin(client, world)
    r = api(client, "patch", f"/{t['id']}", json={"holder": {"billing_number": "(724) 555-0151", "name": "  Example Bakery LLC ", "address": {"street": "1 Example St", "city": "Washington", "state": "pa", "zip": "15301"}},
                                                  "scope": {"type": "partial", "rest": "keep", "new_billing_number": None}})
    assert r.status_code == 200, r.text
    h = r.json()["holder"]
    assert (h["billing_number"], h["name"], h["address"]["state"], r.json()["scope"]["new_billing_number"]) == ("+17245550151", "Example Bakery LLC", "PA", "")
    r = api(client, "patch", f"/{t['id']}", json={"holder": {"signer": "Pat Example"}}).json()                  # what is left out stays
    assert (r["holder"]["billing_number"], r["holder"]["signer"], r["holder"]["name"]) == ("+17245550151", "Pat Example", "Example Bakery LLC")
    assert api(client, "patch", f"/{t['id']}", json={"holder": {"billing_number": None}}).json()["holder"]["billing_number"] == ""
    assert api(client, "patch", f"/{t['id']}", json={"holder": {"billing_number": "12"}}).status_code == 422 == api(client, "patch", f"/{t['id']}", json={"holder": {"address": {"state": "P"}}}).status_code


def test_a_pin_can_be_taken_out_and_a_note_is_no_business_of_telnyxs(client, world, on):
    t = ready(client, world)
    r = api(client, "patch", f"/{t['id']}", json={"holder": {"pin": ""}}).json()
    assert r["holder"]["pin"] == {"set": False} and on.port(A)["end_user"]["admin"]["pin_passcode"] is None and row(t).pin_sealed == ""
    n = len(on.calls)
    assert api(client, "patch", f"/{t['id']}", json={"note": "Moves with the new phones"}).json()["note"] == "Moves with the new phones"
    assert api(client, "patch", f"/{t['id']}", json={"holder": {"pin": ""}, "scope": {"type": "full", "rest": None, "new_billing_number": ""}}).status_code == 200
    assert api(client, "patch", f"/{t['id']}", json={}).status_code == 200 and len(on.calls) == n                 # nothing changed: nothing said
    assert audits("transfer.changed")[-1].detail == {"fields": ["note"]}


def test_what_telnyx_does_not_take_is_saved_here_and_said_and_nothing_can_be_sent_until_it_does(client, world, on):
    t = ready(client, world)
    ref = orders(t)[0].ref
    on.fail_next(f"PATCH /porting_orders/{ref}", status=422, detail=f"postal_code of account {ACCOUNT} is not valid")
    r = api(client, "patch", f"/{t['id']}", json={"holder": {"address": {**HOLDER["address"], "zip": "15302"}}})
    assert r.status_code == 200 and r.json()["holder"]["address"]["zip"] == "15302"
    assert r.json()["error"] == "Saved here, but not at Telnyx yet: Telnyx refused it: postal_code of account … is not valid"
    on.fail_next(f"PATCH /porting_orders/{ref}", status=422, detail="postal_code is not valid")
    d = refused(submit(client, t), 409, "not_sent")
    assert d["detail"].startswith("Nothing was sent. Saved here, but not at Telnyx yet") and confirms(on) == []
    on.fail_next(f"PATCH /porting_orders/{ref}", status=422)
    refused(api(client, "get", f"/{t['id']}/letter"), 409, "not_told")
    assert api(client, "get", f"/{t['id']}/letter").status_code == 200 and look(client, t)["error"] == ""        # told now, and then the letter
    assert on.port(A)["end_user"]["location"]["postal_code"] == "15302"


@pytest.mark.parametrize("scope, billing, sent_scope, missing", [
    ({"type": None}, A, {"type": "full", "remaining_numbers_action": None, "new_billing_phone_number": None}, "scope"),
    ({"type": "partial"}, A, {"type": "partial", "remaining_numbers_action": None, "new_billing_phone_number": None}, "scope"),
    ({"type": "partial", "rest": "keep"}, A, {"type": "partial", "remaining_numbers_action": "keep", "new_billing_phone_number": A}, "scope.new_billing_number"),
    ({"type": "partial", "rest": "keep", "new_billing_number": "+17245550150"}, A, {"type": "partial", "remaining_numbers_action": "keep", "new_billing_phone_number": "+17245550150"}, None),
    ({"type": "partial", "rest": "keep"}, "+17245550151", {"type": "partial", "remaining_numbers_action": "keep", "new_billing_phone_number": "+17245550151"}, None),      # the main number stays
    ({"type": "partial", "rest": "disconnect"}, A, {"type": "partial", "remaining_numbers_action": "disconnect", "new_billing_phone_number": None}, None)])
def test_what_happens_to_the_numbers_that_stay(client, world, on, scope, billing, sent_scope, missing):
    t = ready(client, world)
    r = api(client, "patch", f"/{t['id']}", json={"holder": {"billing_number": billing}, "scope": scope}).json()
    assert [m["what"] for m in r["missing"]] == ([missing] if missing else [])
    if scope["type"]:
        assert on.port(A)["misc"] == sent_scope
    assert submit(client, t).status_code == (409 if missing else 200)


def test_the_number_that_takes_the_main_ones_place_must_be_one_that_stays(client, world, on):
    t = begin(client, world)
    d = refused(api(client, "patch", f"/{t['id']}", json={"scope": {"type": "partial", "rest": "keep", "new_billing_number": B}}), 422, "bad_billing_number")
    assert d["detail"] == "(724) 555-0143 moves too. The account's main number must then be one that stays." and look(client, t)["scope"]["type"] is None


def test_once_sent_the_details_wait_until_telnyx_asks_for_them(client, world, on):
    t = sent(client, world)
    refused(api(client, "patch", f"/{t['id']}", json={"holder": {"name": "X"}}), 409, "not_now")
    refused(put_paper(client, t, "bill"), 409, "not_now")
    refused(api(client, "get", f"/{t['id']}/letter"), 409, "not_now")
    refused(api(client, "post", f"/{t['id']}/record", json={"customer_agreed": True}), 409, "not_now")
    assert look(client, t)["can"]["edit"] is False and api(client, "patch", f"/{t['id']}", json={"note": "still mine"}).status_code == 200


# ---- the day ----

def test_only_a_day_telnyx_offers_a_weekday_and_never_called_confirmed(client, world, on):
    t = begin(client, world)
    monday = next_weekday(10)
    saturday = monday + timedelta(days=5 - monday.weekday())
    on.port_windows = [(monday, monday + timedelta(hours=8)), (saturday, saturday + timedelta(hours=8))]
    offered = api(client, "get", f"/{t['id']}/days").json()
    assert offered == [{"day": monday.date().isoformat(), "from": monday.isoformat(), "to": (monday + timedelta(hours=8)).isoformat()}]           # no Saturday
    for day in (saturday, monday - timedelta(days=1), monday + timedelta(hours=8)):
        refused(api(client, "patch", f"/{t['id']}", json={"day": day.isoformat()}), 409, "day_not_offered")
    assert api(client, "patch", f"/{t['id']}", json={"day": "2027-01-05T15:00:00"}).status_code == 422           # without a time zone nobody knows when it is
    r = api(client, "patch", f"/{t['id']}", json={"day": offered[0]["from"].replace("+00:00", "Z")}).json()
    assert r["day"] == {"wished": monday.isoformat(), "confirmed": None, "change_until": None, "cancel_until": None}
    assert on.port(A)["activation_settings"]["foc_datetime_requested"] == monday.isoformat()
    on.port(A)["activation_settings"]["foc_datetime_actual"] = monday.isoformat()                               # a draft with an "actual" day is still no promise
    r = again(client, t)
    assert r["day"]["confirmed"] is None and r["orders"][0]["confirmed"] is None and client.get(f"/tenants/{world.a}/transfers", headers=auth("a-owner")).json()[0]["day"] is None
    assert api(client, "patch", f"/{t['id']}", json={"day": None}).json()["day"]["wished"] is None
    on.fail_next("GET /porting_orders/*", status=422, detail="no days")
    refused(api(client, "get", f"/{t['id']}/days"), 502, "carrier_error")
    on.fail_next("GET /porting_orders/*", status=422, detail="no days")
    assert refused(api(client, "patch", f"/{t['id']}", json={"day": monday.isoformat()}), 502, "carrier_error")["detail"].startswith("The day wasn't saved.")


def test_the_day_can_be_changed_until_72_hours_before_the_confirmed_one(client, world, on):
    t = sent(client, world)
    late, soon = utcnow() + timedelta(hours=73), utcnow() + timedelta(hours=71)
    on.port_becomes(A, "foc-date-confirmed", day=late)
    r = again(client, t)
    assert (r["state"], r["can"]["edit"], r["can"]["edit_day"]) == ("confirmed", False, True) and r["day"]["change_until"] and r["day"]["confirmed"]
    other = api(client, "get", f"/{t['id']}/days").json()[3]["from"]
    assert api(client, "patch", f"/{t['id']}", json={"day": other}).json()["day"]["wished"] == other
    assert [c["body"] for c in on.calls if c["method"] == "PATCH"][-1] == {"activation_settings": {"foc_datetime_requested": other}}             # the day alone, never the rest
    refused(api(client, "patch", f"/{t['id']}", json={"day": None}), 422, "no_day")
    on.port_becomes(A, "foc-date-confirmed", day=soon)
    assert again(client, t)["can"]["edit_day"] is False
    refused(api(client, "patch", f"/{t['id']}", json={"day": api(client, "get", f"/{begin(client, world, OTHER_AREA)['id']}/days").json()[0]["from"]}), 409, "too_late")
    refused(api(client, "get", f"/{t['id']}/days"), 409, "too_late")


def test_the_day_that_was_chosen_long_ago_is_looked_at_again_before_it_is_sent(client, world, on):
    t = ready(client, world)
    on.port_windows = on.port_windows[3:]
    refused(submit(client, t), 409, "day_not_offered")
    assert confirms(on) == []
    on.fail_next(f"GET /porting_orders/{orders(t)[0].ref}/allowed_foc_windows", status=422, detail="not now")
    refused(submit(client, t), 502, "carrier_error")
    with SystemSession() as s:
        s.execute(update(PortRequest).values(day_wished=utcnow() - timedelta(hours=1)))
        s.commit()
    assert [m["text"] for m in refused(submit(client, t), 409, "missing")["missing"]] == ["The chosen day has passed. Choose another one."]
    assert confirms(on) == []


# ---- papers ----

def test_the_letter_is_telnyxs_filled_in_and_the_signed_one_is_kept_sealed(client, world, on):
    t = begin(client, world)
    d = refused(api(client, "get", f"/{t['id']}/letter"), 409, "missing")
    assert d["detail"] == "The letter is printed with these details. Fill in the name on the old provider's account." and [m["what"] for m in d["missing"]] == [
        "holder.name", "holder.signer", "holder.billing_number", "holder.address"]
    api(client, "patch", f"/{t['id']}", json={"holder": HOLDER})
    r = api(client, "get", f"/{t['id']}/letter")
    assert r.status_code == 200 and r.content.startswith(b"%PDF") and NAME.encode() in r.content and r.headers["content-type"] == "application/pdf"
    assert r.headers["content-disposition"].startswith("attachment") and r.headers["cache-control"] == "no-store" and r.headers["x-content-type-options"] == "nosniff"
    refused(api(client, "get", f"/{t['id']}/papers/letter"), 404, "no_letter")
    when = signed(3)
    out = put_paper(client, t, "letter", signed_on=when, name="C:\\Users\\Pat\\Example <letter>.pdf").json()
    paper = out["papers"]["letter"]
    assert (paper["name"], paper["size"], paper["signed_on"], paper["too_old_on"]) == ("Example letter.pdf", len(PDF), when.isoformat(), (when + timedelta(days=60)).isoformat())
    [doc] = on.documents.values()
    assert doc["content"] == PDF and doc["filename"] == "letter.pdf" and on.port(A)["documents"]["loa"] in on.documents
    with SystemSession() as s:
        [kept] = s.execute(select(PortDocument.sealed)).scalars()
    assert PDF not in kept and crypto.unseal_bytes(kept) == PDF
    r = api(client, "get", f"/{t['id']}/papers/letter")
    assert r.content == PDF and r.headers["content-disposition"] == 'attachment; filename="signed-letter.pdf"'
    assert [a.actor_label for a in audits("transfer.letter_read")] == ["Staff"]


def test_the_bill_goes_to_telnyx_and_is_not_kept_and_the_letter_stays_linked(client, world, on):
    t = begin(client, world)
    assert put_paper(client, t, "letter", signed_on=signed()).status_code == 200
    loa = on.port(A)["documents"]["loa"]
    r = put_paper(client, t, "bill", content=b"\x89PNG\r\n\x1a\n" + b"x" * 20, signed_on=signed(10), name="").json()
    assert (r["papers"]["bill"]["name"], r["papers"]["bill"]["too_old_on"]) == ("bill", (signed(10) + timedelta(days=30)).isoformat())
    assert on.port(A)["documents"]["loa"] == loa and on.documents[on.port(A)["documents"]["invoice"]]["filename"] == "bill.png"
    with SystemSession() as s:
        assert s.execute(select(PortDocument.sealed).where(PortDocument.kind == "bill")).scalar() is None
    assert put_paper(client, t, "letter", content=b"\xff\xd8\xff\xe0xx", signed_on=signed(1)).status_code == 200         # signed again: the first one stays on record
    assert [d.kind for d in documents(t)] == ["letter", "bill", "letter"] and look(client, t)["papers"]["letter"]["signed_on"] == signed(1).isoformat()


@pytest.mark.parametrize("kind, content, days_ago, status, code", [
    ("letter", b"PK\x03\x04", 1, 422, "paper_type"), ("letter", b"", 1, 422, "paper_type"), ("letter", PDF, None, 422, "paper_date"), ("letter", PDF, -1, 422, "paper_date"),
    ("letter", PDF, 60, 422, "paper_date"), ("bill", PDF, 30, 422, "paper_date"), ("letter", b"%PDF-" + b"x" * (5 * 1024 * 1024), 1, 413, "paper_size")])
def test_a_paper_that_does_not_count_never_reaches_telnyx(client, world, on, kind, content, days_ago, status, code):
    t = begin(client, world)
    n = len(on.calls)
    refused(put_paper(client, t, kind, content=content, signed_on=signed(days_ago) if days_ago is not None else None), status, code)
    assert len(on.calls) == n and documents(t) == []


def test_a_paper_of_the_last_day_and_of_the_largest_size_counts(client, world, on):
    t = begin(client, world)
    big = b"%PDF-" + b"x" * (5 * 1024 * 1024 - 5)
    assert put_paper(client, t, "letter", content=big, signed_on=signed(59)).status_code == 200 and documents(t)[0].size == 5 * 1024 * 1024
    assert api(client, "put", f"/{t['id']}/papers/other", content=PDF).status_code == 422


def test_an_upload_that_fails_halfway_keeps_nothing_and_a_new_one_goes_whole(client, world, on):
    t = begin(client, world)
    ref = orders(t)[0].ref
    for where, status in (("POST /documents", None), (f"PATCH /porting_orders/{ref}", 422)):
        on.fail_next(where, status=status, detail="no")
        r = put_paper(client, t, "letter", signed_on=signed())
        assert r.status_code == 502 and r.json()["detail"]["detail"].startswith("The file isn't at Telnyx. Upload it again.") and documents(t) == []
    assert put_paper(client, t, "letter", signed_on=signed()).status_code == 200 and [d.kind for d in documents(t)] == ["letter"]


# ---- sending ----

def test_a_draft_says_everything_that_is_missing_in_the_order_of_the_steps(client, world, on):
    t = begin(client, world)
    d = refused(submit(client, t), 409, "missing")
    assert [m["what"] for m in d["missing"]] == ["holder.name", "holder.signer", "holder.billing_number", "holder.account_number", "holder.address", "scope", "papers.letter", "papers.bill", "day"]
    assert d["detail"] == "Fill in the name on the old provider's account." == look(client, t)["can"]["why_not_submit"] and confirms(on) == []


def test_it_is_sent_once_with_how_many_numbers_typed_back(client, world, on):
    t = ready(client, world)
    for confirm in ("1", "", "3"):
        r = api(client, "post", f"/{t['id']}/submit" + (f"?confirm={confirm}" if confirm else ""))
        assert refused(r, 422, "confirm_required")["detail"] == "Send how many numbers it is (2) as `confirm` to do this."
    r = submit(client, t).json()
    assert (r["state"], r["orders"][0]["telnyx_status"], [n["state"] for n in r["numbers"]]) == ("waiting", "in-process", ["waiting", "waiting"])
    assert r["submitted_at"] and r["missing"] == [] and r["ends_on"] is None and r["orders"][0]["support_key"].startswith("sr_") and row(t).submitted_by_label == "Staff"
    assert r["checklist"][3] == {"key": "letter", "ok": True, "text": "The letter was 2 days old when the transfer was sent.", "link": None}
    refused(submit(client, t), 409, "nothing_to_send")
    assert len(confirms(on)) == 1 and held(A).state == "porting"
    [a] = audits("transfer.sent")
    assert a.detail == {"orders": 1, "numbers": 2}
    assert r["can"]["submit"] is False and r["can"]["why_not_submit"] == ""


def test_the_organization_is_looked_at_again_before_it_is_sent(client, world, on):
    t = ready(client, world)
    with SystemSession() as s:
        s.execute(update(Tenant).where(Tenant.id == uuid.UUID(world.a)).values(status="suspended"))
        s.commit()
    refused(submit(client, t), 409, "organization_not_active")
    with SystemSession() as s:
        s.execute(update(Tenant).where(Tenant.id == uuid.UUID(world.a)).values(status="active", demo=True))
        s.commit()
    refused(submit(client, t), 409, "demo_never_transferred")
    assert confirms(on) == []


def test_a_number_that_left_the_stock_meanwhile_stops_the_sending(client, world, on):
    t = ready(client, world)
    with SystemSession() as s:                                                    # as a version before this one lets staff do
        s.get(HeldNumber, A).tenant_id = uuid.UUID(world.b)
        s.commit()
    d = refused(submit(client, t), 409, "missing")
    assert d["missing"][0]["what"] == "numbers" and d["detail"].startswith("(724) 555-0142: Photon's number stock doesn't have it on its way") and confirms(on) == []


def test_a_refusal_is_told_with_what_telnyx_still_wants_and_nothing_is_sent(client, world, on):
    t = ready(client, world)
    ref = orders(t)[0].ref
    on.requirements = [{"missing": True, "requirement_type": {"name": "Latest Invoice"}}, {"missing": False, "requirement_type": {"name": "LOA"}}, {"missing": True}]
    on.fail_next(f"POST /porting_orders/{ref}/actions/confirm", status=422, detail="the requirements of the porting order are not met")
    d = refused(submit(client, t), 409, "not_sent")
    assert d["detail"] == ("Nothing was sent. Telnyx refused it: the requirements of the porting order are not met It still wants: Latest Invoice, something it doesn't name.")
    r = look(client, t)
    assert r["state"] == "draft" and r["submitted_at"] is None and orders(t)[0].sent_at is None and [a.action for a in audits("transfer.")][-2:] == ["transfer.sent", "transfer.not_sent"]
    on.fail_next(f"POST /porting_orders/{ref}/actions/confirm", status=422, detail="no")
    on.fail_next(f"GET /porting_orders/{ref}/requirements", status=404)
    assert refused(submit(client, t), 409, "not_sent")["detail"] == "Nothing was sent. Telnyx refused it: no"
    on.fail_next(f"POST /porting_orders/{ref}/actions/confirm", status=401, code="10009")
    assert "refused PhotonVox's key" in refused(submit(client, t), 409, "not_sent")["detail"]
    assert submit(client, t).json()["state"] == "waiting"


def test_nothing_is_sent_while_telnyx_can_not_say_how_it_stands(client, world, on):
    t = ready(client, world)
    for _ in range(2):
        on.fail_next("GET /porting_orders", status=500)
    d = refused(submit(client, t), 502, "carrier_unreachable")
    assert d["detail"] == "Nothing was sent. Telnyx is not answering right now. Try again in a minute." and confirms(on) == []


def test_a_request_that_takes_too_long_stops_and_says_so(client, world, on, monkeypatch):
    t = ready(client, world)
    monkeypatch.setattr(ports, "WORK_S", -1.0)
    assert refused(submit(client, t), 502, "out_of_time")["detail"] == "Nothing was sent. This took too long, so PhotonVox stopped. Look at the transfer, then try again."
    assert confirms(on) == []


# ---- several orders of one transfer ----

def test_one_transfer_becomes_several_orders_and_one_is_refused_while_the_other_is_confirmed(client, world, on):
    on.by_area = True
    t = ready(client, world, A, OTHER_AREA)
    assert len(t["orders"]) == 2 and [o["count"] for o in t["orders"]] == [1, 1] and len(on.documents) == 4                 # each has both papers of its own
    assert submit(client, t).json()["state"] == "waiting" and len(confirms(on)) == 2
    day = next_weekday(12)
    on.port_becomes(A, "foc-date-confirmed", day=day)
    r = again(client, t)
    assert r["state"] == "waiting" and r["day"]["confirmed"] is None and r["day"]["cancel_until"] == (day - timedelta(hours=48)).isoformat()      # not every number has its day
    on.port_becomes(OTHER_AREA, "exception", [on.detail("ENTITY_NAME_MISMATCH", "The name does not match.", ("end_user.admin.entity_name",)), on.detail("INVALID_OR_MISSING_INVOICE", "No bill.", paper="invoice")])
    r = again(client, t)
    assert r["state"] == "attention" and r["day"]["confirmed"] is None and {n["number"]: n["state"] for n in r["numbers"]} == {A: "confirmed", OTHER_AREA: "attention"}
    bad = next(o for o in r["orders"] if o["state"] == "attention")
    assert [(p["code"], p["fix"], p["paper"]) for p in bad["problems"]] == [("ENTITY_NAME_MISMATCH", "holder.name", None), ("INVALID_OR_MISSING_INVOICE", None, "bill")]
    assert r["ends_on"] == bad["problems"][0]["ends_on"] == (port_rules.today(utcnow()) + timedelta(days=14)).isoformat()
    assert api(client, "get").json()[0]["text"] == "The name does not match." and api(client, "get").json()[0]["day"] == day.isoformat()          # (the list: the part that has one)
    # corrected, and sent again: only the one that was refused, and the other keeps its day
    before = json.dumps(on.port(A), sort_keys=True)
    r = api(client, "patch", f"/{t['id']}", json={"holder": {"name": "EXAMPLE BAKERY LLC"}, "day": api(client, "get", f"/{t['id']}/days").json()[4]["from"]})
    assert r.status_code == 200 and put_paper(client, t, "bill").status_code == 200 and on.port(OTHER_AREA)["end_user"]["admin"]["entity_name"] == "EXAMPLE BAKERY LLC"
    assert json.dumps(on.port(A), sort_keys=True) == before
    r = submit(client, t).json()
    assert r["state"] == "waiting" and len(confirms(on)) == 3 and confirms(on)[-1]["path"].split("/")[2] == on.port(OTHER_AREA)["id"]
    on.port_becomes(OTHER_AREA, "foc-date-confirmed", day=day + timedelta(days=1))
    r = again(client, t)
    assert r["state"] == "confirmed" and r["day"]["confirmed"] == day.isoformat() and sorted(o["confirmed"] for o in r["orders"]) == [day.isoformat(), (day + timedelta(days=1)).isoformat()]
    assert client.get(f"/tenants/{world.a}/transfers", headers=auth("a-owner")).json() == [
        {"numbers": [OTHER_AREA], "state": "confirmed", "day": (day + timedelta(days=1)).isoformat()}, {"numbers": [A], "state": "confirmed", "day": day.isoformat()}]


def test_one_order_is_not_taken_the_other_goes(client, world, on):
    on.by_area = True
    t = ready(client, world, A, OTHER_AREA)
    on.fail_next(f"POST /porting_orders/{on.port(OTHER_AREA)['id']}/actions/confirm", status=422, detail="the bill can not be read")
    r = submit(client, t)
    assert r.status_code == 200 and r.json()["error"] == "Telnyx didn't take 1 of 2 orders. Telnyx refused it: the bill can not be read"
    assert {n["number"]: n["state"] for n in r.json()["numbers"]} == {A: "waiting", OTHER_AREA: "draft"} and r.json()["submitted_at"]
    assert again(client, t)["error"].startswith("Telnyx didn't take 1 of 2")          # stays until somebody does something about it
    before = json.dumps(on.port(A), sort_keys=True)
    r = api(client, "patch", f"/{t['id']}", json={"holder": {"name": "Example Bakery Inc"}})       # the one that waits for us can be corrected while the other is under way
    assert r.status_code == 200 and r.json()["can"]["edit"] is True and on.port(OTHER_AREA)["end_user"]["admin"]["entity_name"] == "Example Bakery Inc"
    assert json.dumps(on.port(A), sort_keys=True) == before
    r = submit(client, t).json()
    assert r["error"] == "" and r["state"] == "waiting" and len(confirms(on)) == 3


def test_each_order_has_a_letter_of_its_own(client, world, on):
    on.by_area = True
    t = begin(client, world, A, OTHER_AREA)
    api(client, "patch", f"/{t['id']}", json={"holder": HOLDER})
    assert "2 orders" in refused(api(client, "get", f"/{t['id']}/letter"), 409, "several_letters")["detail"]
    of = {n["number"]: n["order_id"] for n in t["numbers"]}
    for n in (A, OTHER_AREA):
        r = api(client, "get", f"/{t['id']}/letter?order={of[n]}")
        assert r.status_code == 200 and n[1:].encode() in r.content
    refused(api(client, "get", f"/{t['id']}/letter?order={uuid.uuid4()}"), 409, "not_there_yet")
    on.fail_next(f"GET /porting_orders/{on.port(A)['id']}/loa_template", status=404)
    refused(api(client, "get", f"/{t['id']}/letter?order={of[A]}"), 502, "carrier_error")


def test_a_number_telnyx_made_no_order_for_stops_the_sending(client, world, on):
    on.left_out = {B}
    t = ready_but_for_numbers(client, world)
    d = refused(submit(client, t), 409, "missing")
    assert d["missing"] == [{"what": "numbers", "text": "Telnyx made no order for (724) 555-0143. Cancel this transfer and start again, or ask Telnyx's porting team."}]
    assert confirms(on) == []


def ready_but_for_numbers(client, world):
    t = begin(client, world)
    api(client, "patch", f"/{t['id']}", json={"holder": HOLDER, "scope": {"type": "full"}, "day": api(client, "get", f"/{t['id']}/days").json()[0]["from"]})
    put_paper(client, t, "letter", signed_on=signed())
    put_paper(client, t, "bill")
    return look(client, t)


def test_an_order_that_telnyx_splits_later_is_followed(client, world, on):
    t = sent(client, world)
    on.port_becomes(A, "exception", [on.detail("OTHER", "Ask the old provider.")])
    new = on.split(B)
    new["status"] = {"value": "in-process", "details": []}
    r = again(client, t)
    assert len(r["orders"]) == 2 and {n["number"]: n["state"] for n in r["numbers"]} == {A: "attention", B: "waiting"} and [o["count"] for o in r["orders"]] == [1, 1]
    new["status"] = {"value": "exception", "details": []}
    new["documents"] = {"loa": None, "invoice": None}
    assert {m["what"] for m in again(client, t)["missing"]} == {"papers.letter", "papers.bill"}                 # the new one has no papers


def test_an_answer_to_a_change_that_is_about_something_else_is_not_believed(client, world, on):
    t = begin(client, world)
    first = on._port
    on._port = lambda method, what, o, body: (200, {"data": {"id": "another", "status": {"value": "ported"}}}) if first(method, what, o, body) and method == "PATCH" else first(method, what, o, body)
    r = api(client, "patch", f"/{t['id']}", json={"holder": HOLDER}).json()
    assert r["state"] == "draft" and r["error"] == "" and on.port(A)["end_user"]["admin"]["entity_name"] == NAME
    assert put_paper(client, t, "bill").json()["state"] == "draft" and orders(t)[0].bill_ref in on.documents


def test_a_number_somebody_added_at_telnyx_is_not_ours_to_say_anything_about(client, world, on):
    t = begin(client, world, A)
    on.port(A)["phone_numbers"].append({"phone_number": "17245550177"})
    r = again(client, t)
    assert [n["number"] for n in r["numbers"]] == [A] and r["orders"][0]["count"] == 1 and held("+17245550177") is None


def test_somebody_elses_orders_are_never_taken_for_ours(client, world, on):
    t = begin(client, world)
    on._new_port(["+17245550177"], "photonvox:somebody-else")
    on.filter_ignored = True
    assert len(again(client, t)["orders"]) == 1 and len(orders(t)) == 1
    on.port_orders.clear()
    on._new_port([A], "test-93e77321")                                              # the sandbox answers for a deleted order with one like this
    assert again(client, t)["state"] == "canceled"                                  # ours was a draft, and Telnyx has it no more


# ---- a status or a code nobody knows ----

def test_a_status_or_a_code_nobody_knows_needs_somebody_to_look(client, world, on):
    t = sent(client, world)
    on.port_becomes(A, "awaiting-telepathy")
    r = again(client, t)
    assert (r["state"], r["orders"][0]["telnyx_status"], r["orders"][0]["problems"], r["ends_on"]) == ("attention", "awaiting-telepathy", [], None)
    assert api(client, "get").json()[0]["text"] == "Telnyx shows a state PhotonVox doesn't know." and r["can"]["submit"] is False and r["missing"] == []
    refused(submit(client, t), 409, "nothing_to_send")
    on.port_becomes(A, "in-process", [on.detail("MOON_IN_THE_WRONG_PHASE", "The moon is in the wrong phase.", ("moon.phase",))])
    r = again(client, t)
    assert r["state"] == "attention" and [(p["code"], p["text"], p["fix"], p["paper"], p["ends_on"]) for p in r["orders"][0]["problems"]] == [
        ("MOON_IN_THE_WRONG_PHASE", "The moon is in the wrong phase.", None, None, None)]
    on.port_becomes(A, "in-process", [on.detail("LSR_PENDING", "Still being processed.")])
    assert again(client, t)["state"] == "waiting" and len(confirms(on)) == 1


# ---- canceling ----

def test_a_draft_is_deleted_and_its_numbers_leave_the_stock(client, world, on):
    t = ready(client, world)
    refused(cancel(client, t, confirm=1), 422, "confirm_required")
    r = cancel(client, t).json()
    assert (r["state"], r["orders"][0]["telnyx_status"], [n["state"] for n in r["numbers"]]) == ("canceled", "deleted", ["canceled", "canceled"]) and on.port_orders == {}
    assert held(A) is None and held(B) is None and r["can"] == {"edit": False, "edit_day": False, "submit": False, "cancel": False, "why_not_submit": "This transfer is over.",
                                                                "why_not_cancel": "This transfer is over."}
    x = row(t)
    assert x.account_number_sealed == x.pin_sealed == "" and r["holder"]["account_number"] == {"set": False, "ends_in": ""} and r["holder"]["pin"] == {"set": False} and x.closed_at
    assert [a.detail["named"] for a in audits("number.transfer_canceled")] == [False, False] and documents(t)[0].kind == "letter"               # the signed letter stays on record
    refused(api(client, "patch", f"/{t['id']}", json={"note": "x"}), 409, "not_now")
    refused(api(client, "get", f"/{t['id']}/letter"), 409, "not_now")
    refused(api(client, "get", f"/{t['id']}/days"), 409, "not_now")
    refused(api(client, "post", f"/{t['id']}/comments", json={"text": "x"}), 409, "not_now")
    refused(submit(client, t), 409, "not_now")
    n = len(on.calls)
    assert again(client, t)["state"] == "canceled" and len(on.calls) == n                                          # over: Telnyx is asked nothing more
    assert begin(client, world)["state"] == "draft"                                                                # and it can be started again


def test_one_under_way_is_asked_to_stop_and_is_canceled_when_telnyx_says_so(client, world, on):
    t = sent(client, world)
    on.port_becomes(A, "foc-date-confirmed", day=utcnow() + timedelta(hours=49))
    r = cancel(client, t).json()
    assert (r["state"], r["orders"][0]["telnyx_status"]) == ("canceling", "cancel-pending") and held(A).state == "porting" and row(t).pin_sealed
    n = len([c for c in on.calls if c["path"].endswith("/actions/cancel")])
    assert cancel(client, t).json()["state"] == "canceling" and len([c for c in on.calls if c["path"].endswith("/actions/cancel")]) == n == 1       # asked once
    on.port_becomes(A, "cancelled")
    r = again(client, t)
    assert r["state"] == "canceled" and held(A) is None and row(t).pin_sealed == "" and row(t).cancel_asked_by_label == "Staff"


@pytest.mark.parametrize("status, hours, words", [
    ("foc-date-confirmed", 47, "The numbers move in less than 48 hours. Now only Telnyx can stop it, by phone."),
    ("activation-in-progress", 1, "Some of the numbers are moving right now, so this can't be canceled any more."),
    ("ported", -1, "Some of the numbers are moving right now, so this can't be canceled any more.")])
def test_never_in_the_last_48_hours_nor_while_numbers_move(client, world, on, status, hours, words):
    t = sent(client, world)
    on.port_becomes(A, status, day=utcnow() + timedelta(hours=hours))               # since the page was drawn: Telnyx is asked first
    assert refused(cancel(client, t), 409, "too_late")["detail"] == words
    assert not [c for c in on.calls if c["path"].endswith("/actions/cancel")] and look(client, t)["can"]["why_not_cancel"] == words


def test_a_cancel_that_telnyx_did_not_answer_is_looked_at_again(client, world, on):
    t = sent(client, world)
    ref = orders(t)[0].ref
    on.fail_next("GET /porting_orders", status=422, detail="no")
    assert refused(cancel(client, t), 502, "carrier_error")["detail"].startswith("Nothing was canceled.")
    on.fail_next(f"POST /porting_orders/{ref}/actions/cancel", status=500)
    r = cancel(client, t).json()
    assert r["state"] == "waiting" and r["error"] == ports.UNSURE_CANCELED + "Telnyx is not answering right now. Try again in a minute."
    on.hooks[f"POST /porting_orders/{ref}/actions/cancel"] = lambda: on.fail_next("GET /porting_orders", status=422, detail="gone fishing")
    r = cancel(client, t).json()
    assert r["error"].startswith(ports.UNSURE_CANCELED) and r["state"] == "waiting"
    assert again(client, t)["state"] == "canceling" and look(client, t)["error"] == ""


def test_an_order_telnyx_stopped_showing_needs_somebody_to_ask_and_can_be_given_up_here(client, world, on):
    t = sent(client, world)
    [ref] = on.port_orders
    order = on.port_orders.pop(ref)
    r = again(client, t)
    assert (r["state"], r["orders"][0]["telnyx_status"], r["orders"][0]["problems"][0]["code"]) == ("attention", "missing", "MISSING") and held(A).state == "porting"
    assert on.calls[-1]["path"] == f"/porting_orders/{ref}"                          # asked for by its id before anybody concludes that
    assert r["can"]["submit"] is False and r["can"]["edit"] is False and r["missing"] == [] and refused(submit(client, t), 409, "nothing_to_send")
    refused(api(client, "get", f"/{t['id']}/days"), 409, "not_now")
    on.port_orders[ref] = order                                                      # back again: as if nothing had been
    assert again(client, t)["state"] == "waiting"
    del on.port_orders[ref]
    assert again(client, t)["state"] == "attention" and cancel(client, t).json()["state"] == "canceled" and held(A) is None


def test_one_odd_answer_is_no_proof_that_an_order_is_gone(client, world, on):
    t = sent(client, world, A)
    draft = begin(client, world, B)
    first = on._porting
    on._porting = lambda method, path, query, body: (200, {"data": [], "meta": {}}) if (method, path) == ("GET", "/porting_orders") else first(method, path, query, body)
    assert again(client, t)["state"] == "waiting" and again(client, draft)["state"] == "draft" and held(B).state == "porting"
    on._port = lambda *a: (200, {"data": None})                                       # an answer without an order says nothing
    refused(api(client, "post", f"/{t['id']}/refresh"), 502, "carrier_unreachable")
    on._port = lambda method, what, o, body: (200, {"data": {**o, "customer_reference": "test-93e77321"}})       # the sandbox's, for one it doesn't have
    assert again(client, draft)["state"] == "canceled"


def test_canceled_by_telnyx_while_somebody_cancels_it_here(client, world, on):
    t = sent(client, world)
    on.port_becomes(A, "cancelled")
    refused(cancel(client, t), 409, "not_now")
    assert look(client, t)["state"] == "canceled" and held(A) is None


# ---- secrets ----

def everything_said(caplog, client, on, t):
    """Every answer, log line and audit row there is about this transfer, and every row's repr."""
    out = [json.dumps(look(client, t)), json.dumps(api(client, "get").json()), client.get(f"/tenants/{t['tenant_id']}/transfers", headers=auth("a-owner")).text, caplog.text,
           *(json.dumps(a.detail, default=str) + a.target_id + a.actor_label for a in audits())]
    with SystemSession() as s:
        out += [repr(x) for m in (PortRequest, PortOrder, PortNumber, PortDocument) for x in s.execute(select(m)).scalars()]
        out += [c.last_error for c in s.execute(select(CarrierConnection)).scalars()]
    return out


def test_the_account_number_and_the_pin_are_nowhere_but_at_telnyx_and_sealed_and_are_deleted_at_the_end(client, world, on, caplog):
    caplog.set_level(logging.DEBUG)
    said = []
    t = ready(client, world)
    ref = orders(t)[0].ref
    x = row(t)
    assert crypto.unseal(x.account_number_sealed) == ACCOUNT and crypto.unseal(x.pin_sealed) == PIN and ACCOUNT not in json.dumps(x.holder)
    assert look(client, t)["holder"]["account_number"] == {"set": True, "ends_in": "1234"} and look(client, t)["holder"]["pin"] == {"set": True}
    # Telnyx repeats them in everything it says
    echo = f"account_number {ACCOUNT} and pin {PIN} do not match"
    on.fail_next(f"PATCH /porting_orders/{ref}", status=422, detail=echo)
    said.append(api(client, "patch", f"/{t['id']}", json={"holder": {"signer": "Sam Example"}}).text)
    for where in (f"GET /porting_orders/{ref}/allowed_foc_windows", f"GET /porting_orders/{ref}/loa_template", "POST /documents", f"POST /porting_orders/{ref}/comments", "GET /porting_orders",
                  "POST /porting/customer_service_records/phone_number_coverages"):
        on.fail_next(where, status=422, detail=echo)
    said += [api(client, "get", f"/{t['id']}/days").text, api(client, "get", f"/{t['id']}/letter").text, put_paper(client, t, "bill").text,
             api(client, "post", f"/{t['id']}/comments", json={"text": "x"}).text, api(client, "post", f"/{t['id']}/refresh").text,
             api(client, "post", f"/{t['id']}/record", json={"customer_agreed": True}).text]
    on.fail_next(f"POST /porting_orders/{ref}/actions/confirm", status=422, detail=echo)
    said.append(submit(client, t).text)
    assert submit(client, t).status_code == 200
    on.port_becomes(A, "exception", [on.detail("ACCOUNT_NUMBER_MISMATCH", echo, ("end_user.admin.account_number",))])
    on.telnyx_says(on.port(A), f"They say that {ACCOUNT} with PIN {PIN} is wrong.")
    r = again(client, t)
    assert r["orders"][0]["problems"][0]["text"] == "account_number … and pin … do not match" and r["comments"][0]["text"] == "They say that … with PIN … is wrong."
    said.append(api(client, "patch", f"/{t['id']}", json={"holder": {"account_number": ACCOUNT * 9, "pin": PIN * 9}}).text)               # a refused value is not said back
    said += everything_said(caplog, client, on, t)
    for secret in SECRETS:
        assert not [x for x in said if secret in x], secret
    assert len(said) > 15
    on.port_becomes(A, "cancelled")
    again(client, t)
    x = row(t)
    assert (x.account_number_sealed, x.pin_sealed, x.record_account_sealed) == ("", "", "")


def test_names_and_addresses_are_in_no_log_line_and_no_audit_row(client, world, on, caplog):
    caplog.set_level(logging.DEBUG)
    t = sent(client, world)
    on.port_becomes(A, "exception", [on.detail("ENTITY_NAME_MISMATCH", f"{NAME} is not the name")])
    work(utcnow() + timedelta(hours=1))
    cancel(client, t)
    logged = caplog.text + json.dumps([[a.action, a.target_id, a.detail] for a in audits()], default=str)
    assert "transfer" in logged and not [p for p in (*PRIVATE, *SECRETS, "15301") if p in logged]


def test_a_refused_request_is_answered_without_what_was_typed(client, world, on):
    t = begin(client, world)
    bad = {"holder": {"name": NAME + "<", "account_number": "9" * 61, "pin": "8" * 31, "billing_number": "12345", "address": {**HOLDER["address"], "zip": "1530x"}}}
    r = api(client, "patch", f"/{t['id']}", json=bad)
    assert r.status_code == 422 and "input" not in r.text and not [x for x in (NAME, "9" * 61, "8" * 31, "1530x", "Example St") if x in r.text]
    said = repr(ChangeIn(holder={"account_number": "9" * 20, "pin": PIN}))
    assert "9" * 20 not in said and PIN not in said and "**" in said


def test_a_papers_name_is_not_in_the_web_servers_log(client, world, on):
    from app.routes.transfers import WithoutFileNames
    line = logging.LogRecord("uvicorn.access", 20, "x", 1, '%s - "%s %s HTTP/%s" %d', ("10.0.0.1", "PUT", "/platform/transfers/abc/papers/letter?name=Pat%20Example.pdf&signed_on=2026-12-20", "1.1", 200), None)
    assert WithoutFileNames().filter(line) and "Pat" not in line.getMessage() and "/platform/transfers/abc/papers/letter?…" in line.getMessage()
    other = logging.LogRecord("uvicorn.access", 20, "x", 1, "plain", None, None)
    assert WithoutFileNames().filter(other) and other.getMessage() == "plain"
    assert any(isinstance(f, WithoutFileNames) for f in logging.getLogger("uvicorn.access").filters)


def test_a_short_account_number_is_not_given_away_by_its_end(client, world, on):
    t = begin(client, world)
    assert api(client, "patch", f"/{t['id']}", json={"holder": {"account_number": "A-12345"}}).json()["holder"]["account_number"] == {"set": True, "ends_in": ""}


# ---- the customer ----

def test_a_customer_reads_only_its_own_numbers_state_and_day(client, world, on):
    t = sent(client, world)
    with SystemSession() as s:
        s.add(PortRequest(id=(x := uuid.uuid4()), tenant_id=uuid.UUID(world.b), note="secret"))
        s.add(PortNumber(request_id=x, number=OTHER_AREA))
        s.commit()
    path = f"/tenants/{world.a}/transfers"
    for who in ("a-owner", "a-admin", "tech", "a-admin-s1"):
        assert client.get(path, headers=auth(who)).json() == [{"numbers": [A, B], "state": "waiting", "day": None}], who
    assert client.get(path, headers=auth("b-owner")).status_code == 404 and client.get(path, headers=auth("a-user")).status_code == 403
    assert client.get(f"/tenants/{world.b}/transfers", headers=auth("b-owner")).json() == [{"numbers": [OTHER_AREA], "state": "draft", "day": None}]
    cancel(client, t)
    on.port_becomes(A, "cancelled")
    again(client, t)
    assert client.get(path, headers=auth("a-owner")).json() == [{"numbers": [A, B], "state": "canceled", "day": None}]
    with SystemSession() as s:
        s.execute(update(PortRequest).where(PortRequest.id == uuid.UUID(t["id"])).values(closed_at=utcnow() - timedelta(days=31)))
        s.commit()
    assert client.get(path, headers=auth("a-owner")).json() == []


# ---- the old provider's record ----

FOUND = {"carrier_name": "EXAMPLE TELEPHONE CO", "associated_phone_numbers": ["17245550142", "+17245550150", "x"],
         "admin": {"name": "EXAMPLE BAKERY LLC", "billing_phone_number": "17245550142", "account_number": "77665544", "authorized_person_name": "PAT EXAMPLE"},
         "address": {"administrative_area": "pa", "locality": "WASHINGTON", "postal_code": "15301", "street_address": "1 EXAMPLE STREET"}}


def ask(client, t, agreed=True):
    return api(client, "post", f"/{t['id']}/record", json={"customer_agreed": agreed})


def test_the_old_providers_record_is_asked_for_once_with_the_customers_yes_and_can_be_taken_over(client, world, on):
    t = begin(client, world)
    refused(ask(client, t, False), 422, "customer_must_agree")
    refused(api(client, "patch", f"/{t['id']}", json={"from_record": True}), 409, "no_record")
    r = ask(client, t)
    assert r.status_code == 202 and r.json()["record"]["state"] == "asked" and r.json()["record"]["holder"] is None and r.json()["record"]["numbers"] == []
    refused(ask(client, t), 409, "record_asked")
    [(rid, rec)] = on.records.items()
    assert rec["asked_with"] is None and rec["phone_number"] == A                                  # nothing more than the provider wants to know
    assert again(client, t)["record"]["state"] == "asked"
    on.record_done(rid, result=FOUND)
    r = again(client, t)["record"]
    assert (r["state"], r["provider"], r["numbers"]) == ("got", "EXAMPLE TELEPHONE CO", [A, "+17245550150"])
    assert r["holder"] == {"name": "EXAMPLE BAKERY LLC", "signer": "PAT EXAMPLE", "billing_number": A, "account_number": {"set": True, "ends_in": "5544"},
                           "address": {"street": "1 EXAMPLE STREET", "unit": "", "city": "WASHINGTON", "state": "PA", "zip": "15301"}}
    assert look(client, t)["holder"]["name"] == ""                                                  # nothing is taken over by itself
    r = api(client, "patch", f"/{t['id']}", json={"from_record": True, "holder": {"signer": "Pat Example"}, "scope": {"type": "full"}}).json()
    assert r["holder"] == {"name": "EXAMPLE BAKERY LLC", "signer": "Pat Example", "billing_number": A, "account_number": {"set": True, "ends_in": "5544"}, "pin": {"set": False},
                           "address": {"street": "1 EXAMPLE STREET", "unit": "", "city": "WASHINGTON", "state": "PA", "zip": "15301"}}
    assert on.port(A)["end_user"]["admin"]["account_number"] == "77665544" and "77665544" not in json.dumps(r) and crypto.unseal(row(t).account_number_sealed) == "77665544"
    # "all numbers", and the record knows one more on the account: it would be cut off
    assert next(m for m in r["missing"] if m["what"] == "scope")["text"].startswith("The old provider's record has (724) 555-0150 on this account, not in this transfer")
    assert "scope" not in [m["what"] for m in api(client, "patch", f"/{t['id']}", json={"scope": {"type": "partial", "rest": "disconnect"}}).json()["missing"]]
    assert api(client, "patch", f"/{t['id']}", json={"from_record": True, "holder": {"account_number": "A-1"}}).status_code == 200 and crypto.unseal(row(t).account_number_sealed) == "A-1"
    assert [a.detail for a in audits("transfer.record_asked")] == [{"customer_agreed": True}]


def test_what_the_provider_wants_to_know_first(client, world, on):
    t = begin(client, world)
    on.coverage = {"has_csr_coverage": True, "additional_data_required": ["name", "pin", "zip_code", "customer_code"]}
    assert refused(ask(client, t), 409, "record_needs")["detail"] == "The old provider wants to know first: the name on the account, the PIN, the ZIP code, a customer code."
    on.coverage["additional_data_required"] = ["name", "zip_code"]
    api(client, "patch", f"/{t['id']}", json={"holder": {**HOLDER, "address": {**HOLDER["address"], "zip": "15301-1234"}}})
    assert ask(client, t).json()["record"]["state"] == "asked"
    assert [r["asked_with"] for r in on.records.values()] == [{"name": NAME, "zip_code": "15301"}]                      # and not the account number or the PIN nobody asked for
    for coverage, words in (({"has_csr_coverage": False, "reason": "Not supported"}, " (Not supported)"), ({"has_csr_coverage": False}, "")):
        on.coverage = coverage
        t2 = begin(client, world, "+17245550144" if words else "+17245550145")
        assert refused(ask(client, t2), 409, "no_record_there")["detail"] == f"Telnyx can't ask this provider for its record{words}. Take the details from the customer's bill."
    assert len(on.records) == 1


def test_a_record_that_is_refused_fails_or_never_comes(client, world, on):
    t = begin(client, world)
    on.fail_next("POST /porting/customer_service_records", status=422, detail="not today")
    r = ask(client, t).json()["record"]
    assert (r["state"], r["detail"]) == ("failed", "Telnyx refused it: not today") and ask(client, t).json()["record"]["state"] == "asked"
    [rid] = on.records
    on.record_done(rid, "failed", error_message="CSR information not available.")
    assert again(client, t)["record"]["detail"] == "CSR information not available."
    ask(client, t)
    on.record_done(list(on.records)[-1], "completed", result=None)
    assert again(client, t)["record"]["detail"] == "The old provider gave no record."
    ask(client, t)
    with SystemSession() as s:
        s.execute(update(PortRequest).values(record_asked_at=utcnow() - timedelta(hours=25)))
        s.commit()
    assert again(client, t)["record"]["detail"] == "The old provider didn't answer within a day."


def test_a_lost_answer_about_the_record_is_looked_up_and_not_asked_for_again(client, world, on):
    t = begin(client, world)
    on.fail_next("POST /porting/customer_service_records", applied=True)
    assert ask(client, t).json()["record"]["state"] == "asked" and row(t).record_ref == ""
    on.record_done(next(iter(on.records)), result={**FOUND, "admin": {**FOUND["admin"], "account_number": ""}})
    r = again(client, t)["record"]
    assert r["state"] == "got" and r["holder"]["account_number"] == {"set": False, "ends_in": ""} and len(on.posts("/porting/customer_service_records")) == 1
    assert api(client, "patch", f"/{t['id']}", json={"from_record": True}).json()["holder"]["account_number"]["set"] is False
    t2 = begin(client, world, OTHER_AREA)
    on.fail_next("POST /porting/customer_service_records", status=500)                                        # never made
    ask(client, t2)
    assert again(client, t2)["record"]["state"] == "asked"
    with SystemSession() as s:
        s.execute(update(PortRequest).values(record_asked_at=utcnow() - timedelta(minutes=16)))
        s.commit()
    assert again(client, t2)["record"]["detail"] == "Telnyx never got the question. Ask again."
    ask(client, t2)
    [rid] = [i for i, x in on.records.items() if x["phone_number"] == OTHER_AREA]
    on.fail_next(f"GET /porting/customer_service_records/{rid}", status=404)
    assert again(client, t2)["record"]["state"] == "asked"                                                    # a refusal of the one question leaves the rest alone
    for _ in range(2):
        on.fail_next(f"GET /porting/customer_service_records/{rid}", status=500)
    refused(api(client, "post", f"/{t2['id']}/refresh"), 502, "carrier_unreachable")
    assert cancel(client, t2).json()["record"]["state"] == "none"


# ---- comments ----

def test_the_conversation_with_telnyxs_porting_team(client, world, on):
    on.by_area = True
    t = sent(client, world, A, OTHER_AREA)
    on.port_becomes(OTHER_AREA, "exception", [on.detail("OTHER")])
    again(client, t)
    r = api(client, "post", f"/{t['id']}/comments", json={"text": "Which name do they have?\nWe ask the customer."})
    assert r.status_code == 201 and [(c["from"], c["text"]) for c in r.json()["comments"]] == [("photon", "Which name do they have?\nWe ask the customer.")]
    assert on.port_comments[0]["porting_order_id"] == on.port(OTHER_AREA)["id"]                               # on the one that needs attention
    on.telnyx_says(on.port(OTHER_AREA), "EXAMPLE BAKERY\x07 LLC")
    assert [(c["from"], c["text"]) for c in again(client, t)["comments"]] == [("photon", "Which name do they have?\nWe ask the customer."), ("telnyx", "EXAMPLE BAKERY  LLC")]
    assert len(again(client, t)["comments"]) == 2
    where = f"/porting_orders/{on.port(OTHER_AREA)['id']}/comments"
    on.fail_next(f"POST {where}", applied=True)
    assert refused(api(client, "post", f"/{t['id']}/comments", json={"text": "again"}), 502, "carrier_unreachable")["detail"].startswith("Look whether the comment is there before you send it again.")
    assert len([c for c in on.calls if (c["method"], c["path"]) == ("POST", where)]) == 2
    on.fail_next(f"POST {where}", status=422, detail="too long")
    assert refused(api(client, "post", f"/{t['id']}/comments", json={"text": "again"}), 502, "carrier_error")["detail"] == "Telnyx refused it: too long"
    on.fail_next(f"GET {where}", status=422)
    assert api(client, "post", f"/{t['id']}/comments", json={"text": "one more"}).status_code == 201 and again(client, t)["comments"][-1]["text"] == "one more"
    for text in ("", "  ", "x" * 2001, "a\x00b"):
        assert api(client, "post", f"/{t['id']}/comments", json={"text": text}).status_code == 422
    assert all("Which" not in json.dumps(a.detail) for a in audits())


def test_a_draft_that_was_talked_about_shows_the_answer_too(client, world, on):
    t = begin(client, world)
    again(client, t)
    assert not [c for c in on.calls if c["path"].endswith("/comments")]                                        # nobody said anything: nothing to look for
    api(client, "post", f"/{t['id']}/comments", json={"text": "Can this one be moved?"})
    on.telnyx_says(on.port(A), "Yes.")
    assert [c["text"] for c in again(client, t)["comments"]] == ["Can this one be moved?", "Yes."]


def test_the_worker_reads_the_same_as_the_button_and_the_list_is_open_ones_first(client, world, on):
    first = begin(client, world, A)
    cancel(client, first)
    second = begin(client, world, B)
    third = begin(client, world, OTHER_AREA)
    assert [x["id"] for x in api(client, "get").json()] == [third["id"], second["id"], first["id"]]
    assert set(api(client, "get").json()[0]) == {"id", "tenant_id", "organization", "state", "count", "first_number", "canceled", "day", "wished", "created_at", "checked_at", "code", "text"}


def test_the_operators_client_and_the_pages_view_never_show_the_key(on):
    assert "KEY" not in repr(on.client()) and isinstance(on, FakeTelnyx) and service.client_factory is not None and port_views.OVER
