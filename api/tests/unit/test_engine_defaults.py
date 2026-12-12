"""A new domain's standard rows (app/engine/defaults.py): the pinned contract for FusionPBX 5.5.12, as recorded from FusionPBX's own
`upgrade.php --defaults` on a scratch engine (engine/scratch/defaults_contract.py), and the rows built from it for one domain."""
import hashlib
import json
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
