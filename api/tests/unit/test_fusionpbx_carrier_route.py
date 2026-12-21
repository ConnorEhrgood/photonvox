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
