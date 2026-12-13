"""911 with a 9 (docs/ENGINE.md, "HUEPC: 911 with a 9"): the outside-line prefix is optional on every outbound route, never required, so a site that
sets it changes nothing for the people who dial without it; the emergency read covers the habit forms and refuses a route that takes one; the
engine's own dial plans are read for 911 after a publish; the protections' commands set and clear the prefix and retire a plan once."""
import copy
import random

import pytest

from app import manage
from app.compiler.compile import Context, compile_plan
from app.document.model import PhoneSystem
from app.engine import compare, fusionpbx, takeover
from app.engine.fusionpbx import Target
from tests import takeover_fixture as F
from tests.unit.test_compiler import CTX, routed
from tests.unit.test_document import SAMPLE

GW = {"htc": "0b5e8c1a-0000-4000-8000-0000000000a1", "upstream-b": "0b5e8c1a-0000-4000-8000-0000000000a2"}
TARGET = Target("0b5e8c1a-0000-4000-8000-000000000001", "0b5e8c1a-0000-4000-8000-0000000000d0", GW)


def plan_with(prefix, ctx=CTX):
    """The sample compiled with this outside-line prefix at every site (None: at none)."""
    d = copy.deepcopy(SAMPLE)
    for s in d["sites"].values():
        s.pop("outside_prefix", None)
        if prefix:
            s["outside_prefix"] = prefix
    d["calling"]["international"] = ["44", "1876"]
    d["calling"]["blocking"] = {"allow": [], "block": ["+1212555", "+4420"], "allow_numbers": ["+17245550199"]}
    return compile_plan(PhoneSystem.model_validate(d), ctx)


# ---- the prefix is optional everywhere: nothing a person dials without it changes ----

def candidates():
    """Every shape of number a person might dial, and many that are not: structured families and seeded noise."""
    nanp = ["212", "724", "800", "888", "900", "976", "876", "809", "340", "787", "901", "912", "919", "999", "242", "011", "555", "122"]
    exch = ["555", "976", "123", "224", "911", "988", "311", "711", "411", "211", "000", "199"]
    out = {"911", "933", "988", "711", "311", "411", "211", "511", "611", "811", "900", "100", "102", "701", "*97", "*732", "*870", "+", ""}
    for a in nanp:
        for e in exch:
            line = "0100"
            n = a + e + line
            out |= {n, "1" + n, "+1" + n, n[:-1], n + "0", e + line, "011" + n, "+" + n, "9" + n, "91" + n, "9+1" + n}
    for cc in ("44", "33", "881", "870", "1", "7", "49"):
        out |= {"011" + cc + "1314960000", "+" + cc + "1314960000", "9011" + cc + "1314960000"}
    for p in ("", "8", "9", "99", "98", "89", "1", "91"):
        for n in ("911", "933", "988", "711", "311", "411", "100", "900", "9911", "8911"):
            out.add(p + n)
    rnd = random.Random(911)
    for _ in range(6000):
        out.add("".join(rnd.choice("0123456789") for _ in range(rnd.randint(1, 14))))
    for _ in range(2000):
        out.add(rnd.choice(["9", "99", "91", "9011", "+", "011", "1", ""]) + "".join(rnd.choice("0123456789") for _ in range(rnd.randint(1, 12))))
    return sorted(out)


@pytest.mark.parametrize("prefix", ["9", "8"])
def test_an_outside_line_prefix_changes_how_nothing_dialed_without_it_routes(prefix):
    none, with_prefix = plan_with(None), plan_with(prefix)
    newly = 0
    for digits in candidates():
        before, after = routed(none, digits), routed(with_prefix, digits)
        if not digits.startswith(prefix):
            assert after == before, (digits, before, after)          # no prefix, no change: the same route, the same number sent
        elif before != (None, None):
            assert after == before, (digits, before, after)          # it already routed (a ten-digit number whose area code starts with it)
        elif after != (None, None):
            newly += 1
            assert after == routed(none, digits[1:]), (digits, after)   # a number that went nowhere now goes where the rest of it goes, sending the rest
    assert newly > 40


def test_the_prefix_is_never_required_on_any_route():
    p = plan_with("9")
    for r in p["outbound_routes"]:
        patterns = [c["pattern"] for c in r["categories"]] if r.get("reject") else [r["pattern"]]
        assert all(pat.startswith("^(?:9)?") for pat in patterns), r["key"]        # optional (the ?), at the start, on every route
    assert [routed(p, d) for d in ("3125550123", "13125550123", "+13125550123", "8005550100", "988")] == [
        ("national", "+13125550123")] * 3 + [("toll_free", "+18005550100"), ("service", "988")]


def test_with_the_prefix_the_emergency_forms_and_what_follows_it_route_to_where_the_number_alone_does():
    p = plan_with("9")
    assert [routed(p, d) for d in ("911", "9911", "933", "9933")] == [("emergency", "911"), ("emergency", "911"), ("emergency", "933"), ("emergency", "933")]
    assert routed(p, "93125550123") == ("national", "+13125550123") and routed(p, "913125550123") == ("national", "+13125550123")
    assert routed(p, "9988") == ("service", "988") and routed(p, "99005550100") == ("block:premium", None)
    assert routed(p, "98095550100") == ("block:high_cost_nanp", None) and routed(p, "92125550100")[0] == "block:listed"
    assert routed(p, "9011441314960000")[0] == "international-44" and routed(p, "98005550100") == ("toll_free", "+18005550100")
    assert routed(p, "9411") == (None, None) and routed(p, "99911") == (None, None) and routed(p, "91911") == (None, None)
    # What is still not a route, with or without it: the seven-digit number, 211, 411, 511, 611, 811 (until the document switches them on, 411 on a switch of its own:
    # tests/unit/test_n11.py), the extensions.
    for d in ("5550123", "95550123", "211", "9211", "411", "9411", "511", "611", "811", "100", "9100", "900", "9900"):
        assert routed(p, d) == (None, None), d


# ---- the emergency read: the habit forms ----

def test_the_read_lists_the_declared_forms_only_and_says_nothing_about_a_habit_form_nothing_takes():
    assert [r["number"] for r in fusionpbx.emergency_read(plan_with(None), TARGET)] == ["911", "933"]
    read = fusionpbx.emergency_read(plan_with("9"), TARGET)
    assert [(r["number"], r["ok"]) for r in read] == [("911", True), ("933", True), ("9911", True), ("9933", True)]


def test_a_route_that_takes_a_habit_form_the_site_does_not_declare_fails_the_read():
    p = plan_with(None)
    nat = next(r for r in p["outbound_routes"] if r["key"] == "national")
    nat["pattern"] = r"^(?:8|9)?(?:\+1|1)?(911|933|[2-9]\d{9})$"            # takes 8911, 9933 and the rest, though the emergency route does not
    bad = [(r["number"], r["got"], r["ok"]) for r in fusionpbx.emergency_read(p, TARGET) if not r["ok"]]
    assert bad == [("8911", "route national", False), ("8933", "route national", False), ("9911", "route national", False), ("9933", "route national", False)]
    p = plan_with(None)
    blk = next(r for r in p["outbound_routes"] if r.get("reject"))
    blk["categories"].append({"category": "oops", "pattern": "^9911$"})
    assert [(r["number"], r["got"]) for r in fusionpbx.emergency_read(p, TARGET) if not r["ok"]] == [("9911", "route block oops")]
    # An exception gate lets a number past the block route; the emergency route taking it is no hazard either.
    blk["except"] = "^9911$"
    assert all(r["ok"] for r in fusionpbx.emergency_read(p, TARGET))
    p = plan_with(None)
    em = next(r for r in p["outbound_routes"] if r["key"] == "emergency")
    em["pattern"] = r"^(?:8|9)?(911|933)$"                                    # the emergency route itself takes the habit forms: fine
    assert [r["ok"] for r in fusionpbx.emergency_read(p, TARGET)] == [True, True]


def test_taken_by_follows_the_order_of_the_routes():
    p = plan_with("9")
    routes = p["outbound_routes"]
    assert [fusionpbx.taken_by(routes, d) for d in ("9911", "9988", "99005550100", "93125550123", "98005550100", "9011441314960000", "5550123")] == [
        "emergency", "service", "block premium", "national", "toll_free", "international-44", None]
    assert fusionpbx.taken_by([r for r in routes if r["key"] != "block"], "99005550100") is None      # no route of ours takes premium: a second line


# ---- the engine's own dial plans, read for 911 after a publish ----

D, NAME = "5c0a0000-0000-4000-8000-0000000000d1", "church.example.test"


def row(order, name, xml, enabled=True, domain=D, context=NAME):
    return {"dialplan_name": name, "dialplan_order": order, "dialplan_xml": xml, "dialplan_enabled": enabled, "domain_uuid": domain,
            "dialplan_context": context}


def emergency_xml(gw, pattern=r"^(?:9)?(911|933)$", send="${photonvox_dial}"):
    return (f'<extension name="photonvox.emergency" continue="false"><condition field="${{user_exists}}" expression="false"/>'
            f'<condition field="destination_number" expression="{pattern}"><action application="set" data="photonvox_dial=$1"/>'
            f'<action application="bridge" data="sofia/gateway/{gw}/{send}"/></condition></extension>')


HAND = ('<extension name="Emergency-911" continue=""><condition field="${user_exists}" expression="false"/>'
        '<condition field="destination_number" expression="^9?911$"><action application="bridge" data="sofia/gateway/0b5e8c1a-0000-4000-8000-0000000000b1/911"/></condition></extension>')


def engine(*plans, extensions=("100", "101")):
    rows = {f"v_dialplans:{i}": p for i, p in enumerate(plans)}
    rows.update({f"v_extensions:{e}": {"extension": e, "domain_uuid": D, "enabled": True, "toll_allow": "national:service"} for e in extensions})
    rows["v_extensions:off"] = {"extension": "999", "domain_uuid": D, "enabled": False, "toll_allow": None}
    rows["v_extensions:elsewhere"] = {"extension": "555", "domain_uuid": "other", "enabled": True, "toll_allow": None}
    return rows


def live(rows, prefix="9"):
    return compare.emergency_live(rows, D, NAME, plan_with(prefix), GW)


def test_the_engines_dial_plans_take_911_only_through_the_emergency_route():
    good = row(100, "photonvox.emergency", emergency_xml(GW["htc"]))
    got = live(engine(good))
    assert [(r["number"], r["ok"], r["kind"]) for r in got] == [("911", True, "emergency, live read"), ("933", True, "emergency, live read"),
                                                                   ("9911", True, "emergency, live read"), ("9933", True, "emergency, live read")]
    assert all(r["got"] == "only the emergency route (photonvox.emergency)" for r in got)
    assert [r["number"] for r in compare.emergency_live(engine(good), D, NAME, plan_with(None), GW)] == ["911", "933"]


def test_a_hand_built_dial_plan_ahead_of_it_fails_911_on_a_transfer_and_9911_where_it_takes_them():
    good = row(100, "photonvox.emergency", emergency_xml(GW["htc"]))
    got = live(engine(good, row(5, "Emergency-911", HAND)))
    assert [(r["number"], r["ok"]) for r in got] == [("911", False), ("933", True), ("9911", False), ("9933", True)]
    assert got[0]["got"] == "extension 100, on a transfer: Emergency-911 (order 5): bridge gateway/…/911"
    # off, in another domain, or ordered after the emergency route: no hazard
    for other in (row(5, "Emergency-911", HAND, enabled="false"), row(5, "Emergency-911", HAND, domain="other", context="other.test"),
                  row(150, "Emergency-911", HAND)):
        assert all(r["ok"] for r in live(engine(good, other)))
    # a global dial plan before it does the same
    assert not live(engine(good, row(60, "redial", HAND, domain=None, context="global")))[0]["ok"]
    # an extension's toll classes never change what 911 does: every enabled extension of the domain is read, the disabled and other domains' never
    # a domain with no enabled extension: no caller was read, which is not a pass (review finding): each declared form fails, the habit forms say nothing
    none = live(engine(good, row(5, "Emergency-911", HAND), extensions=()))
    assert [(r["number"], r["ok"]) for r in none] == [("911", False), ("933", False), ("9911", False), ("9933", False)]
    assert all(r["got"] == "no enabled extension in the domain: no caller was read" for r in none)
    assert [r["number"] for r in live(engine(good, extensions=()), None)] == ["911", "933"]


def test_911_to_a_wrong_gateway_or_a_wrong_number_or_nowhere_fails_the_live_read():
    assert not any(r["ok"] for r in live(engine(row(100, "photonvox.emergency", emergency_xml("other-gateway")))))
    wrong = row(100, "photonvox.emergency", emergency_xml(GW["htc"], send="933"))
    assert [r["ok"] for r in live(engine(wrong))] == [False, True, False, True]
    nothing = live(engine())
    assert [r["ok"] for r in nothing] == [False] * 4 and nothing[0]["got"] == "extension 100: no dial plan"
    assert not any(r["ok"] for r in compare.emergency_live(engine(row(100, "photonvox.emergency", emergency_xml(GW["htc"]))), D, NAME, plan_with("9"), {}))


def test_a_habit_form_the_site_does_not_declare_must_reach_no_other_dial_plan():
    good = row(100, "photonvox.emergency", emergency_xml(GW["htc"], pattern=r"^(?:8|9)?(911|933)$"))
    got = live(engine(good), None)                                       # the engine's route takes 8911 and 9911 although the site declares none: fine
    assert [r["number"] for r in got] == ["911", "933"] and all(r["ok"] for r in got)
    hand = row(5, "Eight", HAND.replace("^9?911$", "^8911$"))
    got = live(engine(row(100, "photonvox.emergency", emergency_xml(GW["htc"])), hand), None)
    assert [(r["number"], r["ok"]) for r in got] == [("911", True), ("933", True), ("8911", False)]
    assert got[2]["got"] == "extension 100, on a transfer: Eight (order 5): bridge gateway/…/911"


def gated(order, condition, name="Gated", extra="", continue_="false"):
    """A hand-added dial plan that takes 911 (or 9911) when `condition` (a <condition .../> element's attributes) holds."""
    return row(order, name, f'<extension name="{name}" continue="{continue_}"><condition field="destination_number" expression="^9?911$"/>'
                            f'<condition {condition}><action application="bridge" data="sofia/gateway/0b5e8c1a-0000-4000-8000-0000000000b1/911"/>{extra}</condition></extension>')


def test_a_condition_the_read_cannot_value_counts_as_holding_and_the_failure_says_which():
    """Review finding: an unmodeled field read as empty, so a plan gated on one (a SIP header, a variable set before it) was read as not taking
    the call and the read passed. The emergency read errs toward taking, as fusionpbx.answers() does."""
    good = row(100, "photonvox.emergency", emergency_xml(GW["htc"]))
    header = gated(5, 'field="${sip_h_X-Line}" expression="^church$"')
    got = live(engine(good, header))
    assert [(r["number"], r["ok"]) for r in got] == [("911", False), ("933", True), ("9911", False), ("9933", True)]
    assert got[0]["got"] == ("extension 100: Gated (order 5): bridge gateway/…/911 (read as taking the call, on conditions this read cannot value: "
                             "Gated (order 5): ${sip_h_X-Line})")
    assert [(r["number"], r["ok"]) for r in live(engine(good, header), None)] == [("911", False), ("933", True), ("9911", False)]     # (9911: a habit form)
    # the outbound reading the dry run prints is unchanged: it still says what it can value
    plans = compare._plans(engine(good, header), D, NAME)
    assert compare.takes(plans, "9911", "100", "national", False)[0] == "photonvox.emergency"
    assert compare.takes(plans, "9911", "100", "national", False, assumed=[])[0] == "Gated"
    # a condition on a field it can value is still evaluated, by its value
    assert all(r["ok"] for r in live(engine(good, gated(5, 'field="${toll_allow}" expression="^never$"'))))
    assert not live(engine(good, gated(5, 'field="${toll_allow}" expression="national"')))[0]["ok"]


CALL_FORWARD = ('<extension name="call-forward-all" continue=""><condition field="${forward_all_enabled}" expression="true"/>'
                '<condition field="${call_direction}" expression="^local$" break="on-true"><action application="set" data="x=1" inline="true"/>'
                '<action application="transfer" data="${forward_all_destination} XML ${domain_name}"/></condition></extension>')


def test_a_dial_plan_about_every_number_is_not_read_as_taking_911_on_a_condition_the_model_cannot_value():
    """Found on the copy of live-a (2026-12-12): FusionPBX's standard call-forward-all gates on what was set for the called user and names no number,
    so reading its unmodeled conditions as holding refused every publish, 8911 included. Only a dial plan about this number is read that way."""
    good = row(100, "photonvox.emergency", emergency_xml(GW["htc"]))
    assert all(r["ok"] for r in live(engine(good, row(515, "call-forward-all", CALL_FORWARD))))
    generic = row(5, "Generic", '<extension name="Generic"><condition field="destination_number" expression="^(\\d+)$"/>'
                                '<condition field="${sip_h_X-Line}" expression="x"><action application="bridge" data="sofia/gateway/g/${destination_number}"/>'
                                '</condition></extension>')
    assert all(r["ok"] for r in live(engine(good, generic)))                     # it names no number: it matches 2125550123 as it does 911
    named = row(5, "Named", generic["dialplan_xml"].replace("^(\\d+)$", "^(?:9)?911$"))
    assert not live(engine(good, named))[0]["ok"]
    assert compare._names(__import__("xml.etree.ElementTree", fromlist=["x"]).fromstring('<extension><condition field="destination_number" expression="("/></extension>'), "911") is False


def test_call_direction_is_empty_before_the_dial_plan_that_sets_it_and_unknown_after():
    good = row(100, "photonvox.emergency", emergency_xml(GW["htc"]))
    cond = 'field="${call_direction}" expression="^outbound$"'
    assert all(r["ok"] for r in live(engine(good, gated(10, cond))))                # FreeSWITCH has set nothing yet: it does not take the call
    assert all(r["ok"] for r in live(engine(good, gated(compare.CALL_DIRECTION_ORDER, cond))))
    after = live(engine(good, gated(compare.CALL_DIRECTION_ORDER + 1, cond)))
    assert [r["ok"] for r in after] == [False, True, False, True] and "${call_direction}" in after[0]["got"]
    assert [compare._modeled(f, 30) for f in ("destination_number", "caller_id_number", "${user_exists}", "${toll_allow}", "${call_direction}", "${x}")] == [
        True, True, True, True, False, False]


def test_a_dial_plan_that_continues_but_carries_the_call_is_read_for_911():
    good = row(100, "photonvox.emergency", emergency_xml(GW["htc"]))
    sets_only = row(5, "sets", '<extension name="sets" continue="true"><condition field="destination_number" expression="^9?911$">'
                                 '<action application="set" data="x=1"/></condition></extension>')
    assert all(r["ok"] for r in live(engine(good, sets_only)))
    carries = gated(5, 'field="${sip_h_X-Line}" expression="x"', name="Carries", continue_="true")
    assert not live(engine(good, carries))[0]["ok"]
    assert compare.takes(compare._plans(engine(good, carries), D, NAME), "911", "100", "", False)[0] == "photonvox.emergency"     # `outbound` skips it


# ---- the dry run's words ----

def test_forms_are_compared_one_by_one():
    before = {"911": "A", "9911": "no route (the call fails)", "3125550123": "B"}
    after = {"911": "A", "9911": "photonvox.emergency", "3125550123": "B"}
    d = compare.forms_diff(before, after)
    assert d["forms"] == 3 and d["unchanged"] == {"911": "A", "3125550123": "B"}
    assert d["changed"] == {"9911": {"what": "9 + 911", "now": "no route (the call fails)", "after": "photonvox.emergency"}}
    assert compare.forms_diff({"x": "1"}, {})["changed"]["x"] == {"what": "x", "now": "1", "after": None}          # a form with no name says itself


def test_every_form_listed_is_unique_and_the_emergency_ones_come_first():
    digits = [d for d, _ in compare.FORMS]
    assert len(digits) == len(set(digits)) and digits[:6] == ["911", "933", "9911", "9933", "8911", "8933"]


# ---- the commands ----

def test_the_outside_line_prefix_is_set_or_cleared_on_the_one_site_or_the_one_named():
    draft = {"sites": {"main": {"emergency_location": "main", "outside_prefix": None}}, "users": {}}
    doc, site, was = takeover.with_outside_prefix(draft, "9")
    assert (site, was, doc["sites"]["main"]["outside_prefix"]) == ("main", None, "9") and draft["sites"]["main"]["outside_prefix"] is None
    assert takeover.with_outside_prefix(doc, "none")[0]["sites"]["main"]["outside_prefix"] is None
    two = {"sites": {"a": {"outside_prefix": None}, "b": {"outside_prefix": "8"}}}
    with pytest.raises(takeover.TakeoverError, match="2 sites: name the one with --site <key> \\(a, b\\)"):
        takeover.with_outside_prefix(two, "9")
    assert takeover.with_outside_prefix(two, "none", "b")[1:] == ("b", "8")
    with pytest.raises(takeover.TakeoverError, match="no site 'c'"):
        takeover.with_outside_prefix(two, "9", "c")
    with pytest.raises(takeover.TakeoverError, match="8, 9 or none"):
        takeover.with_outside_prefix(draft, "7")
    with pytest.raises(takeover.TakeoverError, match="0 sites"):
        takeover.with_outside_prefix(None, "9")


def test_the_commands_words_after_the_fixed_ones():
    assert manage.protect_options(["Emergency-911"]) == (["Emergency-911"], None, None, None, None)
    assert manage.protect_options(["--outside-prefix", "9", "A", "B"]) == (["A", "B"], "9", None, None, None)
    assert manage.protect_options(["A", "--outside-prefix=none", "--site", "main"]) == (["A"], "none", "main", None, None)
    assert manage.protect_options(["--site=main", "--outside-prefix", "8"]) == ([], "8", "main", None, None)
    for bad, why in ((["--outside-prefix"], "needs a value"), (["--outside-prefix", "9", "--outside-prefix", "8"], "twice"), (["--delete"], "not an option"),
                     (["--outside-prefix", "7"], "8, 9 or none"), (["--site", "main"], "goes with"), (["--outside-prefix="], "needs a value")):
        with pytest.raises(SystemExit, match=why):
            manage.protect_options(bad)


def hand_built_with_911():
    from tests.unit.test_takeover import with_911
    return with_911()


def adoption_of(export):
    proof = takeover.prove(export, "0b5e8c1a-0000-4000-8000-000000000001", S1_FIXTURE, "htc")
    return proof


S1_FIXTURE = "00000000-0000-4000-8000-0000000000a1"


class PS:
    def __init__(self, adoption, draft):
        self.adoption, self.draft = adoption, draft


def test_naming_a_plan_already_retired_changes_nothing_and_keeps_the_row_as_it_was_when_retired():
    export = hand_built_with_911()
    proof = adoption_of(export)
    ps = PS(proof["adoption"], proof["document"])
    first = takeover.protect_apply(ps, export, ["Emergency-911"])
    assert first == {"protections": True, "retire": ["Emergency-911"]}
    once = ps.adoption
    off = copy.deepcopy(export)                                  # the engine now: the row switched off (what the publish does)
    for r in off["tables"]["v_dialplans"]:
        if r["dialplan_name"] == "Emergency-911":
            r["dialplan_enabled"] = False
    again = takeover.protect_apply(ps, off, ["Emergency-911"])
    assert again == first and ps.adoption == once               # the same adoption: its row is the one from when it was on
    kept = next(r for r in ps.adoption["retired_rows"].values() if r["dialplan_name"] == "Emergency-911")
    assert kept["dialplan_enabled"] is True and len(ps.adoption["retire"]) == 1
    with pytest.raises(takeover.TakeoverError, match="not a hand-built dial plan of this domain: Main Menu"):
        takeover.protect_apply(ps, off, ["Main Menu"])


def test_protect_apply_sets_the_prefix_in_the_draft_and_refuses_one_an_extension_starts_with():
    export = hand_built_with_911()
    proof = adoption_of(export)
    ps = PS(proof["adoption"], proof["document"])
    site = next(iter(ps.draft["sites"]))
    res = takeover.protect_apply(ps, export, [], "9")
    assert res == {"protections": True, "retire": [], "outside_prefix": {"site": site, "was": None, "now": "9"}}
    assert ps.draft["protections"] is True and ps.draft["sites"][site]["outside_prefix"] == "9"
    assert takeover.protect_apply(ps, export, [], "9")["outside_prefix"] == {"site": site, "was": "9", "now": "9"}           # again: the same draft
    res = takeover.protect_apply(ps, export, [], "none")
    assert res["outside_prefix"] == {"site": site, "was": "9", "now": None} and ps.draft["sites"][site]["outside_prefix"] is None
    ext = next(iter(ps.draft["users"]))
    ps.draft["users"][ext]["extension"] = "850"          # a 9 can never start an extension (the document's shape), an 8 can
    before = copy.deepcopy(ps.draft)
    with pytest.raises(takeover.TakeoverError, match="starts an outside call, so no extension may start with it.*nothing changed"):
        takeover.protect_apply(ps, export, [], "8")
    assert ps.draft == before                                     # nothing changed
    assert takeover.protect_apply(ps, export, [], "9")["outside_prefix"]["now"] == "9"
    assert takeover.protect_apply(ps, export, []) == {"protections": True, "retire": []}


def test_a_dial_plan_switched_off_on_the_engine_is_not_retired_as_it_is():
    """Review finding: a row read while switched off (the undo's switch-on not yet run) was kept as the copy a version without protections
    switches back on, so it stayed off and its hash was wrong."""
    export = hand_built_with_911()
    proof = adoption_of(export)
    ps = PS(proof["adoption"], proof["document"])
    off = copy.deepcopy(export)
    for r in off["tables"]["v_dialplans"]:
        if r["dialplan_name"] == "Emergency-911":
            r["dialplan_enabled"] = False
    before = copy.deepcopy(ps.adoption)
    with pytest.raises(takeover.TakeoverError, match="Emergency-911: switched off on the engine and not retired by PhotonVox: switch it on first"):
        takeover.protect_apply(ps, off, ["Emergency-911"])
    assert ps.adoption == before and not ps.draft.get("protections")                       # nothing changed
    for spelled in ("true", "t", True):                                                  # however the engine's column was read
        on = copy.deepcopy(export)
        for r in on["tables"]["v_dialplans"]:
            if r["dialplan_name"] == "Emergency-911":
                r["dialplan_enabled"] = spelled
        assert takeover.protect_apply(PS(copy.deepcopy(proof["adoption"]), copy.deepcopy(proof["document"])), on, ["Emergency-911"])["retire"] == ["Emergency-911"]


def test_a_readoption_carries_the_protections_and_each_prefix_into_the_fresh_document():
    export = hand_built_with_911()
    fresh = adoption_of(export)["document"]
    site = next(iter(fresh["sites"]))
    assert not fresh.get("protections") and fresh["sites"][site].get("outside_prefix") is None            # what the importer finds
    old = {**fresh, "protections": True, "sites": {site: {**fresh["sites"][site], "outside_prefix": "9"}}}
    doc = takeover.with_draft_settings(old, fresh)
    assert doc["protections"] is True and doc["sites"][site]["outside_prefix"] == "9" and fresh["sites"][site].get("outside_prefix") is None
    assert {k: v for k, v in doc.items() if k not in ("protections", "sites")} == {k: v for k, v in fresh.items() if k not in ("protections", "sites")}
    plain = takeover.with_draft_settings(fresh, fresh)                                                     # nothing set: nothing carried
    assert not plain.get("protections") and plain["sites"][site].get("outside_prefix") is None
    assert takeover.with_draft_settings(None, fresh)["sites"] == plain["sites"]
    with pytest.raises(takeover.TakeoverError, match="the draft's site 'gone' sets the outside-line prefix '9'"):
        takeover.with_draft_settings({"sites": {"gone": {"outside_prefix": "9"}}}, fresh)
    ext = next(iter(fresh["users"]))
    clash = copy.deepcopy(fresh)
    clash["users"][ext]["extension"] = "850"
    with pytest.raises(takeover.TakeoverError, match="starts an outside call, so no extension may start with it.*nothing changed"):
        takeover.with_draft_settings({"sites": {site: {"outside_prefix": "8"}}}, clash)


def test_what_a_publish_would_write_is_the_build_over_the_engines_rows_and_what_it_deletes():
    from app.engine import live911
    plan = plan_with("9")
    built, gone = live911.written(plan, TARGET, [])
    assert gone == set() and any(r["dialplan_name"] == "photonvox.emergency" for r in built.rows["v_dialplans"])
    old = {"table": "v_dialplans", "uuid": "0b5e8c1a-0000-4000-8000-0000000000ff", "hash": "x"}
    kept = {"table": "v_dialplans", "uuid": built.rows["v_dialplans"][0]["dialplan_uuid"], "hash": "y"}
    assert live911.written(plan, TARGET, [old, kept])[1] == {("v_dialplans", old["uuid"])}


def test_the_rows_after_a_write_are_the_engines_with_the_build_over_them(monkeypatch):
    """`live911.read` with `after`: the build's rows win column by column, the deleted rows are gone, the rest of the engine's rows stay."""
    from app.engine import live911, takeover as tk
    plan = plan_with("9")
    built, _gone = live911.written(plan, TARGET, [])
    emergency = next(r for r in built.rows["v_dialplans"] if r["dialplan_name"] == "photonvox.emergency")
    engine_rows = {"tables": {"v_dialplans": [
        {**emergency, "dialplan_enabled": False, "dialplan_xml": "old"},                     # the build's row of the same id: replaced
        {**HAND_ROW, "dialplan_name": "Emergency-911"},                                       # a hand-built one: stays
        {**HAND_ROW, "dialplan_uuid": "gone", "dialplan_name": "Deleted by the write"}], "v_extensions": []}}
    seen = {}

    class Conn:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    class Eng:
        def connect(self):
            return Conn()
    monkeypatch.setattr(tk, "read_domain", lambda conn, domain: engine_rows)
    monkeypatch.setattr(compare, "emergency_live", lambda rows, d, n, p, g: seen.update(rows=rows, d=d, n=n) or ["result"])
    assert live911.read(Eng(), plan, TARGET, (built, {("v_dialplans", "gone")})) == ["result"]
    names = {r["dialplan_name"] for k, r in seen["rows"].items() if k.startswith("v_dialplans:")}
    assert "Emergency-911" in names and "Deleted by the write" not in names and seen["rows"][f"v_dialplans:{emergency['dialplan_uuid']}"]["dialplan_xml"] == emergency["dialplan_xml"]
    assert seen["rows"][f"v_dialplans:{emergency['dialplan_uuid']}"]["dialplan_enabled"] == emergency["dialplan_enabled"] and seen["d"] == TARGET.domain_uuid
    live911.read(Eng(), plan, TARGET)                                                           # now: the engine's rows as they are
    assert "Deleted by the write" in {r["dialplan_name"] for k, r in seen["rows"].items() if k.startswith("v_dialplans:")}


HAND_ROW = {"dialplan_uuid": "0b5e8c1a-0000-4000-8000-0000000000aa", "domain_uuid": D, "dialplan_context": NAME, "dialplan_name": "x", "dialplan_order": 5,
            "dialplan_xml": HAND, "dialplan_enabled": True}


def test_the_rows_a_publish_would_write_are_named_one_by_one():
    export = hand_built_with_911()
    proof = adoption_of(export)
    a = proof["adoption"]
    doc = {**proof["document"], "protections": True}
    pdoc = PhoneSystem.model_validate(doc)
    site = next(iter(doc["sites"]))
    ctx = Context(domain=F.DOMAIN, timezones={site: "America/New_York"}, upstreams={"national": ["htc"]}, emergency_gateway="htc",
                  assigned_numbers=set(pdoc.numbers), adopted=True, validated_locations={site: {doc["sites"][site]["emergency_location"]}})
    tgt = fusionpbx.Target("0b5e8c1a-0000-4000-8000-000000000001", F.D, {"htc": F.GATEWAY},
                           adoption=fusionpbx.Adoption(a["objects"], a["rows"], a["ids"], a["meanings"], fresh=a["fresh"]))
    b = fusionpbx.build(compile_plan(pdoc, ctx), tgt)
    live_rows = compare.live_rows(export)
    diff = compare.rows_diff(b, live_rows)
    lines = takeover._would_write(b, diff)
    assert lines and all({"table", "kind", "what", "columns"} <= set(x) for x in lines)
    assert lines == sorted(lines, key=lambda x: (x["table"], x["what"], x["kind"]))
    assert any(x["table"] == "v_dialplans" and x["what"] == "photonvox.emergency" and x["kind"] == "new row" for x in lines)
    assert any(x["table"] == "v_dialplan_details" and x["what"].startswith("photonvox.emergency: condition") for x in lines)
    # a changed detail shows its data now and as built; a changed row of another table is named by its id
    live_rows = {k: ({**r, "dialplan_detail_data": "^old$"} if r.get("dialplan_detail_data") == "^(?:9)?(911|933)$" else r) for k, r in live_rows.items()}
    changed = [x for x in takeover._would_write(b, compare.rows_diff(b, live_rows)) if x["kind"] == "changed"]
    assert changed == [] or all("data" in x for x in changed if x["table"] == "v_dialplan_details")
    fake = [{"table": "v_extensions", "id": b.rows["v_extensions"][0]["extension_uuid"], "kind": "changed", "columns": ["toll_allow"]}]
    assert takeover._would_write(b, fake) == [{"table": "v_extensions", "kind": "changed", "what": b.rows["v_extensions"][0]["extension_uuid"],
                                              "columns": ["toll_allow"]}]
    pat = next(r for r in b.rows["v_dialplan_details"] if r["dialplan_detail_type"] == "destination_number" and "911" in r["dialplan_detail_data"])
    old = {"table": "v_dialplan_details", "id": pat["dialplan_detail_uuid"], "kind": "changed", "columns": ["dialplan_detail_data"],
           "values": {"dialplan_detail_data": {"live": "^old$", "build": pat["dialplan_detail_data"]}}}
    assert takeover._would_write(b, [old])[0]["data"] == {"live": "^old$", "build": pat["dialplan_detail_data"]}
