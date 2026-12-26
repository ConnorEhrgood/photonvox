"""The golden plans and rows (tests/golden_cases.py; docs/CALL-HANDLING-PLAN.md, phase 0): what the compiler and the FusionPBX builder make of
representative documents, frozen. A change that alters any plan or any row for a document that says nothing new fails here; the change is made on
purpose only by regenerating the files (`VOX_UPDATE_GOLDEN=1 pytest tests/unit/test_golden.py`) and reviewing the difference. The takeover's zero-row
case (a Hickory-shaped domain adopted and published with no new setting writes exactly the rows it has) is asserted on the build and its manifest
here, and on the writer in tests/api/test_zero_rows.py."""
from __future__ import annotations

import copy
import json
import os
from typing import Any, List

import pytest

from app.compiler.compile import compile_plan
from app.document.model import PhoneSystem
from app.document.validate import problems
from app.engine import compare, fusionpbx
from app.engine.fusionpbx import KEYS, TABLES, USER_STATE, Build, Secret
from tests import golden_cases as g
from tests import takeover_fixture as F


def first_difference(a: Any, b: Any, path: str = "") -> List[str]:
    """Where two JSON values first differ, as a short list of paths (the golden files are big: a whole diff would bury the change)."""
    if type(a) is not type(b):
        return [f"{path or '/'}: {str(a)[:80]!r} is not {str(b)[:80]!r}"]
    if isinstance(a, dict):
        out = [f"{path}/{k}: only in the new output" for k in sorted(a.keys() - b.keys())] + [f"{path}/{k}: only in the golden file" for k in sorted(b.keys() - a.keys())]
        for k in sorted(a.keys() & b.keys()):
            out += first_difference(a[k], b[k], f"{path}/{k}")
        return out[:8]
    if isinstance(a, list):
        if len(a) != len(b):
            return [f"{path or '/'}: {len(a)} items, the golden file has {len(b)}"]
        out = []
        for i, (x, y) in enumerate(zip(a, b)):
            out += first_difference(x, y, f"{path}[{i}]")
        return out[:8]
    return [] if a == b else [f"{path or '/'}: {str(a)[:80]!r} is not {str(b)[:80]!r}"]


@pytest.mark.parametrize("name", g.CASES)
def test_the_plan_and_the_rows_are_the_frozen_ones(name):
    if os.environ.get("VOX_UPDATE_GOLDEN") == "1":
        g.write_all()
        pytest.skip("the golden files were regenerated: review `git diff api/tests/golden`")
    got = g.render(name)
    for kind in ("plan", "rows"):
        want = json.loads(g.path(name, kind).read_text())
        assert got[kind] == want, (f"{name} {kind} changed with no new setting asking for it: " + "; ".join(first_difference(got[kind], want))
                                   + " (if it is meant: VOX_UPDATE_GOLDEN=1, and review the diff)")


@pytest.mark.parametrize("name", [n for n in g.CASES if n not in ("hickory-shaped", "telnyx-office", "second-way-office")])
def test_the_frozen_documents_are_publishable(name):
    doc = PhoneSystem.model_validate(g._doc(name))
    assert problems(doc, g.VALID, apps=True) == []


def test_every_case_is_in_the_golden_folder_and_nothing_else_is():
    assert {p.name for p in g.GOLDEN.glob("*.json")} == {f"{n}.{k}.json" for n in g.CASES for k in ("plan", "rows")}
    assert {p.name for p in (g.GOLDEN / "docs").glob("*.json")} == {"everything.document.json", "hickory-shaped.document.json"}


def test_the_hickory_shaped_document_is_what_the_takeover_keeps_for_the_hand_built_domain_today():
    assert g.hickory_proof()["document"] == json.loads((g.GOLDEN / "docs/hickory-shaped.document.json").read_text())


def test_a_document_of_the_old_shape_without_box_numbers_builds_the_same_rows():
    """Every document stored before boxes carried a number says none: each is read as it always was (9901, 9902... in the order of the box keys),
    so the rows the engine already has are the rows built."""
    assert all("number" not in b for b in g._doc("everything")["boxes"].values())          # frozen in the old shape
    old = copy.deepcopy(g._doc("small-office"))
    for b in old["boxes"].values():
        del b["number"]
    plan = compile_plan(PhoneSystem.model_validate(old), g.CTX)
    assert plan == g.render("small-office")["plan"] and fusionpbx.build(plan, fusionpbx.Target(g.PS, g.DOMAIN_UUID, g.GATEWAYS)).manifest() == \
        json.loads(g.path("small-office", "rows").read_text())["manifest"]
    assert [(b["key"], b["number"]) for b in g.render("everything")["plan"]["voicemail_boxes"]] == [("billing", 9901), ("general", 9902), ("sales", 9903)]


# ---- the takeover's zero-row publish: a Hickory-shaped domain adopted, a publish that says nothing new ----

def live_rows():
    """The domain's rows as the engine holds them, without what phone users and people in FusionPBX's screens keep (the call forwarding and Do Not
    Disturb columns), as an adopted publish emits them (FusionPBX's bookkeeping dates stay in them: the writer never writes those)."""
    return {t: sorted(({c: v for c, v in r.items() if c not in USER_STATE.get(t, ())}
                       for r in g.hickory_export()["tables"].get(t, ()) if r.get("domain_uuid") == F.D), key=lambda r: r[KEYS[t]])
            for t in TABLES}


def test_an_adopted_publish_with_no_new_setting_emits_exactly_the_rows_the_engine_has():
    b = g.hickory_build(g._doc("hickory-shaped"))
    imp = g.hickory_import()
    assert set(b.adopted) == set(imp.objects) and len(b.adopted) == 8            # every object is the adoption's own: none rebuilt
    got, want = {t: b.rows[t] for t in TABLES}, {t: rows for t, rows in live_rows().items() if t in TABLES}
    for t in TABLES:       # the rows the builder emits for a table are the adopted objects' rows, and (here) nothing but those
        owned = {u for objs in imp.objects.values() for tab, u in objs if tab == t}
        assert [r for r in got[t]] == [r for r in want[t] if r[KEYS[t]] in owned], t
    assert b.cache == [] and b.features == {}                                     # nothing to clear, no standard dial plan switched
    assert compare.rows_diff(b, compare.live_rows(g.hickory_export())) == []


def test_the_adopted_manifest_is_the_live_rows_manifest_and_names_no_row_that_is_not_there():
    b = g.hickory_build(g._doc("hickory-shaped"))
    expect = Build()
    for t in TABLES:
        owned = {u for objs in g.hickory_import().objects.values() for tab, u in objs if tab == t}
        expect.rows[t] = [r for r in live_rows()[t] if r[KEYS[t]] in owned]
    assert b.manifest() == expect.manifest() and len(b.manifest()) == 21
    assert not any(isinstance(v, Secret) for t in TABLES for r in b.rows[t] for v in r.values())


def test_values_set_by_hand_on_adopted_rows_are_kept_and_never_named_for_writing():
    b = g.hickory_build(g._doc("hickory-shaped"))
    ext = {r["extension"]: r for r in b.rows["v_extensions"]}
    assert (ext["100"]["call_timeout"], ext["101"]["call_timeout"], ext["701"]["call_timeout"]) == (25, 45, 120)
    columns = {c for r in b.rows["v_extensions"] for c in r}
    assert not columns & USER_STATE["v_extensions"]          # forwards on busy and no answer, Do Not Disturb: not in what a publish writes


def test_a_publish_that_does_change_something_writes_exactly_that_objects_rows_and_nothing_else():
    """The contrast that gives the zero-row assertions their meaning: the same machinery does notice a change."""
    doc = copy.deepcopy(g._doc("hickory-shaped"))
    doc["users"]["u-101"]["name"] = "Senior Pastor"
    imp = g.hickory_import()
    b = g.hickory_build(doc)
    assert set(b.adopted) == set(imp.objects) - {"extension:101"}
    diff = compare.rows_diff(b, compare.live_rows(g.hickory_export()))
    assert sorted((d["table"], d["kind"]) for d in diff) == [("v_extensions", "changed"), ("v_voicemails", "changed")]
    ext = next(r for r in b.rows["v_extensions"] if r["extension"] == "101")
    assert ext["call_timeout"] == 45 and "forward_no_answer_enabled" not in ext and "do_not_disturb" not in ext      # the hand-set values stay


def test_a_menu_waits_eight_seconds_for_a_key_and_plays_its_greeting_three_times():
    """Menu timing (2026-12-21): every menu PhotonVox builds is heard three times (timeouts and wrong keys alike) before its timeout action, and a
    key is waited for 8 seconds after each play; the hand-built (adopted) menu keeps its own values."""
    for name in ("small-office", "everything", "telnyx-office"):
        menus = json.loads(g.path(name, "rows").read_text())["rows"]["v_ivr_menus"]
        assert menus and all((m["ivr_menu_timeout"], m["ivr_menu_max_timeouts"], m["ivr_menu_max_failures"], m["ivr_menu_inter_digit_timeout"],
                              m["ivr_menu_digit_len"]) == (8000, 3, 3, 2000, 1) for m in menus), name
        # the repeats play the same file as the first play (a menu with no short greeting may play nothing on them); a recording is referenced, no speech: none
        assert all(m["ivr_menu_greet_short"] == m["ivr_menu_greet_long"] for m in menus), name
    assert [m["ivr_menu_greet_short"] for m in json.loads(g.path("everything", "rows").read_text())["rows"]["v_ivr_menus"]][0] == "AfterHours.wav"
    hickory = json.loads(g.path("hickory-shaped", "rows").read_text())["rows"]["v_ivr_menus"]
    assert [(m["ivr_menu_timeout"], m["ivr_menu_max_failures"]) for m in hickory] == [(5000, 3)]
