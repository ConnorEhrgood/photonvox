"""Call handling at the rows (docs/CALL-HANDLING-PLAN.md §3 and §5): the FusionPBX columns a call rule writes, built only from the document's keys; a column
is named only when a setting is, an explicit value always writes, a cleared setting puts back what it changed (the adoption day's value on an adopted row),
the manifest records what was written, and a phone system taken over in place gets the hang-up dial plan only when a rule needs it. The writer's half
(only where the engine still holds what PhotonVox wrote) is tests/api/test_call_rules_writer.py."""
import copy
import json

import pytest

from app.compiler.compile import compile_plan
from app.engine import fusionpbx as fx
from app.engine import publish
from app.engine.fusionpbx import NEUTRAL, Target
from tests import golden_cases as g
from tests.unit.test_compiler import CTX
from tests.unit.test_document import SAMPLE
from app.document.model import PhoneSystem

PS, DOM = g.PS, g.DOMAIN_UUID
TARGET = Target(PS, DOM, g.GATEWAYS)
GENERAL = {"voicemail": "general"}


def build(rules=None, user_rules=None, previous=(), target=TARGET):
    d = copy.deepcopy(SAMPLE)
    if rules is not None:
        d["call_rules"] = rules
    for uid, r in (user_rules or {}).items():
        d["users"][uid]["call_rules"] = r
    plan = compile_plan(PhoneSystem.model_validate(d), CTX)
    return plan, fx.build(plan, publish.with_managed(target, previous))


def ext(b, number):
    return next(r for r in b.rows["v_extensions"] if r["extension"] == number)


CALL_COLS = ("call_timeout", "forward_no_answer_enabled", "forward_no_answer_destination", "forward_busy_enabled", "forward_busy_destination",
             "forward_user_not_registered_enabled", "forward_user_not_registered_destination")


def test_a_document_without_rules_builds_the_rows_it_always_did():
    _, b = build()
    for x in b.rows["v_extensions"]:
        assert x["call_timeout"] == 30 and not any(c in x for c in CALL_COLS if c.startswith(("forward_no", "forward_busy")))
    assert b.managed == {} and b.conditional == {} and all("managed" not in m for m in b.manifest())


def test_a_rule_writes_the_columns_it_names_and_the_manifest_remembers_them():
    plan, b = build(rules={"ring_seconds": 25, "no_answer": GENERAL}, user_rules={"u-ada": {"no_answer": {"user": "u-pastor"}, "busy": {"group": "annex"},
                                                                                           "offline": {"hangup": True}}})
    ben, ada = ext(b, "101"), ext(b, "100")
    assert (ben["call_timeout"], ben["forward_no_answer_enabled"], ben["forward_no_answer_destination"]) == (25, True, "*999901")
    assert (ben["forward_busy_enabled"], ben["forward_busy_destination"]) == (True, "*999901")
    assert (ben["forward_user_not_registered_enabled"], ben["forward_user_not_registered_destination"]) == (True, "*999901")
    assert (ada["forward_no_answer_destination"], ada["forward_busy_destination"], ada["forward_user_not_registered_destination"]) == ("102", "group-annex", "photonvox-hangup")
    assert ada["forward_user_not_registered_enabled"] is True
    cy = ext(b, "200")                                                    # the annex: its site hangs up for offline phones; that column stays the site's
    assert (cy["forward_user_not_registered_enabled"], cy["forward_user_not_registered_destination"]) == (True, "photonvox-hangup")
    managed = {m["uuid"]: m["managed"] for m in b.manifest() if m.get("managed")}
    assert managed[ben["extension_uuid"]] == {"call_timeout": 25, "forward_no_answer_enabled": True, "forward_no_answer_destination": "*999901",
                                              "forward_busy_enabled": True, "forward_busy_destination": "*999901",
                                              "forward_user_not_registered_enabled": True, "forward_user_not_registered_destination": "*999901"}
    assert set(managed) == {ext(b, n)["extension_uuid"] for n in ("100", "101", "102", "200")}
    json.dumps(b.manifest())                                              # what is stored is plain JSON
    assert fx.HANGUP in {r["dialplan_name"] for r in b.rows["v_dialplans"]}


def test_every_extension_shape_is_a_destination_except_the_service_numbers_over_all_of_them():
    """Exhaustive, not sampled: every number of the extension shape (1 to 8, then 1 to 4 digits), in the plain and the live mode."""
    for n in range(10, 89999):
        number = str(n)
        if not fx.FORWARD.fullmatch(number):
            continue
        for live in (False, True):
            if number in fx.SERVICE:
                with pytest.raises(ValueError):
                    fx.check_forward(number, live)
            else:
                assert fx.check_forward(number, live) == number
    assert {"911", "933", "8911", "8933", "988", "8988"} <= fx.SERVICE


def test_every_destination_a_rule_can_name_is_one_of_the_six_shapes_and_never_911_or_933():
    for good in ("102", "*99102", "*999901", "group-annex", "menu-main", "photonvox-hangup", "29999"):
        assert fx.check_forward(good) == good
    for bad in ("911", "933", "9911", "988", "8911", "8933", "8988", "811", "311", "*99", "*9", "+17245550100", "7245550100", "group-", "Group-x", "menu-A", "photonvox-hangup2", "102;", "", "1"):
        with pytest.raises(ValueError):
            fx.check_forward(bad)
    plan, _ = build(rules={"no_answer": GENERAL})
    b = fx._Builder(plan, TARGET)
    assert b.forward_number("hangup") == "photonvox-hangup" and b.forward_number("ivr:main") == "menu-main"
    for dest in ("voicemail_box:nobody", "number:911", "trunk:x", ""):
        with pytest.raises(ValueError):
            b.forward_number(dest)


def test_an_explicit_ring_time_is_named_even_when_it_is_the_default_and_an_unset_one_is_not():
    _, b = build(user_rules={"u-ada": {"ring_seconds": 30}})
    assert b.managed == {("v_extensions", ext(b, "100")["extension_uuid"]): {"call_timeout": 30}}
    assert ext(b, "100")["call_timeout"] == 30


def test_a_column_a_rule_no_longer_names_goes_back_and_only_where_the_engine_still_holds_what_was_written():
    _, was = build(rules={"ring_seconds": 25, "no_answer": GENERAL})
    previous = was.manifest()
    _, b = build(previous=previous)                                       # the rule is cleared
    ben = ext(b, "101")
    assert ben["call_timeout"] == 30 and all(ben[c] is None for c in CALL_COLS[1:5])
    assert (ben["forward_user_not_registered_enabled"], ben["forward_user_not_registered_destination"]) == (False, None)
    assert b.managed == {}
    key = ("v_extensions", ben["extension_uuid"])
    assert b.conditional[key] == {"call_timeout": 25, "forward_no_answer_enabled": True, "forward_no_answer_destination": "*999901",
                                  "forward_busy_enabled": True, "forward_busy_destination": "*999901",
                                  "forward_user_not_registered_enabled": True, "forward_user_not_registered_destination": "*999901"}
    # one setting cleared of several: what is still named stays, the rest goes back
    _, partly = build(user_rules={"u-ben": {"ring_seconds": 25}}, previous=previous)
    ben = ext(partly, "101")
    assert ben["call_timeout"] == 25 and ben["forward_no_answer_enabled"] is None
    assert set(partly.conditional[("v_extensions", ben["extension_uuid"])]) == set(CALL_COLS) - {"call_timeout"}
    # a row nothing was written on has nothing to put back
    assert ("v_extensions", ext(b, "102")["extension_uuid"]) in b.conditional      # (every user inherited the organization's rule)
    assert fx.NEUTRAL["call_timeout"] == 30 and all(NEUTRAL[c] is None for c in CALL_COLS[1:])


def test_a_hickory_shaped_domain_with_no_rule_is_still_adopted_exactly():
    document = json.loads((g.GOLDEN / "docs/hickory-shaped.document.json").read_text())
    b = g.hickory_build(document)
    assert len(b.adopted) == 8 and b.managed == {} and b.conditional == {}


def adopted(rules=None, user_rules=None, previous=()):
    document = json.loads((g.GOLDEN / "docs/hickory-shaped.document.json").read_text())
    if rules is not None:
        document["call_rules"] = rules
    for uid, r in (user_rules or {}).items():
        document["users"][uid]["call_rules"] = r
    return g.hickory_build(document, previous)


def live(number):
    return next(r for r in g.hickory_proof()["adoption"]["rows"].values() if r.get("extension") == number and "call_timeout" in r)


def test_on_an_adopted_domain_only_the_extensions_a_rule_reaches_are_rebuilt_over_their_live_columns():
    b = adopted(user_rules={"u-102": {"ring_seconds": 40, "no_answer": {"user": "u-101"}}})
    assert len(b.adopted) == 7 and "extension:102" not in b.adopted
    row = ext(b, "102")
    assert (row["call_timeout"], row["forward_no_answer_enabled"], row["forward_no_answer_destination"]) == (40, True, "101")
    skip = set(CALL_COLS) | {"password", "insert_date", "update_date", "insert_user", "update_user"}
    assert {k: v for k, v in row.items() if k not in skip} == {k: v for k, v in live("102").items() if k not in skip and k in row}     # nothing else moved
    for other in ("100", "101", "701"):          # every other extension: exactly its live row (without what phone users keep)
        assert ext(b, other)["call_timeout"] == live(other)["call_timeout"]
    assert ext(b, "100")["call_timeout"] == 25 and "forward_no_answer_enabled" not in ext(b, "100")      # the hand-set values stand: nothing names them


def test_an_explicit_ring_time_writes_even_when_it_equals_the_adoption_days_build_and_an_unset_one_keeps_the_hand_set_value():
    # Extension 100 has 25 by hand; the adoption day's build gave 30. Saying 30 on purpose writes 30; saying nothing keeps 25.
    assert ext(adopted(user_rules={"u-100": {"ring_seconds": 30}}), "100")["call_timeout"] == 30
    assert ext(adopted(user_rules={"u-100": {"no_answer": {"user": "u-102"}}}), "100")["call_timeout"] == 25
    assert ext(adopted(user_rules={"u-100": {"no_answer": {"user": "u-102"}}}), "100")["forward_no_answer_destination"] == "102"     # the hand-set forward is overwritten by name


def test_clearing_a_rule_on_an_adopted_extension_puts_the_adoption_days_values_back():
    was = adopted(user_rules={"u-100": {"ring_seconds": 40, "no_answer": {"user": "u-101"}}, "u-101": {"ring_seconds": 20}})
    cleared = adopted(previous=was.manifest())
    a100, a101 = ext(cleared, "100"), ext(cleared, "101")
    assert a100["call_timeout"] == 25 and a100["forward_no_answer_enabled"] is True and a100["forward_no_answer_destination"] == "102"     # the hand-set forward as adopted
    assert a100["forward_busy_enabled"] is True and a100["forward_busy_destination"] == "*99102"
    assert a101["call_timeout"] == 45
    assert len(cleared.adopted) == 8                                      # the objects are the adoption's own again
    cond = cleared.conditional
    assert set(cond[("v_extensions", a100["extension_uuid"])]) == set(CALL_COLS) and set(cond[("v_extensions", a101["extension_uuid"])]) == {"call_timeout"}
    assert cleared.managed == {}


def test_a_rule_that_ends_a_call_gives_an_adopted_domain_the_hang_up_dial_plan_and_nothing_else_does():
    assert fx.HANGUP not in {r["dialplan_name"] for r in adopted().rows["v_dialplans"]}
    assert fx.HANGUP not in {r["dialplan_name"] for r in adopted(user_rules={"u-102": {"no_answer": {"user": "u-101"}}}).rows["v_dialplans"]}
    b = adopted(user_rules={"u-102": {"no_answer": {"hangup": True}}})
    hang = [r for r in b.rows["v_dialplans"] if r["dialplan_name"] == fx.HANGUP]
    assert len(hang) == 1 and hang[0]["dialplan_context"] == g.F.DOMAIN and "NO_USER_RESPONSE" in hang[0]["dialplan_xml"]


def test_a_new_extension_on_an_adopted_domain_and_a_put_back_without_a_live_row_use_the_neutral_values():
    plan, _ = build(rules={"no_answer": GENERAL})
    t = Target(PS, DOM, g.GATEWAYS, adoption=fx.Adoption({}, {}, {}, {}))
    was = fx.build(plan, t)
    b = fx.build(compile_plan(PhoneSystem.model_validate(SAMPLE), CTX), publish.with_managed(t, was.manifest()))
    assert ext(b, "101")["forward_no_answer_enabled"] is None and ext(b, "101")["call_timeout"] == 30


def test_a_cleared_rule_is_put_back_in_an_object_that_changes_for_another_reason_too():
    was = adopted(user_rules={"u-101": {"ring_seconds": 20, "no_answer": {"user": "u-102"}}})
    document = json.loads((g.GOLDEN / "docs/hickory-shaped.document.json").read_text())
    document["users"]["u-101"]["name"] = "Senior Pastor"                     # the rule is gone and the user is renamed: the object is rebuilt over its live columns
    b = g.hickory_build(document, was.manifest())
    row = ext(b, "101")
    assert "extension:101" not in b.adopted and row["effective_caller_id_name"] == "Senior Pastor"
    assert row["call_timeout"] == 45 and row["forward_no_answer_enabled"] is False and row["forward_no_answer_destination"] is None     # the adoption day's values
    assert set(b.conditional[("v_extensions", row["extension_uuid"])]) == set(CALL_COLS)


def test_a_put_back_does_not_override_a_column_the_same_version_gives_another_value():
    """Review finding: a rule is cleared and the site's `unreachable` changes in one version. The put-back wrote the adoption day's value over the one the
    document now gives; the column is written as built (the same as a build with no rule history), and an unchanged site still puts it back."""
    was = adopted(user_rules={"u-102": {"offline": {"user": "u-101"}}})
    assert "forward_user_not_registered_destination" in was.managed[("v_extensions", ext(was, "102")["extension_uuid"])]
    document = json.loads((g.GOLDEN / "docs/hickory-shaped.document.json").read_text())
    for site in document["sites"].values():
        site["unreachable"] = "none"
    b = g.hickory_build(document, was.manifest())
    row = ext(b, "102")
    fresh = ext(g.hickory_build(document), "102")
    assert row["forward_user_not_registered_enabled"] is True and row["forward_user_not_registered_destination"] == fx.HANGUP
    cols = ("forward_user_not_registered_enabled", "forward_user_not_registered_destination")
    assert {c: row[c] for c in cols} == {c: fresh[c] for c in cols}
    again = ext(adopted(previous=was.manifest()), "102")            # nothing else changed: the adoption day's values
    assert again["forward_user_not_registered_enabled"] == live("102")["forward_user_not_registered_enabled"]


def test_a_switch_kept_as_text_is_the_switch_php_builds():
    from app.engine import compare
    for norm in (fx.norm, compare.norm):
        assert norm("true") is True and norm("t") is True and norm("false") is False and norm("f") is False and norm("truer") == "truer" and norm(True) is True


def test_a_rule_to_a_ring_group_or_menu_the_domain_already_had_dials_the_extension_the_engine_gave_it():
    document = json.loads((g.GOLDEN / "docs/hickory-shaped.document.json").read_text())
    menu = next(iter(document["menus"]))
    document["users"]["u-102"]["call_rules"] = {"no_answer": {"menu": menu}}
    b = g.hickory_build(document)
    live_extension = next(r["ivr_menu_extension"] for r in g.hickory_proof()["adoption"]["rows"].values() if "ivr_menu_extension" in r)
    assert not live_extension.startswith("menu-") and ext(b, "102")["forward_no_answer_destination"] == live_extension
    # a new menu or group of PhotonVox's own is `menu-<key>` and `group-<key>`; an adopted one's number is never a service number
    plan, _ = build(rules={"no_answer": GENERAL})
    t = Target(PS, DOM, g.GATEWAYS, adoption=fx.Adoption({"ivr:main": [("v_ivr_menu_options", "o1"), ("v_ivr_menus", "m1")], "ring_group:g": [("v_ring_group_destinations", "d1"), ("v_ring_groups", "r1")]},
                                                           {"v_ivr_menus:m1": {"ivr_menu_extension": "911"}, "v_ring_groups:r1": {"ring_group_extension": "6000"}}, {}, {}))
    b = fx._Builder(plan, t)
    assert b.number_of("ring_group", "g") == ("6000", True) and b.number_of("ring_group", "other") == ("group-other", False)
    assert b.forward_number("ring_group:g") == "6000" and b.number_of("voicemail_box", "nobody") == ("", False)
    with pytest.raises(ValueError):
        b.forward_number("ivr:main")                 # an engine whose menu is "911" is never forwarded to
    assert fx.check_forward("900", live=True) == "900"
    for bad in ("911", "933", "9911", "988", "8911", "8933", "8988", "811", "1", "1234567"):
        with pytest.raises(ValueError):
            fx.check_forward(bad, live=True)
    with pytest.raises(ValueError):
        fx.check_forward("900")
