"""FusionPBX's standard features added to a domain that lacks them (app/engine/features.py), the pure parts: what a domain lacks, which dial
plan would answer which number, and the conflicts with what the domain does now (read from its rows, never dialed). The guarded write and its
undo against a database: tests/api/test_engine_features.py; against the restored copy of the live engine: engine/scratch/huepc_proof.py."""
import pytest

from app.engine import defaults, features
from app.engine.fusionpbx import OUTBOUND_APP

D, NAME = "0b5e8c1a-0000-4000-8000-0000000000e1", "hue.example.test"
RECORDINGS = "430737df-5385-42d1-b933-22600d3fb79e"


@pytest.fixture(scope="module")
def contract():
    return defaults.contract_for("5.5.12")


def dp(n, name, order, xml, app=None, number=None, enabled=True, context=NAME):
    return {"dialplan_uuid": f"0b5e8c1a-0000-4000-8000-0000000001{n:02d}", "domain_uuid": D, "app_uuid": app, "dialplan_name": name,
            "dialplan_context": context, "dialplan_number": number, "dialplan_order": str(order), "dialplan_enabled": enabled, "dialplan_xml": xml}


ROUTE_911 = ('<extension name="emergency" continue="false"><condition field="${user_exists}" expression="false"/>'
             '<condition field="destination_number" expression="^(911|933)$"><action application="bridge" data="sofia/gateway/x/$1"/></condition></extension>')
EARLY_911 = ('<extension name="Emergency-911" continue=""><condition field="${user_exists}" expression="false"/>'
             '<condition field="destination_number" expression="^9?911$"><action application="bridge" data="sofia/gateway/x/911"/></condition></extension>')


def domain(**over):
    """A hand-built domain like HUEPC: an early hand-built 911 route (before FusionPBX's user_exists: never taken), PhotonVox's emergency
    route, a menu, FusionPBX's recordings, two extensions."""
    rows = {"v_dialplans": [dp(1, "Emergency-911", 5, EARLY_911, OUTBOUND_APP), dp(2, "photonvox.emergency", 100, ROUTE_911, OUTBOUND_APP),
                            dp(3, "Main Menu", 101, '<extension name="m"><condition field="destination_number" expression="^900$">'
                                                    '<action application="ivr" data="x"/></condition></extension>', number="900"),
                            dp(4, "recordings", 400, "<extension/>", RECORDINGS, number="*732"),
                            dp(5, "7245550100", 100, "<extension/>", number="7245550100", context="public")],
            "v_extensions": [{"extension_uuid": "0b5e8c1a-0000-4000-8000-000000000201", "domain_uuid": D, "extension": "100", "number_alias": None},
                             {"extension_uuid": "0b5e8c1a-0000-4000-8000-000000000202", "domain_uuid": D, "extension": "101", "number_alias": "4101"}],
            "v_ivr_menus": [{"ivr_menu_uuid": "x", "ivr_menu_extension": "900"}, {"ivr_menu_uuid": "y", "ivr_menu_extension": None}],
            "v_ring_groups": [{"ring_group_uuid": "g", "ring_group_extension": "group-a"}, {"ring_group_uuid": "h", "ring_group_extension": ""}]}
    rows.update(over)
    return rows


def test_a_domain_lacks_the_standard_dial_plans_of_apps_it_has_none_of_and_never_the_excluded(contract):
    todo = features.lacking(contract, domain()["v_dialplans"])
    names = {d["row"]["dialplan_name"] for d in todo["dialplans"]}
    assert len(names) == 22 and "recordings" not in names and todo["counts"] == {"dialplans": 22, "details": 178}
    assert not names & {n for n, _k, _w in defaults.EXCLUDED.values()}
    assert features.ours(contract, D, domain()["v_dialplans"]) == []
    rows = defaults.build(todo, D, NAME)
    assert len(features.ours(contract, D, rows.dialplans)) == 22                        # under PhotonVox's ids, derived from the domain and the app
    every = features.lacking(contract, domain()["v_dialplans"] + rows.dialplans)
    assert every["dialplans"] == []


def test_which_dial_plan_answers_which_number():
    x = '<extension name="e" continue="{c}"><condition field="destination_number" expression="^\\*(925)$"><action application="lua"/></condition></extension>'
    assert features.answers(x.format(c=""), "*925") and not features.answers(x.format(c=""), "*9250")
    assert not features.answers(x.format(c="true"), "*925") and not features.answers(x.format(c="1"), "*925")      # it continues: takes nothing
    assert not features.answers('<extension name="v"><condition field="${x}" expression="y"/></extension>', "*925")   # no destination: nothing
    either = ('<extension name="p"><condition field="destination_number" expression="^\\*11$" break="on-true"/>'
              '<condition field="destination_number" expression="^\\*12$"/></extension>')
    assert features.answers(either, "*12") and not features.answers(either, "*11")       # the last must hold
    only_true = ('<extension name="p"><condition field="destination_number" expression="^\\*11$" break="on-true"/>'
                 '<condition field="destination_number" expression="^\\*13$" break="never"/></extension>')
    assert features.answers(only_true, "*11") and features.answers(only_true, "*13") and not features.answers(only_true, "*14")
    assert features.answers('<extension name="e"><condition field="destination_number"/></extension>', "anything")


def test_the_numbers_a_domain_answers_now():
    assert features.numbers(domain(), NAME) == {"100": "extension 100", "101": "extension 101", "4101": "extension 101 (its alias)",
                                                "900": "dial plan Main Menu", "*732": "dial plan recordings", "group-a": "a ring group"}


def test_adding_the_standard_features_to_a_domain_like_huepc_conflicts_with_nothing(contract):
    rows = defaults.build(features.lacking(contract, domain()["v_dialplans"]), D, NAME)
    assert features.conflicts(rows, domain(), NAME) == []
    before = features.before_routes(rows, domain(), NAME)
    assert before == ["domain-variables (order 20) runs before photonvox.emergency", "speed_dial (order 70) runs before photonvox.emergency",
                      "default_caller_id (order 80) runs before photonvox.emergency", "user_hold_music (order 80) runs before photonvox.emergency",
                      "default_hold_music (order 82) runs before photonvox.emergency"]
    assert features.before_routes(rows, domain(v_dialplans=[]), NAME) == []


def test_a_feature_code_or_number_already_answered_is_a_conflict(contract):
    taken = domain(v_dialplans=domain()["v_dialplans"] + [dp(6, "hand code", 300, "<extension/>", number="*925")],
                   v_extensions=domain()["v_extensions"] + [{"extension_uuid": "0b5e8c1a-0000-4000-8000-000000000203", "domain_uuid": D,
                                                             "extension": "5901", "number_alias": "*5901"}])
    rows = defaults.build(features.lacking(contract, taken["v_dialplans"]), D, NAME)
    assert features.conflicts(rows, taken, NAME) == ["valet_park would answer *5901, which is extension 5901 (its alias)'s",
                                                     "wake-up would answer *925, which is dial plan hand code's"]
    # valet_park_out (5901-5999 without a star) is added off, as FusionPBX adds it: it answers nothing, so extension 5901 is no conflict.


def test_a_new_dial_plan_that_would_take_a_call_out_first_is_a_conflict(contract):
    rows = defaults.build(features.lacking(contract, domain()["v_dialplans"]), D, NAME)
    rows.dialplans.append(dp(7, "takes 911", 50, '<extension name="t"><condition field="destination_number" expression="^911$">'
                                                 '<action application="hangup" data="X"/></condition></extension>'))
    found = features.conflicts(rows, domain(), NAME, probes=("911", "933"))
    assert found == ["a call to 911 from 100 would go to takes 911 (order 50): hangup X instead of photonvox.emergency (order 100): bridge sofia/gateway/x/911",
                     "a call to 911 from 101 would go to takes 911 (order 50): hangup X instead of photonvox.emergency (order 100): bridge sofia/gateway/x/911"]
    rows.dialplans[-1]["dialplan_enabled"] = False                                      # off: it takes nothing
    assert features.conflicts(rows, domain(), NAME, probes=("911", "933")) == []
