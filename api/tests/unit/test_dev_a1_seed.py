"""A1's staging seed (api/scripts/dev_a1_seed.py, docs/A1-PLAN.md §12.7), its pure parts: the document validates and compiles only on an
engine with the app's gateway (app only and desk only are refused elsewhere), no 911 call-back reaches an app-only user, every number is
fictional, and the seed's constants are never the demo's, spike 2a's or production's. tests/api/test_dev_a1_seed.py runs the whole seed."""
from __future__ import annotations

import importlib.util
import pathlib
import re

import pytest

from app import demo
from app.compiler.compile import Context, compile_plan
from app.document.model import PhoneSystem
from app.document.validate import problems
from app.engine import fusionpbx
from tests.unit.test_engine_build import TARGET

PATH = pathlib.Path(__file__).resolve().parents[2] / "scripts" / "dev_a1_seed.py"


def load():
    spec = importlib.util.spec_from_file_location("dev_a1_seed", PATH)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)        # not as "seed": nothing runs
    return mod


SEED = load()
SITES = [str(SEED.SITE), str(SEED.ANNEX)]
VALID = {s: {"main"} for s in SITES}


def doc() -> PhoneSystem:
    return PhoneSystem.model_validate(SEED.DOC)


def ctx(apps: bool) -> Context:
    return Context(domain=SEED.DOMAIN, timezones={s: "America/New_York" for s in SITES}, upstreams={"national": ["htc"]},
                   emergency_gateway="htc", validated_locations=VALID, assigned_numbers=set(SEED.DOC["numbers"]), apps=apps)


def test_the_plans_users_ring_where_the_plan_says():
    users = {u["extension"]: (u["name"].split()[0], u.get("ring", "everywhere")) for u in SEED.DOC["users"].values()}
    assert users == {"201": ("Ada", "everywhere"), "202": ("Bob", "app"), "203": ("Cy", "everywhere"), "204": ("Dee", "desk"),
                     "205": ("Eve", "app")}
    assert SEED.DOC["numbers"][SEED.ADA_NUMBER]["open"] == {"user": "u-ada"}                    # a DID to 201
    assert SEED.DOC["numbers"][SEED.GROUP_NUMBER]["open"] == {"group": "front"}
    assert {"u-bob", "u-ada"} <= set(SEED.DOC["groups"]["front"]["members"]) and "u-bob" in SEED.DOC["pages"]["all"]["members"]
    # Eve rings the app only at the annex, whose unreachable calls are hung up (L2 #9); Bob at the office, whose go to voicemail.
    assert SEED.DOC["sites"][str(SEED.ANNEX)]["unreachable"] == "none" and SEED.DOC["users"]["u-eve"]["site"] == str(SEED.ANNEX)
    assert SEED.DOC["sites"][str(SEED.SITE)]["unreachable"] == "voicemail" and SEED.DOC["users"]["u-bob"]["site"] == str(SEED.SITE)
    assert set(SEED.DESK_PHONES) == {"201", "202", "204"}                                       # Cy (203) and Eve (205): no desk phone


def test_it_validates_and_compiles_only_where_the_engine_serves_the_app():
    d = doc()
    assert problems(d, VALID, set(d.numbers), apps=True) == []
    refused = problems(d, VALID, set(d.numbers), apps=False)
    assert sorted((p.path, p.code) for p in refused) == [("users.u-bob.ring", "ring_not_available"), ("users.u-dee.ring", "ring_not_available"),
                                                        ("users.u-eve.ring", "ring_not_available")]
    plan = compile_plan(d, ctx(apps=True))
    built = fusionpbx.build(plan, TARGET)
    dial = {x["extension"]: x.get("dial_string") for x in built.rows["v_extensions"]}
    assert dial == {"201": None, "202": fusionpbx.APP_DIAL_STRING, "203": None, "204": None, "205": fusionpbx.APP_DIAL_STRING}
    assert [p["members"] for p in plan["pages"]] == [["201", "202", "204"]]


def test_no_911_call_back_number_rings_an_app_only_user():
    """Validation refuses it (docs/A1-PLAN.md §9.6); the seed's numbers ring Ada, who rings everywhere, and the group."""
    d = SEED.DOC
    callbacks = {s["emergency_number"] for s in d["sites"].values()}
    for n in callbacks:
        target = d["numbers"][n]["open"]
        assert "user" in target and d["users"][target["user"]].get("ring", "everywhere") == "everywhere"


def test_every_number_is_fictional_and_its_own():
    found = set(re.findall(r"\+1\d{10}", str(SEED.DOC)))
    assert found == set(SEED.DOC["numbers"]) and all(re.fullmatch(r"\+12125550(7\d\d)", x) for x in found)
    assert not found & set(demo.document()["numbers"]) and not found & set(demo.OUTSIDE)


def test_the_seeds_own_constants_are_never_the_demo_spike_or_production():
    assert SEED.static_refusals(SEED.ORG, SEED.DOMAIN, "development", demo.ORG, demo.DOMAIN) == []
    assert str(SEED.ORG) != demo.ORG and SEED.DOMAIN not in (demo.DOMAIN, "spike.vox.test")
    for org, domain, env, why in [
        (SEED.ORG, SEED.DOMAIN, "production", "production"),
        (__import__("uuid").UUID(demo.ORG), SEED.DOMAIN, "development", "the demo's"),
        (SEED.ORG, demo.DOMAIN, "development", "not the A1 test's own"),
        (SEED.ORG, "spike.vox.test", "development", "not the A1 test's own"),
        (SEED.ORG, "hickory.example.com", "development", "not the A1 test's own"),
    ]:
        assert any(why in r for r in SEED.static_refusals(org, domain, env, demo.ORG, demo.DOMAIN)), (org, domain, env)


def test_people_are_fixed_and_one_per_user_plus_an_admin():
    assert set(SEED.PEOPLE) == set(SEED.DOC["users"]) | {"admin"}
    assert len({p["id"] for p in SEED.PEOPLE.values()}) == len(SEED.PEOPLE) == 6
    assert SEED.PEOPLE["u-ada"]["id"] == load().PEOPLE["u-ada"]["id"]                       # the same ids every run


def test_it_reaches_the_gateway_the_installer_sets_up():
    env = dict(ln.split("=", 1) for ln in (PATH.parents[2] / "engine/staging/vox-gateway.env").read_text().splitlines()
               if ln and not ln.startswith("#"))
    assert env["VOX_GATEWAY_INSTANCE_ID"] == str(SEED.INSTANCE)
    assert SEED.GATEWAY_ADMIN == "http://" + env["VOX_GATEWAY_ADMIN_LISTEN"]
    assert SEED.GATEWAY_DEVICES == f"wss://{env['VOX_GATEWAY_PUBLIC_NAMES'].split(',')[0]}/v1/device"


@pytest.mark.parametrize("name", ["URL", "SECRET", "GATEWAY_SECRET", "SUBJECTS", "MODE"])
def test_its_inputs_come_with_the_code_never_on_a_command_line(name):
    """scripts/dev-stack.sh seed-a1 hands the inputs over on standard input, read before the code (never as arguments)."""
    stack = (PATH.parents[2] / "scripts/dev-stack.sh").read_text()
    block = stack.split("seed-a1)", 1)[1].split(";;", 1)[0]
    assert name in block and "python -c" in block and "sys.stdin.readline()" in block
