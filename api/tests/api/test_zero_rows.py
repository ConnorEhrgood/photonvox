"""The takeover's zero-row publish, at the writer (docs/CALL-HANDLING-PLAN.md, phase 0): a Hickory-shaped domain (tests/golden_cases.py: the takeover
fixture with ring times, forwards on busy and no answer, and Do Not Disturb set by hand on some extensions) adopted, then published with no new
setting, writes nothing at all: not one row inserted, updated or removed, not even an update date, no cache entry to clear. The same writer does write
a row when the document does change one, and puts back what was edited by hand in a column the document names. The builder-level form of the same
assertions is tests/unit/test_golden.py."""
from __future__ import annotations

import copy
import json
import os

import pytest
from sqlalchemy import create_engine, text

from app.engine import writer
from app.engine.fusionpbx import KEYS, TABLES
from tests import golden_cases as g
from tests import takeover_fixture as F

SCHEMA = "fpbx_zero"


def _type(col, values):
    if col.endswith("_uuid"):
        return "uuid"
    v = next((x for x in values if x is not None), None)
    return {bool: "boolean", int: "numeric", list: "json", dict: "json"}.get(type(v), "text")


@pytest.fixture()
def eng():
    """The Hickory-shaped domain in tables shaped by its own rows (as tests/api/test_takeover.py makes them), with the dates a live engine has."""
    e = create_engine(os.environ["MIGRATE_DATABASE_URL"], connect_args={"options": f"-c search_path={SCHEMA}"})
    export = g.hickory_export()
    with e.begin() as c:
        c.execute(text(f"drop schema if exists {SCHEMA} cascade; create schema {SCHEMA}"))
        c.execute(text("create table v_domains (domain_uuid uuid primary key, domain_name text, domain_enabled boolean)"))
        c.execute(text("insert into v_domains values (:d, :n, true), (:o, 'other.example.test', true)"), {"d": F.D, "n": F.DOMAIN, "o": F.OTHER})
        for t, rows in export["tables"].items():
            cols = {}
            for r in rows:
                for k, v in r.items():
                    cols.setdefault(k, []).append(v)
            cols.setdefault("domain_uuid", [None])
            if t == "v_extensions":
                cols.setdefault("password", ["x"])
            if t == "v_voicemails":
                cols.setdefault("voicemail_password", ["x"])
            if t == "v_ring_groups":
                cols.setdefault("ring_group_extension", [None])
            if t == "v_ring_group_destinations":
                cols.setdefault("destination_number", [None])
            key = KEYS.get(t) or next(k for k in cols if k.endswith("_uuid") and k.startswith(t[2:].rstrip("s").split("_")[0]))
            cols.setdefault(key, [None])
            body = ", ".join(f"{k} {'timestamptz' if k.endswith('_date') else _type(k, v)}" + (" primary key" if k == key else "") for k, v in cols.items())
            c.execute(text(f"create table {t} ({body})"))
            for r in rows:
                names = list(r)
                c.execute(text(f"insert into {t} ({', '.join(names)}) values ({', '.join('cast(:' + n + ' as json)' if isinstance(r[n], (list, dict)) else ':' + n for n in names)})"),
                          {n: json.dumps(v) if isinstance(v, (list, dict)) else v for n, v in r.items()})
        c.execute(text("update v_extensions set password = 'sip-secret-' || extension; update v_voicemails set voicemail_password = '1234'"))
    yield e
    with e.begin() as c:
        c.execute(text(f"drop schema {SCHEMA} cascade"))
    e.dispose()


def snapshot(e):
    with e.connect() as c:
        return {t: sorted(json.dumps(dict(r), sort_keys=True, default=str) for r in c.execute(text(f"select * from {t}")).mappings())
                for t in ("v_extensions", "v_voicemails", "v_destinations", "v_dialplans", "v_dialplan_details", "v_ivr_menus", "v_ivr_menu_options",
                          "v_ring_groups", "v_ring_group_destinations")}


def publish(e, document, previous=()):
    with e.begin() as c:
        return writer.write(c, g.hickory_build(document), F.D, previous)


def test_a_publish_of_the_adopted_document_with_no_new_setting_writes_not_one_row(eng):
    document = json.loads((g.GOLDEN / "docs/hickory-shaped.document.json").read_text())
    # The build is the frozen one: this test builds over an adoption the same code makes, so without this a change to what the plan writes would move both
    # sides together and the publish would still write nothing (the frozen files are the contract with the phone system as it is today).
    frozen = json.loads(g.path("hickory-shaped", "rows").read_text())
    assert g.rows_of(g.hickory_build(document)) == frozen and g._plain(g.hickory_proof()["adoption"]["meanings"]) == frozen["meanings"]
    before = snapshot(eng)
    first = publish(eng, document)
    total = sum(len(g.hickory_build(document).rows[t]) for t in TABLES)
    assert (first.inserted, first.updated, first.removed) == (0, 0, 0) and first.unchanged == total == 21
    assert first.cache == [] and first.new_secrets == {}
    again = publish(eng, document, previous=first.manifest)          # and the next publish, which knows what the last one wrote
    assert (again.inserted, again.updated, again.removed, again.unchanged) == (0, 0, 0, total) and again.cache == []
    assert snapshot(eng) == before                                    # not even an update date moved, in any table
    with eng.connect() as c:                                          # the values set by hand, and the ones phone users keep, are where they were
        ext = {r.extension: r for r in c.execute(text("select * from v_extensions where domain_uuid = :d"), {"d": F.D})}
    assert (ext["100"].call_timeout, ext["101"].call_timeout, ext["701"].call_timeout) == (25, 45, 120)
    assert ext["100"].forward_no_answer_enabled is True and ext["100"].forward_no_answer_destination == "102" and ext["100"].forward_busy_destination == "*99102"
    assert ext["100"].password == "sip-secret-100"


def test_a_document_that_does_change_one_object_writes_that_objects_rows_only(eng):
    document = copy.deepcopy(json.loads((g.GOLDEN / "docs/hickory-shaped.document.json").read_text()))
    document["users"]["u-101"]["name"] = "Senior Pastor"
    before = snapshot(eng)
    res = publish(eng, document)
    assert (res.inserted, res.removed) == (0, 0) and res.updated == 2              # the extension row and its voicemail box row
    after = snapshot(eng)
    assert {t for t in before if before[t] != after[t]} == {"v_extensions", "v_voicemails"}
    with eng.connect() as c:
        row = c.execute(text("select effective_caller_id_name, call_timeout, forward_no_answer_enabled, forward_busy_enabled from v_extensions "
                             "where domain_uuid = :d and extension = '101'"), {"d": F.D}).one()
    assert row.effective_caller_id_name == "Senior Pastor" and row.call_timeout == 45         # the hand-set ring time survived the rebuild
