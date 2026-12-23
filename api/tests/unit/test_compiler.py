"""The compiler: the golden plan for the sample, and the properties that must hold for any document (911 first and locked; premium never routed;
high-cost codes only when switched on; deterministic)."""
import copy
import json
import pathlib
import re

import pytest

from app.compiler import classes
from app.compiler.compile import CompileError, Context, compile_plan
from app.document.model import PhoneSystem
from tests.unit.test_document import S1, S2, SAMPLE, VALID

GOLDEN = pathlib.Path(__file__).resolve().parents[1] / "golden/small-office.plan.json"
APP_USERS = json.loads((pathlib.Path(__file__).resolve().parents[3] / "contract/phone-system/app-users.sample.json").read_text())
APP_GOLDEN = pathlib.Path(__file__).resolve().parents[1] / "golden/app-users.plan.json"
# An engine that serves the PhotonVox app (`apps`: it has a gateway), so where calls ring may be chosen; it changes nothing else in a plan.
CTX = Context(domain="k3x9q2.sip.photoninfra.xyz", timezones={S1: "America/New_York", S2: "America/New_York"},
              upstreams={"national": ["htc"], "international": ["upstream-b", "htc"]}, emergency_gateway="htc", validated_locations=VALID, apps=True)


def plan(d=None, ctx=CTX):
    return compile_plan(PhoneSystem.model_validate(d or SAMPLE), ctx)


def route(p, key):
    return next(r for r in p["outbound_routes"] if r["key"] == key)


def routed(p, digits):
    """The first route that takes these digits (FreeSWITCH tries routes in order), and what it sends; ("block:<category>", None) when the block
    route rejects them."""
    for r in p["outbound_routes"]:
        if r.get("reject"):
            if r["except"] and re.match(r["except"], digits):
                continue
            hit = next((c["category"] for c in r["categories"] if re.match(c["pattern"], digits)), None)
            if hit:
                return f"block:{hit}", None
            continue
        m = re.match(r["pattern"], digits)
        if m:
            return r["key"], r["send"].replace("$1", m.group(1))
    return None, None


def test_the_sample_compiles_to_the_reviewed_golden_plan():
    assert json.loads(json.dumps(plan(), sort_keys=True)) == json.loads(GOLDEN.read_text())


def test_compiling_twice_gives_the_same_bytes():
    assert json.dumps(plan(), sort_keys=True) == json.dumps(plan(copy.deepcopy(SAMPLE)), sort_keys=True)


# ---- 911 ----

@pytest.mark.parametrize("digits", ["911", "9911", "933", "9933"])
def test_911_and_933_with_or_without_the_prefix_go_to_the_emergency_upstream(digits):
    p = plan()
    assert routed(p, digits) == ("emergency", digits[-3:])
    e = route(p, "emergency")
    assert p["outbound_routes"][0] is e and e["locked"] and e["requires"] is None and e["gateways"] == ["htc"]


def test_a_911_call_shows_the_sites_emergency_number_even_for_a_user_who_shows_a_direct_line():
    exts = {x["user"]: x for x in plan()["extensions"]}
    assert exts["u-pastor"]["caller_id_number"] == "+17245550123" and exts["u-pastor"]["emergency_caller_id_number"] == "+17245550100"
    assert exts["u-cy"]["emergency_caller_id_number"] == "+17245550110"
    assert route(plan(), "emergency")["caller_id"] == "emergency_caller_id_number"


def test_911_shows_a_users_own_number_only_when_it_belongs_to_their_own_site():
    """December audit VOX-B-13: a number is registered at the 911 address of its own site, so another site's would send help to that site."""
    d = copy.deepcopy(SAMPLE)
    d["users"]["u-ada"]["caller_id"] = "+17245550123"               # a number of her own site
    d["users"]["u-ben"]["caller_id"] = "+17245550110"               # the annex's, and he sits in the main office
    d["users"]["u-cy"]["caller_id"] = "+17245550100"                # the main office's, and he sits in the annex
    exts = {x.get("user"): x for x in plan(d)["extensions"]}
    assert [(exts[u]["caller_id_number"], exts[u]["emergency_caller_id_number"]) for u in ("u-ada", "u-ben", "u-cy")] == [
        ("+17245550123", "+17245550123"), ("+17245550110", "+17245550100"), ("+17245550100", "+17245550110")]      # what other calls show is unchanged


def test_911_stays_when_every_outside_call_is_switched_off():
    d = copy.deepcopy(SAMPLE)
    d["calling"] = {"national": False, "toll_free": False, "international": [], "spend_limit_usd": 0}
    p = plan(d)
    assert [r["key"] for r in p["outbound_routes"]] == ["emergency", "block", "service"]
    assert routed(p, "911")[0] == "emergency" and routed(p, "988")[0] == "service" and routed(p, "7245550100") == (None, None)
    assert p["extensions"][0]["toll_allow"] == ["service"]


def test_without_an_outside_prefix_anywhere_the_patterns_take_plain_digits_only():
    d = copy.deepcopy(SAMPLE)
    d["sites"][S1].pop("outside_prefix")
    p = plan(d)
    assert routed(p, "917245550100") == (None, None) and routed(p, "9988") == (None, None) and routed(p, "17245550100")[0] == "national"
    assert next(r["pattern"] for r in p["outbound_routes"] if r["key"] == "service") == "^(988|711|311)$"


@pytest.mark.parametrize("prefix", [None, "8", "9"])
def test_911_and_933_go_out_behind_an_8_or_a_9_at_every_site_and_never_hide_the_number(prefix):
    """December audit VOX-B-5 and VOX-B-6: 9911 reached no route at a site without an outside-line prefix, and only the carrier's route canceled *67."""
    d = copy.deepcopy(SAMPLE)
    d["sites"][S1]["outside_prefix"] = prefix
    p = plan(d)
    for first in ("", "8", "9"):
        assert routed(p, first + "911") == ("emergency", "911") and routed(p, first + "933") == ("emergency", "933")
    assert [routed(p, n) for n in ("99911", "89911", "1911", "7911", "91911", "9112", "9912")] == [(None, None)] * 7
    assert [r["key"] for r in p["outbound_routes"] if r.get("clear_privacy")] == ["emergency"]


# ---- call classes ----

@pytest.mark.parametrize("digits,expected", [
    ("7245550100", ("national", "+17245550100")), ("17245550100", ("national", "+17245550100")), ("917245550100", ("national", "+17245550100")),
    ("8005550100", ("toll_free", "+18005550100")), ("18885550100", ("toll_free", "+18885550100")),
    ("+17245550100", ("national", "+17245550100")),
    ("9005550100", ("block:premium", None)), ("19005550100", ("block:premium", None)), ("7249765100", ("block:premium", None)),
    ("8765550100", ("block:high_cost_nanp", None)), ("18095550100", ("block:high_cost_nanp", None)), ("+18095550100", ("block:high_cost_nanp", None)),
    ("3405550100", ("national", "+13405550100")), ("7875550100", ("national", "+17875550100")),      # US territories pass
    ("01144207946000", ("international-44", "+44207946000")), ("+44207946000", ("international-44", "+44207946000")),
    ("01133123456789", ("block:international", None)), ("+33123456789", ("block:international", None)),   # UK on, France not
    ("011881234567", ("block:satellite", None)),
    ("988", ("service", "988")), ("711", ("service", "711")), ("411", (None, None)),
    ("1234567890", (None, None)), ("7240555010", (None, None)),
])
def test_what_each_number_routes_to(digits, expected):
    assert routed(plan(), digits) == expected


def test_a_high_cost_area_code_switched_on_by_an_owner_is_let_through_the_block_and_bad_codes_are_ignored():
    d = copy.deepcopy(SAMPLE)
    d["calling"]["international"] = ["1876", "1724", "0", "x"]
    p = plan(d)
    assert routed(p, "18765550100") == ("national", "+18765550100") and routed(p, "18095550100") == ("block:high_cost_nanp", None)
    assert [r["key"] for r in p["outbound_routes"] if r["key"].startswith("international")] == ["international-1876"]
    d["calling"]["national"] = False                    # without national calls, the code still has its own route
    assert routed(plan(d), "18765550100") == ("international-1876", "+18765550100")


def test_upstream_order_comes_from_the_instance_and_falls_back_to_national():
    ctx = Context(domain="d", timezones={}, upstreams={"national": ["htc", "b"], "toll_free": ["b"], "service": ["htc"]}, emergency_gateway="htc",
                  validated_locations=VALID)
    p = plan(ctx=ctx)
    assert route(p, "toll_free")["gateways"] == ["b"] and route(p, "national")["gateways"] == ["htc", "b"]
    assert route(p, "international-44")["gateways"] == ["htc", "b"] and route(p, "service")["gateways"] == ["htc"]
    assert p["time_conditions"][0]["timezone"] == "America/New_York"       # a site with no time zone known yet: the default


# ---- outcomes ----

def test_outcomes_become_engine_destinations():
    p = plan()
    tc = p["time_conditions"][0]
    assert (tc["open"], tc["closed"], tc["holidays"]) == ("ivr:main", "voicemail_box:general", "us-federal")
    assert {i["number"]: i["to"] for i in p["inbound"]} == {
        "+17245550100": "time_condition:number-17245550100", "+17245550110": "ring_group:annex", "+17245550123": "extension:102"}
    groups = {g["key"]: g for g in p["ring_groups"]}
    assert groups["annex"]["then"] == "voicemail:200" and groups["office"]["members"] == ["100", "101"]
    assert {x["user"]: x["unreachable"] for x in p["extensions"]} == {"u-ada": "voicemail:100", "u-ben": "voicemail:101", "u-pastor": "voicemail:102", "u-cy": "hangup"}


def test_a_group_with_no_next_step_hangs_up():
    d = copy.deepcopy(SAMPLE)
    d["groups"]["office"].pop("then")
    assert {g["key"]: g["then"] for g in plan(d)["ring_groups"]}["office"] == "hangup"


# ---- refusals ----

def test_a_document_with_problems_is_not_compiled():
    d = copy.deepcopy(SAMPLE)
    d["users"]["u-ben"]["extension"] = "100"
    with pytest.raises(CompileError) as e:
        plan(d)
    assert [p.code for p in e.value.problems] == ["extension_taken"] and "users.u-ben.extension" in str(e.value)


@pytest.mark.parametrize("ctx", [
    Context(domain="d", timezones={}, upstreams={"national": ["htc"]}, emergency_gateway="", validated_locations=VALID),
    Context(domain="d", timezones={}, upstreams={}, emergency_gateway="htc", validated_locations=VALID),
])
def test_an_instance_with_no_911_or_national_upstream_gets_nothing(ctx):
    with pytest.raises(CompileError) as e:
        plan(ctx=ctx)
    assert e.value.problems[0].code == "no_upstream"


def test_a_compile_error_with_no_problems_still_says_something():
    assert str(CompileError([])) == "no upstream"


def test_the_class_helpers():
    assert classes.international_pattern("1876") == r"^(?:\+1|1)?(876[2-9]\d{6})$"
    assert classes.is_valid_international("52") and not classes.is_valid_international("1999") and not classes.is_valid_international("1234")


# ---- call blocking (decision 29) ----

def test_the_block_route_comes_right_after_911_and_is_locked():
    keys = [r["key"] for r in plan()["outbound_routes"]]
    assert keys[:2] == ["emergency", "block"] and route(plan(), "block")["locked"] and route(plan(), "block")["list_version"]


@pytest.mark.parametrize("digits", ["911", "933", "9911", "9933", "988", "711", "311"])
def test_no_block_pattern_ever_matches_an_emergency_or_service_code(digits):
    d = copy.deepcopy(SAMPLE)
    d["calling"]["blocking"] = {"block": ["+12", "+9", "+91", "+1911"], "allow": []}
    b = route(plan(d), "block")
    assert not any(re.match(c["pattern"], digits) for c in b["categories"])
    assert routed(plan(d), digits)[0] in ("emergency", "service")


@pytest.mark.parametrize("digits", ["211", "411", "511", "611", "811", "9411", "9611"])
def test_n11_codes_outside_decision_33_are_not_routed(digits):
    d = copy.deepcopy(SAMPLE)
    d["sites"][next(iter(d["sites"]))]["outside_prefix"] = "9"
    assert routed(plan(d), digits) == (None, None)


def test_an_organization_can_allow_a_category_block_numbers_and_let_numbers_through():
    d = copy.deepcopy(SAMPLE)
    d["calling"]["blocking"] = {"allow": ["high_cost_nanp", "satellite"], "block": ["+1212555", "+4420"], "allow_numbers": []}
    p = plan(d)
    assert routed(p, "8765550100") == ("national", "+18765550100")
    assert routed(p, "011881234567") == ("block:international", None)        # satellite allowed, but 881 is not a country switched on
    assert routed(p, "2125550100") == ("block:listed", None) and routed(p, "2125560100") == ("national", "+12125560100")
    assert routed(p, "01144207946000") == ("block:listed", None) and routed(p, "01144131234567") == ("international-44", "+44131234567")
    d["calling"]["blocking"] = {"allow_numbers": ["+1876555", "+18095550100"]}
    p = plan(d)
    assert routed(p, "18765550199") == ("national", "+18765550199") and routed(p, "18765560199") == ("block:high_cost_nanp", None)
    assert routed(p, "8095550100") == ("national", "+18095550100") and routed(p, "8095550101") == ("block:high_cost_nanp", None)
    assert routed(p, "98095550100") == ("national", "+18095550100")          # with the outside-line prefix too


def test_premium_needs_photon_staff_and_stays_out_of_national_even_then():
    d = copy.deepcopy(SAMPLE)
    d["calling"]["blocking"] = {"allow": ["premium"]}
    with pytest.raises(CompileError) as e:
        plan(d)
    assert e.value.problems[0].code == "premium_staff_only"
    staff = Context(**{**CTX.__dict__, "premium_allowed": True})
    p = plan(d, staff)
    assert not any(c["category"] == "premium" for c in route(p, "block")["categories"])
    assert routed(p, "9005550100") == (None, None)                           # no class route carries it either: a second line
    assert any(c["category"] == "premium" for c in route(plan(ctx=staff), "block")["categories"])   # staff alone change nothing


def test_eavesdrop_and_intercept_are_off_unless_switched_on():
    assert plan()["features"] == {"eavesdrop": False, "intercept": False}
    d = copy.deepcopy(SAMPLE)
    d["features"] = {"eavesdrop": True}
    assert plan(d)["features"] == {"eavesdrop": True, "intercept": False}


def test_an_upstream_that_wants_ten_digits_gets_ten_digits():
    import dataclasses
    p = plan(ctx=dataclasses.replace(CTX, dial_formats={g: "nanp10" for gs in CTX.upstreams.values() for g in gs}))
    assert route(p, "national")["send"] == "$1" and route(p, "toll_free")["send"] == "$1"
    p = plan(ctx=dataclasses.replace(CTX, dial_formats={"nobody": "nanp10"}))
    assert route(p, "national")["send"] == "+1$1"


# ---- where calls ring (docs/A1-PLAN.md D10, D11) ----

def test_the_app_users_sample_compiles_to_its_reviewed_golden_plan():
    assert json.loads(json.dumps(plan(APP_USERS), sort_keys=True)) == json.loads(APP_GOLDEN.read_text())


def test_ring_is_in_the_plan_only_when_it_is_not_everywhere():
    exts = {x["user"]: x for x in plan(APP_USERS)["extensions"]}
    assert "ring" not in exts["u-ada"] and exts["u-ben"]["ring"] == "app" and exts["u-cy"]["ring"] == "desk"
    assert not any("ring" in x for x in plan()["extensions"])            # documents that never say keep their plans byte for byte


@pytest.mark.parametrize("ring", ["app", "desk"])
def test_a_users_ring_choice_changes_only_that_users_extension(ring):
    d = copy.deepcopy(SAMPLE)
    d["users"]["u-ben"]["ring"] = ring
    before, after = plan(), plan(d)
    changed = [k for k in before if before[k] != after[k]]
    assert changed == ["extensions"]
    diff = [(a, b) for a, b in zip(before["extensions"], after["extensions"]) if a != b]
    assert len(diff) == 1 and {**diff[0][0], "ring": ring} == diff[0][1] and diff[0][1]["user"] == "u-ben"


def test_where_calls_ring_is_not_compiled_for_an_engine_without_the_apps_gateway():
    """docs/A1-PLAN.md §1: A1 lands dormant. On an engine with no gateway nothing registers on `apps`, so "app only" would ring no phone."""
    import dataclasses
    no_apps = dataclasses.replace(CTX, apps=False)
    with pytest.raises(CompileError) as e:
        plan(APP_USERS, no_apps)
    assert [(p.path, p.code) for p in e.value.problems] == [("users.u-ben.ring", "ring_not_available"), ("users.u-cy.ring", "ring_not_available")]
    assert plan(None, no_apps) == plan()                                # everything else compiles as it did


def test_an_engine_serves_the_app_only_once_its_instance_has_a_gateway():
    """`Context.apps` comes from `service.serves_apps`: the instance's gateway (docs/A1-PLAN.md §8.1, migration 0011, set by `manage
    set-gateway`). An instance has none until an operator sets it, so no instance serves the app on its own."""
    from types import SimpleNamespace
    from app.engine import service
    from app.models import PbxInstance
    assert service.serves_apps(PbxInstance(name="colo-a")) is False
    assert service.serves_apps(SimpleNamespace(gateway={})) is False                 # 0011's default, and `set-gateway off`
    assert service.serves_apps(SimpleNamespace(gateway={"kind": "http", "admin_url": "http://10.10.0.60:8782"})) is True


def test_a_phone_system_taken_over_in_place_cannot_change_where_calls_ring():
    import dataclasses
    d = copy.deepcopy(APP_USERS)
    with pytest.raises(CompileError) as e:
        plan(d, dataclasses.replace(CTX, adopted=True))
    assert [(p.path, p.code) for p in e.value.problems] == [("users.u-ben.ring", "ring_not_available"), ("users.u-cy.ring", "ring_not_available")]
    for u in d["users"].values():
        u["ring"] = "everywhere"
    assert not any("ring" in x for x in plan(d, dataclasses.replace(CTX, adopted=True))["extensions"])
