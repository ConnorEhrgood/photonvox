"""Call handling at the writer (docs/CALL-HANDLING-PLAN.md §5; proofs 9 to 11 in a database shaped like FusionPBX's, the real engine's in
engine/scratch/callrules.py): a rule's columns are written and recorded; clearing the rule puts back what it changed, only where the engine still holds
what was written (a hand edit in between is left alone); and the publish after that writes nothing."""
from __future__ import annotations

import copy
import json

from sqlalchemy import text

from app.engine import fusionpbx, publish, writer
from tests import golden_cases as g
from tests import takeover_fixture as F
from tests.api import fpbx
from tests.api.test_engine_writer import DOMAIN, TARGET
from tests.api.test_zero_rows import eng as hickory, snapshot  # noqa: F401
from tests.unit.test_compiler import plan
from tests.unit.test_document import SAMPLE

import pytest

GENERAL = {"voicemail": "general"}


@pytest.fixture()
def eng():
    e = fpbx.create()
    with e.begin() as c:
        c.execute(text("insert into v_domains (domain_uuid, domain_name, domain_enabled) values (:d, :n, true)"), {"d": DOMAIN, "n": plan()["domain"]})
    yield e
    fpbx.drop(e)


def doc(rules=None, user_rules=None):
    d = copy.deepcopy(SAMPLE)
    if rules is not None:
        d["call_rules"] = rules
    for uid, r in (user_rules or {}).items():
        d["users"][uid]["call_rules"] = r
    return d


def publish_to(e, d, previous=()):
    with e.begin() as c:
        return writer.write(c, fusionpbx.build(plan(d), publish.with_managed(TARGET, previous)), DOMAIN, previous)


def row(e, ext, cols="*"):
    with e.connect() as c:
        return dict(c.execute(text(f"select {cols} from v_extensions where domain_uuid = :d and extension = :x"), {"d": DOMAIN, "x": ext}).mappings().one())


CALLS = "call_timeout, forward_no_answer_enabled, forward_no_answer_destination, forward_busy_enabled, forward_busy_destination"


def test_set_then_clear_on_a_built_row_goes_back_and_the_next_publish_writes_nothing(eng):
    first = publish_to(eng, doc())
    assert row(eng, "101", CALLS) == {"call_timeout": 30, "forward_no_answer_enabled": None, "forward_no_answer_destination": None,
                                      "forward_busy_enabled": None, "forward_busy_destination": None}
    on = publish_to(eng, doc(rules={"ring_seconds": 25, "no_answer": GENERAL}), first.manifest)
    assert on.inserted == 0 and on.updated >= 4 and "directory.101@" + plan()["domain"] in on.cache
    assert row(eng, "101", CALLS) == {"call_timeout": 25, "forward_no_answer_enabled": True, "forward_no_answer_destination": "*999901",
                                      "forward_busy_enabled": True, "forward_busy_destination": "*999901"}
    assert any(m.get("managed") for m in on.manifest)
    off = publish_to(eng, doc(), on.manifest)
    assert row(eng, "101", CALLS) == {"call_timeout": 30, "forward_no_answer_enabled": None, "forward_no_answer_destination": None,
                                      "forward_busy_enabled": None, "forward_busy_destination": None}
    assert not any(m.get("managed") for m in off.manifest)
    again = publish_to(eng, doc(), off.manifest)
    assert (again.inserted, again.updated, again.removed) == (0, 0, 0)


def test_a_value_set_by_hand_after_the_rule_was_written_is_left_alone_when_the_rule_is_cleared(eng):
    first = publish_to(eng, doc())
    on = publish_to(eng, doc(user_rules={"u-ben": {"ring_seconds": 25, "no_answer": GENERAL}}), first.manifest)
    with eng.begin() as c:   
        c.execute(text("update v_extensions set forward_no_answer_destination = '102', forward_busy_destination = '*99102' where extension = '101'"))
    off = publish_to(eng, doc(), on.manifest)
    got = row(eng, "101", CALLS)
    assert got["forward_no_answer_destination"] == "102" and got["forward_busy_destination"] == "*99102"      # theirs: not put back
    assert got["forward_no_answer_enabled"] is None and got["call_timeout"] == 30       # what still held what was written: back
    assert not any(m.get("managed") for m in off.manifest)
    again = publish_to(eng, doc(), off.manifest)                      # and nothing is managed now: the next publish does not touch it either
    assert again.updated == 0 and row(eng, "101", CALLS)["forward_no_answer_destination"] == "102"


def test_a_ring_time_of_30_set_on_purpose_is_written_as_a_column_and_recorded(eng):
    first = publish_to(eng, doc())
    res = publish_to(eng, doc(user_rules={"u-ada": {"ring_seconds": 30}}), first.manifest)
    assert res.updated == 0                                          # it is already 30: nothing to write...
    assert {m["uuid"]: m["managed"] for m in res.manifest if m.get("managed")} == {fusionpbx.build(plan(doc()), TARGET).rows["v_extensions"][0]["extension_uuid"]: {"call_timeout": 30}}


# ---- an adopted domain (the Hickory-shaped fixture: hand-set ring times and forwards on some extensions) ----

def adopted_doc(rules=None, user_rules=None):
    d = json.loads((g.GOLDEN / "docs/hickory-shaped.document.json").read_text())
    if rules is not None:
        d["call_rules"] = rules
    for uid, r in (user_rules or {}).items():
        d["users"][uid]["call_rules"] = r
    return d


def adopted_publish(e, d, previous=()):
    with e.begin() as c:
        return writer.write(c, g.hickory_build(d, previous), F.D, previous)


def arow(e, ext, cols=CALLS):
    with e.connect() as c:
        return dict(c.execute(text(f"select {cols} from v_extensions where domain_uuid = :d and extension = :x"), {"d": F.D, "x": ext}).mappings().one())


def dates(e):
    with e.connect() as c:
        return {r["extension"]: r["update_date"] for r in c.execute(text("select extension, update_date from v_extensions where domain_uuid = :d"), {"d": F.D}).mappings()}


def test_set_publish_clear_publish_on_an_adopted_extension_puts_the_adoption_days_values_back(hickory):
    before, dates0 = snapshot(hickory), dates(hickory)
    zero = adopted_publish(hickory, adopted_doc())
    assert (zero.inserted, zero.updated, zero.removed) == (0, 0, 0)
    adoption_day = arow(hickory, "101")                              # 45 by hand; no forward
    on = adopted_publish(hickory, adopted_doc(user_rules={"u-101": {"ring_seconds": 20, "no_answer": {"user": "u-102"}}}), zero.manifest)
    assert (on.inserted, on.removed) == (0, 0) and on.updated == 1
    assert arow(hickory, "101")["call_timeout"] == 20 and arow(hickory, "101")["forward_no_answer_destination"] == "102"
    assert arow(hickory, "100")["call_timeout"] == 25                # every other extension is as it was
    off = adopted_publish(hickory, adopted_doc(), on.manifest)
    assert arow(hickory, "101") == adoption_day and off.updated == 1
    after = adopted_publish(hickory, adopted_doc(), off.manifest)
    assert (after.inserted, after.updated, after.removed) == (0, 0, 0) and after.cache == []
    assert dates(hickory) == dates0 | {"101": dates(hickory)["101"]}          # only the extension the rule reached ever had its date moved
    assert snapshot(hickory)["v_voicemails"] == before["v_voicemails"]          # the boxes were never touched


def test_a_forward_changed_by_hand_while_a_rule_was_on_survives_clearing_an_adopted_extension(hickory):
    zero = adopted_publish(hickory, adopted_doc())
    on = adopted_publish(hickory, adopted_doc(user_rules={"u-102": {"no_answer": {"user": "u-101"}, "busy": {"user": "u-100"}}}), zero.manifest)
    with hickory.begin() as c:
        c.execute(text("update v_extensions set forward_busy_destination = '*99100' where extension = '102'"))
    off = adopted_publish(hickory, adopted_doc(), on.manifest)
    got = arow(hickory, "102")
    assert got["forward_busy_destination"] == "*99100"               # not what was written: theirs
    assert got["forward_no_answer_destination"] is None and got["forward_no_answer_enabled"] in (None, False)       # as on the adoption day
    again = adopted_publish(hickory, adopted_doc(), off.manifest)
    assert again.updated == 0 and arow(hickory, "102")["forward_busy_destination"] == "*99100"


def test_a_ring_time_changed_by_hand_while_a_rule_was_on_is_left_alone_by_the_clearing_publish_and_the_next_one_puts_the_adoption_days_back(hickory):
    """Review finding, and the rule as it is documented: the ring time is a column of an adopted row (unlike the forward columns, which are the person's own
    state), so a hand edit is kept by the publish that clears the rule only because the engine no longer holds what was written; the next publish
    enforces the adopted row like any column of it (docs/ENGINE.md)."""
    zero = adopted_publish(hickory, adopted_doc())
    adoption_day = arow(hickory, "101")["call_timeout"]
    on = adopted_publish(hickory, adopted_doc(user_rules={"u-101": {"ring_seconds": 20}}), zero.manifest)
    with hickory.begin() as c:
        c.execute(text("update v_extensions set call_timeout = 60 where extension = '101'"))
    off = adopted_publish(hickory, adopted_doc(), on.manifest)
    assert str(arow(hickory, "101")["call_timeout"]) == "60" and off.updated == 0              # theirs: left alone by the publish that clears the rule
    after = adopted_publish(hickory, adopted_doc(), off.manifest)
    assert arow(hickory, "101")["call_timeout"] == adoption_day and after.updated == 1         # and put back by the next one, as any column of an adopted row


def hangups(e):
    with e.connect() as c:
        return c.execute(text("select count(*) from v_dialplans where dialplan_name = :n and domain_uuid is not distinct from :d"), {"n": fusionpbx.HANGUP, "d": F.D}).scalar()


def test_the_hang_up_dial_plan_comes_with_the_first_rule_that_needs_it_and_goes_when_none_does(hickory):
    zero = adopted_publish(hickory, adopted_doc())
    assert hangups(hickory) == 0
    on = adopted_publish(hickory, adopted_doc(user_rules={"u-102": {"no_answer": {"hangup": True}}}), zero.manifest)
    assert hangups(hickory) == 1 and arow(hickory, "102")["forward_no_answer_destination"] == fusionpbx.HANGUP
    off = adopted_publish(hickory, adopted_doc(), on.manifest)
    assert hangups(hickory) == 0 and off.removed >= 1


def test_their_voicemail_chosen_over_a_default_replaces_a_forward_set_by_hand_and_clearing_it_puts_that_back(hickory):
    """Review finding: the opt-out was dropped as "built in", so on an extension with a hand-set forward it did nothing. It is written now when it is
    chosen over a setting from the site or the organization; the Elevator keeps its 120 throughout."""
    zero = adopted_publish(hickory, adopted_doc())
    adoption_day = {e: arow(hickory, e) for e in ("100", "101", "701")}
    org = {"ring_seconds": 20, "no_answer": {"user": "u-101"}}
    on = adopted_publish(hickory, adopted_doc(rules=org), zero.manifest)
    assert arow(hickory, "100")["forward_no_answer_destination"] == "101" and str(arow(hickory, "100")["call_timeout"]) == "20"          # the default, over the hand-set 102
    assert arow(hickory, "701") == adoption_day["701"]                                                                                      # a safety line never takes it
    own = adopted_publish(hickory, adopted_doc(rules=org, user_rules={"u-100": {"no_answer": {"voicemail": "u-100"}}}), on.manifest)
    got = arow(hickory, "100")
    assert got["forward_no_answer_enabled"] is True and got["forward_no_answer_destination"] == "*99100" and got["forward_busy_destination"] == "*99100"
    assert arow(hickory, "701") == adoption_day["701"] and arow(hickory, "101")["forward_no_answer_destination"] is None          # 101 is the one the others ring
    off = adopted_publish(hickory, adopted_doc(), own.manifest)
    assert {e: arow(hickory, e) for e in ("100", "101", "701")} == adoption_day
    again = adopted_publish(hickory, adopted_doc(), off.manifest)
    assert (again.inserted, again.updated, again.removed) == (0, 0, 0)
