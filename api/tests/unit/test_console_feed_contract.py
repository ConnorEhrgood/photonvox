"""contract/console-feed (STEP5-PLAN §3.11, WP2): the PhotonConsole feed, written before the route that serves it (WP10) and before
PhotonConsole's poller (GATE 5). Every sample validates against the schema and check.py's rules; its figures equal figures.py worked out
from its records with PhotonConsole's own semantics; points.py maps it to exactly its golden readings in both ext_* modes; and every
invalid sample is refused, for the reason invalid/index.json gives."""
import copy
import importlib.util
import json
import pathlib
from datetime import timedelta

import jsonschema
import pytest

ROOT = pathlib.Path(__file__).resolve().parents[3] / "contract/console-feed"


def _load(name):
    spec = importlib.util.spec_from_file_location(f"console_feed_{name}", ROOT / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


points, check, figures = _load("points"), _load("check"), _load("figures")
SCHEMA = json.loads((ROOT / "schema.json").read_text())
VALIDATOR = jsonschema.Draft202012Validator(SCHEMA, format_checker=jsonschema.Draft202012Validator.FORMAT_CHECKER)
SAMPLES = sorted(p.name[: -len(".sample.json")] for p in ROOT.glob("*.sample.json"))
INVALID = json.loads((ROOT / "invalid/index.json").read_text())
FIELDS = ("value", "data_type", "display_name", "unit")


def sample(name):
    return json.loads((ROOT / f"{name}.sample.json").read_text())


def records(name):
    return json.loads((ROOT / f"{name}.records.json").read_text())


def golden(name):
    return json.loads((ROOT / f"{name}.points.json").read_text())


def by_key(readings):
    keys = [r["key"] for r in readings]
    assert len(keys) == len(set(keys)), "a key is written once per fetch"
    return {r["key"]: {f: r[f] for f in FIELDS} for r in readings}


def poll(doc, config=None):
    """What PhotonConsole's poller does (STEP5-PLAN §8 C4): the trunk keys first (saved when they changed), then the readings under them."""
    config = config or {}
    return points.readings_for(doc, {**config, "trunk_keys": points.trunk_keys_for(doc, config)})


def values(doc, **config):
    return {k: r["value"] for k, r in by_key(poll(doc, config)).items()}


def schema_errors(doc):
    return ["/" + "/".join(str(p) for p in e.absolute_path) for e in VALIDATOR.iter_errors(doc)]


# ---- the files ----

def test_the_samples_are_the_four_the_plan_names_each_with_its_golden_readings_and_its_records():
    assert SAMPLES == ["engine-unavailable", "small-office", "two-timezones", "with-door"]
    for name in SAMPLES:
        assert (ROOT / f"{name}.points.json").exists() and (ROOT / f"{name}.records.json").exists()
    assert sorted(p.name for p in (ROOT / "invalid").glob("*.json") if p.name != "index.json") == sorted(INVALID)


def test_the_schema_is_a_valid_draft_2020_12_schema():
    jsonschema.Draft202012Validator.check_schema(SCHEMA)
    assert SCHEMA["properties"]["contract"]["const"] == points.CONTRACT


@pytest.mark.parametrize("name", SAMPLES)
def test_every_sample_validates_against_the_schema_and_keeps_the_rules_it_cannot_say(name):
    doc = sample(name)
    assert schema_errors(doc) == []
    assert check.invariants(doc) == []


@pytest.mark.parametrize("name", SAMPLES)
def test_every_sample_maps_to_exactly_its_golden_readings_in_both_modes(name):
    doc, g = sample(name), golden(name)
    assert points.trunk_keys_for(doc, g["config"]) == g["trunk_keys"]
    saved = {**g["config"], "trunk_keys": g["trunk_keys"]}
    assert by_key(points.readings_for(doc, saved)) == by_key(poll(doc, g["config"])) == g["legacy"], "legacy is the default"
    assert by_key(points.readings_for(doc, {**saved, "ext_mode": "legacy"})) == g["legacy"]
    assert by_key(points.readings_for(doc, {**saved, "ext_mode": "new"})) == g["new"]
    assert by_key(points.readings_for(doc, {**saved, "proposed_points": True})) == {**g["legacy"], **g["proposed"]}
    assert by_key(points.readings_for(doc, {**saved, "ext_mode": "new", "proposed_points": True})) == {**g["new"], **g["proposed"]}
    for r in points.readings_for(doc, {**saved, "ext_mode": "new", "proposed_points": True}):
        assert type(r["value"]) is {"bool": bool, "number": float, "text": str}[r["data_type"]], "what PhotonConsole's _fits accepts"
        assert len(r["key"]) <= points.MAX_KEY and len(r["display_name"]) <= points.MAX_NAME
    unsaved = tuple(f"trunk_{k}_" for t, k in g["trunk_keys"].items() if t not in (g["config"].get("trunk_keys") or {}))
    assert by_key(points.readings_for(doc, g["config"])) == {k: v for k, v in g["legacy"].items() if not (unsaved and k.startswith(unsaved))}, \
        "a trunk without a saved key gets no points"


@pytest.mark.parametrize("name", SAMPLES)
def test_every_samples_figures_are_worked_out_from_its_records_with_photonconsoles_semantics(name):
    doc = sample(name)
    ps = doc["phoneSystems"][0]
    rec = records(name)
    assert rec["now"] == doc["sources"]["usage"]["collectedAt"]
    f = figures.figures(rec, ps["windows"]["timezone"], ps["trunks"])
    assert figures.t(ps["windows"]["dayStart"]) == f["windows"]["dayStart"] and figures.t(ps["windows"]["monthStart"]) == f["windows"]["monthStart"]
    assert {k: ps["totals"][k] for k in f["totals"]} == f["totals"]
    assert {x["extension"]: x["enabled"] for x in ps["extensions"] if x["enabled"] is not None} == f["enabled"]
    for t in ps["trunks"]:
        assert {k: t[k] for k in f["trunks"][t["id"]]} == f["trunks"][t["id"]], t["id"]
    if doc["sources"]["engine"]["state"] == "ok":
        assert {x["extension"]: (x["registered"], x["registrations"]) for x in ps["extensions"]} == f["registered"]
    else:
        assert "registrations" not in rec


def _diff(a, b, path=""):
    if isinstance(a, dict) and isinstance(b, dict):
        return [p for k in sorted(set(a) | set(b)) for p in _diff(a.get(k, KeyError), b.get(k, KeyError), f"{path}/{k}")]
    if isinstance(a, list) and isinstance(b, list) and len(a) == len(b):
        return [p for i, (x, y) in enumerate(zip(a, b)) for p in _diff(x, y, f"{path}/{i}")]
    return [] if a == b else [path or "/"]


@pytest.mark.parametrize("name", sorted(INVALID))
def test_every_invalid_sample_is_a_valid_one_with_one_defect_refused_for_its_reason(name):
    why = INVALID[name]
    doc = json.loads((ROOT / "invalid" / name).read_text())
    base = json.loads((ROOT / why["base"]).read_text())
    assert _diff(base, doc) == [why["changed"]], "exactly one change from its valid base"
    if why["refusedBy"] == "schema":
        assert why["errorAt"] in schema_errors(doc)
    else:
        assert schema_errors(doc) == [], "the schema cannot say this one; check.py does"
        assert any(why["says"] in e for e in check.invariants(doc)), check.invariants(doc)


# ---- the cases the plan names ----

def test_cdr_count_7d_counts_every_row_without_a_leg_filter():
    rows, now = records("small-office")["v_xml_cdr"], figures.t(records("small-office")["now"])
    in_week = [r for r in rows if figures.t(r["start_stamp"]) > now - timedelta(days=7)]
    assert figures.cdr_count_7d(rows, now) == len(in_week) == 8
    assert sum(1 for r in in_week if (r["leg"] or "a") == "a") == 7, "the dashboard's coalesce(leg, 'a') = 'a' would leave out the b-leg"
    assert sum(1 for r in in_week if r["billsec"] == 0) == 1, "an unanswered call counts too"
    exactly_7_days = [r for r in rows if figures.t(r["start_stamp"]) == now - timedelta(days=7)]
    assert len(exactly_7_days) == 1 and figures.cdr_count_7d(exactly_7_days, now) == 0, "strictly after now - 7 days, as PhotonConsole's query"
    assert values(sample("small-office"), trunk_keys={"htc": "sip"})["cdr_count_7d"] == 8.0


def test_inbound_minutes_go_to_the_carrier_of_the_number_dialed_a_legs_only():
    rec, doc = records("two-timezones"), sample("two-timezones")
    held = {figures.digits10(h["number"]): h["carrier"] for h in rec["held_numbers"]}
    by_id = {r["xml_cdr_uuid"][-1]: r for r in rec["v_xml_cdr"]}
    gw = {t["id"]: t["engineGatewayId"] for t in doc["phoneSystems"][0]["trunks"]}
    assert figures.on_trunk(by_id["1"], "backup", gw["backup"], held) and not figures.on_trunk(by_id["1"], "htc", gw["htc"], held)
    assert not figures.on_trunk(by_id["2"], "backup", gw["backup"], held), "a b-leg carries the dialed number too: counted once, on the a-leg"
    assert not any(figures.on_trunk(by_id["7"], k, g, held) for k, g in gw.items()), "a number the organization does not hold is no trunk's"
    assert figures.dialed_carrier(by_id["8"], held) == "htc" and figures.dialed_carrier(by_id["9"], held) == "htc", "caller_destination, else destination_number"
    assert figures.dialed_carrier({"caller_destination": "+13125550171", "destination_number": "6145550172"}, held) == "backup", "caller_destination first"
    v = values(doc, trunk_keys={"htc": "sip"})
    assert (v["trunk_sip2_minutes_month_inbound"], v["trunk_sip_minutes_month_inbound"]) == (6.7, 13.6)
    assert v["trunk_sip_minutes_month"] == 38.1 and v["trunk_sip_minutes_month_outbound"] == 24.5


def test_the_day_and_month_windows_follow_the_timezone_asked_for():
    rec, ps = records("two-timezones"), sample("two-timezones")["phoneSystems"][0]
    chicago = figures.figures(rec, "America/Chicago", ps["trunks"])
    new_york = figures.figures(rec, "America/New_York", ps["trunks"])
    assert (chicago["trunks"]["htc"]["minutesToday"], new_york["trunks"]["htc"]["minutesToday"]) == (0.0, 9.8), "05:30Z is yesterday in Chicago"
    assert (chicago["trunks"]["backup"]["minutesMonth"], new_york["trunks"]["backup"]["minutesMonth"]) == (6.7, 11.5), "Dec 1 05:30Z is November in Chicago"


def test_nulls_are_left_out_never_written_as_false_or_zero():
    v = values(sample("engine-unavailable"), trunk_keys={"htc": "sip"})
    assert not [k for k in v if k.startswith("ext_")], "registered is not known while the engine is unavailable"
    assert not {"active_call_count", "registered_extension_count", "trunk_sip_channels_in_use"} & set(v)
    assert v["concurrent_calls_peak_month"] == 1.0 and v["trunk_sip_minutes_month"] == 9.2, "the usage figures still come"
    assert "trunk_sip_channels_in_use" not in values(sample("small-office")), "null until agent 0.2.0 and trunk_profiles"
    assert not [k for k in values(sample("with-door")) if k.endswith("_online")], "online is null until Step 4"

    doc = sample("small-office")
    doc["sources"]["usage"] = {"state": "unavailable", "collectedAt": None}
    ps = doc["phoneSystems"][0]
    ps["windows"].update(dayStart=None, monthStart=None)
    ps["totals"].update(cdrCount7d=None, enabledExtensions=None, totalExtensions=None, concurrentCallsPeakMonth=None)
    for x in ps["extensions"]:
        x["enabled"] = None
    for t in ps["trunks"]:
        t.update(minutesToday=None, minutesMonth=None, minutesMonthInbound=None, minutesMonthOutbound=None, channelsPeakMonth=None)
    assert schema_errors(doc) == [] and check.invariants(doc) == []
    assert sorted(values(doc)) == ["active_call_count", "ext_100_registered", "ext_101_registered", "ext_102_registered", "registered_extension_count"]


def test_ext_points_in_both_modes():
    doc = sample("small-office")
    legacy, new = values(doc), values(doc, ext_mode="new")
    ext = lambda v: {k: x for k, x in v.items() if k.startswith("ext_")}  # noqa: E731
    assert ext(legacy) == {"ext_100_registered": True, "ext_101_registered": True, "ext_102_registered": False}, "only where there is a registration"
    assert ext(new) == {**ext(legacy), "ext_200_registered": False}, "and false for a monitored extension with none; 199 is not monitored"
    tz = sample("two-timezones")
    assert ext(values(tz)) == {"ext_100_registered": True, "ext_101_registered": True, "ext_102_registered": True}, "a softphone or the app counts, as today"
    assert set(ext(values(tz, ext_mode="new"))) - set(ext(values(tz))) == {"ext_300_registered", "ext_301_registered"}, "302 has never had a phone"


def test_a_figure_whose_source_is_not_ok_is_never_written_even_when_given():
    assert "ext_100_registered" not in values(json.loads((ROOT / "invalid/unavailable-engine-says-false.json").read_text()))
    v = values(json.loads((ROOT / "invalid/usage-unavailable-with-figures.json").read_text()))
    assert not [k for k in v if k.startswith(("cdr_", "trunk_", "enabled_", "total_", "concurrent_"))]
    assert not [k for k in values(json.loads((ROOT / "invalid/gdms-not-connected-says-online.json").read_text())) if k.endswith("_online")]
    doc = sample("with-door")
    doc["sources"]["gdms"] = {"state": "ok", "collectedAt": "2026-12-11T14:58:00Z"}
    doc["phoneSystems"][0]["phones"][0]["online"] = True
    assert values(doc)["phone_5a9848d8a6ae54ffa728cfb8a2fc9040_online"] is True, "once GDMS is connected (Step 4)"


def test_peaks_take_the_live_count_and_a_null_peak_stays_null():
    v = values(sample("with-door"))
    assert v["concurrent_calls_peak_month"] == 3.0 and v["trunk_sip_channels_peak_month"] == 2.0, "max(2, 3 live) and max(1, 2 in use)"
    doc = sample("with-door")
    doc["phoneSystems"][0]["totals"]["concurrentCallsPeakMonth"] = None
    doc["phoneSystems"][0]["trunks"][0]["channelsPeakMonth"] = None
    v = values(doc)
    assert "concurrent_calls_peak_month" not in v and "trunk_sip_channels_peak_month" not in v and v["active_call_count"] == 3.0


def test_minutes_round_as_python_rounds_a_float():
    assert figures.minutes(1215) == 20.2 and figures.minutes(1216) == 20.3, "half to even on an exact tie, as PhotonConsole's round()"
    doc = sample("small-office")
    doc["phoneSystems"][0]["trunks"][0]["minutesToday"] = 12.34
    assert values(doc)["trunk_sip_minutes_today"] == 12.3


def test_the_peak_sweep_puts_ends_first_on_a_tie_and_counts_rows_not_calls():
    month = figures.t("2026-12-01T00:00:00Z")
    row = lambda s, e: {"start_stamp": s, "end_stamp": e}  # noqa: E731
    assert figures.peak([row("2026-12-09T16:00:00Z", "2026-12-09T16:20:00Z"), row("2026-12-09T16:20:00Z", "2026-12-09T16:25:00Z")], month) == 1
    assert figures.peak([row("2026-12-09T16:00:00Z", "2026-12-09T16:20:00Z")] * 2, month) == 2, "an a-leg and its b-leg are two rows"
    assert figures.peak([row("2026-12-09T16:00:00Z", None), row("2026-11-30T16:00:00Z", "2026-11-30T16:01:00Z")], month) == 0
    assert figures.peak([], month) == 0


def test_registration_follows_photonconsoles_rule():
    reg = lambda cls, ping, status="Registered(UDP)": {"class": cls, "status": status, "ping": ping}  # noqa: E731
    assert figures.registration([reg("desk", "Unreachable"), reg("soft", "Reachable")]) == (True, {"fixed": 1, "soft": 1, "app": 0})
    assert figures.registration([reg("unknown", "Reachable", "Unregistered")]) == (False, {"fixed": 1, "soft": 0, "app": 0})
    assert figures.registration([reg("door", "Unreachable"), reg("app", "Unreachable")]) == (False, {"fixed": 1, "soft": 0, "app": 1})
    assert figures.registration([]) == (False, {"fixed": 0, "soft": 0, "app": 0})


# ---- the mapper's other rules ----

def test_trunk_keys_are_kept_and_a_new_trunk_gets_the_next_free_sip_n():
    doc = sample("two-timezones")
    assert points.trunk_keys_for(doc) == {"backup": "sip", "htc": "sip2"}, "in the order of the trunks' ids"
    assert points.trunk_keys_for(doc, {"trunk_keys": {"htc": "sip"}}) == {"htc": "sip", "backup": "sip2"}
    assert points.trunk_keys_for(doc, {"trunk_keys": {"old": "sip", "htc": "sip3"}}) == {"old": "sip", "htc": "sip3", "backup": "sip2"}, \
        "a key stays taken after its trunk goes"
    doc["phoneSystems"] = []
    assert points.trunk_keys_for(doc, {"trunk_keys": {"htc": "sip"}}) == {"htc": "sip"}


def test_a_document_is_only_ever_read_for_the_tenant_it_names():
    doc = sample("small-office")
    points.check_linked(doc, "3C9E7A10-5B2D-4F8E-9A61-0D4B8C2E7F53")
    with pytest.raises(points.FeedError, match="different PhotonConsole tenant"):
        points.check_linked(doc, "7d4e2b91-c3a6-4f05-8b17-e9a2d6c4f830")
    doc["organization"]["consoleTenantId"] = None
    with pytest.raises(points.FeedError, match="isn't linked"):
        points.check_linked(doc, "3c9e7a10-5b2d-4f8e-9a61-0d4b8c2e7f53")
    with pytest.raises(points.FeedError, match="isn't linked"):
        points.check_linked({}, "3c9e7a10-5b2d-4f8e-9a61-0d4b8c2e7f53")


def test_slugs_are_photonconsoles():
    assert [points.slug(e) for e in ("100", "*97", "a b-c", "1-2 3", "__7__")] == ["100", "97", "a_b_c", "1_2_3", "7"]


def test_the_mapper_refuses_what_it_cannot_read():
    with pytest.raises(points.FeedError, match="unexpected"):
        points.readings_for(json.loads((ROOT / "invalid/other-contract.json").read_text()))
    with pytest.raises(points.FeedError, match="unexpected"):
        points.readings_for({"contract": points.CONTRACT, "phoneSystems": None})
    doc = sample("small-office")
    with pytest.raises(ValueError, match="ext_mode"):
        points.readings_for(doc, {"ext_mode": "newest"})
    two = copy.deepcopy(doc)
    other = copy.deepcopy(two["phoneSystems"][0])
    other.update(id="e5b4a7f6-bc9d-4e5e-91c2-6fad8e4a3cb5", trunks=[])
    two["phoneSystems"].append(other)
    with pytest.raises(points.FeedError, match="several phone systems"):
        points.readings_for(two)
    assert "trunk_sip_minutes_month" not in values(two, phone_system_id="E5B4A7F6-BC9D-4E5E-91C2-6FAD8E4A3CB5")
    assert values(two, phone_system_id="a1f0c3d2-7e5b-4c1a-9d8e-2b6f4a0c9e71") == values(doc)
    with pytest.raises(points.FeedError, match="no longer has that phone system"):
        points.readings_for(doc, {"phone_system_id": "e5b4a7f6-bc9d-4e5e-91c2-6fad8e4a3cb5"})
    doc["phoneSystems"] = []
    assert points.readings_for(doc) == [], "an organization without a phone system yet reads nothing"


def test_a_key_is_written_once_the_first_wins_and_never_longer_than_photonconsole_holds():
    doc = sample("small-office")
    exts = doc["phoneSystems"][0]["extensions"]
    exts[0]["extension"], exts[2]["extension"] = "1_2", "1-2"   # registered true, then false: one key, the first
    exts[1]["extension"] = "9" * 100
    v = values(doc)
    assert v["ext_1_2_registered"] is True and not [k for k in v if "999" in k]
    phone_keys = [k for k in values(sample("with-door")) if k.startswith("phone_")]
    assert phone_keys and max(len(k) for k in phone_keys) == 49


def test_values_of_the_wrong_kind_are_not_written():
    doc = sample("with-door")
    ps = doc["phoneSystems"][0]
    ps["extensions"][0]["registered"] = "true"
    ps["extensions"][1]["registrations"] = {"fixed": True, "soft": "1", "app": 0}
    ps["totals"]["cdrCount7d"] = "2"
    ps["phones"][0]["id"] = "5a9848d8-a6ae-54ff-a728-cfb8a2fc9040"
    ps["phones"][1]["name"] = None
    ps["sites"][0]["id"] = "not-a-site"
    ps["problems"][0]["severity"] = "dire"
    v = values(doc, proposed_points=True)
    assert "ext_100_registered" not in v and "ext_101_registered" not in v and "cdr_count_7d" not in v
    assert not [k for k in v if k.startswith("phone_5a98") or k.startswith("site_")]
    assert by_key(points.readings_for(doc))["phone_71cddac119c55d008d1532219ac3b8c0_registered"]["display_name"] == "Phone 71cddac1 Registered"
    assert (v["alert_count"], v["alert_worst"]) == (1.0, "none"), "a severity it does not know is not the worst"


def test_proposed_points_name_their_site_and_say_the_worst_problem():
    p = golden("two-timezones")["proposed"]
    assert p["site_77777777777747778777777777777777_outage"] == {"value": True, "data_type": "bool", "display_name": "Chicago plant Outage", "unit": None}
    assert (p["alert_count"]["value"], p["alert_worst"]["value"]) == (1.0, "error")
    doc = sample("with-door")
    doc["phoneSystems"][0]["sites"][0]["name"] = None
    assert by_key(points.readings_for(doc, {"proposed_points": True}))["site_55555555555545558555555555555555_outage"]["display_name"] == "Site Outage"


def test_no_proposed_point_is_written_while_the_engine_is_not_seen():
    """Problems are neither opened nor closed then, so a count of 0 would read as a fresh all-clear (and the stale rule would not fire)."""
    assert golden("engine-unavailable")["proposed"] == {}
    doc = sample("small-office")
    doc["sources"]["engine"]["state"] = "stale"
    ps = doc["phoneSystems"][0]
    ps["totals"].update(registeredExtensions=None, activeCalls=None)
    for x in ps["extensions"]:
        x.update(registered=None, registrations=None, verdict="unknown" if x["kind"] != "other" else None)
    for s in ps["sites"]:
        s.update(phonesOffline=None, outage=None)
    assert schema_errors(doc) == [] and check.invariants(doc) == []
    assert ps["problems"] and not [k for k in values(doc, proposed_points=True) if k.startswith(("alert_", "site_"))]


# ---- check.py's other rules ----

def _broken(name, change):
    doc = sample(name)
    change(doc, doc["phoneSystems"][0])
    return check.invariants(doc)


@pytest.mark.parametrize("name,change,says", [
    ("small-office", lambda d, ps: ps["extensions"].append(dict(ps["extensions"][0])), "extensions repeats 100"),
    ("with-door", lambda d, ps: ps["trunks"].append(dict(ps["trunks"][0])), "engineGatewayId repeats"),
    ("with-door", lambda d, ps: ps["phones"][1].update(extension="100"), "has no door extension '100'"),
    ("small-office", lambda d, ps: ps["totals"].update(totalExtensions=4), "totalExtensions"),
    ("small-office", lambda d, ps: ps["totals"].update(enabledExtensions=5), "enabledExtensions"),
    ("small-office", lambda d, ps: ps["extensions"][0].update(registrations=None), "known together"),
    ("small-office", lambda d, ps: ps["sites"][0].update(phonesOffline=4), "more phones offline than it has"),
    ("small-office", lambda d, ps: ps["sites"][1].update(outage=True), "at least 2 phones"),
    ("small-office", lambda d, ps: ps["windows"].update(timezone="America/Nowhere"), "not a known timezone"),
    ("small-office", lambda d, ps: ps["windows"].update(dayStart="2026-12-10T05:00:00Z"), "not the day and month"),
    ("small-office", lambda d, ps: d["sources"]["usage"].update(collectedAt=None), "not the day and month"),
    ("small-office", lambda d, ps: d["sources"]["engine"].update(collectedAt="2026-12-11T15:00:02Z"), "engine.collectedAt is after generatedAt"),
    ("small-office", lambda d, ps: d["organization"].update(name="Cedar Works +1 724 555 0100"), "organization.name carries a phone number"),
    ("small-office", lambda d, ps: ps["problems"].reverse(), "not worst first, then the oldest"),
    ("small-office", lambda d, ps: ps["problems"][1].update(severity="error"), "not worst first, then the oldest"),
])
def test_the_rules_the_schema_cannot_say(name, change, says):
    assert any(says in e for e in _broken(name, change)), _broken(name, change)


def test_ids_times_and_short_numbers_are_not_mistaken_for_phone_numbers_or_addresses():
    assert check.invariants(sample("small-office")) == []
    doc = sample("small-office")
    doc["phoneSystems"][0]["problems"][0]["message"] = "Extension 12345678 (v1.2.3) has not been connected since 10.5 minutes ago."
    assert check.invariants(doc) == []
    doc["phoneSystems"][0]["sites"][0]["name"] = "Office 2026-12-11"
    assert check.invariants(doc) == []


# ---- the review's findings (2026-12-11) ----

def _restart_grace():
    """The 2026-12-11 replay: the engine source is fresh, but FreeSWITCH restarted (an engine event holds), so every endpoint reads unknown
    and so does each site (STEP5-PLAN §3.1, §3.5); nothing opens or closes."""
    doc = sample("small-office")
    ps = doc["phoneSystems"][0]
    for x in ps["extensions"]:
        if x["kind"] != "other":
            x["verdict"] = "unknown"
    for s in ps["sites"]:
        s.update(phonesOffline=None, outage=None)
    return doc


def test_a_site_reads_null_while_its_state_is_unknown_even_with_the_engine_seen():
    doc = _restart_grace()
    assert doc["sources"]["engine"]["state"] == "ok"
    assert schema_errors(doc) == [] and check.invariants(doc) == []
    v = values(doc, proposed_points=True)
    assert not [k for k in v if k.startswith("site_")], "not known: no reading, never outage false"
    assert v["ext_100_registered"] is True and v["registered_extension_count"] == 2.0, "the registrations were read"
    half = _restart_grace()
    half["phoneSystems"][0]["sites"][0]["outage"] = False
    assert any("known together" in e for e in check.invariants(half))


def test_new_mode_writes_no_false_while_the_rules_hold_an_extension_unknown():
    """The 2026-12-11 replay again, with FreeSWITCH's registrations all collapsed: the engine source is ok, every registration is gone and
    every verdict reads unknown. New mode's false for a monitored extension with no registration would be the false alarm the hold exists
    to prevent, so it is written only where the verdict is known; a registration the engine still reports is written in both modes."""
    doc = _restart_grace()
    ext = lambda v: {k: x for k, x in v.items() if k.startswith("ext_")}  # noqa: E731
    assert ext(values(doc, ext_mode="new")) == ext(values(doc)) == {
        "ext_100_registered": True, "ext_101_registered": True, "ext_102_registered": False}, "200 (monitored, none) is not written"
    ps = doc["phoneSystems"][0]
    for x in ps["extensions"]:
        x.update(registered=False, registrations={"fixed": 0, "soft": 0, "app": 0})
    ps["totals"]["registeredExtensions"] = 0
    assert schema_errors(doc) == [] and check.invariants(doc) == []
    assert ext(values(doc, ext_mode="new")) == ext(values(doc)) == {}
    assert values(doc, ext_mode="new")["registered_extension_count"] == 0.0, "the count is today's, in both modes"
    ps["extensions"][-1]["verdict"] = "offline"                                       # 200 judged again: new mode's false is back
    assert ext(values(doc, ext_mode="new")) == {"ext_200_registered": False}


def test_a_door_stations_false_is_written_only_while_its_verdict_is_known():
    doc = sample("with-door")
    front, side = (f"phone_{p['id']}_registered" for p in doc["phoneSystems"][0]["phones"])
    assert (values(doc)[front], values(doc)[side]) == (True, False), "working and offline: both written"
    for p in doc["phoneSystems"][0]["phones"]:
        p["verdict"] = "unknown"                                                      # the rules hold it: the engine restarted
    for x in doc["phoneSystems"][0]["extensions"]:
        if x["kind"] == "door":
            x.update(verdict="unknown")
    assert schema_errors(doc) == [] and check.invariants(doc) == []
    for mode in ("legacy", "new"):
        v = values(doc, ext_mode=mode)
        assert (v[front], side in v) == (True, False), "a registration that answered is still true; no false while held"


def test_outage_is_the_site_state_now_and_its_problem_outlives_it_until_it_closes():
    doc = sample("two-timezones")
    chicago = doc["phoneSystems"][0]["sites"][1]
    chicago.update(phonesOffline=1, outage=False)  # a phone came back: the outage cleared, its site_offline problem not closed yet
    doc["phoneSystems"][0]["extensions"][3].update(registered=True, registrations={"fixed": 1, "soft": 0, "app": 0}, verdict="working",
                                                   since="2026-12-11T14:58:00Z")
    doc["phoneSystems"][0]["totals"]["registeredExtensions"] = 4
    assert schema_errors(doc) == [] and check.invariants(doc) == []
    assert any(p["code"] == "site_offline" for p in doc["phoneSystems"][0]["problems"])
    chicago["outage"] = True
    assert any("all of at least 2 phones offline" in e for e in check.invariants(doc)), "outage means all of them offline now"


@pytest.mark.parametrize("source,age,refused", [
    ("engine", 60, False), ("engine", 61, False), ("engine", 62, True), ("engine", 7200, True),
    ("usage", 600, False), ("usage", 602, True), ("usage", 3 * 3600, True),
])
def test_an_ok_source_is_fresh_at_generated_at(source, age, refused):
    doc = sample("small-office")
    made = figures.t(doc["generatedAt"])
    read = (made - timedelta(seconds=age)).isoformat().replace("+00:00", "Z")
    doc["sources"][source]["collectedAt"] = read
    if source == "usage":  # the usage read sets the windows; this one is on the same day
        assert figures.windows("America/New_York", figures.t(read))[0] == figures.t(doc["phoneSystems"][0]["windows"]["dayStart"])
    assert schema_errors(doc) == []
    assert any(f"sources.{source} is ok but was read" in e for e in check.invariants(doc)) is refused
    v = values(doc)
    first = "ext_102_registered" if source == "engine" else "cdr_count_7d"
    assert (first not in v) is refused, "PhotonConsole's copy holds an ok source to its window too"
    assert check.FRESH_S == points.FRESH_S and check.SLACK_S == points.SLACK_S


def test_an_ok_source_with_a_time_the_mapper_cannot_read_is_not_ok():
    doc = sample("small-office")
    doc["generatedAt"] = "yesterday"
    assert not [k for k in values(doc) if k.startswith(("ext_", "cdr_", "trunk_"))]
    doc = sample("small-office")
    doc["sources"]["engine"]["collectedAt"] = "2026-12-11T14:59:52"  # no offset
    assert "ext_100_registered" not in values(doc)


def test_an_extension_with_a_registration_is_listed_even_outside_v_extensions_as_photonconsole_counts_it():
    ps = sample("with-door")["phoneSystems"][0]
    x = next(x for x in ps["extensions"] if x["extension"] == "120")
    assert (x["kind"], x["enabled"], x["registered"], x["siteId"], x["verdict"]) == ("other", None, True, None, None)
    rec = records("with-door")
    assert "120" not in {e["extension"] for e in rec["v_extensions"]} and "120" in {r["extension"] for r in rec["registrations"]}
    assert figures.figures(rec, "America/New_York", ps["trunks"])["totals"]["registeredExtensions"] == ps["totals"]["registeredExtensions"] == 4
    assert values(sample("with-door"))["ext_120_registered"] is True
    doc = sample("with-door")
    doc["phoneSystems"][0]["extensions"][2].update(registered=False, registrations={"fixed": 0, "soft": 0, "app": 0})
    doc["phoneSystems"][0]["totals"]["registeredExtensions"] = 3
    assert any("not in v_extensions and with no registration" in e for e in check.invariants(doc)), "listed from nothing"


def test_display_names_fit_photonconsoles_column_and_keep_their_label():
    doc = sample("with-door")
    ps = doc["phoneSystems"][0]
    ps["trunks"][0]["name"], ps["phones"][0]["name"], ps["sites"][0]["name"] = "T" * 200, "P" * 200, "S" * 200
    assert schema_errors(doc) == [] and check.invariants(doc) == []
    named = {r["key"]: r["display_name"] for r in poll(doc, {"proposed_points": True})}
    assert max(len(n) for n in named.values()) == points.MAX_NAME
    assert named["trunk_sip_minutes_month_outbound"].endswith("… Outbound Minutes This Month")
    assert named["phone_5a9848d8a6ae54ffa728cfb8a2fc9040_registered"].endswith("… Registered")
    assert named["site_55555555555545558555555555555555_phones_offline"].endswith("… Phones Offline")
    assert named["trunk_sip_minutes_today"] == "T" * (points.MAX_NAME - len(" Minutes Today") - 1) + "… Minutes Today"


def test_trunk_points_go_only_under_a_saved_key_so_no_history_moves():
    doc = sample("two-timezones")
    htc_only = copy.deepcopy(doc)
    htc_only["phoneSystems"][0]["trunks"] = [t for t in htc_only["phoneSystems"][0]["trunks"] if t["id"] == "htc"]
    saved = points.trunk_keys_for(htc_only)
    assert saved == {"htc": "sip"} and values(htc_only)["trunk_sip_minutes_month"] == 38.1
    # backup appears; its id sorts first, but htc keeps sip because the poller saved it
    assert points.trunk_keys_for(doc, {"trunk_keys": saved}) == {"htc": "sip", "backup": "sip2"}
    v = values(doc, trunk_keys=saved)
    assert (v["trunk_sip_minutes_month"], v["trunk_sip2_minutes_month"]) == (38.1, 6.7)
    # a poller that skips trunk_keys_for writes nothing for the unsaved trunk, never another trunk's history
    raw = {k: r["value"] for k, r in by_key(points.readings_for(doc, {"trunk_keys": saved})).items()}
    assert raw["trunk_sip_minutes_month"] == 38.1 and not [k for k in raw if k.startswith("trunk_sip2_")]
    assert not [k for k in by_key(points.readings_for(doc, {})) if k.startswith("trunk_")]
    for f in (points.readings_for, points.trunk_keys_for):
        with pytest.raises(points.FeedError, match="share the PhotonConsole trunk key sip"):
            f(doc, {"trunk_keys": {"htc": "sip", "backup": "sip"}})


@pytest.mark.parametrize("message,says", [
    ("The phone was last seen at 10.10.0.21.", "carries an address"),
    ("Seen from 2001:db8:85a3::8a2e:370:7334 last", "carries an address"),
    ("Seen from 2001:0db8:85a3:0000:0000:8a2e:0370:7334 last", "carries an address"),
    ("Seen from fe80::1 last", "carries an address"),
    ("Seen from ::1 last", "carries an address"),
    ("Call from (724) 555-0100 missed.", "phone number in full"),
    ("Offline since 2026-12-10 21:15 UTC.", None),
    ("Offline since 2026-12-10T21:15:33Z, at 14:59:52 and 9:41 a.m.", None),
    ("Firmware 1.0.10.21.3 on the Side gate.", None),
    ("Call from 724 555 0100 on 2026-12-10.", "phone number in full"),
])
def test_addresses_and_full_numbers_are_found_and_dates_and_times_are_not(message, says):
    doc = sample("small-office")
    doc["phoneSystems"][0]["problems"][0]["message"] = message
    errors = check.invariants(doc)
    assert (errors == []) if says is None else any(says in e for e in errors), errors


@pytest.mark.parametrize("tz,now,day,month", [
    # Havana springs forward at midnight: 00:00 does not exist, so Postgres takes the offset before the jump (-05:00)
    ("America/Havana", "2026-03-08T17:00:00Z", "2026-03-08T05:00:00Z", "2026-03-01T05:00:00Z"),
    # and falls back to midnight: 00:00 happens twice, so Postgres takes the offset after (-05:00), not the first one (04:00Z)
    ("America/Havana", "2026-11-01T17:00:00Z", "2026-11-01T05:00:00Z", "2026-11-01T05:00:00Z"),
    ("America/Santiago", "2026-09-06T17:00:00Z", "2026-09-06T04:00:00Z", "2026-09-01T04:00:00Z"),
    ("America/New_York", "2026-03-08T17:00:00Z", "2026-03-08T05:00:00Z", "2026-03-01T05:00:00Z"),
    ("America/New_York", "2026-11-01T17:00:00Z", "2026-11-01T04:00:00Z", "2026-11-01T04:00:00Z"),
])
def test_the_windows_where_midnight_is_skipped_or_repeated_are_postgres_ones_and_check_agrees(tz, now, day, month):
    assert figures.windows(tz, figures.t(now)) == (figures.t(day), figures.t(month))
    doc = sample("small-office")
    doc["generatedAt"] = now
    for source in ("engine", "usage"):
        doc["sources"][source]["collectedAt"] = now
    doc["phoneSystems"][0]["windows"] = {"timezone": tz, "dayStart": day, "monthStart": month}
    assert [e for e in check.invariants(doc) if "windows" in e] == []
    if (tz, now) == ("America/Havana", "2026-11-01T17:00:00Z"):
        doc["phoneSystems"][0]["windows"].update(dayStart="2026-11-01T04:00:00Z", monthStart="2026-11-01T04:00:00Z")
        assert any("local midnights" in e for e in check.invariants(doc)), "the first of the two midnights is not the one Postgres gives"
