"""A phone system on Telnyx's routes through the whole publish (docs/TELNYX.md): the routes that check a draft, the worker that publishes it and reads 911 back, on
the FusionPBX-shaped test engine and the fake Telnyx. Never a real engine, never a real call (the fake agent refuses any call to 911 or 933)."""
import uuid

import pytest
from sqlalchemy import select, text

from app.db import SystemSession
from app.engine import service, upstreams
from app.models import (CarrierRequest, EmergencyLocation, EmergencyNumber, HeldNumber, PbxInstance, PhoneSystem, PhoneSystemCarrier,
                        PhoneSystemVersion)
from tests.api.conftest import auth
from tests.api.test_phone_system import MAIN, USERS, agent, built, connect, eng, ps_row, run  # noqa: F401 - fixtures

N2 = "+17245550111"
FAIL = "911 can't be published for this site yet"


def staff(client, method, path, **kw):
    return getattr(client, method)(path, headers=auth("staff"), **kw)


def instance():
    with SystemSession() as s:
        return s.execute(select(PbxInstance)).scalar_one()


def location_id():
    with SystemSession() as s:
        return str(s.execute(select(EmergencyLocation)).scalar_one().id)


def go_telnyx(world, connected):
    """colo-a has Telnyx's own gateway recorded, both of Cedar Works' numbers are Telnyx's (on the account, in service), and its phone system goes out through Telnyx."""
    with SystemSession() as s:
        i = s.execute(select(PbxInstance)).scalar_one()
        i.own_gateways = {"telnyx": upstreams.gateway_uuid(str(i.id), "telnyx")}
        for number in (MAIN, N2):
            n = s.get(HeldNumber, number)
            n.carrier, n.provider_ref = "telnyx", connected.put_number(number)["id"]
        ps = ps_row(world)
        s.add(PhoneSystemCarrier(tenant_id=ps.tenant_id, provider="telnyx", routing={"national": ["telnyx"], "toll_free": ["telnyx"],
                                                                                    "service": ["telnyx"]}, emergency_gateway="telnyx"))
        s.commit()
    return connected


@pytest.fixture()
def on_telnyx(client, world, built, connected):
    return go_telnyx(world, connected)


def register(client, number=MAIN):
    r = staff(client, "post", f"/platform/numbers/{number}/e911", json={"location_id": location_id()})
    assert r.status_code == 200 and r.json()["e911"]["status"] == "registered", r.text
    return r


def publish(client, built):
    return client.post(f"{built}/phone-system/publish", headers=auth("tech"))


def codes(r):
    return [p["code"] for p in r.json()["detail"]["problems"]]


def test_an_unregistered_number_stops_the_publish_with_the_words_staff_and_admins_read(client, world, built, on_telnyx, connect, agent, eng):
    r = publish(client, built)
    assert r.status_code == 422 and r.json()["detail"]["code"] == "not_publishable" and "e911_not_registered" in codes(r)
    first = next(p for p in r.json()["detail"]["problems"] if p["code"] == "e911_not_registered")
    assert first["message"].startswith(FAIL) and "Photon staff register it (Platform, Number stock)." in first["message"]
    assert agent.calls == []


def test_a_version_that_became_unpublishable_in_the_queue_fails_without_touching_the_engine(client, world, built, on_telnyx, connect, agent, eng):
    with SystemSession() as s:                       # queued by the operator's command, which checks nothing before the worker does
        ps = ps_row(world)
        v = service.queue(s, ps, ps.draft, None, "operator", "n")
        s.commit()
        assert service.publish_version(s, v.id, connect) == "failed"
        s.refresh(v)
        assert v.error.startswith("not publishable: ") and FAIL in v.error
    with eng.connect() as c:
        assert c.execute(text("select count(*) from v_dialplans")).scalar() == 0 and c.execute(text("select count(*) from v_extensions")).scalar() == 0
    assert agent.calls == []


def test_once_registered_it_publishes_through_telnyxs_gateway_and_911_is_read_back_as_the_carriers(client, world, built, on_telnyx, connect, agent, eng):
    register(client, MAIN)
    register(client, N2)
    r = publish(client, built)
    assert r.status_code == 202, r.text
    assert run(connect) == 1
    ps = ps_row(world)
    gateway = upstreams.gateway_uuid(str(instance().id), "telnyx")
    assert ps.status == "ready" and ps.published_version == 1
    with eng.connect() as c:
        xml = {n: x for n, x in c.execute(text("select dialplan_name, dialplan_xml from v_dialplans where domain_uuid = :d"), {"d": str(ps.domain_uuid)})}
    assert gateway in xml["photonvox.emergency"] and "sip_cid_type=pid" in xml["photonvox.emergency"] and "sofia/gateway/" + gateway in xml["photonvox.national"]
    htc = upstreams.gateway_uuid(str(instance().id), "htc")
    assert htc not in "".join(xml.values())
    versions = client.get(f"{built}/phone-system/versions", headers=auth("tech")).json()
    assert versions[0]["state"] == "ready" and versions[0]["checks"]["failed"] == []
    with SystemSession() as s:
        rows = {n.number: n for n in s.execute(select(EmergencyNumber)).scalars()}
        assert {n: (r_.carrier, r_.status) for n, r_ in rows.items()} == {MAIN: ("telnyx", "confirmed")}                   # the document holds one number
        assert s.execute(select(CarrierRequest)).first() is None            # nothing emailed to Hickory for a number it does not hold


def test_a_gateway_the_engine_does_not_have_stops_the_publish(client, world, built, on_telnyx):
    register(client, MAIN)
    with SystemSession() as s:
        i = s.execute(select(PbxInstance)).scalar_one()
        i.own_gateways = {}
        s.commit()
    r = publish(client, built)
    assert r.status_code == 422 and "carrier_gateway_missing" in codes(r)


def test_a_911_address_changed_after_registration_stops_the_next_publish_until_it_is_registered_again(client, world, built, on_telnyx, connect, eng):
    register(client, MAIN)
    register(client, N2)
    assert publish(client, built).status_code == 202 and run(connect) == 1
    with SystemSession() as s:
        s.execute(select(EmergencyLocation)).scalar_one().address = {"street": "200 Other St", "unit": "", "city": "Pittsburgh", "state": "PA", "zip": "15222"}
        s.commit()
    d = client.get(f"{built}/phone-system", headers=auth("tech")).json()["draft"]
    d["users"]["u-ben-office"]["name"] = "Ben Renamed"
    assert client.put(f"{built}/phone-system/draft", headers=auth("tech"), json={"document": d}).status_code == 200
    r = publish(client, built)
    assert r.status_code == 422 and "911 address changed after" in str(r.json()) and "e911_not_registered" in codes(r)
    register(client, MAIN)                       # staff register it again at the new address
    register(client, N2)
    assert publish(client, built).status_code == 202 and run(connect) == 1 and ps_row(world).published_version == 2


def test_back_to_the_instances_routes_with_set_routing_clear(client, world, built, on_telnyx, connect, eng):
    import io

    from app import manage
    register(client, MAIN)
    register(client, N2)
    assert publish(client, built).status_code == 202 and run(connect) == 1
    out = io.StringIO()
    assert manage.main(["set-routing", world.a, "clear"], io.StringIO(), out) == 0
    refused = publish(client, built)                 # the draft still names Telnyx numbers, and the instance's routes go out through another carrier
    assert refused.status_code == 422 and {"caller_id_other_carrier"} <= set(codes(refused))
    with SystemSession() as s:                       # (the numbers given back and Hickory's put in their place, as the draft would have them)
        for number in (MAIN, N2):
            n = s.get(HeldNumber, number)
            n.carrier, n.provider_ref, n.e911_status, n.e911_address_ref, n.e911_address_hash = "htc", "", "none", "", ""
        s.commit()
    assert publish(client, built).status_code == 202 and run(connect) == 1
    ps = ps_row(world)
    htc, telnyx_gw = upstreams.gateway_uuid(str(instance().id), "htc"), upstreams.gateway_uuid(str(instance().id), "telnyx")
    with eng.connect() as c:
        xml = "".join(x for (x,) in c.execute(text("select dialplan_xml from v_dialplans where domain_uuid = :d and dialplan_name like 'photonvox.%'"),
                                              {"d": str(ps.domain_uuid)}))
    assert htc in xml and telnyx_gw not in xml and "sip_cid_type" not in xml


def test_a_customer_session_that_checks_the_draft_sees_the_override_too_not_the_instances_routes(client, world, built, on_telnyx):
    """The routes that check a draft run in the API's own session (row-level security): an override it could not read would be ignored there and the
    draft would be checked, and queued, against HTC's routes."""
    r = client.put(f"{built}/phone-system/draft", headers=auth("tech"), json={"document": client.get(f"{built}/phone-system", headers=auth("tech")).json()["draft"]})
    assert r.status_code == 200
    assert publish(client, built).status_code == 422


# ---- the gate is for what is about to be published, never for what already runs ----

def xml_of(eng, world):
    with eng.connect() as c:
        return "".join(x for (x,) in c.execute(text("select dialplan_xml from v_dialplans where domain_uuid = :d and dialplan_name like 'photonvox.%'"),
                                               {"d": str(ps_row(world).domain_uuid)}))


def build_birch(client, world):
    """Birch Co's phone system on the same engine (routes of the instance: Hickory's), built and queued; the caller publishes it."""
    b = f"/tenants/{world.b}"
    assert client.put("/platform/numbers/+17245550222", headers=auth("staff"), json={"tenant_id": world.b}).status_code == 200
    assert client.post(f"{b}/phone-system", headers=auth("tech")).status_code == 201
    loc = client.post(f"{b}/sites/{world.b1}/emergency-locations", headers=auth("tech"),
                      json={"key": "main", "street": "9 Shop St", "city": "Pittsburgh", "state": "PA", "zip": "15222"})
    assert client.post(f"/platform/emergency-locations/{loc.json()['id']}/validate", headers=auth("staff"), json={"ok": True}).status_code == 200
    r = client.post(f"{b}/phone-system/draft/template", headers=auth("tech"),
                    json={"template": "ring-everyone", "site_id": world.b1, "location": "main", "main_number": "(724) 555-0222", "users": "Name,Ext,Email\nBo Shop,300,bo@example.com\n"})
    assert r.status_code == 200 and r.json()["problems"] == [], r.text
    return b


def test_a_gate_that_would_fail_now_never_stops_the_drift_check_of_the_other_phone_systems(client, world, built, on_telnyx, connect, eng):
    register(client, MAIN)
    register(client, N2)
    assert publish(client, built).status_code == 202
    b = build_birch(client, world)
    assert client.post(f"{b}/phone-system/publish", headers=auth("tech")).status_code == 202
    assert run(connect) == 2
    with SystemSession() as s:                        # Telnyx loses a registration: the gate would now refuse a publish of Cedar Works
        s.get(HeldNumber, MAIN).e911_status = "failed"
        s.commit()
    assert publish(client, built).status_code == 422
    with SystemSession() as s:
        assert service.check_all_drift(s, connect) == 2         # both are checked, and the running version of Cedar Works is not "changed" for it
    assert ps_row(world).status == "ready" and ps_row(world).drift["changed"] == []
    with SystemSession() as s:
        assert {p.status for p in s.execute(select(PhoneSystem)).scalars()} == {"ready"} and all(p.drift.get("checked_at") for p in s.execute(select(PhoneSystem)).scalars())


def test_one_phone_system_that_fails_its_check_is_logged_and_the_others_are_still_checked(client, world, built, on_telnyx, connect, eng, caplog, monkeypatch):
    import logging
    register(client, MAIN)
    register(client, N2)
    assert publish(client, built).status_code == 202
    b = build_birch(client, world)
    assert client.post(f"{b}/phone-system/publish", headers=auth("tech")).status_code == 202
    assert run(connect) == 2
    real = service.check_drift
    seen = []

    def broken_for_cedar(db, ps, connect_=service.connect):
        seen.append(ps.id)
        if ps.id == ps_row(world).id:
            raise RuntimeError("engine unreachable")
        return real(db, ps, connect_)
    monkeypatch.setattr(service, "check_drift", broken_for_cedar)
    with caplog.at_level(logging.WARNING, logger="photonvox.publish"), SystemSession() as s:
        assert service.check_all_drift(s, connect) == 1
    assert len(seen) == 2 and "engine unreachable" in caplog.text


def test_an_engine_that_does_not_answer_is_asked_once_a_round(client, world, built, connect, eng, monkeypatch):
    """December audit VOX-A-5: each phone system on an engine that hung cost the worker's round a wait of its own, for its hand edits and for its
    phones' registrations."""
    import httpx
    from sqlalchemy.exc import OperationalError
    from app.engine.agent import AgentError
    from app.models import Phone
    from app.phones import enroll
    assert publish(client, built).status_code == 202
    b = build_birch(client, world)
    assert client.post(f"{b}/phone-system/publish", headers=auth("tech")).status_code == 202
    assert run(connect) == 2
    asked = []

    def down(db, ps, connect_=service.connect):
        asked.append(ps.id)
        raise OperationalError("select 1", {}, Exception("timeout expired"))
    monkeypatch.setattr(service, "check_drift", down)
    with SystemSession() as s:
        assert service.check_all_drift(s, connect) == 0 and len(asked) == 1
        for ps, site in ((ps_row(world), world.a1), (s.execute(select(PhoneSystem).where(PhoneSystem.tenant_id == world.b)).scalar_one(), world.b1)):
            s.add(Phone(tenant_id=ps.tenant_id, site_id=site, phone_system_id=ps.id, mac=f"C074AD{len(asked):06d}", serial="S", state="ready", extension="100"))
            asked.append(None)
        s.commit()

    class Hung:
        def __init__(self, error):
            self.error = error

        def live(self, domain):
            asked.append(domain)
            raise self.error
    # no answer: the engine's other phone systems wait for the next round; an answer that is a refusal is about its own phone system alone
    for error, times in ((httpx.ReadTimeout("timed out"), 1), (AgentError("vox-agent /v1/live: HTTP 404", 404), 2)):
        asked.clear()
        with SystemSession() as s:
            for p in s.execute(select(Phone)).scalars():
                p.status_due_at = enroll.utcnow()
            s.commit()
            assert enroll.refresh_status(s, connect=lambda i: (eng, Hung(error))) == 2 and len(asked) == times


def test_set_routing_before_its_publish_does_not_make_the_running_version_changed(client, world, built, connect, eng, connected):
    """The running version was published on the instance's routes: an override set after it (and not yet published) changes nothing about what runs."""
    assert publish(client, built).status_code == 202 and run(connect) == 1
    go_telnyx(world, connected)
    with SystemSession() as s:
        assert service.check_drift(s, s.get(PhoneSystem, ps_row(world).id), connect)["changed"] == []
    assert ps_row(world).status == "ready"
    with SystemSession() as s:
        assert service.check_all_drift(s, connect) == 1
    assert ps_row(world).status == "ready" and ps_row(world).drift["changed"] == [] and ps_row(world).drift["missing"] == []


def test_a_version_published_on_telnyx_keeps_checking_clean_after_the_override_is_cleared_and_before_the_next_publish(client, world, built, on_telnyx, connect, eng):
    import io

    from app import manage
    register(client, MAIN)
    register(client, N2)
    assert publish(client, built).status_code == 202 and run(connect) == 1
    assert manage.main(["set-routing", world.a, "clear"], io.StringIO(), io.StringIO()) == 0
    with SystemSession() as s:
        found = service.check_drift(s, s.get(PhoneSystem, ps_row(world).id), connect)
    assert found["changed"] == [] and found["missing"] == [] and ps_row(world).status == "ready"      # the engine still has what was published


def test_a_failed_publish_puts_back_the_routes_the_previous_version_had_not_the_override_of_today(client, world, built, connect, agent, eng, connected):
    assert publish(client, built).status_code == 202 and run(connect) == 1             # version 1: the instance's routes (Hickory's)
    htc = upstreams.gateway_uuid(str(instance().id), "htc")
    assert htc in xml_of(eng, world)
    go_telnyx(world, connected)
    register(client, MAIN)
    register(client, N2)
    assert publish(client, built).status_code == 202
    agent.answers["19005550100"] = "national telnyx"             # the check of version 2 fails
    run(connect)
    v2 = client.get(f"{built}/phone-system/versions", headers=auth("tech")).json()[0]
    assert v2["state"] == "failed" and "version 1 restored" in v2["error"]
    xml = xml_of(eng, world)
    assert htc in xml and upstreams.gateway_uuid(str(instance().id), "telnyx") not in xml and "sip_cid_type" not in xml
    assert ps_row(world).status == "failed" and ps_row(world).published_version == 1
    with SystemSession() as s:
        assert s.execute(select(PhoneSystemVersion).where(PhoneSystemVersion.number == 1)).scalar_one().carrier is None       # the running one: the instance's routes


def test_a_published_version_keeps_the_override_it_was_built_from(client, world, built, on_telnyx, connect, eng):
    register(client, MAIN)
    register(client, N2)
    assert publish(client, built).status_code == 202 and run(connect) == 1
    with SystemSession() as s:
        v = s.execute(select(PhoneSystemVersion)).scalar_one()
        assert v.carrier == {"provider": "telnyx", "routing": {"national": ["telnyx"], "toll_free": ["telnyx"], "service": ["telnyx"]}, "emergency_gateway": "telnyx"}


# ---- a Telnyx number on a phone system that is not on Telnyx ----

def test_an_htc_routed_organization_cannot_publish_a_telnyx_number_as_its_911_number(client, world, built, connect, agent):
    with SystemSession() as s:
        for number in (MAIN, N2):
            s.get(HeldNumber, number).carrier = "telnyx"
            s.get(HeldNumber, number).provider_ref = "1"
        s.commit()
    r = publish(client, built)
    assert r.status_code == 422 and "caller_id_other_carrier" in codes(r) and agent.calls == []
    problem = next(p for p in r.json()["detail"]["problems"] if p["code"] == "caller_id_other_carrier")
    assert "Telnyx" in problem["message"] and any(p["path"].endswith(".emergency_number") for p in r.json()["detail"]["problems"])


# ---- the override belongs to the organization ----

def test_the_override_and_a_held_telnyx_number_survive_the_phone_system_being_removed_and_built_again(client, world, built, on_telnyx, connect, eng):
    register(client, MAIN)
    register(client, N2)
    assert publish(client, built).status_code == 202 and run(connect) == 1
    old = ps_row(world)
    with SystemSession() as s:                        # the phone system is removed (its engine rows, its rows and versions), as a rebuild does
        service.remove(s, s.get(PhoneSystem, old.id), s.execute(select(PbxInstance)).scalar_one(), connect)
        for table in ("engine_object", "engine_secret", "phone_system_version"):
            s.execute(text(f"delete from {table} where phone_system_id = :p"), {"p": str(old.id)})
        s.execute(text("delete from phone_system where id = :p"), {"p": str(old.id)})
        s.commit()
    with SystemSession() as s:
        assert s.get(PhoneSystemCarrier, uuid.UUID(world.a)).provider == "telnyx" and s.get(HeldNumber, MAIN).carrier == "telnyx"
    assert client.post(f"{built}/phone-system", headers=auth("tech")).status_code == 201          # built again for the same organization
    new = ps_row(world)
    assert new.id != old.id
    r = client.post(f"{built}/phone-system/draft/template", headers=auth("tech"),
                    json={"template": "ring-everyone", "site_id": world.a1, "location": "main", "main_number": "(724) 555-0100",
                          "users": USERS})
    assert r.status_code == 200 and r.json()["problems"] == [], r.text
    with SystemSession() as s:
        assert service.context(s, s.get(PhoneSystem, new.id), s.execute(select(PbxInstance)).scalar_one()).carrier_gate is not None
    assert publish(client, built).status_code == 202 and run(connect) == 1               # no set-routing again: it goes out through Telnyx
    telnyx_gw = upstreams.gateway_uuid(str(instance().id), "telnyx")
    assert telnyx_gw in xml_of(eng, world) and "sip_cid_type" in xml_of(eng, world)
    with SystemSession() as s:
        assert s.execute(select(PhoneSystemVersion)).scalar_one().carrier["provider"] == "telnyx"


# ---- review fixes: a re-registration that does not complete is never `registered`; the override read once; the mirror follows the carrier ----

ANNEX = {"street": "200 Annex Road", "unit": "", "city": "Pittsburgh", "state": "PA", "zip": "15222"}


def annex():
    """A second validated 911 location of Cedar Works at another address (a number may be moved to it)."""
    with SystemSession() as s:
        main = s.execute(select(EmergencyLocation)).scalar_one()
        loc = EmergencyLocation(tenant_id=main.tenant_id, site_id=main.site_id, key="annex", address=dict(ANNEX), status="validated")
        s.add(loc)
        s.commit()
        return str(loc.id)


def e911_row(number=MAIN):
    with SystemSession() as s:
        n = s.get(HeldNumber, number)
        return n.e911_status, n.e911_address_hash, str(n.e911_location_id), n.e911_detail


@pytest.mark.parametrize("how,status,http", [
    (dict(status=401, code="10009"), "failed", 502),          # the key refused: nothing was done at Telnyx
    (dict(status=422, title="Nope"), "failed", 200),          # Telnyx refused the request
    (dict(status=None), "provisioning", 202)])                # the answer was lost: the sweep reads it back
def test_a_registered_number_moved_to_a_new_address_that_telnyx_does_not_confirm_is_not_registered_and_the_gate_refuses(
        client, world, built, on_telnyx, connect, agent, eng, how, status, http):
    from app.carrier.e911 import address_hash
    register(client, MAIN)
    register(client, N2)
    assert publish(client, built).status_code == 202 and run(connect) == 1             # running, on Telnyx
    loc2 = annex()
    on_telnyx.fail_next(f"POST /phone_numbers/{on_telnyx.numbers[MAIN]['id']}/actions/enable_emergency", **how)
    r = staff(client, "post", f"/platform/numbers/{MAIN}/e911", json={"location_id": loc2})
    assert r.status_code == http, r.text
    got, digest, location, _detail = e911_row()
    assert got == status and got != "registered"
    assert (digest, location) == (address_hash(ANNEX), loc2)                         # the stored hash names the address that was asked for, and the status says it is not held
    d = client.get(f"{built}/phone-system", headers=auth("tech")).json()["draft"]
    d["users"]["u-ben-office"]["name"] = "Ben Renamed"
    assert client.put(f"{built}/phone-system/draft", headers=auth("tech"), json={"document": d}).status_code == 200
    refused = publish(client, built)
    assert refused.status_code == 422 and "e911_not_registered" in codes(refused)
    assert next(p for p in refused.json()["detail"]["problems"] if p["code"] == "e911_not_registered")["message"].startswith(FAIL)
    with SystemSession() as s:                                                        # and the organization's own page is not `confirmed`
        assert s.get(EmergencyNumber, MAIN).status == "unconfirmed"


def test_the_new_address_is_committed_as_provisioning_before_telnyx_is_asked_to_turn_911_on_there(client, world, built, on_telnyx):
    register(client, MAIN)
    loc2 = annex()
    seen = []
    on_telnyx.hooks[f"POST /phone_numbers/{on_telnyx.numbers[MAIN]['id']}/actions/enable_emergency"] = lambda: seen.append(e911_row()[0])
    assert staff(client, "post", f"/platform/numbers/{MAIN}/e911", json={"location_id": loc2}).status_code == 200
    assert seen == ["provisioning"] and e911_row()[0] == "registered"


def test_a_publish_stores_the_override_it_compiled_with_even_if_the_row_changes_meanwhile(client, world, built, on_telnyx, connect, eng, monkeypatch):
    register(client, MAIN)
    register(client, N2)
    real = service.compile_plan

    def meanwhile(doc, ctx):
        plan = real(doc, ctx)
        with SystemSession() as other:                 # staff clear the routing between the compile and the version being marked
            other.execute(text("delete from phone_system_carrier"))
            other.commit()
        return plan
    monkeypatch.setattr(service, "compile_plan", meanwhile)
    assert publish(client, built).status_code == 202 and run(connect) == 1
    with SystemSession() as s:
        v = s.execute(select(PhoneSystemVersion)).scalar_one()
        assert v.carrier["provider"] == "telnyx" and v.carrier["emergency_gateway"] == "telnyx"      # what the routes were built from, not what the table says now


def test_the_organizations_emergency_page_follows_telnyx_when_the_registration_is_lost_or_goes_stale(client, world, built, on_telnyx, connect, eng):
    register(client, MAIN)
    register(client, N2)
    assert publish(client, built).status_code == 202 and run(connect) == 1
    with SystemSession() as s:
        assert s.get(EmergencyNumber, MAIN).status == "confirmed"
    number = on_telnyx.numbers[MAIN]
    number.update(emergency_enabled=False, emergency_status="disabled", emergency_address_id="")
    assert staff(client, "post", f"/platform/numbers/{MAIN}/refresh").json()["e911"]["status"] == "failed"
    with SystemSession() as s:
        n = s.get(EmergencyNumber, MAIN)
        assert (n.status, n.confirmed_location_id, n.confirmed_at) == ("unconfirmed", None, None)
    register(client, MAIN)                                                           # registered again: confirmed again
    with SystemSession() as s:
        assert s.get(EmergencyNumber, MAIN).status == "confirmed"
    with SystemSession() as s:                                                       # the site's address changes in place: stale on the next read
        s.execute(select(EmergencyLocation)).scalar_one().address = dict(ANNEX)
        s.commit()
    assert staff(client, "post", f"/platform/numbers/{MAIN}/refresh").json()["e911"]["status"] == "stale"
    with SystemSession() as s:
        assert s.get(EmergencyNumber, MAIN).status == "unconfirmed"
