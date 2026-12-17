"""Call handling (docs/CALL-HANDLING-PLAN.md): the one resolver (`effective_calls`), the compiler's plan key, the validator's rules (each block where it is
set, loops, the 911 call-back, switched-off boxes), the sentences, and who may change what. The rows these make are in test_call_rules_rows.py."""
import copy
import json

import pytest
from pydantic import ValidationError

from app.compiler.compile import CompileError, compile_plan
from app.document import calls, policy
from app.document.model import PhoneSystem
from app.document.validate import notes, problems
from tests.unit.test_compiler import CTX
from tests.unit.test_document import S1, S2, SAMPLE, VALID

PAT, ADA, BEN, CY = "u-pastor", "u-ada", "u-ben", "u-cy"          # CY is at the annex (S2), whose site says "unreachable: none"


def D(**over):
    """The sample with values set by path ("users__u-ada__call_rules"); None removes the key."""
    d = copy.deepcopy(SAMPLE)
    for path, value in over.items():
        node = d
        *parts, last = path.split("__")
        for p in parts:
            node = node.setdefault(p, {})
        if value is None:
            node.pop(last, None)
        else:
            node[last] = value
    return PhoneSystem.model_validate(d)


def codes(doc):
    return [(p.path, p.code) for p in problems(doc, VALID)]


GENERAL = {"voicemail": "general"}


# ---- the document's shape ----

def test_the_rules_are_optional_and_strict():
    assert PhoneSystem.model_validate(SAMPLE).call_rules is None and all(u.call_rules is None for u in PhoneSystem.model_validate(SAMPLE).users.values())
    for bad in ({"ring_seconds": 4}, {"ring_seconds": 121}, {"no_answer": {"hangup": False}}, {"no_answer": {"user": ADA, "group": "office"}},
                {"no_answer": {"phone": "+17245550100"}}, {"surprise": 1}):
        with pytest.raises(ValidationError):
            D(call_rules=bad)
    assert D(call_rules={"ring_seconds": 5, "no_answer": {"hangup": True}}).call_rules.no_answer.hangup is True      # the call ends: only in rules


def test_the_call_ends_is_not_a_target_anywhere_else():
    with pytest.raises(ValidationError):
        D(numbers__x={"site": S1, "open": {"hangup": True}})
    with pytest.raises(ValidationError):
        PhoneSystem.model_validate({**SAMPLE, "groups": {"g": {"members": [ADA], "then": {"hangup": True}}}})


# ---- the resolver: most specific wins, field by field ----

def test_nothing_set_is_what_fusionpbx_does():
    e = calls.effective_calls(D(), ADA)
    assert (e.ring_seconds, e.ring_source, e.ring_path) == (30, None, None)
    assert all(e.choice(k) == calls.Choice() for k in calls.KINDS)
    assert calls.plan_calls(D(), ADA) == {} and calls.offline_words(D(), ADA) is None


def test_person_over_site_over_organization_over_built_in():
    d = D(call_rules={"ring_seconds": 25, "no_answer": GENERAL})
    e = calls.effective_calls(d, BEN)
    assert (e.ring_seconds, e.ring_source) == (25, "organization") and e.no_answer.source == "organization" and e.no_answer.path == "call_rules.no_answer"
    site = D(call_rules={"ring_seconds": 25, "no_answer": GENERAL}, **{f"sites__{S1}__call_rules": {"ring_seconds": 20}})
    e = calls.effective_calls(site, BEN)
    assert (e.ring_seconds, e.ring_source, e.ring_path) == (20, "site", f"sites.{S1}.call_rules.ring_seconds")
    assert e.no_answer.source == "organization"                      # field by field: the site said nothing about where it goes
    own = D(call_rules={"ring_seconds": 25, "no_answer": GENERAL}, **{f"sites__{S1}__call_rules": {"ring_seconds": 20},
                                                                     f"users__{BEN}__call_rules": {"ring_seconds": 15, "no_answer": {"user": ADA}}})
    e = calls.effective_calls(own, BEN)
    assert (e.ring_seconds, e.ring_source) == (15, "user") and e.no_answer.outcome.user == ADA and e.no_answer.source == "user"
    assert calls.effective_calls(own, ADA).ring_seconds == 20         # the next person inherits the site's time and the organization's place


def test_busy_and_offline_follow_no_answer_at_the_layer_that_sets_it_unless_they_say_otherwise():
    d = D(call_rules={"busy": {"user": PAT}, "no_answer": GENERAL}, **{f"users__{ADA}__call_rules": {"no_answer": {"user": BEN}}})
    e = calls.effective_calls(d, ADA)
    assert e.busy.outcome.user == BEN and e.busy.source == "user" and e.busy.path == f"users.{ADA}.call_rules.no_answer"   # the person's word beats the default's busy
    assert e.offline.outcome.user == BEN
    e = calls.effective_calls(d, BEN)
    assert e.no_answer.outcome.voicemail == "general" and e.busy.outcome.user == PAT and e.busy.path == "call_rules.busy"
    e = calls.effective_calls(d, PAT)                                # the default's busy is Pat: not for Pat, whose busy line then goes where the default says no answer goes
    assert e.busy.outcome.voicemail == "general" and e.busy.path == "call_rules.no_answer"
    own = D(**{f"users__{ADA}__call_rules": {"no_answer": {"user": PAT}, "busy": GENERAL, "offline": {"hangup": True}}})
    e = calls.effective_calls(own, ADA)
    assert (e.no_answer.outcome.user, e.busy.outcome.voicemail, e.offline.outcome.hangup) == (PAT, "general", True)


def test_a_site_that_hangs_up_for_offline_phones_beats_the_organization_and_loses_to_a_rule():
    org = D(call_rules={"no_answer": GENERAL})
    e = calls.effective_calls(org, CY)                               # the annex: unreachable none
    assert e.offline.source == "site-unreachable" and e.offline.outcome.hangup is True and e.offline.path == f"sites.{S2}.unreachable"
    assert e.no_answer.source == "organization"                      # a phone that rings and is not answered still goes to the default
    assert calls.effective_calls(org, ADA).offline.source == "organization"
    assert calls.plan_calls(org, CY) == {"no_answer": "voicemail_box:general", "busy": "voicemail_box:general"}      # the old setting writes its own column
    site_rule = D(**{f"sites__{S2}__call_rules": {"offline": {"user": ADA}}})
    assert calls.effective_calls(site_rule, CY).offline.source == "site"
    person = D(**{f"users__{CY}__call_rules": {"offline": GENERAL}})
    assert calls.effective_calls(person, CY).offline.source == "user"


def test_everyones_calls_going_to_one_person_does_not_send_that_persons_back_to_them():
    d = D(call_rules={"no_answer": {"user": ADA}})
    assert calls.effective_calls(d, ADA).no_answer == calls.Choice()          # Ada is the receptionist: hers keep FusionPBX's own
    assert calls.effective_calls(d, BEN).no_answer.outcome.user == ADA
    assert problems(d, VALID) == []                                           # and the organization's setting is not an error
    g = D(call_rules={"no_answer": {"group": "office"}})                      # Ada and Ben are in the office group
    assert calls.effective_calls(g, ADA).no_answer == calls.Choice() and calls.effective_calls(g, BEN).no_answer == calls.Choice()
    assert calls.effective_calls(g, PAT).no_answer.outcome.group == "office"
    under = D(call_rules={"no_answer": GENERAL}, **{f"sites__{S1}__call_rules": {"no_answer": {"user": ADA}}})
    assert calls.effective_calls(under, ADA).no_answer.outcome.voicemail == "general"     # the site's does not apply to her; the organization's does


# ---- the compiler's key ----

def test_only_what_differs_from_fusionpbx_is_in_the_plan_and_an_explicit_value_always_is():
    assert calls.plan_calls(D(**{f"users__{ADA}__call_rules": {"ring_seconds": 30}}), ADA) == {"ring_seconds": 30}
    own = D(**{f"users__{ADA}__call_rules": {"no_answer": {"voicemail": ADA}}})
    assert calls.plan_calls(own, ADA) == {}                                   # their own box, which is on, with nothing above to opt out of: nothing to write
    over = D(call_rules={"no_answer": GENERAL}, **{f"users__{ADA}__call_rules": {"no_answer": {"voicemail": ADA}}})
    assert calls.plan_calls(over, ADA) == {"no_answer": "voicemail:100", "busy": "voicemail:100", "offline": "voicemail:100"}     # chosen over the organization's: written
    named = D(call_rules={"no_answer": {"voicemail": ADA}})                 # a default that names a person's box: Ada's own box is what she has already
    assert calls.plan_calls(named, ADA) == {} and calls.plan_calls(named, BEN)["no_answer"] == "voicemail:100"
    part = D(call_rules={"busy": GENERAL}, **{f"users__{ADA}__call_rules": {"no_answer": {"voicemail": ADA}}})
    assert calls.plan_calls(part, ADA) == {"busy": "voicemail:100"}               # only the kind the opt-out is over (the organization says nothing for the others)
    assert calls.plan_calls(D(**{f"users__{CY}__call_rules": {"offline": {"voicemail": CY}}}), CY) == {"offline": "voicemail:200"}   # not the annex's own behavior: it hangs up
    assert calls.plan_calls(D(**{f"users__{ADA}__call_rules": {"no_answer": {"voicemail": ADA}, "offline": {"voicemail": ADA}}}), ADA) == {}
    full = D(**{f"users__{ADA}__call_rules": {"ring_seconds": 12, "no_answer": {"user": PAT}, "busy": {"group": "office"}, "offline": {"menu": "main"}}})
    assert calls.plan_calls(full, ADA) == {"ring_seconds": 12, "no_answer": "extension:102", "busy": "ring_group:office", "offline": "ivr:main"}
    hang = D(**{f"users__{BEN}__call_rules": {"no_answer": {"hangup": True}}})
    assert calls.plan_calls(hang, BEN) == {"no_answer": "hangup", "busy": "hangup", "offline": "hangup"}


def test_the_plan_names_only_documents_keys_and_a_document_that_says_nothing_compiles_as_it_always_did():
    plan = compile_plan(D(), CTX)
    assert all("calls" not in x for x in plan["extensions"])
    d = D(call_rules={"ring_seconds": 25, "no_answer": GENERAL}, **{f"users__{ADA}__call_rules": {"no_answer": {"user": PAT}}})
    plan = compile_plan(d, CTX)
    by = {x["user"]: x for x in plan["extensions"]}
    assert by[ADA]["calls"] == {"ring_seconds": 25, "no_answer": "extension:102", "busy": "extension:102", "offline": "extension:102"}
    assert by[BEN]["calls"] == {"ring_seconds": 25, "no_answer": "voicemail_box:general", "busy": "voicemail_box:general", "offline": "voicemail_box:general"}
    assert by[CY]["calls"] == {"ring_seconds": 25, "no_answer": "voicemail_box:general", "busy": "voicemail_box:general"}      # the annex hangs up for offline phones, as it always did
    assert json.dumps(plan, sort_keys=True) == json.dumps(compile_plan(copy.deepcopy(d), CTX), sort_keys=True)


def test_a_document_with_a_rule_problem_does_not_compile():
    with pytest.raises(CompileError) as e:
        compile_plan(D(**{f"users__{ADA}__call_rules": {"no_answer": {"user": "nobody"}}}), CTX)
    assert e.value.problems[0].code == "unknown_user"


def test_doors_never_inherit():
    d = D(call_rules={"ring_seconds": 25, "no_answer": GENERAL}, doors={"front": {"name": "Front door", "site": S1, "extension": "300", "open": {"user": ADA}}})
    door = next(x for x in compile_plan(d, CTX)["extensions"] if x.get("door"))
    assert "calls" not in door and door["voicemail"] is False


# ---- validation ----

def test_each_rule_is_checked_where_it_is_set():
    d = D(call_rules={"no_answer": {"menu": "nope"}, "busy": {"group": "nope"}, "offline": {"voicemail": "nobody"}},
          **{f"sites__{S1}__call_rules": {"no_answer": {"user": "nobody"}}})
    assert codes(d) == [("call_rules.busy", "unknown_group"), ("call_rules.no_answer", "unknown_menu"), ("call_rules.offline", "unknown_voicemail"),
                        (f"sites.{S1}.call_rules.no_answer", "unknown_user")]


def test_a_rule_that_sends_callers_to_a_switched_off_box_is_an_error():
    d = D(**{f"users__{BEN}__voicemail": False, f"users__{ADA}__call_rules": {"no_answer": {"voicemail": BEN}}})
    found = problems(d, VALID)
    assert [(p.path, p.code) for p in found] == [(f"users.{ADA}.call_rules.no_answer", "rule_voicemail_off")]
    assert "Ben Office" in found[0].message
    opted = D(**{f"users__{BEN}__voicemail": False, f"users__{BEN}__call_rules": {"no_answer": {"voicemail": BEN}}})
    assert [p.code for p in problems(opted, VALID)] == ["rule_voicemail_off"]       # "their own voicemail" is the opt-out, and it needs the box on


def test_a_persons_own_rule_may_not_lead_back_to_them():
    d = D(**{f"users__{ADA}__call_rules": {"no_answer": {"user": ADA}, "busy": {"group": "office"}, "offline": {"user": PAT}}})
    found = problems(d, VALID)
    assert [(p.path, p.code) for p in found] == [(f"users.{ADA}.call_rules.busy", "rule_loops_back"), (f"users.{ADA}.call_rules.no_answer", "rule_loops_back")]
    assert any("their own extension" in p.message for p in found) and any("ring them again" in p.message for p in found)
    site = D(**{f"sites__{S1}__call_rules": {"no_answer": {"user": ADA}}})
    assert problems(site, VALID) == []                                        # a site's or the organization's is for everyone else


def test_calls_that_go_round_are_refused_once_and_at_the_setting_that_sends_them_on():
    d = D(**{f"users__{ADA}__call_rules": {"no_answer": {"user": BEN}}, f"users__{BEN}__call_rules": {"no_answer": {"user": ADA}}})
    found = [p for p in problems(d, VALID) if p.code == "loop"]
    assert len(found) == 1 and found[0].path == f"users.{ADA}.call_rules.no_answer" and "Ada Front → Ben Office → Ada Front" in found[0].message
    via_group = D(groups__g2={"members": [PAT], "then": {"user": ADA}}, **{f"users__{ADA}__call_rules": {"no_answer": {"group": "g2"}}})
    assert [(p.path, p.code) for p in problems(via_group, VALID) if p.code == "loop"] == [(f"users.{ADA}.call_rules.no_answer", "loop")]
    via_menu = D(**{"menus__main__timeout": {"user": ADA}, f"users__{ADA}__call_rules": {"no_answer": {"menu": "main"}}})
    assert [p.code for p in problems(via_menu, VALID) if p.code == "loop"] == ["loop"]
    # ...and a loop the organization's default makes: everyone's calls go to Ada, and Ada's own go to Ben, whose calls go to Ada
    org = D(call_rules={"no_answer": {"user": ADA}}, **{f"users__{ADA}__call_rules": {"no_answer": {"user": BEN}}})
    found = [p for p in problems(org, VALID) if p.code == "loop"]
    assert len(found) == 1 and found[0].path in ("call_rules.no_answer", f"users.{ADA}.call_rules.no_answer")
    # a ring group or menu loop alone is still `_loops`' (one problem, as before), and a chain that ends is not a loop
    assert [p for p in problems(D(groups__g2={"members": [PAT], "then": {"group": "g2"}}), VALID) if p.code == "loop"][0].path == "groups.g2"
    chain = D(**{f"users__{ADA}__call_rules": {"no_answer": {"user": BEN}}, f"users__{BEN}__call_rules": {"no_answer": {"user": PAT}}})
    assert [p for p in problems(chain, VALID) if p.code == "loop"] == []


def test_a_rule_may_not_end_the_call_of_a_user_a_911_callback_number_rings():
    cb = {"numbers__+17245550110": {"site": S2, "open": {"user": CY}}}              # the annex's emergency number now rings Cy
    d = D(**cb, **{f"users__{CY}__call_rules": {"no_answer": {"hangup": True}}})
    found = [p for p in problems(d, VALID) if p.code == "rule_emergency_callback"]
    assert [p.path for p in found] == [f"users.{CY}.call_rules.no_answer"] and "Cy Annex" in found[0].message          # once, not once for each of busy, off and no answer
    inherited = D(**cb, call_rules={"no_answer": {"hangup": True}})
    assert [p.path for p in problems(inherited, VALID) if p.code == "rule_emergency_callback"] == ["call_rules.no_answer"]
    # one organization rule that ends the call of two call-back users is one problem naming both, not one each
    two = D(**cb, call_rules={"no_answer": {"hangup": True}}, **{"numbers__+17245550100__open": {"user": BEN}})
    both = [p for p in problems(two, VALID) if p.code == "rule_emergency_callback"]
    assert [p.path for p in both] == ["call_rules.no_answer"] and "Ben Office and Cy Annex" in both[0].message
    only_offline = D(**cb, **{f"users__{CY}__call_rules": {"offline": {"hangup": True}}})
    assert [p.path for p in problems(only_offline, VALID) if p.code == "rule_emergency_callback"] == [f"users.{CY}.call_rules.offline"]
    # not for a user the callback does not ring, and not for the annex's old "unreachable: none" (a setting that exists today)
    other = D(**cb, **{f"users__{BEN}__call_rules": {"no_answer": {"hangup": True}}})
    assert [p for p in problems(other, VALID) if p.code == "rule_emergency_callback"] == []
    assert [p for p in problems(D(**cb), VALID) if p.code == "rule_emergency_callback"] == []
    # a call-back that rings a group, or no one directly, is not "a user a call-back rings"
    group = D(call_rules={"no_answer": {"hangup": True}})
    assert [p for p in problems(group, VALID) if p.code == "rule_emergency_callback"] == []


# ---- notes ----

def test_an_existing_target_at_a_switched_off_box_is_a_note_never_an_error():
    d = D(**{f"users__{BEN}__voicemail": False, "groups__office__then": {"voicemail": BEN}, "menus__main__timeout": {"voicemail": BEN},
             "numbers__+17245550123": {"site": S1, "open": {"voicemail": BEN}, "closed": {"voicemail": BEN}},
             "doors": {"front": {"name": "Front door", "site": S1, "extension": "300", "open": {"user": ADA}}}})
    assert problems(d, VALID) == []
    paths = [n.path for n in notes(d)]
    assert paths == ["groups.office.then", "menus.main.timeout", "numbers.+17245550123.closed", "numbers.+17245550123.open"]
    assert all(n.code == "voicemail_off" and "Ben Office" in n.message for n in notes(d))
    assert notes(D()) == []


def test_a_shared_box_nobody_is_emailed_about_is_a_note_on_the_rule_that_uses_it():
    d = D(boxes={"general": {"name": "General mailbox", "number": 9901}, "sales": {"name": "Sales", "email": "s@example.com", "number": 9902}},
          call_rules={"no_answer": GENERAL, "busy": {"voicemail": "sales"}, "offline": {"voicemail": ADA}})
    assert [(n.path, n.code) for n in notes(d)] == [("call_rules.no_answer", "box_no_email")]


# ---- sentences and the monitor's words ----

def test_the_sentence_is_what_the_phones_do():
    assert calls.sentence(D(), ADA)["text"] == "Calls ring here for 30 seconds, then go to voicemail."
    assert calls.sentence(D(**{f"users__{ADA}__voicemail": False}), ADA)["text"] == "No voicemail. Calls end after 30 seconds."
    d = D(call_rules={"ring_seconds": 25, "no_answer": GENERAL})
    assert calls.sentence(d, BEN) == {"text": "Calls ring here for 25 seconds, then go to the General mailbox.", "seconds": 25, "warning": ""}
    chained = D(**{f"users__{ADA}__call_rules": {"ring_seconds": 20, "no_answer": {"user": PAT}},
                   f"users__{PAT}__call_rules": {"ring_seconds": 15, "no_answer": {"voicemail": PAT}}})
    s = calls.sentence(chained, ADA)
    assert s["text"] == "Calls ring here for 20 seconds, then ring Pat Pastor for up to 15 seconds, then go to Pat Pastor’s voicemail." and s["seconds"] == 35
    long = D(**{f"users__{ADA}__call_rules": {"ring_seconds": 40, "no_answer": {"user": PAT}}, f"users__{PAT}__call_rules": {"ring_seconds": 40}})
    assert "up to 80 seconds" in calls.sentence(long, ADA)["warning"]
    grp = calls.sentence(D(**{f"users__{ADA}__call_rules": {"no_answer": {"group": "annex"}}}), ADA)
    assert grp["text"] == "Calls ring here for 30 seconds, then ring the group “annex” for up to 20 seconds." and grp["seconds"] == 50
    menu = calls.sentence(D(**{f"users__{ADA}__call_rules": {"no_answer": {"menu": "main"}}}), ADA)["text"]
    assert menu.endswith("then go to the menu “main”.")
    end = calls.sentence(D(**{f"users__{ADA}__call_rules": {"no_answer": {"hangup": True}}}), ADA)["text"]
    assert end == "Calls ring here for 30 seconds, then the call ends."
    # a loop is shown as far as it goes and stops
    loop = D(**{f"users__{ADA}__call_rules": {"no_answer": {"user": BEN}}, f"users__{BEN}__call_rules": {"no_answer": {"user": ADA}}})
    assert calls.sentence(loop, ADA)["text"].startswith("Calls ring here for 30 seconds, then ring Ben Office for up to 30 seconds, then ring Ada Front")


def test_a_busy_line_and_an_offline_phone_get_their_own_sentence_only_when_they_differ():
    d = D(**{f"users__{ADA}__call_rules": {"no_answer": GENERAL, "busy": {"user": PAT}, "offline": {"hangup": True}}})
    assert calls.sentence(d, ADA)["text"] == ("Calls ring here for 30 seconds, then go to the General mailbox. "
                                              "If the line is busy or on Do Not Disturb, calls ring Pat Pastor. If the phone has been disconnected for a while, the call ends.")
    annex = calls.sentence(D(), CY)["text"]
    assert annex.endswith("If the phone has been disconnected for a while, the call ends.")             # the site's old setting is said too
    assert "If the" not in calls.sentence(D(call_rules={"no_answer": GENERAL}), ADA)["text"]


def test_a_phone_taken_over_in_place_says_what_it_already_rings():
    assert calls.sentence(D(), ADA, built_in=120)["text"].startswith("Calls ring here for 120 seconds")
    assert calls.effective_calls(D(), ADA, 120).ring_seconds == 120 and calls.effective_calls(D(), ADA, 120).ring_source is None
    set_here = D(**{f"users__{ADA}__call_rules": {"ring_seconds": 120}})
    assert calls.effective_calls(set_here, ADA, 30).ring_source == "user" and calls.plan_calls(set_here, ADA) == {"ring_seconds": 120}     # "Keep 120 seconds"
    chained = D(**{f"users__{ADA}__call_rules": {"no_answer": {"user": PAT}}})
    assert "for up to 30 seconds" in calls.sentence(chained, ADA, 120)["text"] and calls.sentence(chained, ADA, 120)["seconds"] == 150


def test_the_monitor_says_where_calls_go_while_a_phone_is_off_when_a_rule_says_so():
    assert calls.offline_words(D(call_rules={"no_answer": GENERAL}), ADA) == "go to the General mailbox"
    assert calls.offline_words(D(call_rules={"no_answer": GENERAL}), CY) is None          # the annex hangs up for offline phones: the monitor's own words stand
    assert calls.offline_words(D(**{f"users__{ADA}__call_rules": {"offline": {"user": PAT}}}), ADA) == "ring Pat Pastor"
    assert calls.offline_words(D(**{f"users__{ADA}__call_rules": {"offline": {"hangup": True}}}), ADA) == "end"
    assert calls.offline_words(D(**{f"users__{PAT}__call_rules": {"offline": {"group": "annex"}}}), PAT) == "ring the group “annex”"
    by_ext, sites = calls.offline_by_extension(D(call_rules={"no_answer": GENERAL}))
    assert by_ext == {"100": "go to the General mailbox", "101": "go to the General mailbox", "102": "go to the General mailbox"} and sites == {S1: "go to the General mailbox"}
    assert calls.offline_by_extension(D()) == ({}, {})
    mixed = D(call_rules={"no_answer": GENERAL}, **{f"users__{ADA}__call_rules": {"no_answer": {"user": PAT}}})
    assert calls.offline_by_extension(mixed)[1] == {}          # not every phone at the site gets the same: no site sentence


def test_the_view_the_web_app_reads_has_each_setting_its_source_and_the_sentence():
    v = calls.document_view(D(call_rules={"ring_seconds": 25, "no_answer": GENERAL}), BEN)
    assert v["ring_seconds"] == 25 and v["ring_source"] == "organization" and v["no_answer"] == {"outcome": GENERAL, "source": "organization", "path": "call_rules.no_answer"}
    assert v["sentence"]["text"].endswith("General mailbox.")
    plain = calls.document_view(D(), BEN)
    assert plain["no_answer"] is None and plain["busy"] is None and plain["offline"] is None and plain["ring_source"] is None


# ---- who may change what ----

def test_the_organizations_default_is_the_whole_organizations_and_a_persons_rides_with_their_site():
    base = D()
    org = D(call_rules={"ring_seconds": 25})
    assert "whole organization's" in policy.refusal(base, org, lambda c: True, False, {S1, S2})
    assert policy.refusal(base, org, lambda c: True, True, set()) == ""
    mine = D(**{f"users__{ADA}__call_rules": {"ring_seconds": 25}})
    assert policy.refusal(base, mine, lambda c: True, False, {S1}) == ""
    assert "another site" in policy.refusal(base, mine, lambda c: True, False, {S2})
    site = D(**{f"sites__{S1}__call_rules": {"ring_seconds": 25}})
    assert policy.touched_sites(base, site) == {S1}


def test_the_contracts_call_rules_sample_is_publishable_and_says_what_it_means():
    import pathlib
    sample = json.loads((pathlib.Path(__file__).resolve().parents[3] / "contract/phone-system/call-rules.sample.json").read_text())
    d = PhoneSystem.model_validate(sample)
    assert problems(d, VALID) == []
    by = {x["user"]: x.get("calls") for x in compile_plan(d, CTX)["extensions"]}
    own = "voicemail:100"
    assert by[ADA] == {"ring_seconds": 25, "no_answer": own, "busy": own, "offline": own}      # the opt-out is whole, busy and offline too, and written: it replaces what is there
    assert by[BEN] == {"ring_seconds": 15, "no_answer": "extension:100", "busy": "extension:100", "offline": "voicemail_box:general"}
    general = "voicemail_box:general"
    assert by[PAT] == {"ring_seconds": 25, "no_answer": general, "busy": general, "offline": general}      # the site's busy rule names Pat, so it is not Pat's


# ---- the review's findings (call handling wave 1) ----

def test_a_safety_line_never_inherits_the_sites_or_the_organizations_rules():
    """The Elevator keeps its ring time and what it does today until someone sets rules on that person; the others inherit as always."""
    d = D(call_rules={"ring_seconds": 20, "no_answer": GENERAL}, **{f"sites__{S1}__call_rules": {"busy": {"user": PAT}}, f"users__{ADA}__name": "Elevator"})
    e = calls.effective_calls(d, ADA, 120)
    assert (e.ring_seconds, e.ring_source) == (120, None) and all(e.choice(k).outcome is None for k in calls.KINDS)
    assert calls.plan_calls(d, ADA) == {} and calls.offline_words(d, ADA) is None
    assert calls.sentence(d, ADA, 120)["text"].startswith("Calls ring here for 120 seconds, then go to voicemail")
    assert calls.plan_calls(d, BEN)["ring_seconds"] == 20 and calls.plan_calls(d, BEN)["no_answer"] == "voicemail_box:general"
    own = D(call_rules={"ring_seconds": 20}, **{f"users__{ADA}__name": "Elevator", f"users__{ADA}__call_rules": {"ring_seconds": 120}})
    assert calls.plan_calls(own, ADA) == {"ring_seconds": 120}                                # its own words always count
    annex = D(call_rules={"no_answer": GENERAL}, **{f"users__{CY}__name": "Fire alarm panel"})
    assert calls.effective_calls(annex, CY).offline.source == "site-unreachable" and calls.effective_calls(annex, CY).no_answer.outcome is None
    assert calls.plan_calls(D(call_rules={"ring_seconds": 20}, **{f"users__{ADA}__name": "Panic button"}), ADA) == {}
    assert calls.plan_calls(D(call_rules={"ring_seconds": 20}, **{f"users__{ADA}__name": "Alarmed Ada"}), ADA) == {"ring_seconds": 20}      # a whole word of the name, as the phones' own rule reads it


def test_the_sentence_for_a_chained_person_uses_the_ring_time_the_engine_has_there():
    d = D(**{f"users__{ADA}__call_rules": {"no_answer": {"user": PAT}}})
    s = calls.sentence(d, ADA, 30, {PAT: 120})
    assert "then ring Pat Pastor for up to 120 seconds" in s["text"] and s["seconds"] == 150 and "150 seconds" in s["warning"]
    assert calls.sentence(d, ADA)["seconds"] == 60 and calls.document_view(d, ADA, 30, {PAT: 120})["sentence"]["seconds"] == 150
    assert calls.sentence(d, ADA, 45, {ADA: 90, PAT: 120})["text"].startswith("Calls ring here for 45 seconds")      # the person's own `built_in` wins


def test_a_user_with_voicemail_off_and_a_no_answer_rule_is_not_told_the_call_ends():
    d = D(**{f"users__{ADA}__voicemail": False, f"users__{ADA}__call_rules": {"no_answer": GENERAL}})
    assert calls.sentence(d, ADA)["text"] == "Calls ring here for 30 seconds, then go to the General mailbox."
    assert calls.sentence(D(**{f"users__{ADA}__voicemail": False}), ADA)["text"] == "No voicemail. Calls end after 30 seconds."


def test_the_long_wait_warning_starts_above_60_seconds_exactly():
    def at(group_seconds):
        return calls.sentence(D(**{f"users__{ADA}__call_rules": {"no_answer": {"group": "annex"}}, "groups__annex__ring_seconds": group_seconds}), ADA)
    assert at(30)["seconds"] == 60 and at(30)["warning"] == ""
    assert at(31)["seconds"] == 61 and at(31)["warning"] == "A caller can wait up to 61 seconds before this ends."


def test_a_chain_of_people_is_followed_four_hops_and_no_further():
    users = {f"users__c{i}": {"name": f"C{i}", "site": S1, "extension": f"30{i}"} for i in range(1, 7)}
    rules = {f"users__c{i}__call_rules": {"no_answer": {"user": f"c{i + 1}"}} for i in range(1, 6)}
    s = calls.sentence(D(**users, **rules), "c1")
    assert s["text"] == ("Calls ring here for 30 seconds, then ring C2 for up to 30 seconds, then ring C3 for up to 30 seconds, "
                         "then ring C4 for up to 30 seconds, then ring C5.")
    assert s["seconds"] == 120


def test_a_shared_box_number_may_not_be_the_number_of_a_person_a_door_or_a_paging_group():
    box = {"name": "General mailbox", "email": None, "number": 20000}
    d = D(boxes__general=box, **{f"users__{ADA}__extension": "20000"})
    found = [(p.path, p.code) for p in problems(d, VALID)]
    assert ("boxes.general.number", "box_number_extension") in found
    assert ("boxes.general.number", "box_number_extension") not in codes(D(boxes__general=box))
    assert ("boxes.general.number", "box_number_extension") in codes(D(boxes__general={**box, "number": 30000}, pages__p={"name": "All", "site": S1, "extension": "30000", "members": [ADA]}))


# ---- the default of the organization or a site, said by the same resolver (wave 2: the screens' sentence) ----

def test_the_organizations_default_is_said_for_a_person_who_has_nothing_of_their_own():
    nothing = calls.layer_view(D())
    assert nothing["sentence"]["text"] == "Calls ring for 30 seconds, then go to their own voicemail." and nothing["no_answer"] is None and nothing["ring_source"] is None
    assert nothing["follow"] == sorted([ADA, BEN, PAT, CY]) and nothing["own"] == [] and nothing["keep"] == [] and nothing["sites"] == []
    d = D(call_rules={"ring_seconds": 25, "no_answer": GENERAL})
    v = calls.layer_view(d)
    assert v["sentence"] == {"text": "Calls ring for 25 seconds, then go to the General mailbox.", "seconds": 25, "warning": ""}
    assert (v["ring_seconds"], v["ring_source"], v["no_answer"]["source"]) == (25, "organization", "organization")
    chained = calls.layer_view(D(call_rules={"no_answer": {"user": PAT}, "ring_seconds": 20}, **{f"users__{PAT}__call_rules": {"ring_seconds": 15, "no_answer": GENERAL}}))
    assert chained["sentence"]["text"] == "Calls ring for 20 seconds, then ring Pat Pastor for up to 15 seconds, then go to the General mailbox." and chained["sentence"]["seconds"] == 35


def test_the_organizations_default_is_said_without_any_sites_rules_and_a_sites_default_with_them():
    d = D(call_rules={"ring_seconds": 25}, **{f"sites__{S1}__call_rules": {"ring_seconds": 40, "no_answer": GENERAL}})
    assert calls.layer_view(d)["sentence"]["text"] == "Calls ring for 25 seconds, then go to their own voicemail." and calls.layer_view(d)["sites"] == [S1]
    site = calls.layer_view(d, S1)
    assert site["sentence"]["text"] == "Calls ring for 40 seconds, then go to the General mailbox." and (site["ring_source"], site["no_answer"]["source"]) == ("site", "site")
    assert site["sites"] == [] and set(site["follow"]) == {ADA, BEN, PAT}                                  # only the people at that site
    other = calls.layer_view(d, S2)                                                                      # the annex has no rules of its own: the organization's, and its old "offline" setting
    assert other["sentence"]["text"] == "Calls ring for 25 seconds, then go to their own voicemail. If the phone has been disconnected for a while, the call ends."
    assert other["follow"] == [CY]


def test_who_follows_the_default_who_has_their_own_and_which_safety_lines_keep_what_they_have():
    d = D(call_rules={"ring_seconds": 25}, **{f"users__{ADA}__name": "Elevator", f"users__{BEN}__call_rules": {"no_answer": {"user": PAT}},
                                              f"users__{PAT}__call_rules": {"busy": GENERAL}, f"users__{CY}__call_rules": {}})
    v = calls.layer_view(d)
    assert (v["keep"], v["own"], v["follow"]) == ([ADA], [BEN, PAT], [CY])           # an empty block of rules is no setting of their own
    assert calls.layer_view(d, S2)["follow"] == [CY]
    ring = calls.layer_view(D(**{f"users__{CY}__call_rules": {"ring_seconds": 20}}))
    assert (ring["own"], CY in ring["follow"]) == ([CY], False)                      # a ring time alone is a setting of their own


def test_a_persons_view_says_whether_they_are_a_safety_line_and_what_they_get_with_nothing_of_their_own():
    d = D(call_rules={"ring_seconds": 25, "no_answer": GENERAL}, **{f"users__{BEN}__call_rules": {"ring_seconds": 10, "no_answer": {"hangup": True}},
                                                                     f"users__{ADA}__name": "Elevator"})
    ben = calls.document_view(d, BEN)
    assert ben["safety"] is False and ben["ring_seconds"] == 10 and ben["ring_source"] == "user"
    assert ben["inherited"] == {"ring_seconds": 25, "ring_source": "organization", "no_answer": {"outcome": GENERAL, "source": "organization", "path": "call_rules.no_answer"}}
    lift = calls.document_view(d, ADA, 120)
    assert lift["safety"] is True and lift["inherited"] == {"ring_seconds": 120, "ring_source": None, "no_answer": None}
    assert calls.document_view(D(), PAT)["inherited"] == {"ring_seconds": 30, "ring_source": None, "no_answer": None}


def test_a_default_says_what_the_same_choice_stands_for_one_level_up():
    d = D(call_rules={"ring_seconds": 25, "no_answer": GENERAL}, **{f"sites__{S1}__call_rules": {"ring_seconds": 40}})
    assert calls.layer_view(d)["inherited"] == {"ring_seconds": 30, "ring_source": None, "no_answer": None}                    # the organization's: the phones' own
    site = calls.layer_view(d, S1)
    assert site["inherited"] == {"ring_seconds": 25, "ring_source": "organization", "no_answer": {"outcome": GENERAL, "source": "organization", "path": "call_rules.no_answer"}}
    assert site["ring_seconds"] == 40 and calls.layer_view(d, S2)["inherited"]["ring_seconds"] == 25


def test_a_sentence_is_said_even_for_a_rule_that_names_something_that_is_not_there():
    """The page shows the problem; the sentence beside it must not fail (a box removed while a rule still pointed at it)."""
    box = D(call_rules={"no_answer": {"voicemail": "gone"}})
    assert calls.sentence(box, ADA)["text"] == "Calls ring here for 30 seconds, then go to a voicemail box that is not there."
    person = D(**{f"users__{ADA}__call_rules": {"no_answer": {"user": "u-gone"}}})
    assert calls.sentence(person, ADA)["text"] == "Calls ring here for 30 seconds, then ring someone who is not there."
    assert calls.layer_view(box)["sentence"]["text"].endswith("then go to a voicemail box that is not there.")
    assert calls.offline_words(box, ADA) == "go to a voicemail box that is not there"
    assert calls.plan_calls(person, ADA)["no_answer"] == "hangup"            # reading the plan never fails on it (a problem stops the publish, not this)
