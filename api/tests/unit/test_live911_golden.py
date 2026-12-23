"""The read of the engine's own dial plans for 911 (app/engine/compare.py `emergency_live`) on every kind of phone system PhotonVox builds (December audit
VOX-B-15): the golden systems, on an engine with all of FusionPBX's standard dial plans of a domain switched on and the global ones a call meets, are found
good, so making the read refuse (LIVE_911_CHECK=block) refuses none of them; and one rule added by hand ahead of the emergency route is found on each.
Rows are evaluated here, in memory: nothing is ever dialed."""
from __future__ import annotations

import json

import pytest

from app.compiler.compile import compile_plan
from app.engine import compare, defaults, fusionpbx
from tests import golden_cases as g

BUILT = [n for n in g.CASES if n != "hickory-shaped"]        # (that one keeps its hand-built 911 until it is protected: tests/api/test_takeover.py)
FORMS = ["911", "933", "8911", "8933", "9911", "9933"]
# FusionPBX's global dial plans a domain's calls meet, in the shape FusionPBX ships them (not a copy of the live engine's): the ones that set
# something and go on, and the ones that transfer a call within the domain.
GLOBAL = {
    "user_exists": (10, '<condition field="destination_number" expression="^(.*)$"><action application="set" data="user_exists=${user_exists id $1 ${domain_name}}" inline="true"/></condition>', True),
    "caller-details": (15, '<condition field="${caller_destination}" expression="^$" break="never"><action application="set" data="caller_destination=${destination_number}" inline="true"/></condition>'
                           '<condition field="${caller_id_name}" expression="^(.*)$" break="never"><action application="set" data="x=$1"/></condition>', True),
    "call-direction": (22, '<condition field="${call_direction}" expression="^(inbound|outbound|local)$" break="never"><anti-action application="export" data="call_direction=local" inline="true"/></condition>', True),
    "redial": (60, '<condition field="destination_number" expression="^(redial|\\*870)$" break="on-true"><action application="transfer" data="${hash(select/${domain_name}-last_dial/${caller_id_number})}"/></condition>'
                   '<condition break="never"><action application="hash" data="insert/${domain_name}-last_dial/${caller_id_number}/${destination_number}"/></condition>', True),
    "call_privacy": (270, '<condition field="destination_number" expression="^\\*67(\\d+)$"><action application="set" data="privacy=yes"/><action application="transfer" data="$1 XML ${context}"/></condition>', False),
    "is_transfer": (330, '<condition field="destination_number" expression="^att_xfer$"><action application="transfer" data="x"/></condition>', False),
    "call-forward-all": (515, '<condition field="${user_exists}" expression="true"/><condition field="${forward_all_enabled}" expression="true"/>'
                              '<condition field="${call_direction}" expression="^local$" break="on-true"><action application="transfer" data="${forward_all_destination} XML ${domain_name}"/></condition>', False),
    "local_extension": (890, '<condition field="${user_exists}" expression="true"><action application="bridge" data="${dial_string}"/></condition>', False),
}


def engine(name, plan, **more):
    """The golden system's rows as they stand on an engine: every standard dial plan of the domain there and switched on, the global ones, and `more`."""
    rows = {f"{t}:{r[fusionpbx.KEYS[t]]}": r for t, rs in json.loads(g.path(name, "rows").read_text())["rows"].items() for r in rs}
    standard = defaults.build(defaults.contract_for("5.5.12"), g.DOMAIN_UUID, plan["domain"]).dialplans
    assert len(standard) == 32
    rows.update({f"v_dialplans:{d['dialplan_uuid']}": {**d, "dialplan_enabled": True} for d in standard})
    rows.update({f"v_dialplans:{n}": {"dialplan_name": n, "dialplan_order": order, "dialplan_enabled": "true", "domain_uuid": None, "dialplan_context": "global",
                                      "dialplan_xml": f'<extension name="{n}" continue="{"true" if goes_on else "false"}">{xml}</extension>'}
                 for n, (order, xml, goes_on) in GLOBAL.items()})
    return {**rows, **more}


def read(name, plan, **more):
    gateways = g.TELNYX_GATEWAYS if name in ("telnyx-office", "second-way-office") else g.GATEWAYS
    return compare.emergency_live(engine(name, plan, **more), g.DOMAIN_UUID, plan["domain"], plan, gateways)


@pytest.mark.parametrize("name", BUILT)
def test_a_good_phone_system_is_found_good_on_an_engine_with_everything_fusionpbx_adds(name):
    plan = json.loads(g.path(name, "plan").read_text())
    assert [(r["number"], r["ok"], r["got"]) for r in read(name, plan)] == [(n, True, "only the emergency route (photonvox.emergency)") for n in FORMS]


@pytest.mark.parametrize("prefix", ["8", "9"])
def test_so_is_one_whose_people_dial_a_digit_for_an_outside_line(prefix):
    from app.document.model import PhoneSystem
    d = g._doc("small-office")
    for s in d["sites"].values():
        s["outside_prefix"] = prefix
    plan = compile_plan(PhoneSystem.model_validate(d), g.CTX)
    b = fusionpbx.build(plan, fusionpbx.Target(g.PS, g.DOMAIN_UUID, g.GATEWAYS))
    rows = {**{k: r for k, r in engine("small-office", plan).items() if not str(r.get("dialplan_name", "")).startswith("photonvox")}, **compare.as_rows(b)}
    assert all(r["ok"] for r in compare.emergency_live(rows, g.DOMAIN_UUID, plan["domain"], plan, g.GATEWAYS))


@pytest.mark.parametrize("name", BUILT)
def test_a_rule_added_by_hand_ahead_of_the_emergency_route_is_found_on_each(name):
    plan = json.loads(g.path(name, "plan").read_text())
    hand = {"dialplan_name": "Night 911", "dialplan_order": 50, "dialplan_enabled": True, "domain_uuid": g.DOMAIN_UUID, "dialplan_context": plan["domain"],
            "dialplan_xml": '<extension name="Night 911"><condition field="destination_number" expression="^9?911$"><action application="transfer" data="100 XML x"/></condition></extension>'}
    bad = [r for r in read(name, plan, **{"v_dialplans:hand": hand}) if not r["ok"]]
    assert [r["number"] for r in bad] == ["911", "9911"] and "Night 911 (order 50): transfer 100" in bad[0]["got"]
    assert all(r["ok"] for r in read(name, plan, **{"v_dialplans:hand": {**hand, "dialplan_order": 150}}))              # behind it: no harm
