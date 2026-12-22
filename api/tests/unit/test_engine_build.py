"""The FusionPBX builder (app/engine/fusionpbx.py): scoping, stable ids, and the rows and dial plans that run each part of the plan, checked
against what FusionPBX's own pages wrote on staging (docs/SPIKES.md §1). The same rows are proven by calls on staging (engine/staging)."""
import copy
import re
import xml.etree.ElementTree as ET

import pytest

from app.engine import fusionpbx
from app.engine.fusionpbx import Secret, Target, _before
from tests.unit.test_compiler import plan
from tests.unit.test_document import SAMPLE

PS = "0b5e8c1a-0000-4000-8000-000000000001"
DOMAIN = "0b5e8c1a-0000-4000-8000-0000000000d0"
GW = {"htc": "0b5e8c1a-0000-4000-8000-0000000000a1", "upstream-b": "0b5e8c1a-0000-4000-8000-0000000000a2"}
TARGET = Target(PS, DOMAIN, GW)


def built(d=None):
    return fusionpbx.build(plan(d), TARGET)


def rows(b, table, **match):
    return [r for r in b.rows[table] if all(r.get(k) == v for k, v in match.items())]


def dp(b, name):
    return rows(b, "v_dialplans", dialplan_name=name)[0]


def test_every_row_is_in_the_phone_systems_domain():
    b = built()
    assert all(r["domain_uuid"] == DOMAIN for t in fusionpbx.TABLES for r in b.rows[t])


def test_ids_are_stable_per_phone_system_and_differ_between_phone_systems():
    assert built().manifest() == built().manifest()
    other = fusionpbx.build(plan(), Target("0b5e8c1a-0000-4000-8000-000000000002", DOMAIN, GW))
    assert {m["uuid"] for m in other.manifest()}.isdisjoint({m["uuid"] for m in built().manifest()})


def test_every_dial_plan_is_well_formed_xml_carrying_its_own_id():
    for r in built().rows["v_dialplans"]:
        root = ET.fromstring(r["dialplan_xml"])
        assert root.get("uuid") == r["dialplan_uuid"] and root.get("name") == r["dialplan_name"]


def test_secrets_are_left_to_the_writer_and_kept_out_of_the_manifest():
    b = built()
    ext = rows(b, "v_extensions", extension="100")[0]
    assert isinstance(ext["password"], Secret) and ext["password"] == "sip"
    assert isinstance(rows(b, "v_voicemails", voicemail_id="100")[0]["voicemail_password"], Secret)
    assert b.secrets[("v_extensions", ext["extension_uuid"])] == "password"
    changed = fusionpbx.build(plan(), TARGET)
    changed.rows["v_extensions"][0]["password"] = Secret("pin")       # a different secret kind does not change the hash
    assert changed.manifest() == b.manifest()


# ---- extensions and voicemail ----

def test_an_extension_row_carries_its_caller_ids_and_call_classes_in_fusionpbx_form():
    ext = rows(built(), "v_extensions", extension="102")[0]
    assert ext["outbound_caller_id_number"] == "+17245550123" and ext["emergency_caller_id_number"] == "+17245550100"
    assert ext["toll_allow"] == "international:national:service:toll_free"          # colons, as FusionPBX's page stores them
    assert ext["user_context"] == ext["accountcode"] == "k3x9q2.sip.photoninfra.xyz"
    assert ext["forward_user_not_registered_enabled"] is False and ext["forward_user_not_registered_destination"] is None


def test_unreachable_none_forwards_to_the_hang_up_dial_plan():
    b = built()
    ext = rows(b, "v_extensions", extension="200")[0]
    assert ext["forward_user_not_registered_enabled"] is True and ext["forward_user_not_registered_destination"] == fusionpbx.HANGUP
    assert 'expression="^photonvox-hangup$"' in dp(b, fusionpbx.HANGUP)["dialplan_xml"]


def test_every_user_and_shared_box_has_a_voicemail_box_and_shared_boxes_are_numbered_from_9901():
    b = built()
    assert sorted(r["voicemail_id"] for r in b.rows["v_voicemails"]) == ["100", "101", "102", "200", "9901"]
    general = rows(b, "v_voicemails", voicemail_id="9901")[0]
    assert general["voicemail_mail_to"] == "office@example.com" and general["voicemail_file"] == "attach"
    assert rows(b, "v_voicemails", voicemail_id="101")[0]["voicemail_file"] is None          # no email: nothing to attach to


# ---- outbound routes ----

def test_routes_are_ordered_emergency_block_then_classes_within_fusionpbxs_range():
    b = built()
    order = {r["dialplan_name"]: r["dialplan_order"] for r in b.rows["v_dialplans"] if r["dialplan_name"].startswith("photonvox.")}
    names = [n for n in sorted(order, key=order.get) if n.split(".")[1] in ("emergency", "block", "service", "national", "toll_free")
             or n.startswith("photonvox.international")]
    assert names[:5] == ["photonvox.emergency", "photonvox.block", "photonvox.service", "photonvox.national", "photonvox.toll_free"]
    assert all(100 <= order[n] <= 300 for n in names) and order["photonvox.international-44"] > order["photonvox.toll_free"]


def test_call_classes_are_matched_anchored():
    xml = dp(built(), "photonvox.national")["dialplan_xml"]
    cls = re.search(r'field="\$\{toll_allow\}" expression="([^"]+)"', xml).group(1)
    assert cls == "(^|:)national(:|$)"
    assert re.search(cls, "international:national:service") and re.search(cls, "national")
    assert not re.search(cls, "international:service") and not re.search(cls, "international-44")


def test_the_emergency_route_needs_no_class_shows_the_emergency_caller_id_and_uses_the_emergency_gateway():
    xml = dp(built(), "photonvox.emergency")["dialplan_xml"]
    assert "toll_allow" not in xml
    assert "effective_caller_id_number=${emergency_caller_id_number}" in xml
    assert f"sofia/gateway/{GW['htc']}/${{photonvox_dial}}" in xml and GW["upstream-b"] not in xml


def test_a_route_bridges_through_each_upstream_in_order():
    xml = dp(built(), "photonvox.international-44")["dialplan_xml"]
    assert xml.index(f"sofia/gateway/{GW['upstream-b']}/") < xml.index(f"sofia/gateway/{GW['htc']}/")
    assert "effective_caller_id_number=${outbound_caller_id_number}" in xml


def test_routes_inbound_numbers_and_hours_have_detail_rows_for_fusionpbxs_editor_others_do_not():
    b = built()
    with_details = {r["dialplan_uuid"] for r in b.rows["v_dialplan_details"]}
    names = {r["dialplan_name"] for r in b.rows["v_dialplans"] if r["dialplan_uuid"] in with_details}
    assert "photonvox.national" in names and "+17245550123" in names and "photonvox.hours.number-17245550100" in names
    assert not names & {"photonvox.block", "photonvox.group.office", "photonvox.menu.main", fusionpbx.HANGUP, "call_direction-outbound"}


def test_one_call_direction_dial_plan_per_domain():
    assert len(rows(built(), "v_dialplans", dialplan_name="call_direction-outbound")) == 1


# ---- the block route ----

def test_the_block_route_rejects_by_category_and_records_it():
    xml = dp(built(), "photonvox.block")["dialplan_xml"]
    root = ET.fromstring(xml)
    conds = root.findall("condition")
    assert [c.find("action").get("data") for c in conds] == [f"photonvox_blocked={c}" for c in ("premium", "high_cost_nanp", "satellite", "international")]
    assert all(c.get("break") == "on-true" and c.findall("action")[-1].get("data") == "CALL_REJECTED" for c in conds)


def test_numbers_let_through_are_a_gate_before_the_categories():
    d = copy.deepcopy(SAMPLE)
    d["calling"]["blocking"] = {"allow_numbers": ["+1876555"]}
    first = ET.fromstring(dp(built(d), "photonvox.block")["dialplan_xml"]).find("condition")
    gate = first.get("expression")
    assert first.get("break") is None and not first.findall("action")
    assert re.match(gate, "18765550100") is None and re.match(gate, "18765560100") and re.match(gate, "98765550100") is None


# ---- inbound numbers, groups, menus, hours ----

@pytest.mark.parametrize("form", ["+17245550123", "17245550123", "7245550123"])
def test_an_inbound_number_matches_every_form_a_carrier_may_send(form):
    b = built()
    dest = rows(b, "v_destinations", destination_number="7245550123")[0]
    assert re.match(dest["destination_number_regex"], form)
    assert dest["destination_prefix"] == "1" and dest["dialplan_uuid"] == dp(b, "+17245550123")["dialplan_uuid"]
    assert f"dialplan.public.{form}" in b.cache
    assert dest["destination_actions"] == [{"destination_app": "transfer", "destination_data": "102 XML k3x9q2.sip.photoninfra.xyz"}]


def test_an_inbound_dial_plan_sets_the_domain_before_transferring():
    root = ET.fromstring(dp(built(), "+17245550110")["dialplan_xml"])
    acts = [(a.get("application"), a.get("data")) for a in root.iter("action")]
    assert acts[1] == ("set", f"domain_uuid={DOMAIN}") and acts[-1] == ("transfer", "group-annex XML k3x9q2.sip.photoninfra.xyz")


def test_ring_groups_carry_their_members_strategy_and_next_step():
    b = built()
    annex = rows(b, "v_ring_groups", ring_group_name="annex")[0]
    assert (annex["ring_group_strategy"], annex["ring_group_call_timeout"]) == ("sequence", 20)
    assert (annex["ring_group_timeout_app"], annex["ring_group_timeout_data"]) == ("transfer", "*99200 XML k3x9q2.sip.photoninfra.xyz")
    assert [r["destination_number"] for r in rows(b, "v_ring_group_destinations", ring_group_uuid=annex["ring_group_uuid"])] == ["200"]
    office = rows(b, "v_ring_groups", ring_group_name="office")[0]
    assert office["ring_group_timeout_data"] == "*999901 XML k3x9q2.sip.photoninfra.xyz"


def test_one_after_another_each_phone_rings_for_the_time():
    d = copy.deepcopy(SAMPLE)
    d["groups"]["office"].update(strategy="sequence", ring_seconds=15)
    b = built(d)
    office = rows(b, "v_ring_groups", ring_group_name="office")[0]
    members = rows(b, "v_ring_group_destinations", ring_group_uuid=office["ring_group_uuid"])
    assert len(members) > 1 and {m["destination_timeout"] for m in members} == {15}
    assert office["ring_group_call_timeout"] == 15 * len(members)          # at 15 the second phone would never ring
    d["groups"]["office"]["strategy"] = "simultaneous"
    assert rows(built(d), "v_ring_groups", ring_group_name="office")[0]["ring_group_call_timeout"] == 15


def test_a_group_with_no_next_step_hangs_up():
    d = copy.deepcopy(SAMPLE)
    d["groups"]["office"].pop("then")
    office = rows(built(d), "v_ring_groups", ring_group_name="office")[0]
    assert (office["ring_group_timeout_app"], office["ring_group_timeout_data"]) == ("hangup", "NORMAL_CLEARING")


def test_a_menu_has_its_options_and_timeout_and_its_cache_entry():
    b = built()
    menu = rows(b, "v_ivr_menus", ivr_menu_name="main")[0]
    opts = {o["ivr_menu_option_digits"]: o["ivr_menu_option_param"] for o in b.rows["v_ivr_menu_options"]}
    assert opts == {"1": "transfer group-office XML k3x9q2.sip.photoninfra.xyz", "2": "transfer 102 XML k3x9q2.sip.photoninfra.xyz"}
    assert (menu["ivr_menu_exit_app"], menu["ivr_menu_exit_data"]) == ("transfer", "group-office XML k3x9q2.sip.photoninfra.xyz")
    assert f"configuration.ivr.conf.{menu['ivr_menu_uuid']}" in b.cache
    assert f'ivr" data="{menu["ivr_menu_uuid"]}"' in dp(b, "photonvox.menu.main")["dialplan_xml"]


def test_hours_set_the_sites_time_zone_first_close_on_holidays_and_open_on_each_span():
    root = ET.fromstring(dp(built(), "photonvox.hours.number-17245550100")["dialplan_xml"])
    conds = root.findall("condition")
    first = conds[0].find("action")
    assert (first.get("data"), first.get("inline")) == ("timezone=America/New_York", "true")
    holidays = [c for c in conds if c.get("mon")]
    assert len(holidays) == 11 and all(c.find("action").get("data").startswith("*999901 ") for c in holidays)
    spans = [(c.get("wday"), c.get("time-of-day")) for c in conds if c.get("wday") and not c.get("mon")]
    assert ("6", "08:00-11:59:59") in spans and ("6", "13:00-16:59:59") in spans and len(spans) == 6
    assert conds[-1].get("field") == "destination_number" and conds[-1].find("action").get("data").startswith("*999901 ")


def test_hours_without_holidays_have_no_holiday_conditions():
    d = copy.deepcopy(SAMPLE)
    d["hours"]["office"]["holidays"] = "none"
    root = ET.fromstring(dp(built(d), "photonvox.hours.number-17245550100")["dialplan_xml"])
    assert not [c for c in root.findall("condition") if c.get("mon")]


@pytest.mark.parametrize("end,expected", [("17:00", "16:59:59"), ("24:00", "23:59:59"), ("08:30", "08:29:59"), ("00:01", "00:00:59")])
def test_a_span_ends_one_second_before_its_end(end, expected):
    assert _before(end) == expected


# ---- features and the cache ----

def test_eavesdrop_and_intercept_are_switched_off_unless_the_document_says_so():
    assert set(built().features.values()) == {False} and len(built().features) == 3
    d = copy.deepcopy(SAMPLE)
    d["features"] = {"eavesdrop": True}
    f = built(d).features
    assert f[fusionpbx.FEATURE_APPS["eavesdrop"][0]] is True and f[fusionpbx.FEATURE_APPS["intercept"][0]] is False


def test_the_cache_list_covers_the_domain_its_users_and_is_sorted_without_repeats():
    c = built().cache
    assert "dialplan.k3x9q2.sip.photoninfra.xyz" in c and "directory.100@k3x9q2.sip.photoninfra.xyz" in c
    assert c == sorted(set(c))


# ---- the post-publish check's parts ----

def test_the_synthetic_stop_is_first_in_the_domain_and_only_for_synthetic_inbound_calls():
    r = dp(built(), "photonvox.synthetic")
    assert r["dialplan_order"] == 1 and r["dialplan_context"] == "k3x9q2.sip.photoninfra.xyz"
    conds = ET.fromstring(r["dialplan_xml"]).findall("condition")
    assert (conds[0].get("field"), conds[0].get("expression")) == ("${photonvox_synthetic}", "^inbound$")
    assert re.match(conds[1].get("expression"), "hours-number-1") is None and re.match(conds[1].get("expression"), "menu-main")


def test_every_route_bridges_only_when_the_call_is_not_synthetic():
    b = built()
    for name in ("photonvox.emergency", "photonvox.national", "photonvox.international-44"):
        gate = ET.fromstring(dp(b, name)["dialplan_xml"]).findall("condition")[-1]
        assert (gate.get("field"), gate.get("expression")) == ("${photonvox_synthetic}", "^$")
        assert [a.get("application") for a in gate.findall("action")] and all(a.get("application") == "bridge" for a in gate.findall("action"))
        assert [a.get("application") for a in gate.findall("anti-action")] == ["log", "hangup"]
    assert re.match("^$", "")          # FreeSWITCH reads an unset variable as empty: a real call always passes


def test_detail_rows_mirror_the_gate_in_its_own_group():
    b = built()
    uid = dp(b, "photonvox.emergency")["dialplan_uuid"]
    rows = [r for r in b.rows["v_dialplan_details"] if r["dialplan_uuid"] == uid]
    assert {r["dialplan_detail_group"] for r in rows if r["dialplan_detail_tag"] == "anti-action"} == {1}
    assert [r["dialplan_detail_type"] for r in rows if r["dialplan_detail_group"] == 1][0] == "${photonvox_synthetic}"


def test_the_checks_cover_every_number_and_a_premium_number_and_never_call_911_or_933():
    checks = fusionpbx.checks(plan(), TARGET)
    inbound = {c["number"]: c["expect"] for c in checks if c["kind"] == "inbound"}
    assert inbound == {"+17245550100": ["reached *999901", "reached menu-main"], "+17245550110": ["reached group-annex"],
                       "+17245550123": ["reached 102"]}
    routes = {c["number"]: c["expect"] for c in checks if c["kind"] == "route"}
    assert routes == {"19005550100": ["blocked premium"]}
    assert not any("911" in c["number"] or "933" in c["number"] for c in checks)


def test_the_emergency_route_is_verified_by_reading_it():
    read = fusionpbx.emergency_read(plan(), TARGET)
    assert [(r["number"], r["ok"]) for r in read] == [(n, True) for n in ("911", "933", "8911", "8933", "9911", "9933")]
    assert read[4]["got"] == f"emergency {GW['htc']} 911" and read[4]["expect"] == [f"emergency {GW['htc']} 911"]


def test_an_emergency_route_that_would_not_take_911_first_fails_the_read():
    p = copy.deepcopy(plan())
    em = next(r for r in p["outbound_routes"] if r["key"] == "emergency")
    em["pattern"] = "^(912)$"                                  # no longer matches 911
    assert [r["ok"] for r in fusionpbx.emergency_read(p, TARGET)] == [False] * 6
    p = copy.deepcopy(plan())
    blk = next(r for r in p["outbound_routes"] if r.get("reject"))
    blk["categories"].append({"category": "oops", "pattern": "^9?911$"})       # a blocked category that would also match 911
    assert [r["ok"] for r in fusionpbx.emergency_read(p, TARGET)][0] is False
    p = copy.deepcopy(plan())
    t = fusionpbx.Target(TARGET.phone_system_id, TARGET.domain_uuid, {}, False)  # 911's upstream not on this instance
    assert not any(r["ok"] for r in fusionpbx.emergency_read(p, t))


def test_a_kept_dial_plan_that_takes_an_emergency_number_before_the_emergency_route_fails_the_read():
    """HUEPC's Emergency-911 (order 5, ^9?911$) carries 911 and 9911 on a transfer within the domain (the merge review, 2026-12-12): kept
    as PhotonVox's, every publish's read fails until Connor decides. Off, ordered after the route, or taking no emergency number: no
    hazard. An unreadable one is taken to take every number."""
    def kept(n, order, xml, enabled=True):
        return {f"v_dialplans:{n}": {"dialplan_uuid": n, "dialplan_name": f"kept {n}", "dialplan_order": order, "dialplan_enabled": enabled,
                                     "dialplan_xml": xml}}
    e911 = ('<extension name="Emergency-911" continue=""><condition field="${user_exists}" expression="false"/>'
            '<condition field="destination_number" expression="^9?911$"><action application="bridge" data="sofia/gateway/x/911"/></condition></extension>')
    rows = {**kept("a", 5, e911), **kept("b", 5, e911, enabled="false"), **kept("c", "150", e911), **kept("d", 6, e911.replace("9?911", "4000")),
            **kept("e", 7, "<extension"), "v_dialplan_details:f": {"dialplan_uuid": "a"}}
    adoption = fusionpbx.Adoption({}, {}, {}, {}, kept=rows)
    read = fusionpbx.emergency_read(plan(), Target(PS, DOMAIN, GW, adoption=adoption))
    assert [(r["number"], r["ok"]) for r in read][:6] == [(n, True) for n in ("911", "933", "8911", "8933", "9911", "9933")]
    assert [(r["number"], r["got"], r["ok"]) for r in read[6:]] == [
        ("911", "kept dial plan kept a (order 5) before it, on a transfer", False), ("9911", "kept dial plan kept a (order 5) before it, on a transfer", False)] + [
        (n, "kept dial plan kept e (order 7) before it, on a transfer", False) for n in ("911", "933", "8911", "8933", "9911", "9933")]
    for prefixes in ([], ["9"], ["8", "9"]):
        assert fusionpbx.emergency_numbers({"outside_prefixes": prefixes}) == ["911", "933", "8911", "8933", "9911", "9933"]
    assert fusionpbx.answers(e911, "9911") and not fusionpbx.answers(e911.replace('continue=""', 'continue="true"'), "911")
    assert fusionpbx.answers(e911.replace("^9?911$", "^\\Q*97\\E$"), "911")              # PCRE Python cannot read: taken to match


def test_with_premium_let_through_by_staff_the_check_does_not_expect_a_block():
    from app.compiler.compile import Context, compile_plan
    from app.document.model import PhoneSystem as Doc
    from tests.unit.test_compiler import CTX
    d = copy.deepcopy(SAMPLE)
    d["calling"]["blocking"] = {"allow": ["premium"]}
    p = compile_plan(Doc.model_validate(d), Context(**{**CTX.__dict__, "premium_allowed": True}))
    assert "19005550100" not in {c["number"] for c in fusionpbx.checks(p, TARGET)}


@pytest.mark.parametrize("name,send", [("photonvox.emergency", "$1"), ("photonvox.national", "+1$1"), ("photonvox.international-44", "+$1")])
def test_the_number_to_send_is_captured_in_the_condition_that_matched_it(name, send):
    """$1 is the capture of the condition an action sits in. The bridges sit in the synthetic gate (no capture), so the number to send is set in
    the dialed number's condition and the bridges use the variable (a literal $1 reached the upstream on staging before this)."""
    conds = ET.fromstring(dp(built(), name)["dialplan_xml"]).findall("condition")
    matched = next(c for c in conds if c.get("field") == "destination_number")
    assert ("set", f"photonvox_dial={send}") in [(a.get("application"), a.get("data")) for a in matched.findall("action")]
    gate = conds[-1]
    assert all(a.get("data").endswith("/${photonvox_dial}") and "$1" not in a.get("data") for a in gate.findall("action"))


# ---- security review C1: names never become dial-plan code ----

@pytest.mark.parametrize("xml", [
    '<extension name="x"><condition field="destination_number" expression="^1$"><action application="system" data="id"/></condition></extension>',
    '<extension name="x"><condition><action application="eavesdrop" data="all"/></condition></extension>',
    '<extension name="x"><condition><action application="bridge" data="sofia/external/1@evil.example"/></condition></extension>',
    '<extension name="x"><condition><action application="lua" data="evil.lua"/></condition></extension>',
    '<extension name="x"><include/></extension>',
    '<extension name="x"><condition expression="unterminated></extension>',
])
def test_a_dial_plan_with_anything_photonvox_does_not_write_is_refused(xml):
    with pytest.raises(Exception):
        fusionpbx.check_xml(xml)


def test_a_crafted_name_that_slipped_past_the_document_is_escaped_not_obeyed():
    p = plan()
    p["ring_groups"][0]["key"] = 'x$"/><action application="system" data="id"/></condition><condition field="destination_number" expression="^y'
    b = fusionpbx.build(p, TARGET)
    xml = [r for r in b.rows["v_dialplans"] if r["dialplan_name"].startswith("photonvox.group.x")][0]["dialplan_xml"]
    root = ET.fromstring(xml)
    assert [a.get("application") for a in root.iter("action")] == ["ring_ready", "set", "lua"]
    assert root.find("condition").get("expression").startswith("^group\\-x\\$")


# ---- where calls ring: the extension's dial string (docs/A1-PLAN.md D10, D11, §9.3; the template read on staging: docs/SPIKES.md §2e) ----

def test_the_app_only_dial_string_is_fusionpbxs_default_with_only_its_contact_limited_to_the_apps_profile():
    assert fusionpbx.DEFAULT_DIAL_STRING == ("{sip_invite_domain=${domain_name},leg_timeout=${call_timeout},presence_id=${dialed_user}@${dialed_domain}}"
                                             "${sofia_contact(*/${dialed_user}@${dialed_domain})}")     # v_default_settings domain/dial_string
    assert fusionpbx.APP_DIAL_STRING == fusionpbx.DEFAULT_DIAL_STRING.replace("${sofia_contact(*/", "${sofia_contact(apps/")
    assert fusionpbx.APP_DIAL_STRING.count("apps/") == 1 and "*/" not in fusionpbx.APP_DIAL_STRING


def test_each_extensions_dial_string_follows_where_its_calls_ring():
    from tests.unit.test_compiler import APP_USERS
    by = {r["extension"]: r for r in built(APP_USERS).rows["v_extensions"]}
    assert (by["100"]["dial_string"], by["101"]["dial_string"], by["102"]["dial_string"]) == (None, fusionpbx.APP_DIAL_STRING, None)
    # Named on every row PhotonVox builds, as none (FusionPBX's default: NULL, what every row on staging holds), so a user switched back
    # from app only gets the default again; the sample's rows all ring everywhere.
    assert all("dial_string" in r and r["dial_string"] is None for r in built().rows["v_extensions"])


def test_an_app_only_member_of_a_ring_group_or_a_page_is_written_as_any_other_member():
    """Open until L2 (docs/A1-PLAN.md §9.6, §12.8 item 4). FusionPBX 5.5's ring_groups/index.lua dials a member that is an extension with
    `sofia_contact */<ext>@<domain>` and never reads the extension's dial string, so a group still rings an app-only member's desk phones.
    page.lua originates `user/<ext>@<domain>`, which does use it, so a page reaches only the app, and the gateway refuses pages (D16). The
    builder writes such a member like any other, as a bare extension, and only the extension's own row carries "app only": this is the
    output L2 starts from when it proves and settles both on staging."""
    from tests.unit.test_compiler import APP_USERS
    d = copy.deepcopy(APP_USERS)
    site = next(iter(d["sites"]))
    d["pages"] = {"all": {"name": "Everyone", "site": site, "extension": "300", "members": ["u-ada", "u-ben", "u-cy"]}}
    b = built(d)
    assert [r["destination_number"] for r in b.rows["v_ring_group_destinations"]] == ["100", "101", "102"]
    assert "app.lua ring_groups" in dp(b, "photonvox.group.office")["dialplan_xml"]
    assert 'data="destinations=100,101,102"' in dp(b, "photonvox.page.all")["dialplan_xml"]
    assert [r["extension"] for r in b.rows["v_extensions"] if r["dial_string"] == fusionpbx.APP_DIAL_STRING] == ["101"]
    d["users"]["u-ben"]["ring"] = "everywhere"
    every = built(d)
    assert every.rows["v_ring_group_destinations"] == b.rows["v_ring_group_destinations"]
    assert dp(every, "photonvox.page.all") == dp(b, "photonvox.page.all")


def test_desk_only_writes_nothing_for_the_engine():
    """D10: desk only is the gateway's (it does not register that user's app devices); the engine's rows are as for everywhere."""
    d = copy.deepcopy(SAMPLE)
    d["users"]["u-ben"]["ring"] = "desk"
    assert built(d).manifest() == built().manifest()
    d["users"]["u-ben"]["ring"] = "app"
    changed = {(m["table"], m["uuid"]) for m in built(d).manifest()} ^ {(m["table"], m["uuid"]) for m in built().manifest()}
    assert changed == set() and built(d).manifest() != built().manifest()
    assert rows(built(d), "v_extensions", extension="101")[0]["dial_string"] == fusionpbx.APP_DIAL_STRING


def test_a_domain_taken_over_in_place_never_gets_a_dial_string_written():
    """D11: an adopted extension keeps the dial string the engine has (here one set by hand), even when the extension is regenerated, and a
    new extension there names no dial string at all; also for a plan that says "app" past validation (which refuses it there)."""
    from app.compiler.compile import Context, compile_plan
    from app.document.model import PhoneSystem
    from app.engine import importer, takeover
    from tests import takeover_fixture as F
    from tests.unit.test_takeover import PS as ADOPTED, SITE

    hand = "{presence_id=${dialed_user}@${dialed_domain}}${sofia_contact(*/${dialed_user}@${dialed_domain})},loopback/7245550199"
    export = F.hand_built()
    next(x for x in export["tables"]["v_extensions"] if x["extension"] == "101")["dial_string"] = hand
    proof = takeover.prove(export, ADOPTED, SITE, "htc")
    imp = importer.import_domain(export, SITE)
    adoption = fusionpbx.Adoption(imp.objects, imp.rows, imp.ids, proof["adoption"]["meanings"], fresh=proof["adoption"]["fresh"])
    doc = copy.deepcopy(imp.document)
    doc["users"]["u-101"]["name"] = "Senior Pastor"                    # extension 101 is regenerated over its live columns
    doc["users"]["u-103"] = {"name": "New Person", "site": SITE, "extension": "103"}
    p = compile_plan(PhoneSystem.model_validate(doc), Context(domain=F.DOMAIN, timezones={SITE: "America/New_York"}, upstreams={"national": ["htc"]},
                                                              emergency_gateway="htc", assigned_numbers=set(doc["numbers"]), adopted=True))
    for crafted in (False, True):
        if crafted:
            for x in p["extensions"]:
                x["ring"] = "app"
        b = fusionpbx.build(p, Target(ADOPTED, F.D, {"htc": F.GATEWAY}, adoption=adoption))
        ext = {r["extension"]: r for r in b.rows["v_extensions"]}
        assert ext["101"]["effective_caller_id_name"] == "Senior Pastor" and ext["101"]["dial_string"] == hand
        assert "dial_string" not in ext["103"] and "dial_string" not in ext["100"]
        assert not any(r.get("dial_string") == fusionpbx.APP_DIAL_STRING for r in b.rows["v_extensions"])


@pytest.mark.parametrize("value", [
    fusionpbx.DEFAULT_DIAL_STRING,                                                         # the default is written as none, never spelled out
    "",
    fusionpbx.APP_DIAL_STRING + "\n",
    fusionpbx.APP_DIAL_STRING.replace("apps/", "internal/"),
    fusionpbx.APP_DIAL_STRING + ",sofia/gateway/0b5e8c1a-0000-4000-8000-0000000000a1/7245550199",
    fusionpbx.APP_DIAL_STRING + "|loopback/7245550199",
    "{execute_on_answer=system id}" + fusionpbx.APP_DIAL_STRING,
    "{api_on_answer=system id,sip_invite_domain=${domain_name}}${sofia_contact(apps/${dialed_user}@${dialed_domain})}",
    "user/100@k3x9q2.sip.photoninfra.xyz",
])
def test_no_dial_string_but_none_or_the_app_only_one_is_ever_written(value):
    with pytest.raises(ValueError, match="never anything else"):
        fusionpbx.check_dial_string(value)


def test_none_and_the_app_only_dial_string_pass_the_check():
    assert fusionpbx.check_dial_string(None) is None and fusionpbx.check_dial_string(fusionpbx.APP_DIAL_STRING) is None
