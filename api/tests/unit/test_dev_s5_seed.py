"""Step 5's staging seed (api/scripts/dev_s5_seed.py, docs/STEP5-STAGING.md S5-S8), its pure parts: the document validates and compiles,
its sites hold what S5 and S6 need (site A three phones and a door, site B two phones), every number is fictional and its own, the phones'
groups cover every endpoint once, the alert settings are in range, and the seed's constants are never the demo's, spike 2a's or
production's. tests/api/test_dev_s5_seed.py runs the whole seed against the test database and the fake engine."""
from __future__ import annotations

import importlib.util
import pathlib
import re

from app import alerts, demo
from app.compiler.compile import Context, compile_plan
from app.document.model import PhoneSystem
from app.document.validate import problems
from app.engine import fusionpbx
from tests.unit.test_engine_build import TARGET

PATH = pathlib.Path(__file__).resolve().parents[2] / "scripts" / "dev_s5_seed.py"


def load():
    spec = importlib.util.spec_from_file_location("dev_s5_seed", PATH)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)        # not as "seed": nothing runs
    return mod


SEED = load()
SITES = [str(SEED.SITE_A), str(SEED.SITE_B)]
VALID = {s: {"main"} for s in SITES}


def test_it_validates_and_compiles():
    d = PhoneSystem.model_validate(SEED.DOC)
    assert problems(d, VALID, set(d.numbers), apps=False) == []
    ctx = Context(domain=SEED.DOMAIN, timezones={s: "America/New_York" for s in SITES}, upstreams={"national": ["htc"]},
                  emergency_gateway="htc", validated_locations=VALID, assigned_numbers=set(SEED.DOC["numbers"]), apps=False)
    built = fusionpbx.build(compile_plan(d, ctx), TARGET)
    assert sorted(x["extension"] for x in built.rows["v_extensions"]) == ["301", "302", "303", "321", "322", "350"]


def test_site_a_has_three_phones_and_a_door_and_site_b_two_phones():
    at = {s: sorted(u["extension"] for u in SEED.DOC["users"].values() if u["site"] == s) for s in SITES}
    assert at == {str(SEED.SITE_A): ["301", "302", "303"], str(SEED.SITE_B): ["321", "322"]}
    assert [(d["extension"], d["site"]) for d in SEED.DOC["doors"].values()] == [("350", str(SEED.SITE_A))]
    groups = [e for g in SEED.GROUPS.values() for e in g]
    assert sorted(groups) == ["301", "302", "303", "321", "322", "350"] and len(groups) == len(set(groups))
    assert SEED.GROUPS["a301"] == ("301",) and set(SEED.GROUPS["b"]) == {"321", "322"}       # S5 pulls one phone, S6 a whole site


def test_every_number_is_fictional_and_its_own():
    found = set(re.findall(r"\+1\d{10}", str(SEED.DOC)))
    assert found == set(SEED.DOC["numbers"]) and all(re.fullmatch(r"\+12125550(6\d\d)", x) for x in found)


def test_the_alert_settings_are_what_s5_and_s6_count_on():
    a, b = (alerts.SiteSetting.from_json(SEED.ALERTS[s]) for s in SITES)
    assert (a.confirm_min, a.phone_offline_min, b.confirm_min, b.phone_offline_min) == (1, 5, 1, None)
    assert SEED.OWNER["email"].endswith("@s5.example.test")


def test_its_constants_are_never_the_demos_spikes_or_productions():
    assert SEED.static_refusals(SEED.ORG, SEED.DOMAIN, "development", demo.ORG, demo.DOMAIN) == []
    for org, domain, env, why in ((SEED.ORG, SEED.DOMAIN, "production", "production"),
                                  (demo.ORG, SEED.DOMAIN, "development", "the demo's"),
                                  (SEED.ORG, demo.DOMAIN, "development", "not the Step 5 test's own"),
                                  (SEED.ORG, "spike.vox.test", "development", "not the Step 5 test's own"),
                                  (SEED.ORG, "huepc.pbx-pa.photoninfra.xyz", "development", "not the Step 5 test's own")):
        assert any(why in r for r in SEED.static_refusals(org, domain, env, demo.ORG, demo.DOMAIN)), (org, domain, env)
