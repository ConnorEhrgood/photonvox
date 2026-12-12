"""Step 5's staging seed (api/scripts/dev_s5_seed.py, run by scripts/dev-stack.sh seed-s5; docs/STEP5-STAGING.md S5-S8) against the test
database and the fake engine (tests/api/fpbx.py): it publishes the Step 5 test on the dev stack's non-simulated staging instance (so its
alert email runs), with an owner to mail and the alert settings S5 and S6 count on; run again, it publishes again and changes nothing else.
It refuses, before writing anything, production, a demo organization, a simulated instance, another instance named staging, a phone system
taken over in place, a domain another organization holds and a number held for another organization."""
from __future__ import annotations

import importlib.util
import pathlib
import uuid

import pytest
from sqlalchemy import select, text

from app import alerts, crypto
from app.db import SystemSession
from app.models import Access, AlertSetting, HeldNumber, PbxInstance, Person, PhoneSystem, Tenant
from tests.api.test_phone_system import agent, connect, eng   # noqa: F401 - fixtures

PATH = pathlib.Path(__file__).resolve().parents[2] / "scripts" / "dev_s5_seed.py"
spec = importlib.util.spec_from_file_location("dev_s5_seed", PATH)
SEED = importlib.util.module_from_spec(spec)
spec.loader.exec_module(SEED)
URL = "postgresql+psycopg://adapter:x@engine/fusionpbx"
AGENT_SECRET = "a" * 64


def seed(connect, environment="development"):
    with SystemSession() as s:
        return SEED.seed(s, URL, AGENT_SECRET, environment, connect)


def rows(model, **where):
    with SystemSession() as s:
        return list(s.execute(select(model).filter_by(**where)).scalars())


def test_the_seed_publishes_the_step5_test_with_an_owner_to_mail_and_its_alert_settings(connect, eng):
    out = seed(connect)
    assert out["state"] == "ready" and not out["error"] and out["version"] == 1 and out["domain"] == "s5.vox.test", out
    assert out["checks"] and all(ok for _kind, _n, ok in out["checks"])
    assert out["users"] == {"301": ("Ana Ruiz", "Main office"), "302": ("Ben Ode", "Main office"), "303": ("Cal Fox", "Main office"),
                            "321": ("Dot Lin", "Annex"), "322": ("Eli Moss", "Annex")}
    assert out["doors"] == {"350": ("Front door", "Main office")}
    # The dev stack's non-simulated staging instance: its alert email runs. Never a demo organization.
    i, = rows(PbxInstance)
    assert i.id == SEED.INSTANCE and i.name == "staging" and not i.simulated
    assert crypto.unseal(i.agent_secret_sealed) == AGENT_SECRET
    t, = rows(Tenant)
    assert t.id == SEED.ORG and not t.demo and t.status == "active"
    assert {h.number for h in rows(HeldNumber, tenant_id=SEED.ORG)} == set(SEED.DOC["numbers"])
    # The owner the organization's alert email goes to (it has no partner), and the sites' alert settings.
    owner, = rows(Person)
    assert (owner.email, [(a.role, a.source, a.scope_all) for a in rows(Access, person_id=owner.id)]) == \
        ("owner@s5.example.test", [("owner", "direct", True)])
    setting, = rows(AlertSetting)
    sites = {k: alerts.SiteSetting.from_json(v) for k, v in setting.sites.items()}
    assert {k: (v.confirm_min, v.phone_offline_min) for k, v in sites.items()} == {str(SEED.SITE_A): (1, 5), str(SEED.SITE_B): (1, None)}
    # Its six SIP accounts on the engine, in its own domain only.
    with eng.connect() as c:
        exts = sorted(c.execute(text("select extension from v_extensions")).scalars())
    assert exts == ["301", "302", "303", "321", "322", "350"]
    assert AGENT_SECRET not in str(out) and "password" not in str(out)


def test_run_again_it_publishes_again_and_puts_the_alert_settings_back(connect):
    seed(connect)
    with SystemSession() as s:
        s.get(AlertSetting, SEED.ORG).sites = {}
        s.commit()
    second = seed(connect)
    assert second["version"] == 2 and second["state"] == "ready"
    assert len(rows(Person)) == 1 and len(rows(PhoneSystem)) == 1 and len(rows(PbxInstance)) == 1
    setting, = rows(AlertSetting)
    assert setting.sites == SEED.ALERTS


@pytest.mark.parametrize("setup,environment,why", [
    (lambda s: None, "production", "production"),
    (lambda s: s.add(PbxInstance(id=SEED.INSTANCE, name="staging", hostname="vox-staging", simulated=True)), "development", "simulated"),
    (lambda s: s.add(PbxInstance(id=uuid.uuid4(), name="staging", hostname="vox-staging")), "development", "not the dev stack's staging"),
    (lambda s: s.add(Tenant(id=SEED.ORG, name="x", slug="x", status="active", demo=True)), "development", "marked demo"),
    (lambda s: s.add(HeldNumber(number=SEED.A_NUMBER, tenant_id=uuid.uuid4(), carrier="htc")), "development",
     r"\+12125550600 is held for another organization"),
])
def test_it_refuses_before_writing_anything(connect, setup, environment, why):
    with SystemSession() as s:
        setup(s)
        s.commit()
    tenants, instances = len(rows(Tenant)), [(i.id, i.simulated) for i in rows(PbxInstance)]
    with pytest.raises(SystemExit, match=why) as e:
        seed(connect, environment=environment)
    assert "Nothing was written" in str(e.value)
    assert len(rows(Tenant)) == tenants and [(i.id, i.simulated) for i in rows(PbxInstance)] == instances
    assert rows(PhoneSystem) == [] and rows(Person) == [] and rows(AlertSetting) == [] and rows(HeldNumber, tenant_id=SEED.ORG) == []


def test_it_refuses_a_domain_held_elsewhere_and_a_phone_system_taken_over_in_place(connect):
    other = uuid.uuid4()
    with SystemSession() as s:
        s.add(PbxInstance(id=SEED.INSTANCE, name="staging", hostname="vox-staging"))
        s.add(Tenant(id=other, name="Someone", slug="someone", status="active"))
        s.add(PhoneSystem(tenant_id=other, instance_id=SEED.INSTANCE, domain_name="s5.vox.test", domain_uuid=uuid.uuid4(), draft={}))
        s.commit()
    with pytest.raises(SystemExit, match="another organization's phone system"):
        seed(connect)
    with SystemSession() as s:
        s.execute(text("delete from phone_system"))
        s.add(Tenant(id=SEED.ORG, name="Step 5 test (dev)", slug="s5-test", status="active"))
        s.add(PhoneSystem(tenant_id=SEED.ORG, instance_id=SEED.INSTANCE, domain_name="s5.vox.test", domain_uuid=uuid.uuid4(), draft={},
                          adoption={"objects": {}, "rows": {}, "ids": {}, "meanings": {}}))
        s.commit()
    with pytest.raises(SystemExit, match="taken over in place"):
        seed(connect)
    assert rows(Person) == [] and rows(AlertSetting) == []
