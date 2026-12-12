"""A new domain's standard rows (app/engine/defaults.py): the pinned contract for FusionPBX 5.5.12, as recorded from FusionPBX's own
`upgrade.php --defaults` on a scratch engine (engine/scratch/defaults_contract.py), and the rows built from it for one domain."""
import hashlib
import json
import re
import uuid

import pytest

from app.engine import defaults

D, NAME = "0b5e8c1a-0000-4000-8000-0000000000d0", "a.example.test"
D2, NAME2 = "0b5e8c1a-0000-4000-8000-0000000000d9", "b.example.test"


@pytest.fixture(scope="module")
def contract():
    return defaults.contract_for("5.5.12")


def test_the_contract_is_the_reviewed_recording_of_fusionpbx_5_5_12(contract):
    raw = defaults.contract_file("5.5.12").read_bytes()
    assert hashlib.sha256(raw).hexdigest() == defaults.CONTRACTS["5.5.12"]
    assert contract["fusionpbx"] == "5.5.12" and contract["fusionpbx_commit"] == "0d7a9866f98cf63b9e1d6f5e8db52fc72f1b6049"
    assert contract["counts"] == {"dialplans": 32, "details": 335} and len(contract["dialplans"]) == 32
    assert sum(len(d["details"]) for d in contract["dialplans"]) == 335
    names = {d["row"]["dialplan_name"] for d in contract["dialplans"]}
    # The feature codes PhotonVox's own dial plans and documents use, and the two a publish switches off (eavesdrop, intercept).
    assert {"recordings", "page", "page-extension", "valet_park", "valet_park_auto", "eavesdrop", "intercept-ext", "group-intercept",
            "domain-variables", "conf-xfer"} <= names
    contexts = {d["row"]["dialplan_context"] for d in contract["dialplans"]}
    assert contexts == {defaults.DOMAIN_NAME, "conf-xfer@" + defaults.DOMAIN_NAME}
    assert len({d["row"]["app_uuid"] for d in contract["dialplans"]}) == 32         # FusionPBX's own identity for each (its import's key)
    text = json.dumps(contract)
    assert "new.vox.test" not in text and "d0000000-0000-4000-8000-00000000000a" not in text    # what it was recorded with is marked out


def test_an_unknown_version_or_a_changed_file_is_refused(tmp_path):
    for v in (None, "", "5.5.13", "6.0.0"):
        with pytest.raises(defaults.ContractError, match="no reviewed new-domain contract"):
            defaults.contract_for(v)
    with pytest.raises(defaults.ContractError, match="is missing"):
        defaults.contract_for("5.5.12", read=lambda p: (_ for _ in ()).throw(FileNotFoundError(p)))
    raw = defaults.contract_file("5.5.12").read_bytes()
    with pytest.raises(defaults.ContractError, match="not the reviewed one"):
        defaults.contract_for("5.5.12", read=lambda p: raw + b" ")
    other = json.dumps({"fusionpbx": "5.5.11"}).encode()
    pins = {**defaults.CONTRACTS, "5.5.12": hashlib.sha256(other).hexdigest()}
    with pytest.MonkeyPatch.context() as m:
        m.setattr(defaults, "CONTRACTS", pins)
        with pytest.raises(defaults.ContractError, match="says it is for 5.5.11"):
            defaults.contract_for("5.5.12", read=lambda p: other)


def test_a_domains_rows_carry_its_id_name_and_ids_derived_from_them(contract):
    r = defaults.build(contract, D, NAME)
    assert len(r.dialplans) == 32 and len(r.details) == 335
    assert {x["domain_uuid"] for x in r.dialplans + r.details} == {D}
    assert all(NAME in x["dialplan_context"] for x in r.dialplans) and all(x["dialplan_uuid"] in x["dialplan_xml"] for x in r.dialplans)
    assert not any("@@" in json.dumps(x) for x in r.dialplans + r.details)
    ids = [x["dialplan_uuid"] for x in r.dialplans] + [x["dialplan_detail_uuid"] for x in r.details]
    assert len(set(ids)) == len(ids) and all(uuid.UUID(i).version == 5 for i in ids)
    again = defaults.build(contract, D, NAME)
    assert [x["dialplan_uuid"] for x in again.dialplans] == [x["dialplan_uuid"] for x in r.dialplans]       # a retry addresses the same rows
    assert {x["dialplan_uuid"] for x in defaults.build(contract, D2, NAME2).dialplans}.isdisjoint(ids)       # another domain: other ids


def test_each_dial_plan_with_a_pin_gets_its_own_random_one(contract):
    r = defaults.build(contract, D, NAME)
    pins = {}
    for d in r.details:
        if (d["dialplan_detail_data"] or "").startswith("pin_number="):
            pins.setdefault(d["dialplan_uuid"], set()).add(d["dialplan_detail_data"][len("pin_number="):])
    assert len(pins) == 6 and all(len(p) == 1 for p in pins.values())          # page, page-extension, eavesdrop, recordings, disa, ring-group-forward
    values = [next(iter(p)) for p in pins.values()]
    assert all(len(v) == 8 and v.isdigit() for v in values) and len(set(values)) == len(values)
    eavesdrop = next(x for x in r.dialplans if x["dialplan_name"] == "eavesdrop")
    assert f"pin_number={next(iter(pins[eavesdrop['dialplan_uuid']]))}" in eavesdrop["dialplan_xml"]     # the XML names the same PIN
    fixed = defaults.build(contract, D, NAME, pin=lambda: "12345678")
    assert sum("pin_number=12345678" in (x["dialplan_detail_data"] or "") for x in fixed.details) == 6
    assert len(defaults.new_pin()) == defaults.PIN_LENGTH == 8


def test_rows_read_back_normalize_to_the_contract_whatever_the_driver_returned(contract):
    r = defaults.build(contract, D, NAME)
    assert defaults.normalize(r.dialplans, r.details, D, NAME) == contract["dialplans"]
    assert defaults.compare(defaults.normalize(r.dialplans, r.details, D, NAME), contract) == []
    as_read = [{**x, "dialplan_uuid": uuid.UUID(x["dialplan_uuid"]), "app_uuid": uuid.UUID(x["app_uuid"])} for x in r.dialplans]
    assert defaults.normalize(list(reversed(as_read)), list(reversed(r.details)), D, NAME) == contract["dialplans"]


def test_differences_from_the_contract_are_named(contract):
    r = defaults.build(contract, D, NAME)
    rows = defaults.normalize(r.dialplans, r.details, D, NAME)
    assert defaults.compare(rows[1:], contract) == [f"missing: {rows[0]['row']['dialplan_name']} ({rows[0]['row']['app_uuid']})"]
    extra = {"row": {**rows[0]["row"], "app_uuid": "00000000-0000-4000-8000-000000000000", "dialplan_name": "hand"}, "details": []}
    assert defaults.compare(rows + [extra], contract) == ["not in the contract: hand (00000000-0000-4000-8000-000000000000)"]
    changed = [{**rows[0], "row": {**rows[0]["row"], "dialplan_enabled": not rows[0]["row"]["dialplan_enabled"]}}] + rows[1:]
    assert defaults.compare(changed, contract) == [f"{rows[0]['row']['dialplan_name']}: dialplan_enabled differ"]
    fewer = [{**rows[0], "details": rows[0]["details"][1:]}] + rows[1:]
    assert defaults.compare(fewer, contract) == [f"{rows[0]['row']['dialplan_name']}: details differ ({len(rows[0]['details']) - 1} found, "
                                                 f"{len(rows[0]['details'])} in the contract)"]


# ---- what PhotonVox never writes: the EXCLUDED dial plans (listen-in and the like; Connor, 2026-12-12) ----

# The review of every one of FusionPBX 5.5.12's 32 standard per-domain dial plans: written, or never and why. A new contract (another FusionPBX
# version) fails here until its dial plans are reviewed the same way.
REVIEWED = {
    "domain-variables": "written", "call-limit": "written", "call_block": "written", "speed_dial": "written", "default_language": "written",
    "user_hold_music": "written", "caller_id": "written", "default_caller_id": "written", "default_hold_music": "written", "page": "written",
    "page-extension": "written",            # one-way: page.lua joins the paged phone muted (flags{mute}); behind a PIN
    "number_queue": "written", "recordings": "written", "disa": "written", "wake-up": "written", "valet_park": "written",
    "valet_park_auto": "written", "valet_park_in": "written", "valet_park_out": "written", "operator": "written", "call_screen": "written",
    "ring-group-forward": "written", "extension_queue": "written",
    "eavesdrop": defaults.LISTEN_IN, "intercept-ext": defaults.LISTEN_IN, "group-intercept": defaults.LISTEN_IN,
    "user_record": defaults.UNSURE, "record_all": defaults.UNSURE, "nway_conference": defaults.UNSURE, "conf-xfer": defaults.UNSURE,
    "bind_digit_action": defaults.UNSURE, "provision": defaults.UNSURE,
}
# What lets one person hear, join or take another's call or audio, as a dial plan would run it: these applications, and these scripts.
REACH_IN = re.compile(r'application="(eavesdrop|intercept|three_way|conference|record_session|userspy|bind_digit_action)"'
                      r'|uuid_record|data="(eavesdrop|intercept|intercept_group|three_way)\.lua|app\.lua provision')


def test_every_standard_dial_plan_was_reviewed_and_the_excluded_ones_are_named_by_their_fusionpbx_ids(contract):
    by_app = {d["row"]["app_uuid"]: d["row"]["dialplan_name"] for d in contract["dialplans"]}
    assert sorted(by_app.values()) == sorted(REVIEWED)
    assert {a: n for a, (n, _k, _w) in defaults.EXCLUDED.items()} == {a: n for a, n in by_app.items() if REVIEWED[n] != "written"}
    assert all(defaults.EXCLUDED[a][1] == REVIEWED[n] and defaults.EXCLUDED[a][2] for a, n in by_app.items() if a in defaults.EXCLUDED)


def test_every_dial_plan_that_can_reach_into_anothers_call_is_excluded(contract):
    flagged = {d["row"]["dialplan_name"] for d in contract["dialplans"] if REACH_IN.search(d["row"]["dialplan_xml"])}
    assert flagged == {"eavesdrop", "intercept-ext", "group-intercept", "user_record", "record_all", "nway_conference", "conf-xfer",
                       "bind_digit_action", "provision"}
    assert flagged <= {n for n, _k, _w in defaults.EXCLUDED.values()}


def test_what_is_written_is_the_contract_without_the_excluded(contract):
    w = defaults.wanted(contract)
    assert w["counts"] == {"dialplans": 23, "details": 186} and len(w["dialplans"]) == 23 and contract["counts"]["dialplans"] == 32
    assert not {d["row"]["app_uuid"] for d in w["dialplans"]} & set(defaults.EXCLUDED)
    assert w["fusionpbx"] == "5.5.12" and w["dialplans"] == [d for d in contract["dialplans"] if d["row"]["app_uuid"] not in defaults.EXCLUDED]
    r = defaults.build(w, D, NAME)
    assert not any(x in json.dumps(r.dialplans) for x in ("eavesdrop.lua", "intercept.lua", "intercept_group.lua", "record_session"))
