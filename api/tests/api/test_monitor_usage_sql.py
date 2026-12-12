"""The usage figures' SQL (app/monitor/usage.py; docs/STEP5-PLAN.md §3.11, WP5) in Postgres, read as the monitor's login reads an engine
(fpbx.reader: the GATE 1c columns withheld, so a query that touched network_addr would fail here). It equals contract/console-feed/
figures.py on every sample's records, and the values worked out by hand from PhotonConsole's query text (photon
api/app/pollers/fusionpbx.py), the ties included: rounding half to even, ends before starts in the peak sweep, strictly after now - 7 days.
The day and month windows are Postgres' own where clocks change at midnight (Havana, Santiago), which figures.local_midnight and
contract/console-feed/check.py follow."""
from __future__ import annotations

import importlib.util
import json
import pathlib
import uuid

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.pool import NullPool

from app.monitor import usage
from tests.api import fpbx

ROOT = pathlib.Path(__file__).resolve().parents[3] / "contract/console-feed"


def _figures():
    spec = importlib.util.spec_from_file_location("console_feed_figures_sql", ROOT / "figures.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


figures = _figures()
SAMPLES = sorted(p.name[: -len(".records.json")] for p in ROOT.glob("*.records.json"))


@pytest.fixture(scope="module")
def engine_db():
    e = fpbx.create()
    fpbx.create_call_records(e)
    url = fpbx.reader(e, "fpbx_usage_reader")
    yield e, create_engine(url, poolclass=NullPool)
    fpbx.drop(e)


@pytest.fixture()
def engine(engine_db):
    owner, reader = engine_db
    with owner.begin() as c:
        c.execute(text("truncate v_xml_cdr, v_extensions"))
    return owner, reader


def t(v):
    return figures.t(v)


def load(owner, domain, records):
    """A sample's engine rows into the schema, as FusionPBX holds them (an epoch beside each time; every row with a carrier's address)."""
    with owner.begin() as c:
        for x in records["v_extensions"]:
            c.execute(text("insert into v_extensions (extension_uuid, domain_uuid, extension, enabled) values (:u, :d, :e, :on)"),
                      {"u": str(uuid.uuid4()), "d": domain, "e": x["extension"], "on": x["enabled"]})
        for r in records["v_xml_cdr"]:
            start, end = t(r["start_stamp"]), t(r["end_stamp"])
            c.execute(text("insert into v_xml_cdr (xml_cdr_uuid, domain_uuid, leg, direction, start_stamp, end_stamp, start_epoch, end_epoch, "
                           "billsec, last_app, last_arg, caller_destination, destination_number, network_addr) values (:id, :d, :leg, :dir, "
                           ":s, :e, :se, :ee, :b, :app, :arg, :cd, :dn, '203.0.113.200')"),
                      {"id": r["xml_cdr_uuid"], "d": domain, "leg": r["leg"], "dir": r["direction"], "s": start, "e": end,
                       "se": int(start.timestamp()), "ee": int(end.timestamp()) if end else None, "b": r["billsec"], "app": r["last_app"],
                       "arg": r["last_arg"], "cd": r["caller_destination"], "dn": r["destination_number"]})


def held_of(records):
    return {figures.digits10(h["number"]): h["carrier"] for h in records["held_numbers"]}


def other_domain(owner):
    """Another organization's rows on the same engine: never counted."""
    load(owner, str(uuid.uuid4()), {"v_extensions": [{"extension": "100", "enabled": True}], "v_xml_cdr": [
        {"xml_cdr_uuid": str(uuid.uuid4()), "leg": "a", "direction": "outbound", "start_stamp": "2026-12-11T13:00:00Z",
         "end_stamp": "2026-12-11T13:30:00Z", "billsec": 1800, "last_app": "bridge", "last_arg": None, "caller_destination": None,
         "destination_number": "4125550100"}]})


@pytest.mark.parametrize("name", SAMPLES)
def test_every_samples_figures_equal_figures_py_and_the_sample(engine, name):
    owner, reader = engine
    records = json.loads((ROOT / f"{name}.records.json").read_text())
    sample = json.loads((ROOT / f"{name}.sample.json").read_text())["phoneSystems"][0]
    domain = str(uuid.uuid4())
    load(owner, domain, records)
    other_domain(owner)
    trunks = [usage.Trunk(x["id"], x["engineGatewayId"]) for x in sample["trunks"]]
    zones = [sample["windows"]["timezone"]] + [z for z in ("America/New_York", "America/Chicago") if z != sample["windows"]["timezone"]]
    with reader.connect() as c:
        got = usage.figures(c, domain, t(records["now"]), zones, trunks, held_of(records))
    assert list(got) == zones
    for tz in zones:
        want = figures.figures(records, tz, sample["trunks"])
        g = got[tz]
        assert (t(g["dayStart"]), t(g["monthStart"])) == (want["windows"]["dayStart"], want["windows"]["monthStart"]), tz
        assert {k: g[k] for k in want["totals"] if k in g} == {k: v for k, v in want["totals"].items() if k != "registeredExtensions"}, tz
        assert {x["extension"]: x["enabled"] for x in g["extensions"]} == want["enabled"]
        assert {x["id"]: {k: x[k] for k in want["trunks"][x["id"]]} for x in g["trunks"]} == want["trunks"], tz
        assert all(x["inboundAttribution"] == "dialed_number_carrier" for x in g["trunks"])
    own = got[sample["windows"]["timezone"]]                                         # and exactly what the sample says
    assert (own["dayStart"], own["monthStart"]) == (sample["windows"]["dayStart"], sample["windows"]["monthStart"])
    assert {k: own[k] for k in ("cdrCount7d", "enabledExtensions", "totalExtensions", "concurrentCallsPeakMonth")} \
        == {k: sample["totals"][k] for k in ("cdrCount7d", "enabledExtensions", "totalExtensions", "concurrentCallsPeakMonth")}
    for x in sample["trunks"]:
        mine = next(y for y in own["trunks"] if y["id"] == x["id"])
        assert {k: mine[k] for k in ("engineGatewayId", "minutesToday", "minutesMonth", "minutesMonthInbound", "minutesMonthOutbound",
                                    "channelsPeakMonth")} == {k: x[k] for k in ("engineGatewayId", "minutesToday", "minutesMonth",
                                                                                 "minutesMonthInbound", "minutesMonthOutbound",
                                                                                 "channelsPeakMonth")}


# ---- golden values, worked out by hand from PhotonConsole's query text ----

NOW = "2026-12-15T15:00:00Z"            # 10:00 in New York: today began 05:00Z, the month on Dec 1 at 05:00Z; seven days back is Dec 8 15:00Z
G1, G2 = "5b0c8f3e-2a71-5d94-8e6b-3f1a7c9d2e40", "7d2e1f0a-4b3c-5a69-9e8d-1c2b3a4f5e60"   # htc's gateway, backup's


def row(n, direction, start, end, billsec, leg="a", app=None, arg=None, dialed=None, dest=None):
    return {"xml_cdr_uuid": f"c0a50000-0000-4000-8000-{n:012d}", "leg": leg, "direction": direction, "start_stamp": start, "end_stamp": end,
            "billsec": billsec, "last_app": app, "last_arg": arg, "caller_destination": dialed, "destination_number": dest}


GOLDEN = {
    "now": NOW,
    "v_extensions": [{"extension": "101", "enabled": True}, {"extension": "102", "enabled": False}, {"extension": "103", "enabled": True}],
    "held_numbers": [{"number": "+17245550100", "carrier": "htc"}, {"number": "+17245550101", "carrier": "backup"}],
    "v_xml_cdr": [
        # 1: out on htc today, 1215 s (20.25 min: PhotonConsole's round() gives 20.2, Postgres' would give 20.3)
        row(1, "outbound", "2026-12-15T14:00:00Z", "2026-12-15T14:20:15Z", 1215, app="bridge", arg=f"sofia/gateway/{G1}/14125551234"),
        # 2: out on htc earlier this month, 600 s; not in the 7 days
        row(2, "outbound", "2026-12-03T16:00:00Z", "2026-12-03T16:10:00Z", 600, app="bridge", arg=f"sofia/gateway/{G1}/14125551235"),
        # 3: out on htc on Nov 30 at 11:00 New York time: last month, so in nothing
        row(3, "outbound", "2026-11-30T16:00:00Z", "2026-11-30T16:05:00Z", 300, app="bridge", arg=f"sofia/gateway/{G1}/14125551236"),
        # 4: in to htc's number, the a-leg, today, 290 s
        row(4, "inbound", "2026-12-15T13:00:00Z", "2026-12-15T13:05:00Z", 290, dialed="+17245550100", dest="101"),
        # 5: its b-leg toward the phone: a row (7 days, the peak) but no trunk's minutes or channels
        row(5, "inbound", "2026-12-15T13:00:00Z", "2026-12-15T13:05:00Z", 290, leg="b", dialed="+17245550100", dest="101"),
        # 6: in to backup's number on Dec 10, 60 s
        row(6, "inbound", "2026-12-10T12:00:00Z", "2026-12-10T12:01:00Z", 60, dialed="+17245550101", dest="102"),
        # 7: in, dialed number unknown to us, but routed to htc's number (destination_number): htc's, 70 s, today
        row(7, "inbound", "2026-12-15T13:02:00Z", "2026-12-15T13:03:00Z", 70, dialed="+14125550000", dest="7245550100"),
        # 8: out on htc today, unanswered (billsec 0): a channel, no minutes
        row(8, "outbound", "2026-12-15T14:30:00Z", "2026-12-15T14:30:20Z", 0, app="bridge", arg=f"sofia/gateway/{G1}/14125551237"),
        # 9: no end yet: counted in the 7 days, in no peak
        row(9, "outbound", "2026-12-15T14:10:00Z", None, 0, app="bridge", arg=f"sofia/gateway/{G1}/14125551238"),
        # 10: exactly 7 days ago: not in the 7 days (strictly after)
        row(10, "inbound", "2026-12-08T15:00:00Z", "2026-12-08T15:01:00Z", 0, dialed="+17245559999", dest="103"),
        # 11: out on backup yesterday, 1800 s
        row(11, "outbound", "2026-12-14T10:00:00Z", "2026-12-14T10:30:00Z", 1800, app="bridge", arg=f"sofia/gateway/{G2}/14125551239"),
        # 12: htc's gateway, but transferred, not bridged: no trunk's
        row(12, "outbound", "2026-12-15T14:05:00Z", "2026-12-15T14:06:00Z", 60, app="transfer", arg=f"sofia/gateway/{G1}/14125551240"),
        # 13: starts as 7 ends (13:03:00): ends first on a tie, so the peak stays 3
        row(13, "inbound", "2026-12-15T13:03:00Z", "2026-12-15T13:04:00Z", 60, dialed="+17245559999", dest="103"),
    ],
}
GOLDEN_FIGURES = {
    "dayStart": "2026-12-15T05:00:00Z", "monthStart": "2026-12-01T05:00:00Z",
    # rows 1, 4, 5, 6, 7, 8, 9, 11, 12, 13 (not 2, 3: older; not 10: exactly 7 days)
    "cdrCount7d": 10,
    "enabledExtensions": 2, "totalExtensions": 3,
    # Dec 15: 13:00 rows 4 and 5 (2), 13:02 row 7 (3), 13:03 row 7 ends then row 13 starts (2, 3), 13:04 (2), 13:05 (0)
    "concurrentCallsPeakMonth": 3,
    "trunks": {
        # today 1, 4, 7 = 1575 s = 26.25 (26.2); month + row 2 = 2175 s = 36.25 (36.2); in 4, 7 = 360 s (6.0); out 1, 2 = 1815 s = 30.25 (30.2);
        # channels: 4 and 7 together at 13:02 (row 8 has no minutes but is a channel; row 5 is a b-leg)
        "htc": {"minutesToday": 26.2, "minutesMonth": 36.2, "minutesMonthInbound": 6.0, "minutesMonthOutbound": 30.2, "channelsPeakMonth": 2},
        # month 6 and 11 = 1860 s (31.0), none today; in 60 s (1.0), out 1800 s (30.0); never two at once
        "backup": {"minutesToday": 0.0, "minutesMonth": 31.0, "minutesMonthInbound": 1.0, "minutesMonthOutbound": 30.0, "channelsPeakMonth": 1},
    },
}


def test_the_golden_values_worked_out_by_hand_from_photonconsoles_query_text(engine):
    owner, reader = engine
    domain = str(uuid.uuid4())
    load(owner, domain, GOLDEN)
    other_domain(owner)
    trunks = [usage.Trunk("backup", G2), usage.Trunk("htc", G1)]
    with reader.connect() as c:
        [(tz, got)] = usage.figures(c, domain, t(NOW), ["America/New_York"], trunks, held_of(GOLDEN)).items()
    assert tz == "America/New_York"
    assert {k: got[k] for k in GOLDEN_FIGURES if k != "trunks"} == {k: v for k, v in GOLDEN_FIGURES.items() if k != "trunks"}
    assert got["extensions"] == [{"extension": "101", "enabled": True}, {"extension": "102", "enabled": False},
                                 {"extension": "103", "enabled": True}]
    assert {x["id"]: {k: v for k, v in x.items() if k not in ("id", "engineGatewayId", "inboundAttribution")} for x in got["trunks"]} \
        == GOLDEN_FIGURES["trunks"]
    assert [x["engineGatewayId"] for x in got["trunks"]] == [G2, G1]
    # figures.py, worked out in Python from the same rows, agrees
    want = figures.figures(GOLDEN, "America/New_York", [{"id": "htc", "engineGatewayId": G1}, {"id": "backup", "engineGatewayId": G2}])
    assert want["trunks"] == GOLDEN_FIGURES["trunks"] and want["totals"]["concurrentCallsPeakMonth"] == 3 and want["totals"]["cdrCount7d"] == 10


def test_an_engine_with_no_rows_reads_zero_not_nothing(engine):
    _owner, reader = engine
    with reader.connect() as c:
        got = usage.figures(c, str(uuid.uuid4()), t(NOW), ["America/New_York"], [usage.Trunk("htc", G1)], {})["America/New_York"]
    assert (got["cdrCount7d"], got["totalExtensions"], got["concurrentCallsPeakMonth"], got["extensions"]) == (0, 0, 0, [])
    assert got["trunks"] == [{"id": "htc", "engineGatewayId": G1, "minutesToday": 0.0, "minutesMonth": 0.0, "minutesMonthInbound": 0.0,
                              "minutesMonthOutbound": 0.0, "inboundAttribution": "dialed_number_carrier", "channelsPeakMonth": 0}]


def test_enabled_reads_the_same_whether_fusionpbx_keeps_it_as_text_or_boolean(engine):
    owner, reader = engine
    domain = str(uuid.uuid4())
    with owner.begin() as c:
        c.execute(text("alter table v_extensions alter column enabled type text using enabled::text"))
        try:
            for ext, on in (("101", "true"), ("102", "false"), ("103", None)):
                c.execute(text("insert into v_extensions (extension_uuid, domain_uuid, extension, enabled) values (gen_random_uuid(), :d, :e, :on)"),
                          {"d": domain, "e": ext, "on": on})
            got = usage.figures(c, domain, t(NOW), ["UTC"], [], {})["UTC"]
        finally:
            c.execute(text("truncate v_extensions"))
            c.execute(text("alter table v_extensions alter column enabled type boolean using enabled::boolean"))
    assert (got["enabledExtensions"], got["totalExtensions"]) == (1, 3)
    assert [x["enabled"] for x in got["extensions"]] == [True, False, False]


# ---- the windows, where midnight is skipped or happens twice ----

@pytest.mark.parametrize("tz,now,day,month", [
    # Havana springs forward at midnight: 00:00 does not exist, so Postgres takes the offset before the jump (-05:00)
    ("America/Havana", "2026-03-08T17:00:00Z", "2026-03-08T05:00:00Z", "2026-03-01T05:00:00Z"),
    # and falls back to midnight: 00:00 happens twice, so Postgres takes the offset after (-05:00), not the first one (04:00Z)
    ("America/Havana", "2026-11-01T17:00:00Z", "2026-11-01T05:00:00Z", "2026-11-01T05:00:00Z"),
    # the evening before Havana's spring-forward: an ordinary midnight in winter time
    ("America/Havana", "2026-03-08T04:30:00Z", "2026-03-07T05:00:00Z", "2026-03-01T05:00:00Z"),
    # Santiago springs forward at midnight too
    ("America/Santiago", "2026-09-06T17:00:00Z", "2026-09-06T04:00:00Z", "2026-09-01T04:00:00Z"),
    ("America/New_York", "2026-03-08T17:00:00Z", "2026-03-08T05:00:00Z", "2026-03-01T05:00:00Z"),
    ("America/New_York", "2026-11-01T17:00:00Z", "2026-11-01T04:00:00Z", "2026-11-01T04:00:00Z"),
    ("UTC", "2026-12-31T23:59:59Z", "2026-12-31T00:00:00Z", "2026-12-01T00:00:00Z"),
])
def test_the_windows_are_postgres_own_and_figures_py_agrees(engine, tz, now, day, month):
    _owner, reader = engine
    with reader.connect() as c:
        got = usage.windows(c, tz, t(now))
    assert got == (t(day), t(month)) == figures.windows(tz, t(now))
    with reader.connect() as c:
        whole = usage.figures(c, str(uuid.uuid4()), t(now), [tz], [], {})[tz]
    assert (whole["dayStart"], whole["monthStart"]) == (day, month)


def test_the_monitors_login_cannot_read_the_withheld_columns_and_does_not_need_them(engine):
    _owner, reader = engine
    with reader.connect() as c:
        with pytest.raises(Exception, match="permission denied"):
            c.execute(text("select network_addr from v_xml_cdr limit 1")).all()
    with reader.connect() as c:
        assert usage.figures(c, str(uuid.uuid4()), t(NOW), ["UTC"], [usage.Trunk("htc", G1)], {"7245550100": "htc"})["UTC"]["cdrCount7d"] == 0
