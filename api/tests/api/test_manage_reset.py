"""`manage reset-phone-system` (app/manage.py): the organization back to "no phone system" for the Photon Industries demo. A phone system PhotonVox built
is taken off its engine as `unpublish` does and then removed from PhotonVox, so the organization sees Start again; the organization, its sites and
911 addresses, every number it holds (Telnyx's with their registration), its carrier override and the carrier connection are kept. Never an adopted
phone system, the demo, a simulated engine, a wrong domain, a version in flight, a phone still added, or a gateway that could not be told."""
from __future__ import annotations

import io
import json
import uuid

import pytest
from sqlalchemy import select, text

from app import manage
from app.db import SystemSession
from app.engine import service, upstreams
from app.models import (AppDevice, AuditLog, Base, CarrierConnection, CarrierRequest, EmergencyLocation, EmergencyNumber, Enrollment, EngineObject,
                        EngineSecret, GatewayPush, HeldNumber, PairingCode, PbxInstance, Phone, PhoneSystem, PhoneSystemCarrier, PhoneSystemVersion,
                        PhoneUserLink, Site, Tenant)
from tests.api.conftest import auth
from tests.api.test_devices import make_code, ready                      # noqa: F401 - fixture
from tests.api.test_gateway_push import ada, manage_run
from tests.api.test_phone_system import MAIN, agent, built, connect, eng, ps_row, run                       # noqa: F401 - fixtures
from tests.api.test_publish_carrier import N2, on_telnyx, publish, register                                 # noqa: F401 - fixtures

HTC_NUMBER = "+17245550999"


def reset(connect, org, domain):
    out = io.StringIO()
    rc = manage.main(["reset-phone-system", org, domain], io.StringIO(), out, connect)
    return rc, json.loads(out.getvalue())


def rows(model, **where):
    with SystemSession() as s:
        return list(s.execute(select(model).filter_by(**where)).scalars())


def engine_rows(eng, ps):
    """What PhotonVox wrote in the domain (the domain's own row and FusionPBX's standard dial plans stay, empty, after a removal)."""
    with eng.connect() as c:
        one = lambda sql: c.execute(text(sql), {"d": str(ps.domain_uuid)}).scalar()
        return (one("select count(*) from v_extensions where domain_uuid = :d") + one("select count(*) from v_destinations where domain_uuid = :d")
                + one("select count(*) from v_voicemails where domain_uuid = :d")
                + one("select count(*) from v_dialplans where domain_uuid = :d and dialplan_name like 'photonvox.%'"))


def keyed_to(ps_id):
    """Every row of every table that has a phone system id, for that phone system."""
    found = {}
    with SystemSession() as s:
        for table in Base.metadata.sorted_tables:
            if "phone_system_id" in table.c:
                n = s.execute(select(table).where(table.c.phone_system_id == ps_id)).all()
                if n:
                    found[table.name] = len(n)
    return found


def organization_state():
    """What the organization keeps, in a form that can be compared before and after."""
    with SystemSession() as s:
        return {"tenants": [(t.id, t.name, t.demo) for t in s.execute(select(Tenant).order_by(Tenant.id)).scalars()],
                "sites": [(x.id, x.name) for x in s.execute(select(Site).order_by(Site.id)).scalars()],
                "locations": [(x.id, x.site_id, x.key, x.status, json.dumps(x.address, sort_keys=True)) for x in s.execute(select(EmergencyLocation).order_by(EmergencyLocation.id)).scalars()],
                "held": [(h.number, h.tenant_id, h.carrier, h.provider_ref, h.e911_status, h.e911_address_ref, h.e911_address_hash, h.e911_location_id,
                          h.state) for h in s.execute(select(HeldNumber).order_by(HeldNumber.number)).scalars()],
                "override": [(o.tenant_id, o.provider, json.dumps(o.routing, sort_keys=True), o.emergency_gateway)
                             for o in s.execute(select(PhoneSystemCarrier)).scalars()],
                "connection": [(c.provider, c.connection_id, c.api_key_sealed) for c in s.execute(select(CarrierConnection)).scalars()]}


def add_htc_records(world):
    """What an email carrier (HTC) has on file for the organization: a held number, its 911 row confirmed, a request in flight."""
    with SystemSession() as s:
        loc = s.execute(select(EmergencyLocation).where(EmergencyLocation.tenant_id == uuid.UUID(world.a))).scalars().first()
        s.add(HeldNumber(number=HTC_NUMBER, tenant_id=uuid.UUID(world.a), carrier="htc", note="Hickory's"))
        s.add(EmergencyNumber(number=HTC_NUMBER, tenant_id=uuid.UUID(world.a), carrier="htc", status="confirmed", location_id=loc.id,
                              confirmed_location_id=loc.id))
        s.add(CarrierRequest(tenant_id=uuid.UUID(world.a), carrier="htc", items=[{"number": HTC_NUMBER, "action": "add", "address": dict(loc.address)}]))
        s.commit()


@pytest.fixture()
def published(client, world, built, on_telnyx, connect):
    """Cedar Works on Telnyx's routes, both numbers registered for 911, published, with an HTC number and its 911 records beside them (made after
    the publish, as the document does not hold that number: a publish would ask HTC to remove it)."""
    register(client, MAIN)
    register(client, N2)
    assert publish(client, built).status_code == 202 and run(connect) == 1
    add_htc_records(world)
    ps = ps_row(world)
    assert ps.published_version == 1 and ps.status == "ready"
    return ps


def test_a_reset_takes_the_phone_system_off_the_engine_and_out_of_photonvox_and_keeps_what_is_the_organizations(client, world, published, connect, eng):
    ps = published
    with SystemSession() as s:                      # what a used phone system holds besides its document
        s.add(PhoneUserLink(phone_system_id=ps.id, user_key="u-ada-front", tenant_id=ps.tenant_id, person_id=uuid.uuid4()))
        s.commit()
    assert engine_rows(eng, ps) >= 14 and rows(EngineObject, phone_system_id=ps.id) and rows(EngineSecret, phone_system_id=ps.id)
    before = organization_state()
    assert {n.number: (n.carrier, n.status) for n in rows(EmergencyNumber)} == {MAIN: ("telnyx", "confirmed"), HTC_NUMBER: ("htc", "confirmed")}
    htc_row = [(n.number, n.status, n.location_id, n.confirmed_location_id) for n in rows(EmergencyNumber, number=HTC_NUMBER)]
    htc_request = [(r.id, r.status, r.items) for r in rows(CarrierRequest)]

    rc, out = reset(connect, world.a, ps.domain_name)
    assert rc == 0 and out["reset"] == str(ps.id) and out["domain"] == ps.domain_name and out["instance"] == "colo-a" and out["engine_rows_removed"] >= 14
    assert out["kept"] == {"held_numbers": 3, "emergency_locations": 1, "carrier_override": True}
    assert {"phone_system_version", "engine_secret", "emergency_number"} <= set(out["removed"])   # (the engine rows and the links go as unpublish does it)

    # Nothing of the phone system on the engine or in PhotonVox: the organization sees no phone system (the page offers Start).
    assert engine_rows(eng, ps) == 0 and rows(PhoneSystem) == [] and keyed_to(ps.id) == {}
    assert client.get(f"/tenants/{world.a}/phone-system", headers=auth("tech")).status_code == 404
    # What is the organization's is exactly as it was: sites, the validated 911 address, every number (Telnyx's registration too), the override,
    # the carrier connection (and its sealed key).
    assert organization_state() == before
    # 911 records: Telnyx's mirror row is gone (a publish makes it again); HTC's row and request are what that carrier has on file: kept as they were.
    assert [(n.number, n.carrier) for n in rows(EmergencyNumber)] == [(HTC_NUMBER, "htc")]
    assert [(n.number, n.status, n.location_id, n.confirmed_location_id) for n in rows(EmergencyNumber)] == htc_row
    assert [(r.id, r.status, r.items) for r in rows(CarrierRequest)] == htc_request
    audit = rows(AuditLog, action="phone_system.reset")
    assert len(audit) == 1 and audit[0].actor_label == manage.OPERATOR and audit[0].tenant_id == ps.tenant_id
    assert audit[0].detail["domain"] == ps.domain_name and audit[0].detail["rows_removed"] == out["removed"]
    # Safe to run twice.
    with pytest.raises(SystemExit, match="no phone system"):
        reset(connect, world.a, ps.domain_name)
    assert len(rows(AuditLog, action="phone_system.reset")) == 1


def test_started_again_it_is_a_new_phone_system_that_publishes_through_the_override(client, world, built, published, connect, agent, eng):
    old = published
    assert reset(connect, world.a, old.domain_name)[0] == 0
    a = f"/tenants/{world.a}"
    assert client.post(f"{a}/phone-system", headers=auth("tech")).status_code == 201
    new = ps_row(world)
    assert new.id != old.id and new.domain_name != old.domain_name and new.status == "new" and new.published_version is None
    assert keyed_to(new.id) == {} or set(keyed_to(new.id)) <= {"gateway_push"}
    r = client.post(f"{a}/phone-system/draft/template", headers=auth("tech"), json={
        "template": "ring-everyone", "site_id": world.a1, "location": "main", "main_number": "(724) 555-0100",
        "users": "Name,Ext,Email\nAda Front,100,ada@example.com\nBen Office,,\n"})
    assert r.status_code == 200 and r.json()["problems"] == [], r.text      # the kept 911 address and numbers are all it needs
    assert publish(client, built).status_code == 202 and run(connect) == 1
    new = ps_row(world)
    assert new.status == "ready" and new.published_version == 1 and engine_rows(eng, new) >= 14
    gateway = upstreams.gateway_uuid(str(rows(PbxInstance)[0].id), "telnyx")
    with eng.connect() as c:
        xml = "".join(x for (x,) in c.execute(text("select dialplan_xml from v_dialplans where domain_uuid = :d and dialplan_name like 'photonvox.%'"),
                                              {"d": str(new.domain_uuid)}))
    assert gateway in xml and "sofia/gateway/" + gateway in xml                                   # the override still carries it, no set-routing again
    # Telnyx's mirror row is made again from the number's own registration. HTC's row was kept, so the new phone system compares with it as any
    # publish would: the number is not in this document, so HTC is asked to remove it (a request, never an assumption that it is gone).
    nums = {n.number: (n.carrier, n.status) for n in rows(EmergencyNumber)}
    assert nums[MAIN] == ("telnyx", "confirmed") and nums[HTC_NUMBER][0] == "htc" and nums[HTC_NUMBER][1] != "confirmed"


def test_a_reset_never_touches_another_organization_or_an_adopted_one(client, world, published, connect, eng):
    from tests.api.test_publish_carrier import build_birch
    b = build_birch(client, world)
    assert client.post(f"{b}/phone-system/publish", headers=auth("tech")).status_code == 202 and run(connect) == 1
    birch = rows(PhoneSystem, tenant_id=uuid.UUID(world.b))[0]
    birch_before = (keyed_to(birch.id), engine_rows(eng, birch), [(n.number, n.status) for n in rows(EmergencyNumber, tenant_id=uuid.UUID(world.b))])
    assert reset(connect, world.a, published.domain_name)[0] == 0
    assert (keyed_to(birch.id), engine_rows(eng, birch), [(n.number, n.status) for n in rows(EmergencyNumber, tenant_id=uuid.UUID(world.b))]) == birch_before
    # Birch made Hickory-shaped (taken over in place): refused, whatever domain is typed, and nothing of it changes.
    with SystemSession() as s:
        s.get(PhoneSystem, birch.id).adoption = {"adopted_at": "2026-12-01"}
        s.commit()
    with pytest.raises(SystemExit, match="only a phone system PhotonVox built"):
        reset(connect, world.b, birch.domain_name)
    assert (keyed_to(birch.id), engine_rows(eng, birch)) == birch_before[:2] and rows(PhoneSystem, id=birch.id)


def test_it_refuses_the_demo_a_simulated_engine_and_a_domain_not_typed_again(client, world, published, connect, eng):
    ps = published
    snapshot = (keyed_to(ps.id), engine_rows(eng, ps))
    with pytest.raises(SystemExit, match="only a phone system PhotonVox built"):
        reset(connect, world.a, "another.domain")
    with pytest.raises(SystemExit, match="only a phone system PhotonVox built"):
        reset(connect, world.a, ps.domain_name.upper())
    with SystemSession() as s:
        s.get(Tenant, ps.tenant_id).demo = True
        s.commit()
    with pytest.raises(SystemExit, match="not the demo"):
        reset(connect, world.a, ps.domain_name)
    with SystemSession() as s:
        s.get(Tenant, ps.tenant_id).demo = False
        s.execute(select(PbxInstance)).scalar_one().simulated = True
        s.commit()
    with pytest.raises(SystemExit, match="simulated"):
        reset(connect, world.a, ps.domain_name)
    assert rows(PhoneSystem, id=ps.id) and (keyed_to(ps.id), engine_rows(eng, ps)) == snapshot[:2]
    assert rows(AuditLog, action="phone_system.reset") == []


def test_it_refuses_a_phone_system_with_a_version_in_flight(client, world, published, connect, eng):
    ps = published
    with SystemSession() as s:                     # queued by the operator (or the app), not yet written
        v = service.queue(s, s.get(PhoneSystem, ps.id), s.get(PhoneSystem, ps.id).draft, None, "operator", "n")
        s.commit()
        number = v.number
    with pytest.raises(SystemExit, match=f"version {number} is still"):
        reset(connect, world.a, ps.domain_name)
    assert rows(PhoneSystem, id=ps.id) and engine_rows(eng, ps) >= 14 and ps_row(world).published_version == 1


def _phone(ps, state, mac="A0B1C2D3E4F5"):
    with SystemSession() as s:
        p = Phone(tenant_id=ps.tenant_id, site_id=uuid.uuid4(), phone_system_id=ps.id, mac=mac, serial="S1", state=state)
        s.add(p)
        s.commit()
        return p.id


@pytest.mark.parametrize("state", ["enrolling", "ready", "failed", "removing"])
def test_it_refuses_while_a_phone_is_still_added_and_says_so(client, world, published, connect, eng, state):
    ps = published
    _phone(ps, state)
    with pytest.raises(SystemExit, match="remove its phones first"):
        reset(connect, world.a, ps.domain_name)
    assert rows(PhoneSystem, id=ps.id) and engine_rows(eng, ps) >= 14 and ps_row(world).published_version == 1


def test_it_refuses_while_an_enrollment_is_waiting_even_for_a_removed_phone_and_ignores_finished_ones(client, world, published, connect, eng):
    ps = published
    pid = _phone(ps, "removed")
    with SystemSession() as s:
        s.add(Enrollment(tenant_id=ps.tenant_id, phone_id=pid, kind="remove", state="queued"))
        s.commit()
    with pytest.raises(SystemExit, match="remove its phones first"):
        reset(connect, world.a, ps.domain_name)
    with SystemSession() as s:
        s.execute(select(Enrollment)).scalar_one().state = "done"
        s.commit()
    rc, out = reset(connect, world.a, ps.domain_name)           # removed phones and their finished enrollments are history: they go with it
    assert rc == 0 and out["removed"]["phone"] == 1 and out["removed"]["enrollment"] == 1
    assert rows(Phone) == [] and rows(Enrollment) == []


def test_a_failed_enrollment_of_a_phone_that_is_already_removed_does_not_block_the_reset(client, world, published, connect, eng):
    ps = published
    pid = _phone(ps, "removed")
    with SystemSession() as s:
        s.add(Enrollment(tenant_id=ps.tenant_id, phone_id=pid, kind="remove", state="failed", error_code="gdms_429"))
        s.commit()
    rc, out = reset(connect, world.a, ps.domain_name)
    assert rc == 0 and out["removed"]["phone"] == 1 and out["removed"]["enrollment"] == 1


def test_a_failed_enrollment_of_a_phone_that_is_not_removed_still_blocks_it(client, world, published, connect, eng):
    ps = published
    pid = _phone(ps, "ready")
    with SystemSession() as s:
        s.add(Enrollment(tenant_id=ps.tenant_id, phone_id=pid, kind="remove", state="failed", error_code="gdms_429"))
        s.commit()
    with pytest.raises(SystemExit, match="remove its phones first"):
        reset(connect, world.a, ps.domain_name)


def test_a_gateway_that_cannot_be_told_stops_the_reset_before_anything_changes_and_one_that_can_forgets_the_domain(client, world, ready, gateways, connect, eng):
    ps = ps_row(world)
    device_id = ada(client, world)
    make_code(client, world)
    assert ready.gw.snapshot(ready.domain)["devices"] != []
    before = keyed_to(ps.id)
    ready.gw.down = True
    with pytest.raises(SystemExit, match="gateway could not be told"):
        manage_run(gateways, connect, "reset-phone-system", world.a, ready.domain)
    assert rows(PhoneSystem, id=ps.id) and ps_row(world).published_version == 1 and engine_rows(eng, ps) >= 14
    assert set(keyed_to(ps.id)) == set(before) and not rows(AuditLog, action="phone_system.reset")
    assert [d.revoked_at for d in rows(AppDevice)] == [None]
    ready.gw.down = False
    rc, out = manage_run(gateways, connect, "reset-phone-system", world.a, ready.domain)
    assert rc == 0 and out["gateway"] == "deleted" and ready.gw.snapshot(ready.domain) is None
    assert rows(PhoneSystem) == [] and keyed_to(ps.id) == {} and engine_rows(eng, ps) == 0
    assert rows(AppDevice) == [] and rows(PairingCode) == [] and rows(GatewayPush) == [] and rows(PhoneUserLink) == [] and device_id
    assert len(rows(Site)) > 0 and len(rows(HeldNumber)) > 0 and len(rows(EmergencyLocation)) > 0


def test_a_gateway_whose_settings_cannot_be_used_stops_the_reset_too(client, world, ready, gateways, connect, eng):
    ps = ps_row(world)
    with SystemSession() as s:
        s.get(PbxInstance, ps.instance_id).gateway_secret_sealed = "not sealed with any key"
        s.commit()
    with pytest.raises(SystemExit, match="settings could not be used"):
        manage_run(gateways, connect, "reset-phone-system", world.a, ready.domain)
    assert rows(PhoneSystem, id=ps.id) and engine_rows(eng, ps) >= 14
