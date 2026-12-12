"""A1's staging seed (api/scripts/dev_a1_seed.py, run by scripts/dev-stack.sh seed-a1; docs/A1-PLAN.md §12.7) against the test database,
the fake engine (tests/api/fpbx.py) and the fake gateway (tests/api/fake_gateway.py): it sets and proves the staging instance's gateway,
publishes the A1 test with app lines (only possible once the gateway is set), links each user to their person, and pushes the registry;
run again, it publishes again and changes nothing else. It refuses, before writing anything, production, a demo organization, a simulated
instance, a phone system taken over in place, a domain another organization holds, a number held for another organization, and a gateway
that does not prove itself. The desk phones' passwords come out only in `phones` mode."""
from __future__ import annotations

import importlib.util
import pathlib
import uuid

import pytest
from sqlalchemy import select, text

from app import crypto
from app.db import SystemSession
from app.models import (Access, AuditLog, EngineSecret, HeldNumber, PbxInstance, Person, PhoneSystem, PhoneSystemVersion, PhoneUserLink,
                        Tenant)
from tests.api.test_phone_system import agent, connect, eng   # noqa: F401 - fixtures

PATH = pathlib.Path(__file__).resolve().parents[2] / "scripts" / "dev_a1_seed.py"
spec = importlib.util.spec_from_file_location("dev_a1_seed", PATH)
SEED = importlib.util.module_from_spec(spec)
spec.loader.exec_module(SEED)
URL = "postgresql+psycopg://adapter:x@engine/fusionpbx"
AGENT_SECRET = "a" * 64
GATEWAY_SECRET = "photonvox gateway TEST-ONLY secret for the A1 seed, protects nothing"


def seed(gateways, connect, subjects=None, environment="development"):
    with SystemSession() as s:
        return SEED.seed(s, URL, AGENT_SECRET, GATEWAY_SECRET, subjects or {}, environment, connect, gateways)


def phones(environment="development"):
    with SystemSession() as s:
        return SEED.phones(s, environment)


def rows(model, **where):
    with SystemSession() as s:
        return list(s.execute(select(model).filter_by(**where)).scalars())


@pytest.fixture()
def gw(gateways):
    return gateways.add(SEED.GATEWAY_ADMIN, str(SEED.INSTANCE), GATEWAY_SECRET)


def test_the_seed_sets_the_gateway_publishes_app_lines_links_people_and_pushes(gateways, gw, connect, eng):
    out = seed(gateways, connect)
    assert out["state"] == "ready" and not out["error"] and out["version"] == 1 and out["domain"] == "a1.vox.test", out
    assert out["pushed"]["ok"] and out["gateway"]["device_url"] == "wss://10.10.0.60:8443/v1/device"
    assert all(ok for _kind, _n, ok in out["checks"]) and out["checks"]
    assert {u["extension"]: u["ring"] for u in out["users"].values()} == {"201": "everywhere", "202": "app", "203": "everywhere",
                                                                         "204": "desk", "205": "app"}
    # The dev stack's non-simulated staging instance, its gateway proved and kept.
    i, = rows(PbxInstance)
    assert i.id == SEED.INSTANCE and i.name == "staging" and not i.simulated
    assert i.gateway == {"kind": "http", "admin_url": SEED.GATEWAY_ADMIN, "device_url": SEED.GATEWAY_DEVICES}
    assert crypto.unseal(i.gateway_secret_sealed) == GATEWAY_SECRET
    # The organization, never a demo; its numbers; its people with direct access (users, and an owner); every user linked to their own.
    t, = rows(Tenant)
    assert t.id == SEED.ORG and not t.demo and t.status == "active"
    assert {h.number for h in rows(HeldNumber, tenant_id=SEED.ORG)} == set(SEED.DOC["numbers"])
    access = {(a.person_id, a.role, a.source) for a in rows(Access, tenant_id=SEED.ORG)}
    assert access == {(uuid.UUID(p["id"]), "owner" if k == "admin" else "user", "direct") for k, p in SEED.PEOPLE.items()}
    ps, = rows(PhoneSystem)
    links = {x.user_key: str(x.person_id) for x in rows(PhoneUserLink, phone_system_id=ps.id)}
    assert links == {k: SEED.PEOPLE[k]["id"] for k in SEED.DOC["users"]} == out["people"]
    # App-only users' extensions reach only the apps profile on the engine (P4's dial string); the others keep the default.
    with eng.connect() as c:
        dial = dict(c.execute(text("select extension, dial_string from v_extensions")).all())
    assert {k for k, v in dial.items() if v} == {"202", "205"}
    # The gateway holds the domain at the pushed revision. No device yet, so no line carries a credential (D5).
    held = gw.held["a1.vox.test"]
    assert held["revision"] == out["pushed"]["revision"] and held["snapshot"]["lines"] == [] and held["snapshot"]["devices"] == []
    assert gw.refused == []
    # Audited as the operator's set-gateway and the seed's publish.
    actions = [a.action for a in rows(AuditLog)]
    assert "instance.gateway_set" in actions
    # Nothing printed holds a secret.
    text_out = str(out)
    assert GATEWAY_SECRET not in text_out and AGENT_SECRET not in text_out and "password" not in text_out


def test_run_again_it_publishes_again_and_keeps_people_and_links(gateways, gw, connect):
    first = seed(gateways, connect)
    with SystemSession() as s:
        before = sorted((x.user_key, x.person_id) for x in s.execute(select(PhoneUserLink)).scalars())
    second = seed(gateways, connect)
    assert second["version"] == 2 and second["state"] == "ready" and second["pushed"]["revision"] > first["pushed"]["revision"]
    with SystemSession() as s:
        assert sorted((x.user_key, x.person_id) for x in s.execute(select(PhoneUserLink)).scalars()) == before
    assert len(rows(Person)) == 6 and len(rows(PhoneSystem)) == 1 and len(rows(PbxInstance)) == 1


def test_a_subject_given_makes_that_person_able_to_sign_in_and_an_existing_one_is_used(gateways, gw, connect):
    with SystemSession() as s:
        s.add(Person(id=uuid.uuid4(), sub="dev-connor", name="Connor (dev)", email="c@example.test"))
        s.commit()
    seed(gateways, connect, {"u-ada": "dev-connor", "admin": "dev-admin"})
    by_sub = {p.sub: p for p in rows(Person) if p.sub}
    assert set(by_sub) == {"dev-connor", "dev-admin"} and by_sub["dev-connor"].name == "Connor (dev)"
    ps, = rows(PhoneSystem)
    link, = rows(PhoneUserLink, phone_system_id=ps.id, user_key="u-ada")
    assert link.person_id == by_sub["dev-connor"].id
    assert {(a.role, a.source) for a in rows(Access, person_id=by_sub["dev-admin"].id)} == {("owner", "direct")}


def test_phones_gives_the_desk_phones_passwords_only_once_published(gateways, gw, connect):
    with pytest.raises(SystemExit, match="not published yet"):
        phones()
    seed(gateways, connect)
    got = phones()
    ps, = rows(PhoneSystem)
    with SystemSession() as s:
        want = {e: crypto.unseal(s.get(EngineSecret, (ps.id, f"extension:{e}")).sealed) for e in ("201", "202", "204")}
    assert got == want and all(len(v) >= 16 for v in got.values())


def _nothing_written():
    assert rows(Tenant) == [] and rows(PhoneSystem) == [] and rows(Person) == [] and rows(PhoneUserLink) == []
    assert all(not i.gateway for i in rows(PbxInstance))


@pytest.mark.parametrize("setup,environment,why", [
    (lambda s: None, "production", "production"),
    (lambda s: s.add(PbxInstance(id=SEED.INSTANCE, name="staging", hostname="vox-staging", simulated=True)), "development", "simulated"),
    (lambda s: s.add(PbxInstance(id=uuid.uuid4(), name="staging", hostname="vox-staging")), "development", "not the dev stack's staging"),
    (lambda s: s.add(Tenant(id=SEED.ORG, name="x", slug="x", status="active", demo=True)), "development", "marked demo"),
    (lambda s: s.add(HeldNumber(number=SEED.ADA_NUMBER, tenant_id=uuid.uuid4(), carrier="htc")), "development",
     r"\+12125550700 is held for another organization"),
])
def test_it_refuses_before_writing_anything(gateways, gw, connect, setup, environment, why):
    with SystemSession() as s:
        setup(s)
        s.commit()
    tenants, instances = len(rows(Tenant)), [(i.id, i.simulated) for i in rows(PbxInstance)]
    with pytest.raises(SystemExit, match=why) as e:
        seed(gateways, connect, environment=environment)
    assert "Nothing was written" in str(e.value)
    assert len(rows(Tenant)) == tenants and [(i.id, i.simulated) for i in rows(PbxInstance)] == instances
    assert all(not i.gateway for i in rows(PbxInstance)) and rows(PhoneSystem) == [] and rows(Person) == []
    assert gw.held == {} and rows(HeldNumber, tenant_id=SEED.ORG) == []


def test_a_number_from_photons_stock_is_taken_and_one_held_elsewhere_is_left_alone(gateways, gw, connect):
    """Stock (held for no organization) is the A1 test's to take; a number another organization holds stays theirs, nothing written."""
    other = uuid.uuid4()
    with SystemSession() as s:
        s.add(HeldNumber(number=SEED.ADA_NUMBER, tenant_id=None, carrier="htc"))
        s.add(HeldNumber(number=SEED.GROUP_NUMBER, tenant_id=other, carrier="htc"))
        s.commit()
    with pytest.raises(SystemExit, match=r"\+12125550701 is held for another organization") as e:
        seed(gateways, connect)
    assert "Nothing was written" in str(e.value)
    with SystemSession() as s:
        assert s.get(HeldNumber, SEED.GROUP_NUMBER).tenant_id == other and s.get(HeldNumber, SEED.ADA_NUMBER).tenant_id is None
    _nothing_written()
    with SystemSession() as s:
        s.get(HeldNumber, SEED.GROUP_NUMBER).tenant_id = None
        s.commit()
    assert seed(gateways, connect)["state"] == "ready"
    assert {h.number for h in rows(HeldNumber, tenant_id=SEED.ORG)} == set(SEED.DOC["numbers"])


def test_it_refuses_a_domain_held_elsewhere_and_a_phone_system_taken_over_in_place(gateways, gw, connect):
    other = uuid.uuid4()
    with SystemSession() as s:
        s.add(PbxInstance(id=SEED.INSTANCE, name="staging", hostname="vox-staging"))
        s.add(Tenant(id=other, name="Someone", slug="someone", status="active"))
        s.add(PhoneSystem(tenant_id=other, instance_id=SEED.INSTANCE, domain_name="a1.vox.test", domain_uuid=uuid.uuid4(), draft={}))
        s.commit()
    with pytest.raises(SystemExit, match="another organization's phone system"):
        seed(gateways, connect)
    with SystemSession() as s:
        s.execute(text("delete from phone_system"))
        s.add(Tenant(id=SEED.ORG, name="A1 test (dev)", slug="a1-test", status="active"))
        s.add(PhoneSystem(tenant_id=SEED.ORG, instance_id=SEED.INSTANCE, domain_name="a1.vox.test", domain_uuid=uuid.uuid4(), draft={},
                          adoption={"objects": {}, "rows": {}, "ids": {}, "meanings": {}}))
        s.commit()
    with pytest.raises(SystemExit, match="taken over in place"):
        seed(gateways, connect)
    with pytest.raises(SystemExit, match="taken over in place"):
        phones()
    assert gw.held == {} and rows(PhoneUserLink) == []


def test_a_gateway_that_does_not_prove_itself_stops_it_before_the_organization(gateways, connect):
    with pytest.raises(SystemExit, match="did not prove the secret"):
        seed(gateways, connect)                  # nothing listens at the admin URL
    _nothing_written()
    gateways.add(SEED.GATEWAY_ADMIN, str(uuid.uuid4()), GATEWAY_SECRET)      # a gateway serving another instance
    with pytest.raises(SystemExit, match="serves another instance"):
        seed(gateways, connect)
    _nothing_written()
    assert rows(PhoneSystemVersion) == []
