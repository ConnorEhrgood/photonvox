"""The route builder (app/engine/fusionpbx.py) for a carrier that reads the caller from P-Asserted-Identity: `sip_cid_type=pid` is set on a route whose
plan says so, right after the caller ID is set and before the bridge; a route without the key has exactly the actions it always had."""
import re

from app.engine import fusionpbx
from tests import golden_cases as g


def dialplans(name):
    plan, b = g.plan_and_build(name)
    return plan, {r["dialplan_name"]: r for r in b.rows["v_dialplans"]}, b


def details(b, dialplan_uuid):
    return [d for d in b.rows["v_dialplan_details"] if d["dialplan_uuid"] == dialplan_uuid]


def test_a_telnyx_route_sets_pid_after_the_caller_id_and_before_the_bridge():
    plan, plans, b = dialplans("telnyx-office")
    for key in ("emergency", "service", "national", "toll_free"):
        row = plans[f"photonvox.{key}"]
        xml = row["dialplan_xml"]
        fusionpbx.check_xml(xml)
        assert xml.count('data="sip_cid_type=pid"') == 1
        assert xml.index("effective_caller_id_number") < xml.index("sip_cid_type=pid") < xml.index("photonvox_dial=") < xml.index('application="bridge"')
        assert any(d["dialplan_detail_data"] == "sip_cid_type=pid" for d in details(b, row["dialplan_uuid"]))
    assert "sip_cid_type" not in plans["photonvox.block"]["dialplan_xml"]


def test_a_route_without_the_key_is_exactly_what_it_was():
    for name in ("small-office", "everything", "hickory-shaped"):
        _plan, plans, b = dialplans(name)
        assert not any("sip_cid_type" in r["dialplan_xml"] for r in plans.values()), name
        assert not any("sip_cid_type" in str(d["dialplan_detail_data"]) for d in b.rows["v_dialplan_details"]), name
    _plan, plans, _b = dialplans("small-office")
    actions = re.findall(r'<action application="(\w+)" data="([^"]*)"', plans["photonvox.national"]["dialplan_xml"])
    assert [a for a, _d in actions][:10] == ["export", "unset", "set", "set", "set", "set", "set", "set", "set", "set"]


def test_the_emergency_route_of_a_telnyx_plan_goes_through_the_carriers_gateway_id():
    plan, plans, _b = dialplans("telnyx-office")
    assert g.TELNYX_GATEWAYS["telnyx"] in plans["photonvox.emergency"]["dialplan_xml"]
    results = fusionpbx.emergency_read(plan, fusionpbx.Target(g.PS, g.DOMAIN_UUID, g.TELNYX_GATEWAYS))
    assert results and all(r["ok"] for r in results)
    missing = fusionpbx.emergency_read(plan, fusionpbx.Target(g.PS, g.DOMAIN_UUID, g.GATEWAYS))      # the engine's own gateway not recorded: not ok
    assert not all(r["ok"] for r in missing)


PRIVACY_CANCEL = [("unset", "sip_h_Privacy"), ("unset", "origination_privacy"), ("set", "privacy=no"), ("privacy", "no")]


def action_pairs(xml):
    return re.findall(r'<action application="(\w+)" data="([^"]*)"', xml)


def test_the_carriers_emergency_route_cancels_caller_id_privacy_before_the_bridge():
    """*67933 and *67911 go through FusionPBX's call_privacy (privacy full, sip_h_Privacy=id) and then re-enter this route: proved on the live engine
    2026-12-21 that the Telnyx INVITE then carried Privacy: id. A 911 or 933 call must never hide the number."""
    plan, plans, b = dialplans("telnyx-office")
    row = plans["photonvox.emergency"]
    xml = row["dialplan_xml"]
    fusionpbx.check_xml(xml)
    acts = action_pairs(xml)
    first = acts.index(PRIVACY_CANCEL[0])
    assert acts[first:first + 4] == PRIVACY_CANCEL                                          # all four, in this order, together
    assert all(acts.count(a) == 1 for a in PRIVACY_CANCEL)
    assert acts.index(("set", "sip_cid_type=pid")) < first                                  # right after the caller ID and sip_cid_type
    assert first < acts.index(("set", "inherit_codec=true"))
    assert first < acts.index(("set", "photonvox_dial=$1")) < len(acts)
    assert first < xml.index('application="bridge"')                                         # every cancel sits before the bridge
    assert xml.index('data="privacy=no"') < xml.index('application="bridge"') and xml.index('application="privacy"') < xml.index('application="bridge"')
    rows = sorted((d for d in details(b, row["dialplan_uuid"]) if d["dialplan_detail_tag"] == "action"), key=lambda d: d["dialplan_detail_order"])
    pairs = [(d["dialplan_detail_type"], d["dialplan_detail_data"]) for d in rows]
    assert pairs[pairs.index(PRIVACY_CANCEL[0]):][:4] == PRIVACY_CANCEL                     # the rows say the same as the XML


def test_every_phone_systems_emergency_route_cancels_privacy_and_no_other_route_does():
    """December audit VOX-B-6: *67911 hid the caller's number at every phone system without the carrier."""
    for name in ("telnyx-office", "small-office", "app-users", "everything"):
        _plan, plans, b = dialplans(name)
        acts = action_pairs(plans["photonvox.emergency"]["dialplan_xml"])
        first = acts.index(PRIVACY_CANCEL[0])
        assert acts[first:first + 4] == PRIVACY_CANCEL and first < next(i for i, (a, _d) in enumerate(acts) if a == "bridge"), name
        ours = plans["photonvox.emergency"]["dialplan_uuid"]
        assert not any("privacy" in r["dialplan_xml"].lower() for n, r in plans.items() if n != "photonvox.emergency"), name
        assert not any("privacy" in str(d["dialplan_detail_data"]).lower() or d["dialplan_detail_type"] == "privacy"
                       for d in b.rows["v_dialplan_details"] if d["dialplan_uuid"] != ours), name
    _plan, plans, b = dialplans("hickory-shaped")        # adopted and not yet protected: PhotonVox writes no outbound route there at all
    assert not any("privacy" in r["dialplan_xml"].lower() for r in plans.values())


def test_the_read_fails_an_emergency_route_that_would_let_the_number_be_hidden():
    plan, _plans, _b = dialplans("small-office")
    target = fusionpbx.Target("0b5e8c1a-0000-4000-8000-000000000001", "0b5e8c1a-0000-4000-8000-0000000000d0", {g: "gw" for r in plan["outbound_routes"] for g in r.get("gateways", ())})
    assert all(r["ok"] for r in fusionpbx.emergency_read(plan, target))
    next(r for r in plan["outbound_routes"] if r["key"] == "emergency").pop("clear_privacy")
    read = fusionpbx.emergency_read(plan, target)
    assert not any(r["ok"] for r in read) and all("the caller's number can be hidden" in r["got"] for r in read)


def test_the_privacy_application_is_one_the_writer_may_use():
    fusionpbx.check_xml('<extension name="x"><condition><action application="privacy" data="no"/></condition></extension>')
