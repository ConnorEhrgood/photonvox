"""211, 511, 611, 811 and 411 (Connor, 2026-12-12: "go ahead and add the N11 numbers"; 2026-12-13: "split 411 onto its own switch, off for now";
docs/ENGINE.md, "HUEPC: the N11 numbers"). Two classes a document switches on, each off by default: 211, 511, 611 and 811 (`calling.information`)
and 411 (`calling.directory_assistance`: usually charged per call, can connect onward, no spend breaker exists). Each is routed like 988, 711 and
311 (the three digits, as dialed, through the service upstreams) and with a 9 first as for every route, as a route of its own: neither switch
changes the other's route. They change nothing else: no form that does not start with an N11 code (with or without the 9) routes differently,
and none of them can take 911 or 933 or an extension."""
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

INFO = ("211", "511", "611", "811")
DIRECTORY = ("411",)
N11 = tuple(sorted(INFO + DIRECTORY))
ROUTE = {n: "information" for n in INFO} | {n: "directory" for n in DIRECTORY}


def plan_with(prefix=None, information=True, ctx=CTX, directory=False):
    d = copy.deepcopy(SAMPLE)
    for s in d["sites"].values():
        s.pop("outside_prefix", None)
        if prefix:
            s["outside_prefix"] = prefix
    d["calling"]["information"] = information
    d["calling"]["directory_assistance"] = directory
    d["calling"]["international"] = ["44", "1876"]
    d["calling"]["blocking"] = {"allow": [], "block": ["+1212555", "+4420"], "allow_numbers": ["+17245550199"]}
    return compile_plan(PhoneSystem.model_validate(d), ctx)


# ---- off by default: the plan of every document that never says is what it was ----

def keys(plan):
    return [r["key"] for r in plan["outbound_routes"]]


def test_the_numbers_are_off_unless_the_document_says_so_and_a_plan_without_them_is_unchanged():
    assert PhoneSystem.model_validate(SAMPLE).calling.information is False and PhoneSystem.model_validate(SAMPLE).calling.directory_assistance is False
    off, info, directory, both = plan_with(None, False), plan_with(None, True), plan_with(None, False, directory=True), plan_with(None, True, directory=True)
    base = ["emergency", "block", "service"], ["national", "toll_free", "international-1876", "international-44"]
    assert keys(off) == base[0] + base[1]
    assert keys(info) == base[0] + ["information"] + base[1]
    assert keys(directory) == base[0] + ["directory"] + base[1]
    assert keys(both) == base[0] + ["information", "directory"] + base[1]
    for on, extra in ((info, {"information"}), (directory, {"directory"}), (both, {"information", "directory"})):
        assert [r for r in on["outbound_routes"] if r["key"] not in extra] == off["outbound_routes"]       # nothing else in the routes changes
        assert {k: v for k, v in on.items() if k != "outbound_routes"} == {k: v for k, v in off.items() if k != "outbound_routes"}    # nor in the rest
    for d in N11 + tuple("9" + n for n in N11):
        assert routed(off, d) == (None, None), d
    # each switch writes its own route and not the other's: the information route is the same with 411 on or off, and the 411 route with it on or off
    route = lambda p, k: next(r for r in p["outbound_routes"] if r["key"] == k)          # noqa: E731
    assert route(info, "information") == route(both, "information") and route(directory, "directory") == route(both, "directory")


@pytest.mark.parametrize("prefix", [None, "9", "8"])
def test_each_switch_routes_its_own_numbers_as_dialed_through_the_service_upstreams_and_the_prefix_is_optional(prefix):
    info, directory = plan_with(prefix, True, directory=False), plan_with(prefix, False, directory=True)
    both = plan_with(prefix, True, directory=True)
    for p, ours, other in ((info, INFO, DIRECTORY), (directory, DIRECTORY, INFO), (both, N11, ())):
        for n in ours:
            assert routed(p, n) == (ROUTE[n], n), n                          # the three digits, as 988, 711 and 311 are sent
            if prefix:
                assert routed(p, prefix + n) == (ROUTE[n], n), n
        for n in other:                                                      # the other switch is off: not routed, with or without the 9
            assert routed(p, n) == (None, None) and routed(p, "9" + n) == (None, None), n
    svc = next(r for r in both["outbound_routes"] if r["key"] == "service")
    for key, codes in (("information", INFO), ("directory", DIRECTORY)):
        r = next(r for r in both["outbound_routes"] if r["key"] == key)
        assert (r["gateways"], r["caller_id"], r["send"], r["requires"], r["locked"]) == (svc["gateways"], "caller_id_number", "$1", "service", False)
        assert r["pattern"].startswith("^(?:" + prefix + ")?" if prefix else "^(") and set(re.findall(r"\d{3}", r["pattern"])) == set(codes)


def test_the_routes_follow_the_service_upstream_when_the_instance_has_one_and_the_national_one_when_not():
    from dataclasses import replace
    own = replace(CTX, upstreams={**CTX.upstreams, "service": ["upstream-b"]})
    gw = lambda p, k: next(r for r in p["outbound_routes"] if r["key"] == k)["gateways"]          # noqa: E731
    p = plan_with(None, ctx=own, directory=True)
    assert gw(p, "information") == gw(p, "directory") == gw(p, "service") == ["upstream-b"]
    p = plan_with(None, directory=True)
    assert gw(p, "information") == gw(p, "directory") == gw(p, "service") == gw(p, "national")


def test_the_numbers_are_exactly_the_four_and_the_one_and_never_overlap_the_other_classes():
    assert classes.INFORMATION == INFO and classes.DIRECTORY_ASSISTANCE == DIRECTORY and set(INFO) | set(DIRECTORY) == {"211", "411", "511", "611", "811"}
    assert not set(INFO) & set(DIRECTORY)
    assert not (set(INFO) | set(DIRECTORY)) & (set(classes.SERVICES) | set(classes.EMERGENCY))
    both = plan_with("9", True, directory=True)
    for key, ours in (("information", INFO), ("directory", DIRECTORY)):
        pat = re.compile(next(r for r in both["outbound_routes"] if r["key"] == key)["pattern"])
        for n in INFO + DIRECTORY:
            assert bool(pat.match(n)) == (n in ours) and bool(pat.match("9" + n)) == (n in ours), (key, n)
        for d in ("311", "711", "988", "911", "933", "9911", "9933", "9988", "411 ", " 411", "4111", "41", "94111", "99411", "2411", "811811", "8911", "9", ""):
            assert not pat.match(d), (key, d)


# ---- nothing else changes: with a switch on, only a form that is one of its numbers (with or without the 9) routes differently ----

@pytest.mark.parametrize("prefix", [None, "9", "8"])
@pytest.mark.parametrize("which", ["information", "directory", "both"])
def test_switching_them_on_changes_how_nothing_but_their_own_numbers_route(prefix, which):
    on_info, on_dir = which in ("information", "both"), which in ("directory", "both")
    off, on = plan_with(prefix, False), plan_with(prefix, on_info, directory=on_dir)
    mine = (INFO if on_info else ()) + (DIRECTORY if on_dir else ())
    ours = set(mine) | ({prefix + n for n in mine} if prefix else set())
    changed = 0
    for digits in candidates() + list(N11) + [p + n for p in ("", "9", "8", "99", "1", "91") for n in N11]:
        before, after = routed(off, digits), routed(on, digits)
        if digits in ours:
            assert before == (None, None) and after == (ROUTE[digits[-3:]], digits[-3:]), digits
            changed += 1
        else:
            assert after == before, (digits, before, after)
    assert changed >= len(mine)


def test_411_alone_leaves_the_other_four_unrouted_and_the_four_leave_411_unrouted():
    """The point of the split (Connor, 2026-12-13): with the information switch on and 411 off, 411 and 9411 are unrouted exactly as before the
    N11 numbers were added."""
    for prefix in (None, "9"):
        p, off = plan_with(prefix, True), plan_with(prefix, False)
        for d in ("411", "9411", "99411", "4111"):
            assert routed(p, d) == routed(off, d) == (None, None), d
        for n in INFO:
            assert routed(p, n) == ("information", n) and routed(plan_with(prefix, False, directory=True), n) == (None, None)


def test_911_and_933_never_reach_the_routes_and_the_emergency_read_passes_with_them_on():
    for prefix in (None, "9", "8"):
        order = fusionpbx.ORDER
        assert order["emergency"] < order["block"] < order["service"] < order["information"] < order["directory"] < order["national"]
        for p in (plan_with(prefix), plan_with(prefix, False, directory=True), plan_with(prefix, directory=True)):
            for d in ("911", "933", "9911", "9933", "8911", "8933", "99911", "91911"):
                assert fusionpbx.taken_by(p["outbound_routes"], d) in (None, "emergency"), (prefix, d)
            read = fusionpbx.emergency_read(p, TARGET)
            assert read and all(r["ok"] for r in read)
        both = plan_with(prefix, directory=True)
        assert [fusionpbx.taken_by(both["outbound_routes"], d) for d in ("211", "411", "511")] == ["information", "directory", "information"]
        assert fusionpbx.taken_by(both["outbound_routes"], "9411") == ("directory" if prefix == "9" else None)
    # a route of any kind that put the numbers ahead of 911 would be seen: the read refuses a first route that is not the emergency one
    p = plan_with("9", directory=True)
    for key in ("information", "directory"):
        q = copy.deepcopy(p)
        q["outbound_routes"].insert(0, {**next(r for r in q["outbound_routes"] if r["key"] == key), "key": "ahead"})
        assert fusionpbx.taken_by(q["outbound_routes"], "9911") == "emergency"           # its pattern does not match 911 anyway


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

def test_the_routes_are_built_between_service_and_national_and_change_no_extension_row_and_no_other_dial_plan():
    off = fusionpbx.build(plan_with(None, False), TARGET)
    names = lambda b: {r["dialplan_name"] for r in b.rows["v_dialplans"]}                         # noqa: E731
    for info, directory, added in ((True, False, {"photonvox.information"}), (False, True, {"photonvox.directory"}),
                                   (True, True, {"photonvox.information", "photonvox.directory"})):
        on = fusionpbx.build(plan_with(None, info, directory=directory), TARGET)
        order = {r["dialplan_name"]: r["dialplan_order"] for r in on.rows["v_dialplans"]}
        assert order["photonvox.service"] < order["photonvox.national"]
        assert order.get("photonvox.information", 115) == 115 and order.get("photonvox.directory", 116) == 116
        assert order["photonvox.service"] < order.get("photonvox.information", 115) <= order.get("photonvox.directory", 116) < order["photonvox.national"]
        assert names(on) - names(off) == added and names(off) <= names(on)
        assert on.rows["v_extensions"] == off.rows["v_extensions"]                              # every extension row (its toll_allow too) as it was
        for key in ("emergency", "block", "service", "national", "toll_free", "international-1876", "international-44"):      # every other dial plan as it was
            a = next(r for r in off.rows["v_dialplans"] if r["dialplan_name"] == "photonvox." + key)
            b = next(r for r in on.rows["v_dialplans"] if r["dialplan_name"] == "photonvox." + key)
            assert a == b, key                                                                  # the international routes' orders too
        for name in added:
            xml = next(r for r in on.rows["v_dialplans"] if r["dialplan_name"] == name)["dialplan_xml"]
            assert 'expression="(^|:)service(:|$)"' in xml and "photonvox_dial=$1" in xml and f"sofia/gateway/{GW['htc']}/${{photonvox_dial}}" in xml
            assert "effective_caller_id_number=${outbound_caller_id_number}" in xml
    both = fusionpbx.build(plan_with(None, True, directory=True), TARGET)
    assert len([r for r in both.rows["v_dialplan_details"] if r["dialplan_uuid"] == next(
        x["dialplan_uuid"] for x in both.rows["v_dialplans"] if x["dialplan_name"] == "photonvox.directory")]) == len(
        [r for r in both.rows["v_dialplan_details"] if r["dialplan_uuid"] == next(
            x["dialplan_uuid"] for x in both.rows["v_dialplans"] if x["dialplan_name"] == "photonvox.information")])


def test_a_door_station_cannot_dial_them_and_the_post_publish_checks_never_call_them():
    d = copy.deepcopy(SAMPLE)
    d["doors"] = {"front": {"name": "Front door", "site": next(iter(d["sites"])), "extension": "790", "open": {"user": next(iter(d["users"]))}}}
    d["calling"]["information"] = True
    d["calling"]["directory_assistance"] = True
    p = compile_plan(PhoneSystem.model_validate(d), CTX)
    door = next(x for x in p["extensions"] if x.get("door"))
    assert door["toll_allow"] == [] and "service" not in door["toll_allow"]          # the routes need the "service" class: a door has none
    assert not any(n in c["number"] for c in fusionpbx.checks(p, TARGET) for n in N11)


# ---- the document, its policy, the commands ----

def doc(**calling):
    return PhoneSystem.model_validate({**SAMPLE, "calling": {**SAMPLE["calling"], **calling}})


def test_switching_them_on_opens_up_calling_so_it_is_an_owners_change_and_closing_is_anyones():
    off, info, directory, both = doc(), doc(information=True), doc(directory_assistance=True), doc(information=True, directory_assistance=True)
    assert policy.widened(off, info) == ["211, 511, 611 and 811 switched on"] and policy.widened(info, off) == []
    assert policy.widened(off, directory) == ["411 (directory assistance) switched on (it can cost per call and connect onward)"]
    assert policy.widened(directory, off) == [] and policy.widened(both, both) == [] and policy.widened(info, info) == []
    assert len(policy.widened(off, both)) == 2
    assert policy.widened(info, both) == policy.widened(off, directory) and policy.widened(directory, both) == policy.widened(off, info)     # each its own
    for a, b in ((off, info), (off, directory), (info, both), (directory, both)):
        assert "Only an owner" in policy.refusal(a, b, lambda cap: cap != "vox.calling.policy", True, set())
        assert policy.refusal(a, b, lambda cap: True, True, set()) == "" and policy.refusal(b, a, lambda cap: cap != "vox.calling.policy", True, set()) == ""


def test_the_draft_says_each_on_or_off_and_nothing_else_changes():
    draft = {"calling": {"national": True, "toll_free": True, "international": []}, "sites": {"main": {}}}
    on = takeover.with_information(draft, True)
    assert on["calling"] == {"national": True, "toll_free": True, "international": [], "information": True} and "information" not in draft["calling"]
    assert takeover.with_information(on, False)["calling"]["information"] is False and takeover.with_information(on, True) == on
    assert takeover.with_information(None, True) == {"calling": {"information": True}}
    assert takeover.with_information({"sites": {}}, True)["sites"] == {}
    d = takeover.with_directory_assistance(on, True)                                          # the other switch is not touched, either way
    assert d["calling"] == {**on["calling"], "directory_assistance": True} and takeover.with_information(d, False)["calling"]["directory_assistance"] is True
    assert takeover.with_directory_assistance(d, False)["calling"] == {**on["calling"], "directory_assistance": False}
    assert takeover.with_directory_assistance(None, True) == {"calling": {"directory_assistance": True}} and "directory_assistance" not in draft["calling"]


def test_a_readoption_carries_each_switch_into_the_fresh_document_and_does_not_invent_either():
    from tests.unit.test_prefix911 import adoption_of, hand_built_with_911
    fresh = adoption_of(hand_built_with_911())["document"]
    assert not fresh["calling"].get("information") and not fresh["calling"].get("directory_assistance")      # what the importer finds: off
    for switch, other in (("information", "directory_assistance"), ("directory_assistance", "information")):
        kept = takeover.with_draft_settings({**fresh, "calling": {**fresh["calling"], switch: True}}, fresh)
        assert kept["calling"] == {**fresh["calling"], switch: True} and not fresh["calling"].get(switch)        # kept, the other not made up
        assert not kept["calling"].get(other)
        assert takeover.with_draft_settings({**fresh, "calling": {switch: False}}, fresh)["calling"] == fresh["calling"]
    both = takeover.with_draft_settings({**fresh, "calling": {"information": True, "directory_assistance": True}}, fresh)
    assert both["calling"] == {**fresh["calling"], "information": True, "directory_assistance": True}
    assert takeover.with_draft_settings(fresh, fresh)["calling"] == fresh["calling"]                  # nothing set: nothing carried
    assert takeover.with_draft_settings(None, fresh)["calling"] == fresh["calling"]
    assert takeover.with_draft_settings({"calling": None}, fresh)["calling"] == fresh["calling"]


def test_protect_apply_switches_each_on_or_off_in_the_draft_beside_the_other_changes():
    from tests.unit.test_prefix911 import PS, adoption_of, hand_built_with_911
    export = hand_built_with_911()
    proof = adoption_of(export)
    ps = PS(proof["adoption"], proof["document"])
    assert takeover.protect_apply(ps, export, [], None, None, True) == {"protections": True, "retire": [], "information": {"was": False, "now": True}}
    assert ps.draft["calling"]["information"] is True and ps.draft["protections"] is True and not ps.draft["calling"].get("directory_assistance")
    assert takeover.protect_apply(ps, export, [], "9", None, True)["information"] == {"was": True, "now": True}              # again: the same draft
    res = takeover.protect_apply(ps, export, [], None, None, False)
    assert res["information"] == {"was": True, "now": False} and ps.draft["calling"]["information"] is False
    assert takeover.protect_apply(ps, export, [], None, None, None) == {"protections": True, "retire": []}              # not given: not touched
    assert ps.draft["calling"]["information"] is False
    # 411 on its own switch: given or not, never moves the other
    assert takeover.protect_apply(ps, export, [], None, None, None, True) == {"protections": True, "retire": [], "directory_assistance": {"was": False, "now": True}}
    assert ps.draft["calling"]["directory_assistance"] is True and ps.draft["calling"]["information"] is False
    res = takeover.protect_apply(ps, export, [], None, None, True, True)
    assert res["information"] == {"was": False, "now": True} and res["directory_assistance"] == {"was": True, "now": True}
    res = takeover.protect_apply(ps, export, [], None, None, None, False)
    assert res == {"protections": True, "retire": [], "directory_assistance": {"was": True, "now": False}}
    assert ps.draft["calling"]["information"] is True and ps.draft["calling"]["directory_assistance"] is False


def test_a_draft_that_had_the_one_switch_on_before_the_split_keeps_the_four_and_does_not_gain_411():
    """The migration rule (docs/ENGINE.md): `information` once meant all five; no production document ever had it on, so nothing is migrated: a
    stored document that says information (true) and says nothing of directory_assistance compiles the four and not 411, and publishes so."""
    old = {**SAMPLE, "calling": {**SAMPLE["calling"], "information": True}}
    assert "directory_assistance" not in old["calling"]
    p = PhoneSystem.model_validate(old)
    assert p.calling.information is True and p.calling.directory_assistance is False
    plan = compile_plan(p, CTX)
    assert keys(plan).count("information") == 1 and "directory" not in keys(plan)
    for n in INFO:
        assert routed(plan, n) == ("information", n)
    assert routed(plan, "411") == (None, None)


def test_the_commands_words_include_each_switch_on_or_off():
    assert manage.protect_options(["--information", "on", "A"]) == (["A"], None, None, True, None)
    assert manage.protect_options(["--information=off", "--outside-prefix", "9", "A"]) == (["A"], "9", None, False, None)
    assert manage.protect_options(["A", "--outside-prefix=9", "--information", "on", "--site", "main"]) == (["A"], "9", "main", True, None)
    assert manage.protect_options(["--directory-assistance", "on", "A"]) == (["A"], None, None, None, True)
    assert manage.protect_options(["--directory-assistance=off", "--information", "on"]) == ([], None, None, True, False)
    assert manage.protect_options(["--outside-prefix", "9", "--information", "on", "--directory-assistance", "on", "E"]) == (["E"], "9", None, True, True)
    for bad, why in ((["--information", "yes"], "--information is on or off"), (["--information"], "needs a value"), (["--information", "on", "--information", "off"], "twice"),
                     (["--information="], "needs a value"), (["--directory-assistance", "yes"], "--directory-assistance is on or off"),
                     (["--directory-assistance"], "needs a value"), (["--directory-assistance", "on", "--directory-assistance=off"], "twice"),
                     (["--directory"], "not an option"), (["--directory-assistance="], "needs a value")):
        with pytest.raises(SystemExit, match=why):
            manage.protect_options(bad)


def test_every_n11_form_is_listed_for_the_dry_run_with_and_without_the_9():
    forms = dict(compare.FORMS)
    for n in N11:
        assert forms[n] == n and forms["9" + n] == "9 + " + n
    assert len(compare.FORMS) == len({d for d, _ in compare.FORMS}) == 59
