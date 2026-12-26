"""The second way out for 911 (docs/911-SECOND-WAY-OUT.md, part 2): the document, who may set it, what a publish must prove, the plan, the dial plan and what it
does with a call. Every call here is made in memory (tests/fake_switch.py): nothing is ever dialed."""
from __future__ import annotations

import copy
import json
from dataclasses import replace

import pytest
from pydantic import ValidationError

from app import carrier as carriers
from app import ways911
from app.compiler.compile import CarrierGate, CompileError, compile_plan
from app.document import policy
from app.document.model import PhoneSystem
from app.document.validate import emergency_lines, problems
from app.engine import compare, fusionpbx
from tests import fake_switch as fs
from tests import golden_cases as g

S1, S2, MAIN, ANNEX = g.S1, g.S2, "+17245550100", "+17245550110"
HTC, TELNYX = g.TELNYX_GATEWAYS["htc"], g.TELNYX_GATEWAYS["telnyx"]
TARGET = fusionpbx.Target(g.PS, g.DOMAIN_UUID, g.TELNYX_GATEWAYS)


def raw(**changes):
    """The golden office with a second way out; a change replaces what a path names ("sites__<id>__emergency_backup"), None takes it out."""
    d = g.second_way_doc()
    for path, value in changes.items():
        *parts, last = path.split("__")
        node = d
        for p in parts:
            node = node[p]
        if value is None:
            node.pop(last, None)
        else:
            node[last] = value
    return d


def doc(**changes):
    return PhoneSystem.model_validate(raw(**changes))


def codes(d):
    return [(p.path, p.code) for p in problems(d, g.VALID, apps=True)]


def refused(d=None, **ctx):
    with pytest.raises(CompileError) as e:
        compile_plan(d or doc(), replace(g.SECOND_CTX, **ctx))
    return {p.path: (p.code, p.message) for p in e.value.problems}


def gate(**kw):
    return {"telnyx": replace(g.SECOND_GATE, **kw)}


# ---- the document ----

def test_a_document_without_a_second_way_is_stored_exactly_as_it_was_before_there_was_one():
    plain = PhoneSystem.model_validate(g._doc("small-office")).model_dump(mode="json")
    assert "emergency_backup" not in json.dumps(plain)                      # an older PhotonVox, which knows no such field, still reads it
    with_one = doc().model_dump(mode="json")
    assert with_one["sites"][S1]["emergency_backup"] == {"carrier": "telnyx", "number": g.SECOND, "leads": False} and "emergency_backup" not in with_one["sites"][S2]
    assert PhoneSystem.model_validate(with_one) == doc()


@pytest.mark.parametrize("bad", [{"carrier": "Telnyx!", "number": g.SECOND}, {"carrier": "telnyx", "number": "7245550190"}, {"carrier": "telnyx"},
                                 {"carrier": "telnyx", "number": g.SECOND, "after": 3}])
def test_shapes_that_are_refused(bad):
    with pytest.raises(ValidationError):
        doc(**{f"sites__{S1}__emergency_backup": bad})


def test_the_lines_are_each_sites_and_each_phone_with_a_911_number_of_its_own():
    assert [(x.path, x.number, x.name, x.backup and x.backup.number) for x in emergency_lines(doc())] == [
        (f"sites.{S1}", MAIN, "", g.SECOND), (f"sites.{S2}", ANNEX, "", None), ("users.u-lift", g.LIFT, "Elevator (701)", g.SECOND_LIFT)]
    assert codes(doc()) == []


def test_the_second_ways_number_is_the_organizations_own_and_rings_what_the_first_rings():
    at = f"sites.{S1}.emergency_backup"
    d = raw()
    del d["numbers"][g.SECOND]
    assert codes(PhoneSystem.model_validate(d)) == [(at, "not_held")]
    elsewhere = {"site": S1, "open": {"user": "u-ada"}}
    found = problems(doc(**{f"numbers__{g.SECOND}": elsewhere}), g.VALID, apps=True)
    assert [(p.path, p.code) for p in found] == [(at, "backup_callback")]
    assert found[0].message == f"911 may call back {g.SECOND}, the number of the second way out, so it must ring the same place at the same hours as {MAIN}. Set both the same (Numbers)."
    for change in ({"site": S2}, {"hours": "nights"}, {"closed": {"voicemail": "u-ada"}}):
        d = raw()
        d["hours"]["nights"] = {"week": {"mon": ["18:00-20:00"]}}
        d["numbers"][g.SECOND].update(change)
        assert codes(PhoneSystem.model_validate(d)) == [(at, "backup_callback")], change
    d = raw()
    d["numbers"][g.SECOND]["hours"] = "office"                               # the site's hours, said out loud: the same thing
    assert codes(PhoneSystem.model_validate(d)) == []


def test_one_number_serves_one_line_and_never_one_that_911_already_shows():
    at = f"sites.{S1}.emergency_backup"
    assert (at, "backup_is_first") in codes(doc(**{f"sites__{S1}__emergency_backup": {"carrier": "telnyx", "number": ANNEX}}))
    shared = codes(doc(**{"users__u-lift__emergency_backup": {"carrier": "telnyx", "number": g.SECOND}}))
    assert ("users.u-lift.emergency_backup", "backup_shared") in shared
    d = raw()
    d["users"]["u-lift2"] = {**d["users"]["u-lift"], "extension": "702", "emergency_backup": {"carrier": "telnyx", "number": g.SECOND}}
    assert ("users.u-lift2.emergency_backup", "backup_conflict") in codes(PhoneSystem.model_validate(d))          # two phones that show the same number
    d["users"]["u-lift2"]["emergency_backup"] = d["users"]["u-lift"]["emergency_backup"]
    assert codes(PhoneSystem.model_validate(d)) == []


def test_a_line_that_shows_its_sites_number_has_its_sites_second_way():
    d = raw()
    d["users"]["u-ada"]["emergency_backup"] = {"carrier": "telnyx", "number": g.SECOND}
    assert codes(PhoneSystem.model_validate(d)) == [("users.u-ada.emergency_backup", "backup_not_own")]
    d = raw(**{f"sites__{S2}__emergency_number": g.LIFT, f"sites__{S2}__emergency_backup": {"carrier": "telnyx", "number": g.SECOND_LIFT}})
    assert (f"sites.{S2}.emergency_backup", "backup_other_site") in codes(PhoneSystem.model_validate(d))
    d = raw(**{f"sites__{S1}__emergency_number": "+17245559999"})                                                   # (its own problem, said once)
    assert codes(PhoneSystem.model_validate(d)) == [(f"sites.{S1}.emergency_number", "not_held")]


def test_the_people_a_call_back_over_the_second_way_rings_must_be_reachable_like_the_firsts():
    d = raw()
    d["users"]["u-lift"]["ring"] = "app"
    assert ("users.u-lift.ring", "ring_emergency_callback") in codes(PhoneSystem.model_validate(d))


# ---- who may set it ----

def test_a_customers_save_never_touches_it_whatever_the_page_sends():
    stored = doc()
    sent = raw(**{f"sites__{S1}__emergency_backup": None, "users__u-lift__emergency_backup": {"carrier": "telnyx", "number": ANNEX},
                  f"sites__{S2}__emergency_backup": {"carrier": "telnyx", "number": g.SECOND}})
    sent["users"]["u-new"] = {"name": "New", "site": S1, "extension": "150", "caller_id": ANNEX, "emergency_backup": {"carrier": "telnyx", "number": g.SECOND}}
    kept = policy.keep_backups(PhoneSystem.model_validate(sent), stored)
    assert {ln.path: ln.backup and ln.backup.number for ln in emergency_lines(kept)} == {f"sites.{S1}": g.SECOND, f"sites.{S2}": None, "users.u-lift": g.SECOND_LIFT}
    assert kept.users["u-new"].emergency_backup is None
    yes = lambda _c: True                                                    # noqa: E731
    assert policy.refusal(stored, kept, yes, True, set()) == ""
    assert policy.refusal(stored, PhoneSystem.model_validate(sent), yes, True, set()) == "Only Photon staff can set or change the second way out for 911."


def test_what_the_first_number_rings_the_second_follows_and_a_line_that_goes_takes_its_own_along():
    stored = doc()
    sent = raw(**{f"numbers__{MAIN}": {"site": S1, "open": {"user": "u-ben"}}})
    del sent["numbers"][g.SECOND]                                            # taken off the Numbers page: a 911 call back must still ring
    del sent["users"]["u-lift"], sent["numbers"][g.LIFT], sent["numbers"][g.SECOND_LIFT]
    kept = policy.keep_backups(PhoneSystem.model_validate(sent), stored)
    assert kept.numbers[g.SECOND] == kept.numbers[MAIN] and g.SECOND_LIFT not in kept.numbers and codes(kept) == []
    own = raw(**{"users__u-lift__caller_id": None})
    kept = policy.keep_backups(PhoneSystem.model_validate(own), stored)       # the elevator shows the site's number from now on
    assert kept.users["u-lift"].emergency_backup is None and codes(kept) == []
    gone = policy.keep_backups(doc(**{f"sites__{S1}__emergency_number": "+17245550123"}), stored)
    assert gone.numbers[g.SECOND] == gone.numbers["+17245550123"]


def test_a_document_without_any_comes_back_untouched():
    plain = PhoneSystem.model_validate(g._doc("small-office"))
    assert policy.keep_backups(plain, plain) is plain


# ---- what a publish must prove ----

def test_a_good_one_compiles_and_the_first_route_of_all_stays_what_it_was():
    p = compile_plan(doc(), g.SECOND_CTX)
    office = json.loads(g.path("small-office", "plan").read_text())
    assert json.loads(json.dumps(p["outbound_routes"])) == office["outbound_routes"] and "emergency_backups" not in office
    main, lift = p["emergency_backups"]
    assert [(r["key"], r["for"], r["answer_within_s"]) for r in (main, lift)] == [("emergency-17245550100", MAIN, 6), ("emergency-17245550180", g.LIFT, 6)]
    assert main["legs"] == [{"gateway": "htc", "caller_id": MAIN, "sip_cid_type": None}, {"gateway": "telnyx", "caller_id": g.SECOND, "sip_cid_type": "pid"}]
    assert compile_plan(doc(), replace(g.SECOND_CTX, backup_after_s=9))["emergency_backups"][0]["answer_within_s"] == 9


def test_the_number_must_be_that_carriers_registered_at_the_same_address_and_the_engine_must_have_its_gateway():
    at = f"sites.{S1}.emergency_backup"
    assert refused(backup_gates={})[at] == ("backup_not_held", f"{g.SECOND} is not a number this organization has with Telnyx, so 911 can't go out through Telnyx with it.")
    assert refused(backup_gates=gate(held=frozenset({g.SECOND_LIFT})))[at][0] == "backup_not_held"             # (failed, given back, another organization's)
    code, words = refused(backup_gates=gate(registered={g.SECOND_LIFT: "hash-main"}))[at]
    assert code == "backup_not_registered" and words.startswith(f"The second way out for 911 isn't ready: {g.SECOND} is not registered for 911 at the site's 911 address")
    code, words = refused(backup_gates=gate(registered={g.SECOND: "hash-old", g.SECOND_LIFT: "hash-main"}))[at]
    assert code == "backup_not_registered" and "the site's 911 address changed after" in words
    assert refused(backup_gates=gate(location_hashes={}))[at][0] == "backup_not_registered"
    assert refused(backup_gates=gate(known_gateways=frozenset({"htc"})))[at][0] == "backup_gateway_missing"
    assert set(refused(backup_gates={})) == {at, "users.u-lift.emergency_backup"}                                # each line answers for itself


def test_the_same_carrier_twice_is_no_second_way():
    """A site's main number ported to the second way's carrier ends here until staff choose another second way (docs, "When a number moves")."""
    d = doc(calling__international=[])
    found = refused(d, emergency_gateway="telnyx", upstreams={"national": ["telnyx"]}, carrier_gate=replace(g.SECOND_GATE, held=frozenset(d.numbers), registered={
        n: "hash-main" if x.site == S1 else "hash-annex" for n, x in d.numbers.items()}))
    assert {v[0] for v in found.values()} == {"backup_same_carrier"} and "must be another carrier" in found[f"sites.{S1}.emergency_backup"][1]


def test_htc_is_nobodys_second_way_until_it_has_said_where_its_911_reaches():
    d = doc(**{f"sites__{S1}__emergency_backup": {"carrier": "htc", "number": g.SECOND}, "users__u-lift__emergency_backup": None})
    code, words = refused(d)[f"sites.{S1}.emergency_backup"]
    assert code == "backup_carrier" and "may only reach the 911 center of its own area" in words and words == carriers.CARRIERS["htc"].no_backup
    d = doc(**{f"sites__{S1}__emergency_backup": {"carrier": "acme", "number": g.SECOND}, "users__u-lift__emergency_backup": None})
    assert "no adapter for the carrier acme" in refused(d)[f"sites.{S1}.emergency_backup"][1]


def test_a_phone_system_whose_911_is_still_hand_built_gets_none_and_a_running_version_is_never_refused():
    assert {v[0] for v in refused(adopted=True, apps=False).values()} == {"backup_adopted"}
    d = raw(protections=True)
    assert compile_plan(PhoneSystem.model_validate(d), replace(g.SECOND_CTX, adopted=True))["emergency_backups"]          # taken over and protected: Hickory
    running = compile_plan(doc(), replace(g.SECOND_CTX, enforce_carrier=False, backup_gates={}))                            # the drift check, a put-back
    assert running == compile_plan(doc(), g.SECOND_CTX)


# ---- neutral: any two carriers, in either order ----

@pytest.fixture
def acme(monkeypatch):
    """A carrier PhotonVox does not have, as its adapter's entry would say it: the caller read from the From header, 911 registered through an API."""
    monkeypatch.setitem(carriers.CARRIERS, "acme", carriers.Carrier("acme", "Acme Voice", "acme", registers_911=True, test_911="933"))
    return {**g.TELNYX_GATEWAYS, "acme": "0b5e8c1a-0000-4000-8000-0000000000ac"}


def test_a_telnyx_phone_system_gets_its_second_way_through_any_carrier_with_an_adapter(acme):
    d = g.second_way_doc()
    d["calling"]["international"] = []
    d["users"]["u-lift"].pop("emergency_backup"), d["numbers"].pop(g.SECOND_LIFT)
    d["sites"][S1]["emergency_backup"]["carrier"] = "acme"
    first = replace(g.TELNYX_CTX.carrier_gate, held=frozenset(d["numbers"]) - {g.SECOND}, registered={MAIN: "hash-main", ANNEX: "hash-annex", g.LIFT: "hash-main"})
    second = CarrierGate("acme", frozenset({"acme"}), frozenset({"telnyx", "acme"}), frozenset({g.SECOND}), {g.SECOND: "hash-main"}, {S1: {"loc-main": "hash-main"}})
    p = compile_plan(PhoneSystem.model_validate(d), replace(g.TELNYX_CTX, carrier_gate=first, backup_gates={"acme": second}))
    [r] = p["emergency_backups"]
    assert r["legs"] == [{"gateway": "telnyx", "caller_id": MAIN, "sip_cid_type": "pid"}, {"gateway": "acme", "caller_id": g.SECOND, "sip_cid_type": None}]
    b = fusionpbx.build(p, fusionpbx.Target(g.PS, g.DOMAIN_UUID, acme))
    call = fs.dial(b.rows["v_dialplans"], "911", {"emergency_caller_id_number": MAIN}, {acme["telnyx"]: [(0, 503)], acme["acme"]: [(1, 200)]})
    assert [(x.gateway, x.shown, x.header) for x in call.legs] == [(acme["telnyx"], MAIN, "pid"), (acme["acme"], g.SECOND, None)]          # each its own way


def test_the_order_turned_around_sends_911_the_second_way_first():
    turned = {"carrier": "telnyx", "number": g.SECOND, "leads": True}
    p = compile_plan(doc(**{f"sites__{S1}__emergency_backup": turned}), g.SECOND_CTX)
    assert [leg["caller_id"] for leg in p["emergency_backups"][0]["legs"]] == [g.SECOND, MAIN] and p["emergency_backups"][0]["for"] == MAIN
    rows = fusionpbx.build(p, TARGET).rows["v_dialplans"]
    assert [x.shown for x in fs.dial(rows, "911", {"emergency_caller_id_number": MAIN}, {TELNYX: fs.SILENT, HTC: [(1, 180), (4, 200)]}).legs] == [g.SECOND, MAIN]
    assert all(r["ok"] for r in fusionpbx.emergency_read(p, TARGET))


def test_the_same_plan_on_a_second_engine_differs_only_in_that_engines_gateway_ids():
    """The main engine and its standby: one document, one plan; each engine has ids of its own for the same two carriers."""
    p = compile_plan(doc(), g.SECOND_CTX)
    standby = {**g.GATEWAYS, "htc": "0b5e8c1a-1111-4000-8000-0000000000a1", "telnyx": "0b5e8c1a-1111-4000-8000-0000000000a9"}
    here, there = (json.dumps(g._plain(fusionpbx.build(p, fusionpbx.Target(g.PS, g.DOMAIN_UUID, gws)).rows)) for gws in (g.TELNYX_GATEWAYS, standby))
    assert here != there and here.replace(HTC, standby["htc"]).replace(TELNYX, standby["telnyx"]) == there
    lacking = fusionpbx.emergency_read(p, fusionpbx.Target(g.PS, g.DOMAIN_UUID, {"htc": standby["htc"]}))         # a standby without the second trunk
    assert [r["ok"] for r in lacking if r["kind"] == "emergency, second way read"] == [False] * 12


# ---- the dial plan ----

def built(**changes):
    p = compile_plan(doc(**changes), g.SECOND_CTX)
    return p, fusionpbx.build(p, TARGET)


def route(b, number=MAIN):
    return next(r for r in b.rows["v_dialplans"] if r["dialplan_name"] == f"photonvox.emergency-{number.lstrip('+')}")


def test_only_the_phones_that_show_the_number_get_the_route_and_everybody_elses_is_the_same_row():
    p, b = built()
    plain = json.loads(g.path("small-office", "rows").read_text())["rows"]["v_dialplans"]
    same = next(r for r in plain if r["dialplan_name"] == "photonvox.emergency")
    assert g._plain(next(r for r in b.rows["v_dialplans"] if r["dialplan_name"] == "photonvox.emergency")) == same
    assert route(b)["dialplan_order"] == 99 and '<condition field="${emergency_caller_id_number}" expression="^\\+17245550100$"/>' in route(b)["dialplan_xml"]
    silent = {HTC: fs.SILENT, TELNYX: [(1, 200)]}
    for shows, legs in ((MAIN, 2), (g.LIFT, 2), (ANNEX, 1), ("", 1)):
        call = fs.dial(b.rows["v_dialplans"], "911", {"emergency_caller_id_number": shows}, silent)
        assert len(call.legs) == legs, shows


def test_the_details_say_what_the_xml_says():
    _p, b = built()
    r = route(b)
    import xml.etree.ElementTree as ET
    said = [(el.tag, el.get("application") or el.get("field"), el.get("data") if el.tag != "condition" else el.get("expression"))
            for c in ET.fromstring(r["dialplan_xml"]) for el in (c, *c)]
    rows = sorted((d for d in b.rows["v_dialplan_details"] if d["dialplan_uuid"] == r["dialplan_uuid"]), key=lambda d: d["dialplan_detail_order"])
    assert [(d["dialplan_detail_tag"], d["dialplan_detail_type"], d["dialplan_detail_data"]) for d in rows] == said


def test_the_one_command_it_has_the_engine_run_is_that_one_exactly():
    ear = '<extension name="x"><condition><action application="{}" data="{}"/></condition></extension>'
    when = fusionpbx.HEARD
    fusionpbx.check_xml(ear.format("export", f"nolocal:{when}={fusionpbx.HEARD_DATA}"))
    for app, data in (("set", f"{when}={fusionpbx.HEARD_DATA}"), ("export", f"nolocal:{when}=system id"), ("export", f"{when}={fusionpbx.HEARD_DATA}"),
                      ("export", f"nolocal:{when}={fusionpbx.HEARD_DATA};system id"), ("export", "nolocal:api_on_answer=" + fusionpbx.HEARD_DATA)):
        with pytest.raises(ValueError):
            fusionpbx.check_xml(ear.format(app, data))


# ---- what it does with a call ----

def call(first, second=((2, 180), (5, 200)), number="911", shows=MAIN, **kw):
    return fs.dial(built()[1].rows["v_dialplans"], number, {"emergency_caller_id_number": shows}, {HTC: first, TELNYX: second}, **kw)


def test_a_first_carrier_that_takes_the_call_is_the_only_one_to_see_it():
    c = call([(0, 100), (3, 183), (8, 200)])
    assert [(x.gateway, x.dialed, x.shown, x.hidden) for x in c.legs] == [(HTC, "911", MAIN, False)] and c.answered_by == HTC


@pytest.mark.parametrize("first,after", [
    ((), 6), ([(0, 100)], 6),                                                                              # nobody there; a request that arrived and nothing more
    ([(0, "GATEWAY_DOWN")], 0), ([(0, "INVALID_GATEWAY")], 0), ([(0, "INVALID_PROFILE")], 0),               # FreeSWITCH could not even send it
    *[([(1, status)], 1) for status in (500, 501, 502, 503, 504, 505, 513, 580, 404, 408, 410, 480, 484, 488, 482, 483, 485, 604, 400, 405, 415)],
    *[([(1, status)], 1) for status in (401, 403, 407, 428, 438, 486, 487, 600, 603, 607, 608)],            # refused, blocked, busy: nobody is on the line
    *[([(1, (status, cause))], 1) for status, cause in ((503, 47), (503, 21), (503, 17), (500, 16), (480, 19), (480, 31), (403, 57), (500, 96), (500, 250))],   # its own reason
    *[([(1, says), (3, end)], 3) for says in (180, 182, "183 without sound") for end in (503, 480, 486, 403, 488, (480, 16))],      # rang, and the carrier itself ended it
    *[([(1, 183), (4, end)], 4) for end in (503, 500, 502, 504, 404, 486, 403, (503, 47), (503, 34), (500, 41))],                    # sound, and then the network failed
])
def test_one_that_does_not_take_it_hands_it_to_the_second_with_that_carriers_own_number(first, after):
    c = call(first)
    assert [(x.gateway, x.dialed, x.shown, x.header, x.hidden, x.at) for x in c.legs] == [(HTC, "911", MAIN, None, False, 0), (TELNYX, "911", g.SECOND, "pid", False, after)]
    assert c.answered_by == TELNYX and any("going out the second way" in x for x in c.log)


@pytest.mark.parametrize("end,cause", [(480, "NO_USER_RESPONSE"), (487, "ORIGINATOR_CANCEL"), ((500, 16), "NORMAL_CLEARING"), ((480, 31), "NORMAL_UNSPECIFIED"), ((480, 19), "NO_ANSWER")])
def test_a_call_that_had_sound_and_was_hung_up_is_over(end, cause):
    """Some 911 trunks never say "answered": the caller talks with the center on sound alone, and when the center hangs up nobody else may be called."""
    for says in ([(1, 183)], [(1, 180), (4, 183)]):
        c = call([*says, (95, end)])
        assert [x.gateway for x in c.legs] == [HTC] and (c.answered_by, c.cause, c.seconds) == (None, cause, 95)


def test_a_center_that_rings_or_talks_is_never_left():
    """FreeSWITCH alone would end a call that rings for a minute, and the route would then take it away from a center whose phones still ring."""
    assert call([(1, 180), (170, 200)]).answered_by == HTC and call([(5.9, "183 without sound"), (299, 200)]).answered_by == HTC
    c = call([(5.9, 183)])                                                                              # sound, and nothing after it
    assert ([x.gateway for x in c.legs], c.cause) == ([HTC], "STILL CONNECTED")
    c = call([(1, 180)])                                                                                # five minutes and nobody picks up: another way, then
    assert [(x.gateway, x.at) for x in c.legs] == [(HTC, 0), (TELNYX, 300)] and c.answered_by == TELNYX
    c = call((), [(3, 180), (200, 200)])
    assert c.answered_by == TELNYX and call((), [(0, 100)]).cause == "PROGRESS_TIMEOUT" and call((), [(0, 100)]).seconds == 66       # the second silent: a minute, as ever


def test_the_second_has_all_the_time_it_needs_and_the_call_ends_with_its_word():
    assert call((), [(20, 180), (40, 200)]).answered_by == TELNYX
    c = call((), [(3, 503)])
    assert [x.ended for x in c.legs] == ["PROGRESS_TIMEOUT", "NORMAL_TEMPORARY_FAILURE"] and c.cause == "NORMAL_TEMPORARY_FAILURE"
    assert c.last == ("bridge", f"sofia/gateway/{TELNYX}/911")                                           # what the call record keeps: the monitor reads it
    for end in (486, 403, (503, 47), "GATEWAY_DOWN"):                                                     # whatever the second says, nothing comes after it
        assert [x.gateway for x in call([(0, 503)], [(1, 183), (3, end)]).legs] == [HTC, TELNYX]


def test_a_caller_who_hangs_up_is_not_called_back_by_the_second_way():
    c = call((), hang_up_at=4)
    assert [x.gateway for x in c.legs] == [HTC] and c.cause == "ORIGINATOR_CANCEL"
    assert call((), [(3, 180)], hang_up_at=12).cause == "ORIGINATOR_CANCEL"


@pytest.mark.parametrize("dialed", ["911", "933", "8911", "8933", "9911", "9933"])
def test_every_form_people_dial_goes_both_ways_and_none_can_hide_the_number(dialed):
    """`*67911` marks the call private before it comes back to the route (FusionPBX's call_privacy)."""
    c = call((), number=dialed, channel={"sip_h_Privacy": "id", "(hidden)": "1", "privacy": "yes"})
    assert [(x.dialed, x.hidden) for x in c.legs] == [(dialed[-3:], False)] * 2
    assert not call((), number="9" + dialed).legs or dialed in ("911", "933")


def test_a_door_station_and_the_elevator_have_their_two_ways():
    """A door's own dial plan sends whatever it dials to its flow, but 911; the elevator shows a number of its own, over both carriers."""
    d = raw()
    d["doors"] = {"gate": {"name": "Gate", "site": S1, "extension": "300", "open": {"user": "u-ada"}}}
    b = fusionpbx.build(compile_plan(PhoneSystem.model_validate(d), g.SECOND_CTX), TARGET)
    rows = {r["extension"]: r for r in b.rows["v_extensions"]}
    for ext, shown in (("300", [MAIN, g.SECOND]), ("701", [g.LIFT, g.SECOND_LIFT])):
        user = {k: rows[ext][k] for k in ("emergency_caller_id_number", "toll_allow")}
        c = fs.dial(b.rows["v_dialplans"], "911", user, {HTC: [(1, 403)], TELNYX: [(1, 180), (4, 200)]})
        assert [x.shown for x in c.legs] == shown and c.answered_by == TELNYX, ext


def test_a_ringing_that_crosses_with_giving_up_never_ends_the_call_with_neither():
    """The hook answers silence with silence: after "nothing said in time", a late ring may set it, and the call still goes on."""
    assert "PROGRESS_TIMEOUT" in fusionpbx.AFTER_SOUND and fusionpbx.HEARD_DATA == "uuid_setvar ${uuid} continue_on_fail " + ",".join(fusionpbx.AFTER_SOUND)
    assert not set(fusionpbx.AFTER_SOUND) & {"NO_USER_RESPONSE", "NO_ANSWER", "NORMAL_CLEARING", "NORMAL_UNSPECIFIED", "ORIGINATOR_CANCEL", "UNKNOWN", "16", "31"}


# ---- the reads around a publish ----

def test_the_plan_is_read_for_each_line_and_a_wrong_one_fails():
    p, _b = built()
    read = [r for r in fusionpbx.emergency_read(p, TARGET) if r["kind"] == "emergency, second way read"]
    assert len(read) == 12 and all(r["ok"] for r in read) and read[0]["got"] == f"{HTC} as {MAIN} then {TELNYX} as {g.SECOND}, 911"
    for spoil in (lambda r: r["legs"].pop(), lambda r: r["legs"][1].update(gateway="htc"), lambda r: r["legs"][1].update(caller_id=MAIN), lambda r: r.update(answer_within_s=0),
                  lambda r: r.pop("clear_privacy"), lambda r: r.update(pattern=r"^(911)$"), lambda r: r.update({"for": ANNEX}), lambda r: r["legs"][0].update(gateway="gone")):
        q = copy.deepcopy(p)
        spoil(q["emergency_backups"][0])
        bad = [r for r in fusionpbx.emergency_read(q, TARGET) if not r["ok"]]
        assert bad and all(r["kind"] == "emergency, second way read" for r in bad)
    q = copy.deepcopy(p)
    next(r for r in q["outbound_routes"] if r.get("reject"))["categories"].append({"category": "oops", "pattern": "^9911$"})
    assert {(r["kind"], r["number"]) for r in fusionpbx.emergency_read(q, TARGET) if not r["ok"]} == {("emergency, read", "9911"), ("emergency, second way read", "9911")}


def test_a_kept_hand_built_dial_plan_right_before_the_emergency_route_is_no_longer_before_the_second_ways():
    kept = {"v_dialplans:x": {"dialplan_name": "Old", "dialplan_order": 99, "dialplan_enabled": True,
                              "dialplan_xml": '<extension name="Old"><condition field="destination_number" expression="^911$"><action application="hangup"/></condition></extension>'}}
    t = replace(TARGET, adoption=fusionpbx.Adoption(objects={}, rows={}, ids={}, meanings={}, kept=kept))
    p, _b = built()
    assert all(r["ok"] for r in fusionpbx.emergency_read(p, t))
    assert not all(r["ok"] for r in fusionpbx.emergency_read(compile_plan(PhoneSystem.model_validate(g._doc("small-office")), g.CTX), t))


def live(rows, p):
    return compare.emergency_live(rows, g.DOMAIN_UUID, p["domain"], p, g.TELNYX_GATEWAYS)


def test_the_engines_own_dial_plans_are_read_for_both_ways():
    p, b = built()
    rows = compare.as_rows(b)
    assert all(r["ok"] for r in live(rows, p))
    key = f"v_dialplans:{route(b)['dialplan_uuid']}"

    def without(old, new=""):
        assert old in rows[key]["dialplan_xml"], old
        return {**rows, key: {**rows[key], "dialplan_xml": rows[key]["dialplan_xml"].replace(old, new)}}
    swapped = rows[key]["dialplan_xml"].replace(HTC, "(first)").replace(TELNYX, HTC).replace("(first)", TELNYX)
    spoiled = [without(f"effective_caller_id_number={g.SECOND}", f"effective_caller_id_number={MAIN}"), without("nolocal:leg_progress_timeout=6", "nolocal:leg_progress_timeout=30"),
               without("continue_on_fail=false", "continue_on_fail=true"), without("continue_on_fail=true", "continue_on_fail=NORMAL_TEMPORARY_FAILURE"),
               without("call_timeout=300", "call_timeout=30"), without('<action application="set" data="call_timeout=300"/>', '<action application="unset" data="call_timeout"/>'),
               without('<action application="privacy" data="no"/>'), without('<action application="unset" data="sip_h_Privacy"/>'),
               without("api_on_media=uuid_setvar", "api_on_media=uuid_getvar"), without(TELNYX, HTC),
               without("nolocal:outbound_redirect_fatal=true", "nolocal:outbound_redirect_fatal=false"), without('<action application="unset" data="nolocal:outbound_redirect_fatal"/>'),
               without('<action application="unset" data="nolocal:api_on_media"/>'), without("nolocal:leg_progress_timeout=60", "nolocal:leg_progress_timeout=6"), {**rows, key: {**rows[key], "dialplan_xml": swapped}},
               without('expression="^$">', 'expression="^$">\n<action application="bridge" data="user/100"/>')]
    for i, bad in enumerate(spoiled):
        got = [r for r in live(bad, p) if not r["ok"]]
        assert got, i
        assert len(got) == 6 and "extension 100: photonvox.emergency-17245550100 (order 99)" in got[0]["got"] and "without the second way out the plan gives it" in got[0]["got"]
    off = {**rows, key: {**rows[key], "dialplan_enabled": False}}               # switched off by hand: the call goes the one way, which the read says
    assert "photonvox.emergency (order 100)" in [r for r in live(off, p) if not r["ok"]][0]["got"]


# ---- which way a call went ----

def test_a_call_record_names_the_way():
    at = ways911.by_extension(doc(), "htc", g.TELNYX_GATEWAYS)
    assert set(at) == {"100", "101", "102", "701"} and at["701"].carriers == ("Hickory Telephone", "Telnyx") and at["100"].gateways == (HTC, TELNYX)
    assert {n: b.number for n, b in ways911.seconds(doc()).items()} == {MAIN: g.SECOND, g.LIFT: g.SECOND_LIFT}
    assert ways911.by_extension(PhoneSystem.model_validate(g._doc("small-office")), "htc", g.TELNYX_GATEWAYS) == {}
    row = lambda to, app="bridge": {"last_app": app, "last_arg": to}               # noqa: E731
    assert ways911.went(at["100"], row(f"sofia/gateway/{TELNYX}/911")) == "second" and ways911.went(at["100"], row(f"sofia/gateway/{HTC}/911")) == "first"
    assert ways911.went(at["100"], row("user/100")) is None and ways911.went(at["100"], row(f"sofia/gateway/{TELNYX}/911", "log")) is None
    assert ways911.went(None, row("x")) is None and ways911.went(at["100"], {"last_app": "bridge"}) is None
    turned = {"carrier": "telnyx", "number": g.SECOND, "leads": True}
    d = raw(**{f"sites__{S1}__emergency_backup": turned})
    d["doors"] = {"gate": {"name": "Gate", "site": S1, "extension": "300", "open": {"user": "u-ada"}}}
    at = ways911.by_extension(PhoneSystem.model_validate(d), "htc", {"htc": HTC})          # an engine without the other gateway: no call matches it
    assert at["300"].gateways == ("", HTC) and at["300"].carriers == ("Telnyx", "Hickory Telephone") and ways911.went(at["300"], row("sofia/gateway//911")) is None
