"""A Telnyx number's life after the order (app/carrier/service.py, app/routes/platform.py): its 911 registration with Telnyx (every refusal, the address
Telnyx can not use, the address record shared, the slow answer, the lost one), its removal, its read-back, its assignment, its release, and what the
organization's admins are shown of it."""
import json
import uuid

import pytest
from sqlalchemy import select

from app import crypto
from app.carrier import telnyx as t
from app.db import SystemSession
from app.models import AuditLog, EmergencyLocation, HeldNumber, PbxInstance, PhoneSystem, Tenant
from tests.api.conftest import auth, pull
from tests.fake_telnyx import DEFAULT_KEY

N, N2 = "+17243504845", "+17243504846"
QN, QN2 = "%2B17243504845", "%2B17243504846"           # the number as a query value (a bare + would read as a space)
TOS = "You must accept the Emergency Terms of Service before you can enable emergency services for a phone number."
ADDR = {"street": "57 East Chestnut Street", "unit": "", "city": "Washington", "state": "PA", "zip": "15301"}
FLOOR = {**ADDR, "unit": "Floor 2"}


def staff(client, method, path, **kw):
    return getattr(client, method)(path, headers=auth("staff"), **kw)


def audits(*actions):
    with SystemSession() as s:
        return [a for a in s.execute(select(AuditLog).order_by(AuditLog.id)).scalars() if not actions or a.action in actions]


def row(number=N):
    with SystemSession() as s:
        return s.get(HeldNumber, number)


def make_number(fake, number, tenant=None, **kw):
    """A Telnyx number on the account and held by Photon, in service."""
    account = fake.put_number(number)
    with SystemSession() as s:
        s.add(HeldNumber(number=number, tenant_id=uuid.UUID(tenant) if tenant else None, carrier="telnyx", state=kw.pop("state", "active"),
                         provider_ref=kw.pop("provider_ref", account["id"]), **kw))
        s.commit()
    return account


def make_location(world, key="main", address=ADDR, status="validated", tenant=None, site=None):
    with SystemSession() as s:
        loc = EmergencyLocation(tenant_id=uuid.UUID(tenant or world.a), site_id=uuid.UUID(site or world.a1), key=key, address=dict(address), status=status)
        s.add(loc)
        s.commit()
        return str(loc.id)


@pytest.fixture()
def office(world, connected):
    """Cedar Works: a validated 911 location at its main site and a Telnyx number assigned to it."""
    loc = make_location(world)
    account = make_number(connected, N, world.a)
    return {"loc": loc, "id": account["id"]}


def register(client, loc, number=N):
    return staff(client, "post", f"/platform/numbers/{number}/e911", json={"location_id": loc})


def phone_system(tenant, **kw):
    with SystemSession() as s:
        i = PbxInstance(name=f"i-{uuid.uuid4().hex[:6]}", hostname="h", database_url_sealed=crypto.seal("postgresql+psycopg://x"), simulated=kw.pop("simulated", False))
        s.add(i)
        s.flush()
        s.add(PhoneSystem(tenant_id=uuid.UUID(tenant), instance_id=i.id, domain_name=f"{uuid.uuid4().hex[:6]}.sip.test", domain_uuid=uuid.uuid4(), **kw))
        s.commit()


# ---- registering ----

def test_a_registration_makes_the_address_record_turns_911_on_and_is_registered_when_telnyx_says_active(client, world, office, connected):
    r = register(client, office["loc"])
    assert r.status_code == 200, r.text
    e = r.json()["e911"]
    assert r.json()["number"] == N and e["status"] == "registered" and e["location_id"] == office["loc"] and e["address_line"] == "57 East Chestnut Street, Washington, PA 15301"
    n = row()
    assert (n.e911_status, str(n.e911_location_id), n.e911_at is not None) == ("registered", office["loc"], True) and n.e911_address_ref in connected.addresses
    assert [(c["method"], c["path"]) for c in connected.writes] == [("POST", "/addresses/actions/validate"), ("POST", "/addresses"),
                                                                    ("POST", f"/phone_numbers/{office['id']}/actions/enable_emergency")]
    made = connected.posts("/addresses")[0]["body"]
    assert made["business_name"] == "Cedar Works" and made["customer_reference"] == f"photonvox:{office['loc']}" and made["street_address"] == "57 East Chestnut Street"
    assert connected.posts(f"/phone_numbers/{office['id']}/actions/enable_emergency")[0]["body"] == {"emergency_enabled": True, "emergency_address_id": n.e911_address_ref}
    got = audits("number.e911_requested", "number.e911_registered")
    assert [a.action for a in got] == ["number.e911_requested", "number.e911_registered"] and all(str(a.tenant_id) == world.a for a in got)
    assert "Chestnut" not in json.dumps([a.detail for a in audits()]) and DEFAULT_KEY not in json.dumps([a.detail for a in audits()])


def test_the_same_registration_again_asks_telnyx_nothing(client, world, office, connected):
    register(client, office["loc"])
    before = len(connected.calls)
    r = register(client, office["loc"])
    assert r.status_code == 200 and r.json()["e911"]["status"] == "registered" and len(connected.calls) == before
    assert [a.action for a in audits("number.e911_requested")] == ["number.e911_requested"]


def test_two_numbers_at_one_address_share_one_address_record(client, world, office, connected):
    make_number(connected, N2, world.a)
    register(client, office["loc"])
    r = register(client, office["loc"], N2)
    assert r.json()["e911"]["status"] == "registered" and len(connected.posts("/addresses")) == 1 and len(connected.posts("/addresses/actions/validate")) == 1
    assert row(N).e911_address_ref == row(N2).e911_address_ref
    assert len([w for w in connected.writes if w["path"].endswith("enable_emergency")]) == 2


def test_a_slow_answer_is_202_in_progress_until_a_read_back_says_active(client, world, office, connected):
    connected.async_emergency = True
    r = register(client, office["loc"])
    assert r.status_code == 202 and r.json()["e911"]["status"] == "provisioning" and row().e911_status == "provisioning"
    assert audits("number.e911_registered") == []
    assert register(client, office["loc"]).status_code == 200            # asking again while it is in progress writes nothing more
    assert len(connected.posts("/addresses")) == 1
    first = staff(client, "post", f"/platform/numbers/{N}/refresh")
    assert first.status_code == 200 and first.json()["e911"]["status"] == "provisioning" and audits("number.e911_registered") == []
    second = staff(client, "post", f"/platform/numbers/{N}/refresh")
    assert second.json()["e911"]["status"] == "registered" and [a.action for a in audits("number.e911_registered")] == ["number.e911_registered"]
    assert second.json()["state"] == "active"


def test_a_registration_telnyx_fails_to_provision_is_failed_with_a_sentence(client, world, office, connected):
    connected.async_emergency, connected.emergency_outcome = True, "provisioning-failed"
    register(client, office["loc"])
    staff(client, "post", f"/platform/numbers/{N}/refresh")
    e = staff(client, "post", f"/platform/numbers/{N}/refresh").json()["e911"]
    assert e["status"] == "failed" and e["detail"].startswith("Telnyx could not set up 911 for this number")
    assert row().e911_status == "failed" and [a.action for a in audits("number.e911_failed")] == ["number.e911_failed"]
    connected.async_emergency, connected.emergency_outcome = False, "active"       # staff correct it in Telnyx and register again
    again = register(client, office["loc"])
    assert again.status_code == 200 and again.json()["e911"]["status"] == "registered"


def test_an_address_telnyx_validates_only_by_hand_is_failed_with_the_85009_sentence(client, world, office, connected):
    connected.fail_next(f"POST /phone_numbers/{office['id']}/actions/enable_emergency", status=422, code="85009")
    r = register(client, office["loc"])
    assert r.status_code == 200 and r.json()["e911"] == {**r.json()["e911"], "status": "failed", "detail": t.BY_HAND}
    assert row().e911_detail == t.BY_HAND and [a.action for a in audits("number.e911_failed")] == ["number.e911_failed"]


def test_an_address_telnyx_can_not_use_is_refused_with_its_suggestion_and_writes_nothing(client, world, office, connected):
    connected.invalid_addresses["57 East Chestnut Street"] = {"suggested": {"street_address": "57 E Chestnut St", "extended_address": "", "locality": "Washington",
                                                                           "administrative_area": "PA", "postal_code": "15301-1234"}}
    r = register(client, office["loc"])
    assert r.status_code == 422 and r.json()["detail"]["code"] == "address_invalid"
    assert r.json()["detail"]["suggested"] == {"street": "57 E Chestnut St", "unit": "", "city": "Washington", "state": "PA", "zip": "15301-1234"}
    assert r.json()["detail"]["detail"].startswith("Telnyx can not use this address for 911:")
    assert connected.posts("/addresses") == [] and not [w for w in connected.writes if "enable_emergency" in w["path"]]
    n = row()
    assert (n.e911_status, n.e911_address_ref, n.e911_location_id) == ("none", "", None)
    connected.invalid_addresses["57 East Chestnut Street"] = {"errors": [{"detail": "The house number is missing"}]}
    r = register(client, office["loc"])
    assert r.status_code == 422 and r.json()["detail"]["suggested"] is None and "house number is missing" in r.json()["detail"]["detail"]


def test_telnyx_failing_before_the_number_is_touched_is_a_502_and_the_number_stays_as_it_was(client, world, office, connected):
    connected.fail_next("POST /addresses/actions/validate", status=503)
    r = register(client, office["loc"])
    assert r.status_code == 502 and r.json()["detail"]["code"] == "carrier_unreachable" and row().e911_status == "none"
    connected.fail_next("POST /addresses", status=422, title="Bad address")
    r = register(client, office["loc"])
    assert r.status_code == 502 and r.json()["detail"] == {"code": "carrier_error", "detail": "Telnyx refused it: Bad address"} and row().e911_status == "none"


def test_a_registration_whose_answer_is_lost_is_in_progress_for_the_sweep_to_settle(client, world, office, connected):
    connected.fail_next(f"POST /phone_numbers/{office['id']}/actions/enable_emergency", status=None, applied=True)
    r = register(client, office["loc"])
    assert r.status_code == 202 and r.json()["e911"]["status"] == "provisioning"
    assert staff(client, "post", f"/platform/numbers/{N}/refresh").json()["e911"]["status"] == "registered"          # Telnyx did take it


def test_a_key_telnyx_refuses_while_registering_is_a_502_and_the_number_is_not_left_registered(client, world, office, connected):
    connected.fail_next(f"POST /phone_numbers/{office['id']}/actions/enable_emergency", status=401, code="10009")
    r = register(client, office["loc"])
    assert r.status_code == 502 and r.json()["detail"]["code"] == "carrier_refused"
    n = row()
    assert (n.e911_status, n.e911_detail) == ("failed", t.REFUSED_KEY) and connected.numbers[N]["emergency_enabled"] is False        # nothing was done at Telnyx
    assert [a.action for a in audits("number.e911_failed")] == ["number.e911_failed"]


@pytest.mark.parametrize("make,expect", [
    ("htc", (409, "not_telnyx")), ("ordering", (409, "not_active")), ("stock", (409, "not_assigned")), ("demo", (409, "demo_never_registered")),
    ("simulated", (409, "demo_never_registered")), ("none", (404, "no_number"))])
def test_every_refusal_is_plain_and_asks_telnyx_nothing(client, world, connected, make, expect):
    loc = make_location(world)
    number = "+17245550150"
    if make == "htc":
        with SystemSession() as s:
            s.add(HeldNumber(number=number, carrier="htc", tenant_id=uuid.UUID(world.a)))
            s.commit()
    elif make == "none":
        pass
    else:
        make_number(connected, number, None if make == "stock" else world.a, **({"state": "ordering", "provider_ref": ""} if make == "ordering" else {}))
    if make == "demo":
        with SystemSession() as s:
            s.get(Tenant, uuid.UUID(world.a)).demo = True
            s.commit()
    if make == "simulated":
        phone_system(world.a, simulated=True)
    r = register(client, loc, number)
    assert (r.status_code, r.json()["detail"]["code"]) == expect
    assert connected.writes == [] and audits("number.e911_requested") == []


def test_the_location_must_exist_be_validated_and_be_the_numbers_own_organizations(client, world, office, connected):
    assert register(client, str(uuid.uuid4())).json()["detail"]["code"] == "no_location"
    pending = make_location(world, key="pending", status="pending")
    other = make_location(world, key="main", tenant=world.b, site=world.b1)
    for bad in (pending, other):
        r = register(client, bad)
        assert r.status_code == 422 and r.json()["detail"]["code"] == "location_not_validated"
    assert staff(client, "post", f"/platform/numbers/{N}/e911", json={"location_id": "nope"}).status_code == 422
    assert connected.writes == []


def test_registering_without_a_connection_is_refused(client, world, telnyx):
    loc = make_location(world)
    make_number(telnyx, N, world.a)
    r = register(client, loc)
    assert r.status_code == 409 and r.json()["detail"]["code"] == "carrier_not_connected"


def test_the_locations_a_number_may_be_registered_at_are_its_organizations_validated_ones(client, world, office):
    make_location(world, key="floor-2", address=FLOOR, site=world.a2)
    make_location(world, key="draft", status="pending")
    make_location(world, key="theirs", tenant=world.b, site=world.b1)
    r = staff(client, "get", f"/platform/numbers/{N}/e911/locations")
    assert r.status_code == 200
    assert [(x["key"], x["site_name"], x["address_line"]) for x in r.json()] == [
        ("floor-2", "Annex", "57 East Chestnut Street, Floor 2, Washington, PA 15301"), ("main", "Main office", "57 East Chestnut Street, Washington, PA 15301")]
    assert r.json()[1]["id"] == office["loc"] and r.json()[1]["address"] == ADDR
    assert staff(client, "get", "/platform/numbers/+17245550999/e911/locations").status_code == 404


def test_locations_need_an_assigned_telnyx_number(client, world, connected):
    make_number(connected, N)
    assert staff(client, "get", f"/platform/numbers/{N}/e911/locations").json()["detail"]["code"] == "not_assigned"
    with SystemSession() as s:
        s.add(HeldNumber(number="+17245550100", carrier="htc"))
        s.commit()
    assert staff(client, "get", "/platform/numbers/+17245550100/e911/locations").json()["detail"]["code"] == "not_telnyx"


# ---- a changed address, a lost registration ----

def test_a_registered_number_whose_sites_address_changed_reads_stale_to_staff_and_needs_attention_to_the_customer(client, world, office, connected):
    register(client, office["loc"])
    with SystemSession() as s:
        s.get(EmergencyLocation, uuid.UUID(office["loc"])).address = FLOOR           # replaced in place: the same location id
        s.commit()
    rows = {r["number"]: r for r in staff(client, "get", "/platform/numbers").json()}
    assert rows[N]["e911"]["status"] == "stale" and rows[N]["e911"]["address_line"].endswith("Floor 2, Washington, PA 15301")
    mine = client.get(f"/tenants/{world.a}/numbers", headers=auth("a-admin")).json()
    assert mine[0]["e911"] == {"state": "needs_attention", "text": "911 for this number needs attention. Contact Photon."}
    r = register(client, office["loc"])                                                 # registered again at the new address: a new record
    assert r.json()["e911"]["status"] == "registered" and len(connected.posts("/addresses")) == 2


def test_the_sweeps_read_back_notices_a_registration_telnyx_lost(client, world, office, connected):
    register(client, office["loc"])
    connected.numbers[N].update(emergency_enabled=False, emergency_status="disabled", emergency_address_id="")
    r = staff(client, "post", f"/platform/numbers/{N}/refresh")
    assert r.json()["e911"]["status"] == "failed" and r.json()["e911"]["detail"] == "Telnyx shows 911 turned off for this number."
    assert [a.action for a in audits("number.e911_lost")] == ["number.e911_lost"]
    again = staff(client, "post", f"/platform/numbers/{N}/refresh")
    assert again.json()["e911"]["status"] == "failed" and len(audits("number.e911_lost")) == 1


@pytest.mark.parametrize("change,detail", [
    (dict(emergency_status="deprovisioning"), "Telnyx is turning 911 off for this number."),
    (dict(emergency_address_id="another"), "Telnyx has a different 911 address on this number.")])
def test_what_else_telnyx_can_say_of_a_registered_number(client, world, office, connected, change, detail):
    register(client, office["loc"])
    connected.numbers[N].update(change)
    assert staff(client, "post", f"/platform/numbers/{N}/refresh").json()["e911"]["detail"] == detail


def test_a_number_telnyx_no_longer_has_is_failed_and_so_not_in_service(client, world, office, connected):
    register(client, office["loc"])
    del connected.numbers[N]
    r = staff(client, "post", f"/platform/numbers/{N}/refresh")
    assert r.json()["state"] == "failed" and row().state_detail == "Telnyx no longer has this number."


def test_refreshing_a_read_telnyx_can_not_answer_is_a_502_and_changes_nothing(client, world, office, connected):
    register(client, office["loc"])
    for _ in range(3):
        connected.fail_next("GET /phone_numbers", status=502)
    assert staff(client, "post", f"/platform/numbers/{N}/refresh").json()["detail"]["code"] == "carrier_unreachable"
    assert row().e911_status == "registered"


# ---- removing a registration ----

def test_a_registration_is_removed_at_telnyx_and_forgotten(client, world, office, connected):
    register(client, office["loc"])
    n_ref = row().e911_address_ref
    r = staff(client, "delete", f"/platform/numbers/{N}/e911?confirm={QN}")
    assert r.status_code == 200 and r.json()["e911"]["status"] == "none"
    n = row()
    assert (n.e911_status, n.e911_address_ref, n.e911_location_id, n.e911_address_hash, n.e911_at) == ("none", "", None, "", None)
    assert connected.numbers[N]["emergency_enabled"] is False
    assert connected.writes[-1]["body"] == {"emergency_enabled": False, "emergency_address_id": n_ref} and [a.action for a in audits("number.e911_removed")] == ["number.e911_removed"]
    before = len(connected.calls)
    assert staff(client, "delete", f"/platform/numbers/{N}/e911?confirm={QN}").status_code == 200 and len(connected.calls) == before         # nothing registered: nothing asked


def test_a_registration_is_not_removed_while_a_phone_system_names_the_number(client, world, office, connected):
    register(client, office["loc"])
    phone_system(world.a, draft={"numbers": {N: {"site": world.a1}}})
    r = staff(client, "delete", f"/platform/numbers/{N}/e911?confirm={QN}")
    assert r.status_code == 409 and r.json()["detail"]["code"] == "in_use" and row().e911_status == "registered"


def test_removing_a_registration_when_telnyx_is_down_changes_nothing(client, world, office, connected):
    register(client, office["loc"])
    connected.fail_next(f"POST /phone_numbers/{office['id']}/actions/enable_emergency", status=500)
    assert staff(client, "delete", f"/platform/numbers/{N}/e911?confirm={QN}").status_code == 502 and row().e911_status == "registered"
    with SystemSession() as s:
        s.add(HeldNumber(number="+17245550100", carrier="htc"))
        s.commit()
    assert staff(client, "delete", "/platform/numbers/+17245550100/e911").json()["detail"]["code"] == "not_telnyx"
    assert staff(client, "delete", "/platform/numbers/+17245550999/e911").status_code == 404


# ---- assigning ----

def test_assigning_a_telnyx_number_keeps_its_carrier_and_its_note(client, world, connected):
    make_number(connected, N, note="front desk")
    r = staff(client, "put", f"/platform/numbers/{N}", json={"tenant_id": world.a})            # what the Number stock page sends
    assert r.status_code == 200 and r.json() == {"number": N, "tenant_id": world.a}
    n = row()
    assert (n.carrier, n.note, str(n.tenant_id)) == ("telnyx", "front desk", world.a)
    staff(client, "put", f"/platform/numbers/{N}", json={"tenant_id": world.a, "note": "changed"})
    assert row().note == "changed"
    staff(client, "put", f"/platform/numbers/{N}", json={"tenant_id": world.a, "carrier": "telnyx"})                 # naming the same carrier is fine
    assert row().carrier == "telnyx"


def test_a_telnyx_number_is_added_by_ordering_and_its_carrier_never_changes(client, world, connected):
    r = staff(client, "put", "/platform/numbers/+17245550150", json={"carrier": "telnyx"})
    assert r.status_code == 422 and r.json()["detail"]["code"] == "carrier_by_order" and row("+17245550150") is None
    make_number(connected, N)
    r = staff(client, "put", f"/platform/numbers/{N}", json={"carrier": "htc"})
    assert r.status_code == 422 and r.json()["detail"]["code"] == "carrier_fixed" and row().carrier == "telnyx"
    new = staff(client, "put", "/platform/numbers/+17245550151", json={})                      # a new number is HTC's, as before
    assert new.status_code == 200 and row("+17245550151").carrier == "htc" and row("+17245550151").note == ""
    staff(client, "put", "/platform/numbers/+17245550152", json={"carrier": "other", "note": "n"})
    assert (row("+17245550152").carrier, row("+17245550152").note) == ("other", "n")


def test_a_registered_number_does_not_change_organization_until_its_registration_is_removed(client, world, office, connected):
    register(client, office["loc"])
    r = staff(client, "put", f"/platform/numbers/{N}", json={"tenant_id": world.b})
    assert r.status_code == 409 and r.json()["detail"] == {"code": "e911_registered", "detail": "Remove its 911 registration first."}
    assert staff(client, "put", f"/platform/numbers/{N}", json={"tenant_id": world.a}).status_code == 200            # the same organization: nothing moves
    staff(client, "delete", f"/platform/numbers/{N}/e911?confirm={QN}")
    assert staff(client, "put", f"/platform/numbers/{N}", json={"tenant_id": world.b}).status_code == 200


def test_the_in_use_refusal_comes_before_the_911_one(client, world, office, connected):
    register(client, office["loc"])
    phone_system(world.a, draft={"numbers": {N: {"site": world.a1}}})
    assert staff(client, "put", f"/platform/numbers/{N}", json={"tenant_id": None}).json()["detail"]["code"] == "in_use"


# ---- giving a number back ----

def test_a_number_is_given_back_at_telnyx_only_when_unassigned_and_not_in_flight(client, world, connected):
    account = make_number(connected, N, world.a)
    r = staff(client, "delete", f"/platform/numbers/{N}?confirm={QN}")
    assert r.status_code == 409 and r.json()["detail"]["code"] == "assigned" and N in connected.numbers
    staff(client, "put", f"/platform/numbers/{N}", json={})
    assert staff(client, "delete", f"/platform/numbers/{N}?confirm={QN}").status_code == 204
    assert N not in connected.numbers and row() is None and connected.writes[-1]["method"] == "DELETE" and connected.writes[-1]["path"].endswith(account["id"])
    got = audits("number.released")
    assert len(got) == 1 and got[0].detail == {"provider": "telnyx"}
    assert staff(client, "delete", f"/platform/numbers/{N}?confirm={QN}").status_code == 404


def test_a_number_telnyx_no_longer_has_is_released_here_too_and_a_failed_order_is_looked_for_first(client, world, connected):
    make_number(connected, N)
    del connected.numbers[N]
    assert staff(client, "delete", f"/platform/numbers/{N}?confirm={QN}").status_code == 204 and row() is None
    make_number(connected, N2, state="failed", provider_ref="")
    connected.numbers.pop(N2, None)
    writes = len(connected.writes)
    assert staff(client, "delete", f"/platform/numbers/{N2}?confirm={QN2}").status_code == 204 and len(connected.writes) == writes      # not there: nothing to give back


def test_a_failed_order_that_telnyx_finished_after_all_is_given_back_at_telnyx_too(client, world, connected):
    """December audit VOX-A-8: the row was removed here, and the monthly charge went on."""
    account = make_number(connected, N, state="failed", provider_ref="")
    assert N in connected.numbers
    connected.numbers[N]["connection_id"] = "somebody-elses"
    r = staff(client, "delete", f"/platform/numbers/{N}?confirm={QN}")
    assert r.status_code == 409 and r.json()["detail"]["code"] == "on_other_connection" and row() is not None and N in connected.numbers
    connected.numbers[N]["connection_id"] = ""
    assert staff(client, "delete", f"/platform/numbers/{N}?confirm={QN}").status_code == 204 and row() is None and N not in connected.numbers


def test_a_number_still_being_ordered_is_not_given_back(client, world, connected):
    make_number(connected, N, state="ordering", provider_ref="")
    r = staff(client, "delete", f"/platform/numbers/{N}?confirm={QN}")
    assert r.status_code == 409 and r.json()["detail"]["code"] == "ordering" and row() is not None


def test_a_number_under_a_deletion_lock_is_not_given_back_and_says_why(client, world, connected):
    account = make_number(connected, N)
    connected.deletion_locked.add(account["id"])
    r = staff(client, "delete", f"/platform/numbers/{N}?confirm={QN}")
    assert r.status_code == 502 and r.json()["detail"]["detail"] == t.LOCKED and row() is not None


def test_giving_back_a_number_while_telnyx_is_down_keeps_it(client, world, connected):
    make_number(connected, N)
    for _ in range(3):
        connected.fail_next("DELETE /phone_numbers/*", status=500)
    assert staff(client, "delete", f"/platform/numbers/{N}?confirm={QN}").status_code == 502 and row() is not None


def test_an_htc_number_is_given_back_as_it_always_was_with_no_call_to_telnyx(client, world, connected):
    with SystemSession() as s:
        s.add(HeldNumber(number="+17245550100", carrier="htc"))
        s.commit()
    assert staff(client, "delete", "/platform/numbers/+17245550100").status_code == 204 and connected.calls == []
    assert [a.detail for a in audits("number.released")] == [{}]


# ---- what the organization is shown ----

def test_the_organizations_admins_see_the_carriers_name_and_where_911_stands_and_no_carrier_ids_or_prices(client, world, office, connected):
    with SystemSession() as s:
        s.add(HeldNumber(number="+17245550100", carrier="htc", tenant_id=uuid.UUID(world.a)))
        s.add(HeldNumber(number="+17245550160", carrier="telnyx", tenant_id=uuid.UUID(world.a), provider_ref="9", monthly_cents=100, upfront_cents=100))
        s.commit()
    register(client, office["loc"])
    r = client.get(f"/tenants/{world.a}/numbers", headers=auth("a-admin"))
    assert r.status_code == 200
    by = {x["number"]: x for x in r.json()}
    assert by[N] == {"number": N, "carrier": "telnyx", "carrier_label": "Telnyx",
                     "e911": {"state": "registered", "text": "911 is set up for this number at 57 East Chestnut Street, Washington, PA 15301."}}
    assert by["+17245550100"] == {"number": "+17245550100", "carrier": "htc", "carrier_label": "Hickory Telephone", "e911": None}
    assert by["+17245550160"]["e911"]["state"] == "not_set_up"
    text = r.text
    assert "provider_ref" not in text and "monthly" not in text and "cents" not in text and office["id"] not in text and "address_ref" not in text
    connected.async_emergency = True
    make_number(connected, N2, world.a)
    register(client, office["loc"], N2)
    assert {x["number"]: x for x in client.get(f"/tenants/{world.a}/numbers", headers=auth("a-admin")).json()}[N2]["e911"]["state"] == "in_progress"
    assert client.get(f"/tenants/{world.b}/numbers", headers=auth("a-admin")).status_code in (403, 404)


def test_a_customer_cant_use_the_staff_routes_to_register_911(client, world, office):
    for who in ("a-owner", "a-admin", "tech"):
        assert client.post(f"/platform/numbers/{N}/e911", headers=auth(who), json={"location_id": office["loc"]}).status_code == 403


# ---- the audit of 911, and an address record this number already has ----

def test_a_new_address_on_a_number_that_stays_registered_is_audited_and_every_move_says_from_and_to(client, world, office, connected):
    register(client, office["loc"])
    first = audits("number.e911_registered")
    assert [(a.detail["from"], a.detail["to"]) for a in first] == [("provisioning", "registered")]          # (and "none" to "provisioning" before it)
    with SystemSession() as s:
        s.get(EmergencyLocation, uuid.UUID(office["loc"])).address = FLOOR
        s.commit()
    assert register(client, office["loc"]).json()["e911"]["status"] == "registered"
    # a new address is never `registered` until Telnyx says active there: registered, then provisioning (committed before Telnyx is asked), then registered again
    got = audits("number.e911_registered", "number.e911_provisioning")
    assert [(a.action, a.detail["from"], a.detail["to"]) for a in got] == [("number.e911_provisioning", "none", "provisioning"), ("number.e911_registered", "provisioning", "registered"),
                                                                           ("number.e911_provisioning", "registered", "provisioning"), ("number.e911_registered", "provisioning", "registered")]
    assert got[3].detail["address_ref"] != got[1].detail["address_ref"] == got[0].detail["address_ref"]


def test_a_move_to_provisioning_is_audited_too(client, world, office, connected):
    connected.async_emergency = True
    register(client, office["loc"])
    got = audits("number.e911_provisioning")
    assert [(a.detail["from"], a.detail["to"]) for a in got] == [("none", "provisioning")]


def test_a_number_registered_again_at_its_own_address_reuses_its_own_address_record(client, world, office, connected):
    connected.async_emergency, connected.emergency_outcome = True, "provisioning-failed"
    register(client, office["loc"])
    staff(client, "post", f"/platform/numbers/{N}/refresh")
    assert staff(client, "post", f"/platform/numbers/{N}/refresh").json()["e911"]["status"] == "failed"
    ref = row().e911_address_ref
    connected.async_emergency, connected.emergency_outcome = False, "active"
    assert register(client, office["loc"]).json()["e911"]["status"] == "registered"
    assert row().e911_address_ref == ref and len(connected.posts("/addresses")) == 1 and len(connected.posts("/addresses/actions/validate")) == 1


# ---- an address record Telnyx no longer has ----

ENABLE = lambda office: f"POST /phone_numbers/{office['id']}/actions/enable_emergency"  # noqa: E731


def failed_once(client, office, connected):
    """The number registered once and failed, so its address record is stored (and reused by the next registration)."""
    connected.async_emergency, connected.emergency_outcome = True, "provisioning-failed"
    register(client, office["loc"])
    staff(client, "post", f"/platform/numbers/{N}/refresh")
    assert staff(client, "post", f"/platform/numbers/{N}/refresh").json()["e911"]["status"] == "failed"
    connected.async_emergency, connected.emergency_outcome = False, "active"
    return row().e911_address_ref


def trail():
    return [a.action for a in audits("number.e911_requested", "number.e911_address_dropped", "number.e911_registered")]


@pytest.mark.parametrize("how", ["422", "404"])
def test_a_reused_address_record_telnyx_no_longer_has_is_dropped_a_new_one_made_and_911_asked_once_more(client, world, office, connected, how):
    old = failed_once(client, office, connected)
    before = trail()
    if how == "422":
        del connected.addresses[old]                                  # deleted in Telnyx's portal: Telnyx answers 422 "address not found"
    else:
        connected.fail_next(ENABLE(office), status=404, title="Not Found")
    r = register(client, office["loc"])
    assert r.status_code == 200 and r.json()["e911"]["status"] == "registered", r.text
    n = row()
    assert n.e911_address_ref not in ("", old) and n.e911_address_ref in connected.addresses and n.e911_status == "registered"
    assert len(connected.posts("/addresses")) == 2 and len(connected.posts("/addresses/actions/validate")) == 2           # the new record is validated, then made
    assert [c["body"]["emergency_address_id"] for c in connected.posts(f"/phone_numbers/{office['id']}/actions/enable_emergency")][-2:] == [old, n.e911_address_ref]
    assert trail()[len(before):] == ["number.e911_requested", "number.e911_address_dropped", "number.e911_requested", "number.e911_registered"]
    dropped = audits("number.e911_address_dropped")[0]
    assert dropped.detail["address_ref"] == old and DEFAULT_KEY not in json.dumps(dropped.detail) and "Chestnut" not in json.dumps(dropped.detail)


def test_another_numbers_dead_address_record_is_dropped_from_this_number_only(client, world, office, connected):
    make_number(connected, N2, world.a)
    register(client, office["loc"])
    shared = row(N).e911_address_ref
    del connected.addresses[shared]
    r = register(client, office["loc"], N2)
    assert r.status_code == 200 and r.json()["e911"]["status"] == "registered"
    assert row(N2).e911_address_ref not in ("", shared) and row(N2).e911_address_ref in connected.addresses and row(N).e911_address_ref == shared
    assert "number.e911_address_dropped" in [a.action for a in audits()] and len(connected.posts("/addresses")) == 2


def test_a_record_made_just_now_that_telnyx_refuses_is_not_made_again_and_911_is_asked_once(client, world, office, connected):
    connected.fail_next(ENABLE(office), status=422, code="10015", title="Bad Request", detail=TOS)
    r = register(client, office["loc"])
    assert r.status_code == 200 and r.json()["e911"]["status"] == "failed" and r.json()["e911"]["detail"] == "Telnyx refused it: " + TOS
    assert len(connected.posts("/addresses")) == 1 and len(connected.posts(f"/phone_numbers/{office['id']}/actions/enable_emergency")) == 1
    assert row().e911_address_ref in connected.addresses and trail() == ["number.e911_requested"]
    assert audits("number.e911_address_dropped") == [] and [a.action for a in audits("number.e911_failed")] == ["number.e911_failed"]


def test_a_second_refusal_after_a_new_record_is_stored_with_no_stale_record_and_never_a_third_ask(client, world, office, connected):
    old = failed_once(client, office, connected)
    del connected.addresses[old]
    connected.fail_next(ENABLE(office), status=422, code="10015", title="Bad Request", detail="No.")       # the first ask of the second registration
    connected.fail_next(ENABLE(office), status=422, code="10015", title="Bad Request", detail=TOS)          # and the second, with the new record
    r = register(client, office["loc"])
    asks = connected.posts(f"/phone_numbers/{office['id']}/actions/enable_emergency")
    assert r.status_code == 200 and r.json()["e911"]["status"] == "failed" and r.json()["e911"]["detail"] == "Telnyx refused it: " + TOS
    assert len(asks) == 3 and asks[-1]["body"]["emergency_address_id"] == row().e911_address_ref != old and row().e911_address_ref in connected.addresses
    assert row().e911_address_ref != old and len(audits("number.e911_address_dropped")) == 1


def test_a_refused_key_or_a_busy_telnyx_is_no_reason_to_drop_the_address_record(client, world, office, connected):
    old = failed_once(client, office, connected)
    for status, code, want in ((401, "10009", 502), (503, None, 202), (429, None, 202), (None, None, 202)):
        with SystemSession() as db:
            db.get(HeldNumber, N).e911_status = "failed"                  # asked again from the state a failure leaves
            db.commit()
        connected.fail_next(ENABLE(office), status=status, code=code)
        r = register(client, office["loc"])
        assert r.status_code == want and row().e911_address_ref == old
    assert audits("number.e911_address_dropped") == [] and len(connected.posts("/addresses")) == 1


def test_when_the_new_record_can_not_be_made_the_number_is_failed_in_words_and_holds_no_record(client, world, office, connected):
    old = failed_once(client, office, connected)
    del connected.addresses[old]
    connected.fail_next("POST /addresses", status=422, title="Bad address")
    r = register(client, office["loc"])
    assert r.status_code == 502 and r.json()["detail"] == {"code": "carrier_error", "detail": "Telnyx refused it: Bad address"}
    n = row()
    assert (n.e911_status, n.e911_address_ref, n.e911_address_hash, n.e911_detail) == ("failed", "", "", "Telnyx refused it: Bad address")


def test_a_dead_record_then_telnyx_refusing_the_key_while_the_new_one_is_made_is_a_502(client, world, office, connected):
    old = failed_once(client, office, connected)
    del connected.addresses[old]
    connected.fail_next("POST /addresses/actions/validate", status=401, code="10009")
    r = register(client, office["loc"])
    assert r.status_code == 502 and r.json()["detail"]["code"] == "carrier_refused"
    n = row()
    assert (n.e911_status, n.e911_address_ref, n.e911_detail) == ("failed", "", t.REFUSED_KEY)


def test_a_new_record_the_address_check_refuses_fails_the_number_with_telnyxs_words(client, world, office, connected):
    old = failed_once(client, office, connected)
    del connected.addresses[old]
    connected.invalid_addresses["57 East Chestnut Street"] = {"errors": [{"detail": "The house number is missing"}]}
    r = register(client, office["loc"])
    assert r.status_code == 422 and r.json()["detail"]["code"] == "address_invalid"
    n = row()
    assert (n.e911_status, n.e911_address_ref) == ("failed", "") and "house number is missing" in n.e911_detail


# ---- one bad read is not a lost number ----

def flaky(connected, key, bad, good):
    """The next read of `key` (METHOD /path) sees what `bad` makes of the fake, and the read after it what `good` makes."""
    def first():
        bad()
        connected.hooks[key] = good
    connected.hooks[key] = first


def test_one_bad_read_of_a_registered_number_does_not_lose_its_registration(client, world, office, connected):
    register(client, office["loc"])
    n = connected.numbers[N]
    ok = dict(emergency_enabled=True, emergency_address_id=n["emergency_address_id"], emergency_status="active")
    flaky(connected, f"GET /phone_numbers/{office['id']}/voice", lambda: n.update(emergency_enabled=False, emergency_status="disabled", emergency_address_id=""),
          lambda: n.update(ok))
    r = staff(client, "post", f"/platform/numbers/{N}/refresh")
    assert r.json()["e911"]["status"] == "registered" and row().e911_status == "registered" and audits("number.e911_lost") == []


def test_one_empty_answer_about_an_active_number_does_not_fail_it(client, world, office, connected):
    gone = connected.numbers.pop(N)
    flaky(connected, "GET /phone_numbers", lambda: None, lambda: connected.numbers.update({N: gone}))
    # (the first read finds nothing because the number is not on the fake at that moment; the second finds it again)
    r = staff(client, "post", f"/platform/numbers/{N}/refresh")
    assert r.json()["state"] == "active" and row().state == "active" and audits("number.order_failed") == []


def test_a_number_missing_in_two_reads_in_a_row_is_failed_and_is_healed_when_it_is_back(client, world, office, connected):
    gone = connected.numbers.pop(N)
    assert staff(client, "post", f"/platform/numbers/{N}/refresh").json()["state"] == "failed"
    assert row().state_detail == "Telnyx no longer has this number." and len(audits("number.order_failed")) == 1
    connected.numbers[N] = gone
    r = staff(client, "post", f"/platform/numbers/{N}/refresh")
    assert r.json()["state"] == "active" and row().state_detail == ""
    got = audits("number.recovered")
    assert [(a.detail["from"], a.detail["to"]) for a in got] == [("failed", "active")]


def test_an_empty_or_malformed_answer_is_unknown_not_gone(client, world, office, connected, monkeypatch):
    from app.carrier import service
    from app.carrier.telnyx import TelnyxClient
    for answer in ((200, {}), (200, None), (200, {"data": "nope"})):
        client_ = TelnyxClient(connected.key, transport=lambda *a, answer=answer: answer, sleep=lambda _s: None)
        with SystemSession() as s:
            with pytest.raises(service.CarrierError) as e:
                service.refresh(s, service.SYSTEM, N, client_)
            assert e.value.body["code"] == "carrier_unreachable"
        assert row().state == "active"


def test_a_read_back_with_no_status_anywhere_leaves_the_registration_as_it_was(client, world, office, connected):
    register(client, office["loc"])
    n = connected.numbers[N]
    connected.voice_without_status = True
    n["emergency_status"] = None                                 # the number's own record has none either
    r = staff(client, "post", f"/platform/numbers/{N}/refresh")
    assert r.status_code == 200 and r.json()["e911"]["status"] == "registered" and audits("number.e911_lost") == []


def test_a_registration_whose_answer_has_no_status_is_in_progress_for_the_sweep(client, world, office, connected):
    connected.voice_without_status = True
    # the POST's answer also carries no status: it is read back by the sweep, never taken as active
    del_status = connected._emergency

    def no_status(n):
        d = del_status(n)
        (d.get("emergency") or d).pop("emergency_status", None)
        return d
    connected._emergency = no_status
    r = register(client, office["loc"])
    assert r.status_code == 202 and r.json()["e911"]["status"] == "provisioning"


# ---- the operator's registration (manage carrier-register-911): the button's registration, from the command line ----

def _manage(*argv, tfake):
    import io
    from app import manage
    out = io.StringIO()
    rc = manage.main(list(argv), io.StringIO(""), out, telnyx_client=tfake.factory())
    return rc, json.loads(out.getvalue())


def test_the_operators_registration_is_the_buttons_registration(office, connected):
    from app.carrier import service
    was = service.client_factory
    rc, out = _manage("carrier-register-911", "telnyx", N, office["loc"], tfake=connected)
    assert rc == 0 and out["http"] == 200 and out["e911"]["status"] == "registered"
    assert row().e911_status == "registered" and str(row().e911_location_id) == office["loc"]
    assert [a.action for a in audits("number.e911_requested", "number.e911_registered")] == ["number.e911_requested", "number.e911_registered"]
    assert service.client_factory is was                    # the injected client was put back


@pytest.mark.parametrize("number, loc, sentence", [
    ("7243504845", "00000000-0000-0000-0000-000000000000", "a North American number in +1 form"),
    (N, "not-a-uuid", "the 911 location id is a UUID"),
    (N, "00000000-0000-0000-0000-000000000000", "There is no such 911 location."),
])
def test_the_operators_registration_refuses_in_words(office, connected, number, loc, sentence):
    with pytest.raises(SystemExit) as e:
        _manage("carrier-register-911", "telnyx", number, loc, tfake=connected)
    assert str(e.value) == sentence
    assert row().e911_status == "none"


# ---- who may spend, give back and take 911 away (December audit VOX-A-12) ----

def test_only_a_platform_administrator_orders_gives_back_or_removes_a_registration(client, world, office, connected, fake):
    """`staff` is a platform administrator. `pia` is staff as a member of partner Photon only: everything else of these pages stays hers."""
    fake.add_person("pia", name="Pia", partners=[{"partner_id": world.photon, "slug": "photon", "role": "owner"}])
    pull(fake)
    register(client, office["loc"])
    make_number(connected, N2)
    connected.offer("+17245550188")
    writes = len(connected.writes)
    refused = {"code": "platform_administrators_only", "detail": "Only a platform administrator can order a number, give one back to Telnyx, or remove a 911 "
               "registration. Ask one to do it. Nothing was changed."}
    order = {"number": "+17245550188", "expect_monthly_cents": 100, "expect_upfront_cents": 100}
    for method, path, body in (("post", "/platform/numbers/order", order), ("post", "/platform/numbers/order", {**order, "adopt": True}),
                               ("delete", f"/platform/numbers/{N}/e911?confirm={QN}", None), ("delete", f"/platform/numbers/{N2}?confirm={QN2}", None)):
        r = getattr(client, method)(path, headers=auth("pia"), **({"json": body} if body else {}))
        assert (r.status_code, r.json()["detail"]) == (403, refused), path
    assert len(connected.writes) == writes and row().e911_status == "registered" and row(N2) is not None and row("+17245550188") is None
    # still hers: looking, assigning, registering an address, reading a number again, and taking an HTC number off the list (a record, nothing at a carrier)
    assert client.get("/platform/numbers", headers=auth("pia")).status_code == 200
    assert client.post(f"/platform/numbers/{N}/refresh", headers=auth("pia")).status_code == 200
    assert client.post(f"/platform/numbers/{N}/e911", headers=auth("pia"), json={"location_id": str(office["loc"])}).status_code == 200
    assert client.put(f"/platform/numbers/{N2}", headers=auth("pia"), json={"tenant_id": world.b}).status_code == 200
    assert client.put("/platform/numbers/+17245550177", headers=auth("pia"), json={}).status_code == 200
    assert client.delete("/platform/numbers/+17245550177", headers=auth("pia")).status_code == 204
    assert staff(client, "delete", f"/platform/numbers/{N}/e911?confirm={QN}").status_code == 200              # the administrator
