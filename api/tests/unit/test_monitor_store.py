"""What the monitor keeps between cycles, as the database holds it (app/monitor/store.py; STEP5-PLAN WP4), with no database: every piece of
a snapshot back equal to what was stored, the pane's columns, a stored state that cannot be read starting the instance again from
nothing, a problem's update holding only what the rules change, and the expectations read by phone system. tests/unit/
test_monitor_timelines.py runs every timeline again with the monitor restarted before every cycle; tests/api/test_monitor_models.py stores
through the models in Postgres."""
import json
import uuid
from dataclasses import fields, replace
from datetime import datetime, timedelta, timezone

import pytest

from app.monitor import store
from app.monitor.classify import Device
from app.monitor.rules import (KINDS, RECOVER_AFTER, Cycle, Endpoint, Event, GatewayState, InstanceState, Problem, Snapshot, StatusRead,
                               Tracked, Want, endpoint_id, track)

T0 = datetime(2026, 12, 11, 15, 0, 0, 123456, tzinfo=timezone.utc)
IID, PS, TENANT, SITE = (str(uuid.uuid4()) for _ in range(4))


def at(seconds):
    return T0 + timedelta(seconds=seconds)


def as_stored(value):
    return json.loads(json.dumps(value))


READ = StatusRead(at(0), True, None, (("internal", "RUNNING"), ("external", "RUNNING")), 864000, 40, "0.3.0", "FreeSWITCH Version 1.10.12",
                  ("live", "status"), 2, (("0b5e8c1a-0000-4000-8000-0000000000a1", "external", "REGED"),))
HEALTH = InstanceState(IID, "engine_down", at(-300), replace(READ, at=at(30), error="TimeoutError"), at(30), at(20), 2, at(-300),
                       "event socket: TimeoutError", 864000, 40, at(-900), "engine_down", at(-600), 44, "event_socket", at(-300), True)
GATEWAY = GatewayState("0b5e8c1a-0000-4000-8000-0000000000a1", "external", "FAIL_WAIT", "DOWN", True, 3, at(-60), at(-60))
DESK = Device("desk", "internal", "reachable", True, 300, "Grandstream", "GXP2170", "1.0.11.23", "Grandstream GXP2170 1.0.11.23")
APP = Device("app", "apps", "other", None, 60, None, None, None, "PhotonVox-Gateway/0.2.0 device=8c1d…", "8c1d")
ENDPOINT = Endpoint(endpoint_id(PS, "user", "ada"), PS, TENANT, "user", "ada", "101", "Ada", SITE, "unknown", "engine", at(10), "offline",
                    at(-20), 2, "offline", at(-20), at(-86400), at(-30), (DESK,), (APP,), True, at(-5), True, 300, ("Zoiper rv2.10",), True)
PROBLEM = Problem("site_offline", f"site:{SITE}", "customer", "site", "error", "Main campus lost its connection.", at(-600), at(-300), at(0),
                  TENANT, SITE, IID, {"phones": 3, "together": 3, "cause": "site"}, at(-10), at(-5), "recovered", str(uuid.uuid4()),
                  at(-1), at(-4), at(-2), str(uuid.uuid4()), "ISP ticket 123")
DESK_AND_APP = (DESK, APP)
SNAP = Snapshot(HEALTH, {ENDPOINT.id: ENDPOINT}, {PS: at(-45)}, {GATEWAY.name: GATEWAY}, {SITE: "unknown"}, (PROBLEM,),
                {PS: (at(-30), "AgentTimeout")})


def test_every_field_of_every_piece_is_set_here_so_the_round_trips_below_prove_each_one():
    """A field left at its default would round-trip by luck: each piece above sets every field away from it (whether or not the rules
    would ever combine them so)."""
    for value in (HEALTH, HEALTH.last, GATEWAY, ENDPOINT, PROBLEM):
        same = [f.name for f in fields(value) if getattr(value, f.name) == f.default]
        assert same == [], (type(value).__name__, same)
    assert [f.name for f in fields(Device) if all(getattr(d, f.name) == f.default for d in DESK_AND_APP)] == []     # the two between them


def test_a_snapshot_comes_back_equal_through_its_rows():
    systems = [{"phone_system_id": uuid.UUID(k), "rules_state": as_stored(store.system_state(SNAP, k))} for k in store.systems_of(SNAP)]
    endpoints = [as_stored_row(store.endpoint_columns(e)) for e in SNAP.endpoints.values()]
    problems = [as_stored_row(store.problem_columns(p)) for p in SNAP.problems]
    assert store.load(IID, as_stored(store.health_state(SNAP)), systems, endpoints, problems) == SNAP


def as_stored_row(row):
    return {k: as_stored(v) if isinstance(v, (dict, list)) else v for k, v in row.items()}


def test_ids_are_uuids_in_the_rows_and_text_in_the_rules():
    row = store.endpoint_columns(ENDPOINT)
    assert {k: type(row[k]) for k in store.ENDPOINT_IDS} == {k: uuid.UUID for k in store.ENDPOINT_IDS}
    assert row["devices"] == [{"class": "desk", "vendor": "Grandstream", "model": "GXP2170", "firmware": "1.0.11.23", "profile": "internal",
                               "ping": "reachable", "expires_s": 300, "ua": "Grandstream GXP2170 1.0.11.23", "reachable": True}]
    assert row["app_devices"][0]["device"] == "8c1d" and row["companions"] == ["Zoiper rv2.10"]
    p = store.problem_columns(PROBLEM)
    assert all(isinstance(p[k], uuid.UUID) for k in store.PROBLEM_IDS)
    fresh = store.problem_columns(replace(PROBLEM, id=None, tenant_id=None, site_id=None, acknowledged_by=None))
    assert "id" not in fresh and (fresh["tenant_id"], fresh["site_id"], fresh["acknowledged_by"]) == (None, None, None)
    assert store.problem_from_row({**fresh, "id": None}) == replace(PROBLEM, id=None, tenant_id=None, site_id=None, acknowledged_by=None)


def test_rows_may_be_model_instances_too():
    class Row:
        def __init__(self, cols):
            self.__dict__.update(cols)
    assert store.endpoint_from_row(Row(as_stored_row(store.endpoint_columns(ENDPOINT)))) == ENDPOINT
    assert store.problem_from_row(Row(store.problem_columns(PROBLEM))) == PROBLEM


def test_an_old_agents_read_and_a_fresh_instance_come_back_equal():
    old = StatusRead(at(0), True, None, (("internal", "RUNNING"),), 100, 3, "0.1.0", None, None, None, None)
    for h in (InstanceState(IID), replace(InstanceState(IID), last=old), replace(InstanceState(IID), last=StatusRead.failed(at(0), "ConnectError"))):
        assert store.instance_from_json(as_stored(store.instance_json(h))) == h


def test_the_panes_columns_come_from_the_rules_and_from_an_answer_that_carried_them():
    cols = store.health_columns(replace(SNAP, health=replace(HEALTH, last=READ, state="ok")), at(60))
    assert cols["instance_id"] == uuid.UUID(IID) and cols["collected_at"] == at(60) and (cols["state"], cols["state_since"]) == ("ok", at(-300))
    assert (cols["agent_ok"], cols["error"], cols["agent_version"], cols["freeswitch"], cols["calls"]) == (True, None, "0.3.0",
                                                                                                         "FreeSWITCH Version 1.10.12", 2)
    assert cols["operations"] == ["live", "status"] and cols["profiles"] == [{"name": "internal", "state": "RUNNING"},
                                                                             {"name": "external", "state": "RUNNING"}]
    assert (cols["uptime_s"], cols["registrations"]) == (864000, 40)
    assert cols["gateways"] == [{"profile": "external", "gateway": GATEWAY.name, "state": "FAIL_WAIT", "status": "DOWN", "down": True,
                                 "since": at(-60).isoformat()}]
    assert cols["rules_state"] == store.health_state(replace(SNAP, health=replace(HEALTH, last=READ, state="ok")))
    json.dumps({k: cols[k] for k in ("operations", "profiles", "gateways", "rules_state")})          # JSON as it is, nothing to convert
    assert store.health_columns(replace(SNAP, health=replace(HEALTH, last=replace(READ, operations=None))), at(60))["operations"] is None
    # A failure (unanswered, or the engine's own) keeps what the latest answer said: those columns are left out of the update.
    reported = {"agent_version", "freeswitch", "calls", "operations", "profiles"}
    for last, ok in ((StatusRead.failed(at(30), "AgentTimeout"), False), (StatusRead.failed(at(30), "TimeoutError", answered=True), True)):
        cols = store.health_columns(replace(SNAP, health=replace(HEALTH, last=last)), at(60))
        assert not reported & set(cols) and (cols["agent_ok"], cols["error"]) == (ok, last.error)
    cols = store.health_columns(Snapshot(InstanceState(IID)), at(60))                 # never read yet
    assert (cols["state"], cols["agent_ok"], cols["error"], cols["gateways"]) == ("unknown", False, None, []) and not reported & set(cols)


def test_a_stored_state_that_cannot_be_read_starts_the_instance_again_from_nothing():
    fresh = (InstanceState(IID), {}, {})
    good = as_stored(store.health_state(SNAP))
    assert store.health_from_state(IID, good) == (HEALTH, {GATEWAY.name: GATEWAY}, {SITE: "unknown"})
    for bad in (None, {}, {"instance": None}, {**good, "gateways": None}, {**good, "sites": []},
                {**good, "instance": {**good["instance"], "state_since": "yesterday"}},
                {**good, "instance": {**good["instance"], "state_since": "2026-12-11T15:00:00"}},     # no offset: refused, never guessed
                {**good, "instance": {k: v for k, v in good["instance"].items() if k != "looping"}}):  # an older monitor's
        assert store.health_from_state(IID, bad) == fresh, bad


def test_another_instances_state_is_not_taken():
    other = str(uuid.uuid4())
    assert store.health_from_state(other, as_stored(store.health_state(SNAP))) == (InstanceState(other), {}, {})


def test_a_phone_systems_state_comes_back_or_starts_again():
    assert store.system_from_state(as_stored(store.system_state(SNAP, PS))) == (at(-45), (at(-30), "AgentTimeout"))
    assert store.system_state(SNAP, "another") == {"live_at": None, "live_failing": None}
    assert store.system_from_state({"live_at": None, "live_failing": None}) == (None, None)
    for bad in (None, {}, {"live_at": "now", "live_failing": None}, {"live_at": None, "live_failing": [None, "x"]},
                {"live_at": None, "live_failing": "x"},
                {"live_at": None, "live_failing": []}, {"live_at": None, "live_failing": [at(0).isoformat()]}):   # too short
        assert store.system_from_state(bad) == (None, None), bad


def test_load_takes_each_phone_systems_reads_and_leaves_out_endpoints_already_removed():
    gone = replace(ENDPOINT, id=endpoint_id(PS, "user", "cy"), doc_key="cy", state="removed", removed_at=at(-15))
    failing_only = {"phone_system_id": uuid.UUID(PS), "rules_state": {"live_at": None, "live_failing": [at(-30).isoformat(), "Refused"]}}
    nothing = {"phone_system_id": uuid.uuid4(), "rules_state": {}}
    snap = store.load(IID, None, [failing_only, nothing], [store.endpoint_columns(e) for e in (ENDPOINT, gone)], [])
    assert snap == Snapshot(InstanceState(IID), {ENDPOINT.id: ENDPOINT}, {}, {}, {}, (), {PS: (at(-30), "Refused")})
    assert store.systems_of(SNAP) == [PS] and store.systems_of(Snapshot(InstanceState(IID))) == []


def test_an_event_is_a_row_with_its_detail_cut_to_the_column():
    ev = Event(at(0), "endpoint", ENDPOINT.id, "working", "offline", "x" * 400, TENANT, SITE)
    row = store.event_columns(ev)
    assert row == {"at": at(0), "tenant_id": uuid.UUID(TENANT), "site_id": uuid.UUID(SITE), "subject_type": "endpoint",
                   "subject_id": ENDPOINT.id, "from_state": "working", "to_state": "offline", "detail": "x" * store.DETAIL_MAX}
    platform = store.event_columns(Event(at(0), "instance", IID, None, "blind"))
    assert (platform["tenant_id"], platform["site_id"], platform["detail"], platform["from_state"]) == (None, None, None, None)


def test_a_time_without_its_offset_is_refused():
    with pytest.raises(ValueError, match="without its offset"):
        store._dt("2026-12-11T15:00:00")
    assert store._dt(None) is None and store._dt(at(0).isoformat()) == at(0)


# ---- a problem's writers ----

FIXED = ("id", "kind", "subject", "audience", "whose", "severity", "opened_at", "tenant_id", "instance_id")     # set once, at the insert


def test_every_problem_column_has_one_writer():
    names = [f.name for f in fields(Problem)]
    assert sorted(names) == sorted(FIXED + store.PROBLEM_RULES + store.PROBLEM_OTHERS)
    assert len(set(FIXED + store.PROBLEM_RULES + store.PROBLEM_OTHERS)) == len(names)


def test_track_changes_a_stored_problem_only_in_what_problem_updates_writes():
    """Kept (with new words, data and site), cleared, closed after its hold, closed by force, held while frozen, and a kind with no hold:
    every other column comes out as it went in, so leaving it out of the update loses nothing."""
    open_ = replace(PROBLEM, cleared_at=None, closed_at=None, close_reason=None)
    want = Want(PROBLEM.kind, PROBLEM.subject, "Main campus is still offline.", at(-900), tenant_id=TENANT, site_id=str(uuid.uuid4()),
                data={"phones": 4})
    call = replace(open_, kind="emergency_call", subject="call:x")
    now = at(60)
    outs = [track([open_], [want], now).kept, track([open_], [], now).cleared, track([replace(open_, cleared_at=now - RECOVER_AFTER)], [], now).closed,
            track([open_], [], now, forced={open_.subject: "removed"}).closed, track([open_], [], now, frozen={open_.subject}).kept,
            track([call], [], now).closed]
    assert [len(o) for o in outs] == [1] * len(outs) and KINDS["emergency_call"].hold.total_seconds() == 0
    for out, before in zip(outs, [open_] * 5 + [call]):
        changed = [f.name for f in fields(Problem) if getattr(out[0], f.name) != getattr(before, f.name)]
        assert set(changed) <= set(store.PROBLEM_RULES), changed
    assert {f for o in outs for f in store.PROBLEM_RULES if getattr(o[0], f) != getattr(open_, f)} >= {"words", "data", "site_id",
                                                                                                       "last_seen_at", "cleared_at"}


def test_an_update_holds_the_id_and_what_the_rules_change_and_never_the_notices_nor_the_acknowledgement():
    row = store.problem_updates(PROBLEM)
    assert list(row) == ["id", *store.PROBLEM_RULES]
    assert row["id"] == uuid.UUID(PROBLEM.id) and row["site_id"] == uuid.UUID(PROBLEM.site_id) and row["data"] == dict(PROBLEM.data)
    assert not set(row) & set(store.PROBLEM_OTHERS)
    assert set(store.problem_columns(PROBLEM)) >= set(store.PROBLEM_OTHERS)          # the insert has them all (null for a new problem)
    with pytest.raises(ValueError, match="has no id"):
        store.problem_updates(replace(PROBLEM, id=None))


def test_problems_just_opened_get_ids_the_same_in_the_cycle_and_its_snapshot():
    kept = replace(PROBLEM, closed_at=None, close_reason=None)
    opened = replace(PROBLEM, kind="phone_offline", subject="endpoint:x", id=None, closed_at=None, close_reason=None, notified_at=None,
                     acknowledged_at=None, acknowledged_by=None, note=None)
    stray = replace(opened, kind="emergency_call", subject="call:y")              # one without an id that this cycle did not open: left
    c = Cycle(Snapshot(InstanceState(IID), problems=(kept, opened, stray)), (), Tracked(opened=(opened,), kept=(kept,)), None, {})
    named = store.with_problem_ids(c, new_id=lambda: "p-1")
    assert named.tracked.opened == (replace(opened, id="p-1"),) and named.tracked.kept == (kept,)
    assert named.snapshot.problems == (kept, replace(opened, id="p-1"), stray)
    assert store.with_problem_ids(named, new_id=lambda: "p-2") == named               # named once
    by_default = store.with_problem_ids(c)                                         # a fresh UUID, as text like every id in the rules
    assert by_default.tracked.opened[0].id == str(uuid.UUID(by_default.tracked.opened[0].id)) == by_default.snapshot.problems[1].id


def test_expectations_are_read_by_phone_system_and_endpoint_together():
    """A row under another phone system with this one's endpoint id (staff may write one for any id) never sets this one's endpoint."""
    other = str(uuid.uuid4())

    class Row:
        def __init__(self, **cols):
            self.__dict__.update(cols)
    rows = [{"phone_system_id": uuid.UUID(PS), "endpoint_id": uuid.UUID(ENDPOINT.id), "expect": "yes"},
            Row(phone_system_id=uuid.UUID(other), endpoint_id=uuid.UUID(ENDPOINT.id), expect="no"),
            Row(phone_system_id=uuid.UUID(PS), endpoint_id=uuid.UUID(endpoint_id(PS, "door", "gate")), expect="no")]
    assert store.expects_of(PS, rows) == {ENDPOINT.id: "yes", endpoint_id(PS, "door", "gate"): "no"}
    assert store.expects_of(other, rows) == {ENDPOINT.id: "no"} and store.expects_of(str(uuid.uuid4()), rows) == {}
