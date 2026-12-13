"""211, 411, 511, 611 and 811 (Connor, 2026-12-12: "go ahead and add the N11 numbers"; docs/ENGINE.md, "HUEPC: the N11 numbers"). A class a
document switches on (`calling.information`, off by default: 411 is usually charged per call and no spend breaker exists), routed like 988, 711
and 311 (the three digits, as dialed, through the service upstreams) and with a 9 first as for every route. It changes nothing else: no form that
does not start with an N11 code (with or without the 9) routes differently, and none of them can take 911 or 933 or an extension."""
import copy
import random
import re

import pytest

from app import manage
from app.compiler import classes
from app.compiler.compile import compile_plan
from app.document import policy
from app.document.model import PhoneSystem
from app.engine import compare, fusionpbx, takeover
from tests.unit.test_compiler import CTX, routed
from tests.unit.test_document import SAMPLE
from tests.unit.test_prefix911 import GW, TARGET, candidates

N11 = ("211", "411", "511", "611", "811")


def plan_with(prefix=None, information=True, ctx=CTX):
    d = copy.deepcopy(SAMPLE)
    for s in d["sites"].values():
        s.pop("outside_prefix", None)
        if prefix:
            s["outside_prefix"] = prefix
    d["calling"]["information"] = information
    d["calling"]["international"] = ["44", "1876"]
    d["calling"]["blocking"] = {"allow": [], "block": ["+1212555", "+4420"], "allow_numbers": ["+17245550199"]}
    return compile_plan(PhoneSystem.model_validate(d), ctx)


# ---- off by default: the plan of every document that never says is what it was ----

def test_the_numbers_are_off_unless_the_document_says_so_and_a_plan_without_them_is_unchanged():
    assert PhoneSystem.model_validate(SAMPLE).calling.information is False
    off, on = plan_with(None, False), plan_with(None, True)
    assert [r["key"] for r in off["outbound_routes"]] == ["emergency", "block", "service", "national", "toll_free", "international-1876", "international-44"]
    assert [r["key"] for r in on["outbound_routes"]] == ["emergency", "block", "service", "information", "national", "toll_free", "international-1876", "international-44"]
    assert [r for r in on["outbound_routes"] if r["key"] != "information"] == off["outbound_routes"]       # nothing else in the routes changes
    assert {k: v for k, v in on.items() if k != "outbound_routes"} == {k: v for k, v in off.items() if k != "outbound_routes"}    # nor in the rest of the plan
    for d in N11 + tuple("9" + n for n in N11):
        assert routed(off, d) == (None, None), d


@pytest.mark.parametrize("prefix", [None, "9", "8"])
def test_switched_on_each_goes_out_as_dialed_through_the_service_upstreams_and_the_prefix_is_optional(prefix):
    p = plan_with(prefix)
    for n in N11:
        assert routed(p, n) == ("information", n), n                          # the three digits, as 988, 711 and 311 are sent
    if prefix:
        for n in N11:
            assert routed(p, prefix + n) == ("information", n), n
    info = next(r for r in p["outbound_routes"] if r["key"] == "information")
    svc = next(r for r in p["outbound_routes"] if r["key"] == "service")
    assert (info["gateways"], info["caller_id"], info["send"], info["requires"], info["locked"]) == (svc["gateways"], "caller_id_number", "$1", "service", False)
    assert info["pattern"].startswith("^(?:" + prefix + ")?" if prefix else "^(") and set(re.findall(r"\d{3}", info["pattern"])) == set(N11)


def test_the_route_follows_the_service_upstream_when_the_instance_has_one_and_the_national_one_when_not():
    from dataclasses import replace
    own = replace(CTX, upstreams={**CTX.upstreams, "service": ["upstream-b"]})
    gw = lambda p, k: next(r for r in p["outbound_routes"] if r["key"] == k)["gateways"]          # noqa: E731
    p = plan_with(None, ctx=own)
    assert gw(p, "information") == gw(p, "service") == ["upstream-b"]
    p = plan_with(None)
    assert gw(p, "information") == gw(p, "service") == gw(p, "national")


def test_the_numbers_are_exactly_the_five_and_never_overlap_the_other_classes():
    assert classes.INFORMATION == N11 and not set(classes.INFORMATION) & (set(classes.SERVICES) | set(classes.EMERGENCY))
    info = re.compile(next(r for r in plan_with("9")["outbound_routes"] if r["key"] == "information")["pattern"])
    for d in ("311", "711", "988", "911", "933", "9911", "9933", "9988", "411 ", " 411", "4111", "41", "94111", "99411", "2411", "811811", "8911", "9", ""):
        assert not info.match(d), d


# ---- nothing else changes: with them on, only a form that is an N11 number (with or without the 9) routes differently ----

@pytest.mark.parametrize("prefix", [None, "9", "8"])
def test_switching_them_on_changes_how_nothing_but_an_n11_number_routes(prefix):
    off, on = plan_with(prefix, False), plan_with(prefix, True)
    ours = set(N11) | ({prefix + n for n in N11} if prefix else set())
    changed = 0
    for digits in candidates() + list(N11) + [p + n for p in ("", "9", "8", "99", "1", "91") for n in N11]:
        before, after = routed(off, digits), routed(on, digits)
        if digits in ours:
            assert before == (None, None) and after == ("information", digits[-3:]), digits
            changed += 1
        else:
            assert after == before, (digits, before, after)
    assert changed >= len(N11)


def test_911_and_933_never_reach_the_route_and_the_emergency_read_passes_with_it_on():
    for prefix in (None, "9", "8"):
        p = plan_with(prefix)
        assert fusionpbx.ORDER["emergency"] < fusionpbx.ORDER["block"] < fusionpbx.ORDER["service"] < fusionpbx.ORDER["information"] < fusionpbx.ORDER["national"]
        for d in ("911", "933", "9911", "9933", "8911", "8933", "99911", "91911"):
            assert fusionpbx.taken_by(p["outbound_routes"], d) in (None, "emergency"), (prefix, d)
        read = fusionpbx.emergency_read(p, TARGET)
        assert read and all(r["ok"] for r in read)
        assert [fusionpbx.taken_by(p["outbound_routes"], d) for d in ("211", "411", "511")] == ["information"] * 3
        assert fusionpbx.taken_by(p["outbound_routes"], "9411") == ("information" if prefix == "9" else None)
    # a route of any kind that put the numbers ahead of 911 would be seen: the read refuses a first route that is not the emergency one
    p = plan_with("9")
    p["outbound_routes"].insert(0, {**next(r for r in p["outbound_routes"] if r["key"] == "information"), "key": "ahead"})
    assert fusionpbx.taken_by(p["outbound_routes"], "9911") == "emergency"           # its pattern does not match 911 anyway


def test_no_extension_can_be_one_of_the_numbers_or_a_9_and_one_of_them():
    from app.document.validate import SERVICE_CODES, problems
    from tests.unit.test_document import VALID
    assert set(N11) <= SERVICE_CODES
    d = copy.deepcopy(SAMPLE)
    d["users"][next(iter(d["users"]))]["extension"] = "411"
    d["sites"][next(iter(d["sites"]))]["outside_prefix"] = "8"
    codes = {p.code for p in problems(PhoneSystem.model_validate(d), VALID)}
    assert "extension_reserved" in codes
    for n in N11:                                # an extension is 1-8 then 1 to 4 digits: a 9 never starts one, so 9411 is never an extension
        assert re.fullmatch(r"^[1-8][0-9]{1,4}$", "9" + n) is None


# ---- what is built on the engine ----

def test_the_route_is_built_between_service_and_national_and_changes_no_extension_row():
    off, on = fusionpbx.build(plan_with(None, False), TARGET), fusionpbx.build(plan_with(None, True), TARGET)
    order = {r["dialplan_name"]: r["dialplan_order"] for r in on.rows["v_dialplans"]}
    assert order["photonvox.service"] < order["photonvox.information"] < order["photonvox.national"] and order["photonvox.information"] == 115
    names = lambda b: {r["dialplan_name"] for r in b.rows["v_dialplans"]}                         # noqa: E731
    assert names(on) - names(off) == {"photonvox.information"} and names(off) <= names(on)
    assert on.rows["v_extensions"] == off.rows["v_extensions"]                                  # every extension row (its toll_allow too) as it was
    xml = next(r for r in on.rows["v_dialplans"] if r["dialplan_name"] == "photonvox.information")["dialplan_xml"]
    assert 'expression="(^|:)service(:|$)"' in xml and "photonvox_dial=$1" in xml and f"sofia/gateway/{GW['htc']}/${{photonvox_dial}}" in xml
    assert "effective_caller_id_number=${outbound_caller_id_number}" in xml
    for key in ("emergency", "block", "service", "national", "toll_free", "international-44"):      # every other dial plan is as it was
        a = next(r for r in off.rows["v_dialplans"] if r["dialplan_name"] == "photonvox." + key)
        b = next(r for r in on.rows["v_dialplans"] if r["dialplan_name"] == "photonvox." + key)
        assert a == b, key


def test_a_door_station_cannot_dial_them_and_the_post_publish_checks_never_call_them():
    d = copy.deepcopy(SAMPLE)
    d["doors"] = {"front": {"name": "Front door", "site": next(iter(d["sites"])), "extension": "790", "open": {"user": next(iter(d["users"]))}}}
    d["calling"]["information"] = True
    p = compile_plan(PhoneSystem.model_validate(d), CTX)
    door = next(x for x in p["extensions"] if x.get("door"))
    assert door["toll_allow"] == [] and "service" not in door["toll_allow"]          # the route needs the "service" class: a door has none
    assert not any("211" in c["number"] or "411" in c["number"] for c in fusionpbx.checks(p, TARGET))


# ---- the document, its policy, the commands ----

def test_switching_them_on_opens_up_calling_so_it_is_an_owners_change_and_closing_is_anyones():
    off, on = PhoneSystem.model_validate(SAMPLE), PhoneSystem.model_validate({**SAMPLE, "calling": {**SAMPLE["calling"], "information": True}})
    assert policy.widened(off, on) == ["211, 411, 511, 611 and 811 switched on (411 can cost per call)"] and policy.widened(on, off) == []
    assert policy.widened(on, on) == []
    assert "Only an owner" in policy.refusal(off, on, lambda cap: cap != "vox.calling.policy", True, set())
    assert policy.refusal(off, on, lambda cap: True, True, set()) == "" and policy.refusal(on, off, lambda cap: cap != "vox.calling.policy", True, set()) == ""


def test_the_draft_says_it_on_or_off_and_nothing_else_changes():
    draft = {"calling": {"national": True, "toll_free": True, "international": []}, "sites": {"main": {}}}
    on = takeover.with_information(draft, True)
    assert on["calling"] == {"national": True, "toll_free": True, "international": [], "information": True} and "information" not in draft["calling"]
    assert takeover.with_information(on, False)["calling"]["information"] is False and takeover.with_information(on, True) == on
    assert takeover.with_information(None, True) == {"calling": {"information": True}}
    assert takeover.with_information({"sites": {}}, True)["sites"] == {}


def test_a_readoption_carries_the_numbers_into_the_fresh_document_and_does_not_invent_them():
    from tests.unit.test_prefix911 import adoption_of, hand_built_with_911
    fresh = adoption_of(hand_built_with_911())["document"]
    assert not fresh["calling"].get("information")                                                    # what the importer finds: off
    kept = takeover.with_draft_settings({**fresh, "calling": {**fresh["calling"], "information": True}}, fresh)
    assert kept["calling"] == {**fresh["calling"], "information": True} and not fresh["calling"].get("information")
    assert takeover.with_draft_settings(fresh, fresh)["calling"] == fresh["calling"]                  # nothing set: nothing carried
    assert takeover.with_draft_settings({**fresh, "calling": {"information": False}}, fresh)["calling"] == fresh["calling"]
    assert takeover.with_draft_settings(None, fresh)["calling"] == fresh["calling"]
    assert takeover.with_draft_settings({"calling": None}, fresh)["calling"] == fresh["calling"]


def test_protect_apply_switches_them_on_or_off_in_the_draft_beside_the_other_changes():
    from tests.unit.test_prefix911 import PS, adoption_of, hand_built_with_911
    export = hand_built_with_911()
    proof = adoption_of(export)
    ps = PS(proof["adoption"], proof["document"])
    assert takeover.protect_apply(ps, export, [], None, None, True) == {"protections": True, "retire": [], "information": {"was": False, "now": True}}
    assert ps.draft["calling"]["information"] is True and ps.draft["protections"] is True
    assert takeover.protect_apply(ps, export, [], "9", None, True)["information"] == {"was": True, "now": True}              # again: the same draft
    res = takeover.protect_apply(ps, export, [], None, None, False)
    assert res["information"] == {"was": True, "now": False} and ps.draft["calling"]["information"] is False
    assert takeover.protect_apply(ps, export, [], None, None, None) == {"protections": True, "retire": []}              # not given: not touched
    assert ps.draft["calling"]["information"] is False


def test_the_commands_words_include_information_on_or_off():
    assert manage.protect_options(["--information", "on", "A"]) == (["A"], None, None, True)
    assert manage.protect_options(["--information=off", "--outside-prefix", "9", "A"]) == (["A"], "9", None, False)
    assert manage.protect_options(["A", "--outside-prefix=9", "--information", "on", "--site", "main"]) == (["A"], "9", "main", True)
    for bad, why in ((["--information", "yes"], "on or off"), (["--information"], "needs a value"), (["--information", "on", "--information", "off"], "twice"),
                     (["--information="], "needs a value")):
        with pytest.raises(SystemExit, match=why):
            manage.protect_options(bad)


def test_every_n11_form_is_listed_for_the_dry_run_with_and_without_the_9():
    forms = dict(compare.FORMS)
    for n in N11:
        assert forms[n] == n and forms["9" + n] == "9 + " + n
    assert len(compare.FORMS) == len({d for d, _ in compare.FORMS}) == 59
