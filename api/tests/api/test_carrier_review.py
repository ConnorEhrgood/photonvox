"""The fixes from the independent review of the Telnyx change (docs/TELNYX.md): what staff must type to give a number back or turn its 911 off, a demo
organization never gets a real number, a number is "in use" wherever a phone system names it, and a number live on another connection is never moved by
adopting it. (The re-registration, override and mirror fixes are in test_publish_carrier.py, the sweep's in test_carrier_sweep.py.)"""
import uuid

import pytest
from sqlalchemy import select

from app import crypto
from app.carrier import service, telnyx as t
from app.db import SystemSession
from app.models import AuditLog, CarrierConnection, HeldNumber, PbxInstance, PhoneSystem, PhoneSystemVersion, Tenant
from tests.api.test_carrier_numbers import N, N2, QN, audits, make_location, make_number, phone_system, register, row, staff
from tests.api.test_takeover import adopt, connect, eng, instance  # noqa: F401 - fixtures
from tests import takeover_fixture as F

ORDER = {"number": N, "expect_monthly_cents": 100, "expect_upfront_cents": 100}


# ---- the number typed back ----

@pytest.mark.parametrize("query", ["", "?confirm=", "?confirm=%2B17243504846", "?confirm=17243504845", "?confirm=+17243504845"])
def test_giving_a_telnyx_number_back_needs_the_number_itself_as_confirm(client, world, connected, query):
    make_number(connected, N)
    r = staff(client, "delete", f"/platform/numbers/{N}{query}")
    assert r.status_code == 422 and r.json()["detail"]["code"] == "confirm_required" and "confirm" in r.json()["detail"]["detail"]
    assert row() is not None and N in connected.numbers and connected.writes == []
    assert staff(client, "delete", f"/platform/numbers/{N}?confirm={QN}").status_code == 204 and row() is None


@pytest.mark.parametrize("query", ["", "?confirm=%2B17243504846"])
def test_turning_911_off_needs_the_number_itself_as_confirm(client, world, connected, query):
    loc = make_location(world)
    make_number(connected, N, world.a)
    assert register(client, loc).status_code == 200
    writes = len(connected.writes)
    r = staff(client, "delete", f"/platform/numbers/{N}/e911{query}")
    assert r.status_code == 422 and r.json()["detail"]["code"] == "confirm_required"
    assert row().e911_status == "registered" and len(connected.writes) == writes and audits("number.e911_removed") == []
    assert staff(client, "delete", f"/platform/numbers/{N}/e911?confirm={QN}").json()["e911"]["status"] == "none"


def test_hickorys_numbers_need_no_confirm_and_the_unknown_is_still_404_not_422(client, world, connected):
    with SystemSession() as s:
        s.add(HeldNumber(number="+17245550100", carrier="htc"))
        s.commit()
    assert staff(client, "delete", "/platform/numbers/+17245550100").status_code == 204
    assert staff(client, "delete", f"/platform/numbers/{N}").status_code == 404
    assert staff(client, "delete", f"/platform/numbers/{N}/e911").status_code == 404


# ---- a demo organization never gets a real number ----

def test_a_demo_organization_is_never_given_an_ordered_number(client, world, connected):
    connected.offer(N)
    with SystemSession() as s:
        s.get(Tenant, uuid.UUID(world.a)).demo = True
        s.commit()
    r = staff(client, "post", "/platform/numbers/order", json={**ORDER, "tenant_id": world.a})
    assert r.status_code == 409 and r.json()["detail"]["code"] == "demo_never_ordered"
    assert connected.calls == [] and row() is None and audits("number.order_requested") == []
    assert staff(client, "post", "/platform/numbers/order", json={**ORDER, "tenant_id": world.b}).status_code in (201, 202)       # another organization: as ever


# ---- in use, wherever a phone system names the number ----

def system_naming(tenant, where, number, live=False):
    """A phone system of the organization whose draft (or whose published version) names the number in `where`."""
    docs = {"numbers": {"numbers": {number: {"site": "s1"}}},
            "site_911": {"sites": {"s1": {"emergency_number": number}}}, "site_cid": {"sites": {"s1": {"caller_id": number}}},
            "user_cid": {"users": {"u1": {"caller_id": number}}}, "user_direct": {"users": {"u1": {"direct_number": number}}},
            "other": {"sites": {"s1": {"emergency_number": "+17245550199", "caller_id": None}}, "users": {"u1": {"caller_id": "", "direct_number": None}}}}
    document = docs[where]
    with SystemSession() as s:
        i = PbxInstance(name=f"i-{uuid.uuid4().hex[:6]}", hostname="h", database_url_sealed=crypto.seal("postgresql+psycopg://x"))
        s.add(i)
        s.flush()
        ps = PhoneSystem(tenant_id=uuid.UUID(tenant), instance_id=i.id, domain_name=f"{uuid.uuid4().hex[:6]}.sip.test", domain_uuid=uuid.uuid4(),
                         draft={} if live else document, published_version=1 if live else None)
        s.add(ps)
        s.flush()
        if live:
            s.add(PhoneSystemVersion(tenant_id=ps.tenant_id, phone_system_id=ps.id, number=1, document=document, state="ready"))
        s.commit()


@pytest.mark.parametrize("live", [False, True])
@pytest.mark.parametrize("where", ["numbers", "site_911", "site_cid", "user_cid", "user_direct"])
def test_a_number_a_phone_system_uses_in_any_way_is_in_use_in_the_draft_or_the_published_version(client, world, connected, where, live):
    loc = make_location(world)
    make_number(connected, N, world.a)
    register(client, loc)
    system_naming(world.a, where, N, live)
    r = staff(client, "delete", f"/platform/numbers/{N}/e911?confirm={QN}")
    assert r.status_code == 409 and r.json()["detail"]["code"] == "in_use" and row().e911_status == "registered"
    r = staff(client, "put", f"/platform/numbers/{N}", json={"tenant_id": None})
    assert r.status_code == 409 and r.json()["detail"]["code"] == "in_use" and str(row().tenant_id) == world.a


def test_a_number_no_phone_system_names_is_free_and_a_missing_published_version_names_nothing(client, world, connected):
    loc = make_location(world)
    make_number(connected, N, world.a)
    register(client, loc)
    system_naming(world.a, "other", N)
    with SystemSession() as s:
        ps = s.execute(select(PhoneSystem)).scalar_one()
        ps.published_version = 7                       # a published version that is not there
        s.commit()
        assert service.in_use(s, ps.tenant_id, N) is False
    assert staff(client, "delete", f"/platform/numbers/{N}/e911?confirm={QN}").status_code == 200
    assert staff(client, "put", f"/platform/numbers/{N}", json={"tenant_id": None}).status_code == 200


# ---- the connection a key is refused on, and a call that was never made ----

def test_an_unreachable_telnyx_never_replaces_the_refused_key_sentence_and_a_call_not_made_is_no_failure_of_telnyxs(client, world, connected):
    with SystemSession() as s:
        s.execute(select(CarrierConnection)).scalar_one().last_error = t.REFUSED_KEY
        s.commit()
    for _ in range(3):
        connected.fail_next("GET /balance", status=503)
    assert staff(client, "post", "/platform/carriers/telnyx/check").json()["detail"]["code"] == "carrier_unreachable"
    with SystemSession() as s:
        assert s.execute(select(CarrierConnection)).scalar_one().last_error == t.REFUSED_KEY
        conn = s.execute(select(CarrierConnection)).scalar_one()
        e = service.failure(s, conn, t.TelnyxError(None, None, t.OUT_OF_TIME))
        assert (e.status, e.body["code"]) == (502, "out_of_time") and conn.last_error == t.REFUSED_KEY
    connected.fail_next("GET /balance", status=403, title="No permission")                 # a 403 is about that call: the key is not marked refused
    r = staff(client, "post", "/platform/carriers/telnyx/check")
    assert r.status_code == 502 and r.json()["detail"] == {"code": "carrier_error", "detail": "Telnyx refused it: No permission"}


# ---- a takeover never takes a Telnyx number ----

def test_a_phone_system_taken_over_in_place_never_takes_a_number_held_through_telnyx(client, world, instance, eng):
    number = "+1" + F.MAIN
    with SystemSession() as s:
        s.add(HeldNumber(number=number, carrier="telnyx", provider_ref="9"))
        s.commit()
    r = adopt(client, world, instance)
    assert r.status_code == 409 and "held through Telnyx" in r.json()["detail"]["detail"] and number[-4:] in r.json()["detail"]["detail"]
    with SystemSession() as s:
        assert s.execute(select(PhoneSystem)).first() is None and s.get(HeldNumber, number).tenant_id is None
    with SystemSession() as s:
        s.delete(s.get(HeldNumber, number))
        s.commit()
    assert adopt(client, world, instance).status_code == 201
