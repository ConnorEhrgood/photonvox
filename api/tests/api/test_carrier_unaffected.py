"""A phone system with no carrier override is exactly what it was (docs/TELNYX.md): the same compile context field for field, the same plan, the same
911 bookkeeping with Hickory; and the override is readable where the API checks a draft (row-level security), so it can never be silently ignored."""
from dataclasses import fields

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import ProgrammingError

from app.carrier.gate import carrier_gate
from app.compiler.compile import Context, compile_plan
from app.db import SessionLocal, SystemSession
from app.document.model import PhoneSystem as Document
from app.engine import service
from app.models import HeldNumber, PbxInstance, PhoneSystem, PhoneSystemCarrier
from tests.api.conftest import as_person
from tests.api.test_phone_system import MAIN, agent, built, connect, eng, ps_row  # noqa: F401 - fixtures


def test_without_an_override_the_context_is_what_it_always_was(client, world, built):
    with SystemSession() as s:
        ps = s.execute(select(PhoneSystem)).scalar_one()
        i = s.get(PbxInstance, ps.instance_id)
        ctx = service.context(s, ps, i)
    assert ctx.carrier_gate is None and ctx.upstreams == dict(i.routing) == {"national": ["htc"]} and ctx.emergency_gateway == i.emergency_upstream == "htc"
    assert {f.name for f in fields(Context)} == {"domain", "timezones", "upstreams", "emergency_gateway", "validated_locations", "premium_allowed",
                                                "assigned_numbers", "adopted", "dial_formats", "apps", "carrier_gate", "enforce_carrier", "provider_held", "applied_carrier", "unconfirmed_911",
                                                "backup_gates", "backup_after_s", "porting"}
    assert ctx.porting == frozenset() == ctx.provider_held      # (nothing on its way from another provider: docs/PORTING.md)
    assert ctx.backup_gates == {}                               # (no number of a carrier with an API: nothing is read, and no second way out)
    assert ctx.unconfirmed_911 == frozenset()                  # (asked in production only: December audit VOX-A-7)
    plan = compile_plan(Document.model_validate(ps.draft), ctx)
    assert not any("sip_cid_type" in r for r in plan["outbound_routes"]) and plan["outbound_routes"][0]["gateways"] == ["htc"]


def override(world, **kw):
    with SystemSession() as s:
        ps = ps_row(world)
        s.add(PhoneSystemCarrier(tenant_id=ps.tenant_id, provider="telnyx",
                                 routing=kw.get("routing", {"national": ["telnyx"], "service": ["telnyx"]}), emergency_gateway="telnyx"))
        s.commit()


def test_a_customer_sessions_context_carries_the_override_never_silently_the_instances_routes(client, world, built):
    override(world)
    with SystemSession() as s:
        ps = s.execute(select(PhoneSystem)).scalar_one()
        instance = s.get(PbxInstance, ps.instance_id)
        s.expunge(instance)
    admin = as_person(world.pid("a-admin"))
    try:
        mine = admin.execute(select(PhoneSystem)).scalar_one()
        ctx = service.context(admin, mine, instance)
        assert ctx.carrier_gate is not None and ctx.upstreams == {"national": ["telnyx"], "service": ["telnyx"]} and ctx.emergency_gateway == "telnyx"
    finally:
        admin.close()
    staff = as_person(world.pid("staff"), platform_admin=True)
    try:
        assert service.context(staff, staff.execute(select(PhoneSystem)).scalar_one(), instance).carrier_gate is not None
    finally:
        staff.close()


def test_the_override_is_read_only_for_the_api_and_the_other_organizations_never_see_it(client, world, built):
    override(world)
    other = as_person(world.pid("b-owner"))
    try:
        assert other.execute(select(PhoneSystemCarrier)).first() is None
    finally:
        other.close()
    stranger = as_person(world.pid("stranger"))
    try:
        assert stranger.execute(select(PhoneSystemCarrier)).first() is None
    finally:
        stranger.close()
    user = as_person(world.pid("a-user"))
    try:
        assert user.execute(select(PhoneSystemCarrier)).first() is None            # a plain user is not the organization's team
    finally:
        user.close()
    admin = as_person(world.pid("a-admin"))
    try:
        assert admin.execute(select(PhoneSystemCarrier)).scalar_one().provider == "telnyx"
        for sql in ("update phone_system_carrier set note = 'x'", "delete from phone_system_carrier",
                    f"insert into phone_system_carrier (tenant_id, provider, routing, emergency_gateway) values ('{world.a}', 'telnyx', '{{}}', 'x')"):
            with pytest.raises(ProgrammingError):
                admin.execute(text(sql))
            admin.rollback()
    finally:
        admin.close()


def test_the_api_role_has_no_privilege_on_the_sealed_key(client, world):
    s = SessionLocal()
    try:
        with pytest.raises(ProgrammingError):
            s.execute(text("select api_key_sealed from carrier_connection"))
    finally:
        s.rollback()
        s.close()


def test_the_system_may_write_both_tables_and_the_gate_reads_what_it_wrote(client, world, built):
    with SystemSession() as s:
        ps = s.execute(select(PhoneSystem)).scalar_one()
        s.add(PhoneSystemCarrier(tenant_id=ps.tenant_id, provider="telnyx", routing={"national": ["telnyx"]}, emergency_gateway="telnyx"))
        s.get(HeldNumber, MAIN).carrier = "telnyx"
        s.commit()
        g = carrier_gate(s, ps, s.get(PbxInstance, ps.instance_id), service.applied_carrier(s.get(PhoneSystemCarrier, ps.tenant_id)))
    assert g.held == frozenset({MAIN}) and g.registered == {} and g.gateway_keys == frozenset({"telnyx"}) and g.known_gateways == frozenset({"htc"})
    assert list(g.location_hashes.values())[0].keys() == {"main"}


def test_hickorys_911_bookkeeping_is_unchanged_for_an_all_htc_publish(client, world, built, connect, eng):
    from app.models import CarrierRequest, EmergencyNumber
    from tests.api.conftest import auth
    from tests.api.test_phone_system import run
    assert client.post(f"{built}/phone-system/publish", headers=auth("tech")).status_code == 202 and run(connect) == 1
    with SystemSession() as s:
        assert {n.number: n.carrier for n in s.execute(select(EmergencyNumber)).scalars()} == {MAIN: "htc"}
        req = s.execute(select(CarrierRequest)).scalar_one()
        assert req.carrier == "htc" and [i["number"] for i in req.items] == [MAIN]

