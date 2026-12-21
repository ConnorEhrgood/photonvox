"""A phone system on a carrier's own routes (Telnyx; app/compiler/compile.py `carrier_problems`): the plan it makes (the carrier's gateway for outside
calls and 911, the caller read from P-Asserted-Identity) and what stops a publish: every caller ID the carrier's own, no international calls, the
gateway on the engine, and 911 only from a number the carrier has registered at the site's address (the words staff and admins read)."""
import copy
import json

import pytest

from app.compiler.compile import CarrierGate, CompileError, Context, compile_plan
from app.document.model import PhoneSystem
from tests.unit.test_compiler import CTX, plan as hickory_plan, route
from tests.unit.test_document import S1, S2, SAMPLE, VALID

HELD = frozenset({"+17245550100", "+17245550110", "+17245550123"})       # the sample's three numbers, all held through the carrier
HASH = {S1: {"loc-main": "hash-main"}, S2: {"loc-annex": "hash-annex"}}
REGISTERED = {"+17245550100": "hash-main", "+17245550110": "hash-annex"}


def document(**calling):
    d = copy.deepcopy(SAMPLE)
    d["calling"]["international"] = []
    d["calling"].update(calling)
    return d


def gate(**kw):
    base = dict(provider="telnyx", gateway_keys=frozenset({"telnyx"}), known_gateways=frozenset({"htc", "telnyx"}), held=HELD, registered=REGISTERED,
                location_hashes=HASH)
    return CarrierGate(**{**base, **kw})


def context(g=None, **kw):
    base = dict(domain="k3x9q2.sip.photoninfra.xyz", timezones={S1: "America/New_York", S2: "America/New_York"},
                upstreams={"national": ["telnyx"], "toll_free": ["telnyx"], "service": ["telnyx"]}, emergency_gateway="telnyx",
                validated_locations=VALID, apps=True, carrier_gate=g or gate())
    return Context(**{**base, **kw})


def compiled(d=None, g=None, **kw):
    return compile_plan(PhoneSystem.model_validate(d or document()), context(g, **kw))


def refused(d=None, g=None, **kw):
    with pytest.raises(CompileError) as e:
        compiled(d, g, **kw)
    return [(p.path, p.code) for p in e.value.problems], e.value.problems


# ---- the plan ----

def test_a_registered_phone_system_compiles_with_the_carriers_gateway_for_outside_calls_and_911():
    p = compiled()
    routes = {r["key"]: r for r in p["outbound_routes"]}
    assert routes["emergency"]["gateways"] == ["telnyx"] and routes["emergency"]["send"] == "$1" and routes["emergency"]["caller_id"] == "emergency_caller_id_number"
    assert routes["national"]["gateways"] == ["telnyx"] and routes["national"]["send"] == "+1$1"
    assert routes["toll_free"]["gateways"] == ["telnyx"] and routes["service"]["gateways"] == ["telnyx"] and routes["service"]["send"] == "$1"
    assert p["outbound_routes"][0] is routes["emergency"] and routes["emergency"]["locked"]


def test_every_route_that_goes_through_the_carrier_reads_the_caller_from_p_asserted_identity():
    p = compiled(document(information=True, directory_assistance=True))
    through = [r for r in p["outbound_routes"] if r.get("gateways")]
    assert {r["key"] for r in through} == {"emergency", "service", "information", "directory", "national", "toll_free"}
    assert all(r["sip_cid_type"] == "pid" for r in through)
    assert "sip_cid_type" not in route(p, "block")


def test_only_the_carriers_emergency_route_cancels_caller_id_privacy():
    p = compiled(document(information=True, directory_assistance=True))
    assert route(p, "emergency")["clear_privacy"] is True
    assert [r["key"] for r in p["outbound_routes"] if "clear_privacy" in r] == ["emergency"]
    assert not any("clear_privacy" in r for r in hickory_plan(document())["outbound_routes"])        # no carrier override: the plan is what it was


def test_a_route_that_also_uses_another_gateway_is_left_alone():
    p = compiled(g=gate(gateway_keys=frozenset({"telnyx"})), upstreams={"national": ["telnyx", "htc"], "toll_free": ["htc"], "service": ["telnyx"]})
    assert "sip_cid_type" not in route(p, "national") and "sip_cid_type" not in route(p, "toll_free") and route(p, "service")["sip_cid_type"] == "pid"


def test_without_a_gate_nothing_changes_and_no_route_says_pid():
    p = hickory_plan(document())
    assert not any("sip_cid_type" in r for r in p["outbound_routes"])
    assert json.dumps(p, sort_keys=True) == json.dumps(compile_plan(PhoneSystem.model_validate(document()), CTX), sort_keys=True)


# ---- what stops a publish ----

def test_an_adopted_phone_system_can_not_use_a_carrier_override():
    found, _ = refused(adopted=True)
    assert ("instance", "carrier_adopted") in found


def test_the_gateway_must_be_on_the_engine():
    found, problems = refused(g=gate(known_gateways=frozenset({"htc"})))
    assert found == [("instance", "carrier_gateway_missing")] and "no Telnyx gateway yet" in problems[0].message


def test_international_calling_is_refused_for_any_country():
    found, problems = refused(document(international=["44"]))
    assert found == [("calling.international", "carrier_international")] and problems[0].message == "International calling is not available on this carrier yet."


def test_every_caller_id_must_be_one_of_the_carriers_numbers():
    d = document()
    d["sites"][S2]["caller_id"] = "+17245550123"                       # a site's
    d["users"]["u-ada"]["caller_id"] = "+17245550123"                  # a user's own
    # u-pastor shows the direct number +17245550123 (the number shown for a user who shows a direct line)
    found, problems = refused(d, gate(held=HELD - {"+17245550123"}))
    assert found == [("users.u-ada.caller_id", "caller_id_not_carrier"), ("users.u-pastor.direct_number", "caller_id_not_carrier"),
                     (f"sites.{S2}.caller_id", "caller_id_not_carrier")]
    assert problems[0].message == "Calls out use this carrier's numbers only. Pick one of the numbers Photon assigned from Telnyx."


def test_a_user_who_shows_the_site_number_or_no_number_of_their_own_proves_nothing_more():
    d = document()
    d["users"]["u-ada"]["caller_id"] = "+17245550100"                  # the site's own emergency number: proven once, at the site
    assert compiled(d)["extensions"]


def test_911_is_refused_until_the_carrier_has_the_number_registered():
    found, problems = refused(g=gate(registered={"+17245550110": "hash-annex"}))
    assert found == [(f"sites.{S1}.emergency_number", "e911_not_registered")]
    assert problems[0].message == ("911 can't be published for this site yet: +17245550100 is not registered for 911 at the site's 911 address with the "
                                   "carrier. Photon staff register it (Platform, Number stock).")


def test_911_is_refused_when_the_sites_address_changed_after_the_number_was_registered():
    found, problems = refused(g=gate(location_hashes={S1: {"loc-main": "hash-moved"}, S2: HASH[S2]}))
    assert found == [(f"sites.{S1}.emergency_number", "e911_not_registered")]
    assert problems[0].message == ("911 can't be published for this site yet: the site's 911 address changed after +17245550100 was registered; "
                                   "Photon staff must register it again.")


def test_a_site_whose_validated_address_the_gate_does_not_know_is_not_registered_there():
    assert refused(g=gate(location_hashes={S2: HASH[S2]}))[0] == [(f"sites.{S1}.emergency_number", "e911_not_registered")]


def test_an_emergency_number_the_carrier_does_not_hold_is_not_registered_either():
    found, problems = refused(g=gate(held=HELD - {"+17245550110"}, registered={"+17245550100": "hash-main"}))
    # not the carrier's number at all: said so, and not "not registered" (the registration is not looked at for a number the carrier does not hold)
    assert (f"sites.{S2}.emergency_number", "caller_id_not_carrier") in found and (f"sites.{S2}.caller_id", "caller_id_not_carrier") in found
    assert (f"sites.{S2}.emergency_number", "e911_not_registered") not in found


def test_a_users_own_caller_id_is_a_911_number_too_and_must_be_registered_at_their_sites_address():
    d = document()
    d["users"]["u-ada"]["caller_id"] = "+17245550123"                  # held, never registered
    found, problems = refused(d)
    assert found == [("users.u-ada.caller_id", "e911_not_registered")] and "+17245550123 is not registered for 911" in problems[0].message
    ok = gate(registered={**REGISTERED, "+17245550123": "hash-main"})
    assert compiled(d, ok)["extensions"]
    stale = gate(registered={**REGISTERED, "+17245550123": "hash-annex"})        # registered at the other site's address
    assert refused(d, stale)[0] == [("users.u-ada.caller_id", "e911_not_registered")]


def test_a_door_station_shows_its_sites_emergency_number_which_the_site_check_already_covers():
    d = document()
    d["doors"] = {"front": {"name": "Front door", "site": S1, "extension": "300", "open": {"user": "u-ada"}}}
    assert next(x for x in compiled(d)["extensions"] if x.get("door"))["emergency_caller_id_number"] == "+17245550100"
    assert refused(d, gate(registered={}))[0] == [(f"sites.{S1}.emergency_number", "e911_not_registered"), (f"sites.{S2}.emergency_number", "e911_not_registered")]


def test_the_error_names_the_first_problem_in_the_words_staff_read():
    with pytest.raises(CompileError, match="problem"):
        compiled(g=gate(registered={}))


# ---- a phone system on the instance's own routes (no gate) ----

def plain(**kw):
    """The instance's own routes (Hickory's): no carrier gate."""
    base = dict(domain="k3x9q2.sip.photoninfra.xyz", timezones={S1: "America/New_York", S2: "America/New_York"}, upstreams={"national": ["htc"]},
                emergency_gateway="htc", validated_locations=VALID, apps=True)
    return Context(**{**base, **kw})


def test_a_number_held_through_telnyx_is_no_caller_id_or_911_number_on_the_instances_own_routes():
    d = document()
    with pytest.raises(CompileError) as e:
        compile_plan(PhoneSystem.model_validate(d), plain(provider_held=frozenset({"+17245550100"})))        # the sample's emergency number and caller ID
    found = [(p.path, p.code) for p in e.value.problems]
    assert (f"sites.{S1}.emergency_number", "caller_id_other_carrier") in found and (f"sites.{S1}.caller_id", "caller_id_other_carrier") in found
    assert "Telnyx" in e.value.problems[0].message and "switch the phone system to Telnyx" in e.value.problems[0].message


def test_a_users_own_caller_id_and_direct_number_are_checked_the_same_way():
    d = document()
    d["users"]["u-ada"]["caller_id"] = "+17245550123"
    with pytest.raises(CompileError) as e:
        compile_plan(PhoneSystem.model_validate(d), plain(provider_held=frozenset({"+17245550123"})))
    assert [(p.path, p.code) for p in e.value.problems] == [("users.u-ada.caller_id", "caller_id_other_carrier"), ("users.u-pastor.direct_number", "caller_id_other_carrier")]


def test_a_telnyx_number_that_is_only_a_line_is_no_problem_on_the_instances_own_routes():
    assert compile_plan(PhoneSystem.model_validate(document()), plain(provider_held=frozenset({"+17245559999"})))["extensions"]


def test_the_carriers_proofs_are_not_asked_of_a_version_that_is_already_running():
    d = document()
    unregistered = gate(registered={})
    with pytest.raises(CompileError):
        compiled(d, unregistered)
    p = compiled(d, unregistered, enforce_carrier=False)                       # rebuilt as it is running (drift check, put-back): routes yes, proofs no
    assert route(p, "national")["gateways"] == ["telnyx"] and route(p, "national")["sip_cid_type"] == "pid"
    assert compile_plan(PhoneSystem.model_validate(d), plain(provider_held=frozenset({"+17245550100"}), enforce_carrier=False))["extensions"]
