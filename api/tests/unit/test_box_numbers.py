"""Shared voicemail boxes keep their number (docs/CALL-HANDLING-PLAN.md, phase 0): a box's number is stored in the document, not its place in the sorted
keys, so adding or removing another box never renumbers one (and never orphans its messages, or a forward that dials it). A document stored before that
says none and is read as it always was, so nothing changes for any document that exists today."""
import copy

import pytest
from pydantic import ValidationError

from app.compiler.compile import compile_plan
from app.document.model import BOX_BASE, PhoneSystem, keep_box_numbers, with_box_numbers
from app.document.validate import problems
from app.engine import fusionpbx
from tests.unit.test_compiler import CTX
from tests.unit.test_document import SAMPLE, VALID, doc

from tests.unit.test_engine_build import TARGET


def raw(**boxes):
    d = copy.deepcopy(SAMPLE)
    d["boxes"] = {k: dict(v) for k, v in boxes.items()}
    return d


def numbers(d):
    return {k: b["number"] for k, b in PhoneSystem.model_validate(d).model_dump()["boxes"].items()}


def box(**kw):
    return {"name": "Box", **kw}


# ---- reading a document that says no number ----

def test_a_document_that_numbers_none_is_read_as_it_always_was_by_the_order_of_the_keys():
    assert numbers(raw(general=box(), billing=box(), sales=box())) == {"billing": 9901, "general": 9902, "sales": 9903}
    assert numbers(raw()) == {} and numbers(raw(only=box())) == {"only": 9901}


def test_a_box_added_to_numbered_boxes_takes_the_highest_number_plus_one_whatever_its_key():
    d = raw(general=box(number=9901), zzz=box(number=9905))
    d["boxes"]["aaa"] = box()
    d["boxes"]["bbb"] = box()
    assert numbers(d) == {"aaa": 9906, "bbb": 9907, "general": 9901, "zzz": 9905}


def test_adding_or_removing_a_box_never_renumbers_another():
    before = numbers(raw(a=box(), b=box(), c=box()))
    assert before == {"a": 9901, "b": 9902, "c": 9903}
    stored = copy.deepcopy(SAMPLE)
    stored["boxes"] = {k: {**v, "number": before[k]} for k, v in raw(a=box(), b=box(), c=box())["boxes"].items()}
    added = copy.deepcopy(stored)
    added["boxes"]["0first"] = box()                             # sorts before all of them: it used to push every other box up
    assert numbers(added) == {**before, "0first": 9904}
    removed = copy.deepcopy(stored)
    del removed["boxes"]["a"]                                    # it used to pull every later box down
    assert numbers(removed) == {"b": 9902, "c": 9903}


def test_a_stored_number_is_the_boxs_id_on_the_engine_in_any_key_order():
    d = raw(a={"name": "Alpha", "number": 9903}, b={"name": "Bravo", "number": 9901}, c={"name": "Charlie", "number": 9902}, general=box(number=9904))
    d["groups"]["office"]["then"] = {"voicemail": "a"}
    p = compile_plan(PhoneSystem.model_validate(d), CTX)
    assert [(x["key"], x["number"]) for x in p["voicemail_boxes"]] == [("a", 9903), ("b", 9901), ("c", 9902), ("general", 9904)]
    b = fusionpbx.build(p, TARGET)
    assert {r["voicemail_description"]: r["voicemail_id"] for r in b.rows["v_voicemails"] if r["voicemail_description"] in ("Alpha", "Bravo", "Charlie")} == \
        {"Alpha": "9903", "Bravo": "9901", "Charlie": "9902"}
    group = next(r for r in b.rows["v_ring_groups"] if r["ring_group_name"] == "office")
    assert group["ring_group_timeout_data"] == f"*999903 XML {p['domain']}"                  # *99 + Alpha's own number


def test_the_conversion_changes_nothing_for_a_document_that_exists_today():
    """Today's boxes (no number) and the same boxes with the numbers they were given by position build the same plan but for the number itself, and
    the same rows exactly."""
    legacy = raw(general=box(), billing=box(), sales=box())
    explicit = {**legacy, "boxes": {k: {**v, "number": 9901 + i} for i, (k, v) in enumerate(sorted(legacy["boxes"].items()))}}
    a, b = (compile_plan(PhoneSystem.model_validate(x), CTX) for x in (legacy, explicit))
    assert a == b
    assert fusionpbx.build(a, TARGET).manifest() == fusionpbx.build(b, TARGET).manifest()


# ---- what is not a document, or not a valid box, is left for validation to say ----

@pytest.mark.parametrize("data", [None, "x", [], {}, {"boxes": None}, {"boxes": []}, {"boxes": {"a": "not a box"}}, {"boxes": {"a": {"name": "A", "number": 9901}}}])
def test_anything_else_comes_back_as_it_was(data):
    assert with_box_numbers(data) is data


def test_the_argument_is_never_changed_and_a_number_that_is_not_one_is_refused_or_ignored_in_the_count():
    d = {"boxes": {"a": {"name": "A"}}}
    out = with_box_numbers(d)
    assert d == {"boxes": {"a": {"name": "A"}}} and out["boxes"]["a"]["number"] == 9901
    out = with_box_numbers({"boxes": {"a": {"name": "A", "number": "x"}, "b": {"name": "B"}, "c": {"name": "C", "number": True}}})
    assert out["boxes"]["b"]["number"] == BOX_BASE + 1 and out["boxes"]["a"]["number"] == "x"        # the count ignores them; validation refuses them
    for bad in ("x", True, 9900, 100000, 9901.5):
        with pytest.raises(ValidationError):
            PhoneSystem.model_validate(raw(a=box(number=bad)))


def test_two_boxes_with_one_number_cannot_be_published_and_the_second_is_named():
    d = doc(boxes={"a": box(number=9901), "b": box(number=9902)}, groups={}, menus={}, numbers={}, sites={}, users={})
    assert [(p.path, p.code) for p in problems(d, {})] == []
    d = PhoneSystem.model_validate({**raw(a=box(number=9901), b=box(number=9901)), "groups": {}, "menus": {}, "numbers": {}, "sites": {}, "users": {}})
    assert [(p.path, p.code) for p in problems(d, {})] == [("boxes.b.number", "box_number_taken")]


def test_the_second_box_in_key_order_is_the_one_named_whatever_order_they_were_added_in():
    d = PhoneSystem.model_validate({**raw(b=box(number=9901), a=box(number=9901)), "groups": {}, "menus": {}, "numbers": {}, "sites": {}, "users": {}})
    assert list(d.boxes) == ["b", "a"]
    assert [(p.path, p.code) for p in problems(d, {})] == [("boxes.b.number", "box_number_taken")]


def test_boxes_without_a_number_are_numbered_in_key_order_not_the_order_they_came_in():
    d = raw(general=box(number=9901))
    d["boxes"]["zzz"] = box()
    d["boxes"]["aaa"] = box()
    assert numbers(d) == {"general": 9901, "zzz": 9903, "aaa": 9902}
    assert numbers(raw(zzz=box(), aaa=box())) == {"zzz": 9902, "aaa": 9901}


def test_the_highest_box_number_is_99999():
    assert numbers(raw(a=box(number=99999))) == {"a": 99999}


# ---- keeping the numbers a stored document has when a page sends none ----

def test_a_save_that_leaves_the_numbers_out_keeps_the_stored_ones_and_numbers_only_the_new_box():
    stored = raw(general=box(number=9901), billing=box(number=9905))
    sent = raw(general=box(), billing=box(), aaa=box())
    kept = keep_box_numbers(sent, stored)
    assert {k: b.get("number") for k, b in kept["boxes"].items()} == {"aaa": None, "billing": 9905, "general": 9901}
    assert numbers(kept) == {"aaa": 9906, "billing": 9905, "general": 9901}
    assert "number" not in sent["boxes"]["general"]                                          # the argument is not changed


def test_a_stored_document_of_the_old_shape_gives_its_numbers_by_position():
    kept = keep_box_numbers(raw(general=box(), aaa=box()), raw(general=box()))
    assert {k: b.get("number") for k, b in kept["boxes"].items()} == {"aaa": None, "general": 9901}
    assert numbers(kept) == {"aaa": 9902, "general": 9901}


@pytest.mark.parametrize("new,old", [(None, {}), ({}, {}), ({"boxes": []}, {"boxes": {}}), ({"boxes": {"a": box()}}, None), ({"boxes": {"a": box()}}, {"boxes": []}),
                                     ({"boxes": {"a": "x"}}, {"boxes": {"a": box(number=9901)}}), ({"boxes": {"a": box()}}, {"boxes": {"a": "x"}})])
def test_nothing_is_kept_from_what_is_not_a_document_with_boxes(new, old):
    assert keep_box_numbers(new, old) == new
