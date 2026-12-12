"""Migration 0015's tables and their models (docs/STEP5-PLAN.md §3.9, WP4), in Postgres: the models match what the migration made, the
check constraints hold the rules' own vocabularies, one open problem per kind and subject, the endpoint id never changes, a snapshot
stored through the models (app/monitor/store.py) comes back equal, so a restart of the monitor loses nothing, and the monitor's write of a
problem keeps what others wrote to it since its load. Who sees which row is tests/api/test_rls.py's."""
from __future__ import annotations

import re
import uuid
from dataclasses import replace

import pytest
from sqlalchemy import String, select, text, update
from sqlalchemy.exc import IntegrityError

from app import models
from app.db import SystemSession, owner_engine
from app.models import (EndpointSetting, EndpointStatus, InstanceHealth, MonitorProblem, MonitorState, PbxInstance, StatusEvent,
                        SystemStatus)
from app.monitor import rules, store
from app.monitor.classify import MonitorSettings
from tests.api.conftest import as_person
from tests.unit.test_monitor_store import ENDPOINT, HEALTH, IID, PS, SNAP, TENANT, at

TABLES = ("instance_health", "system_status", "endpoint_status", "endpoint_setting", "status_event", "problem", "monitor_state")


def _db_columns(table):
    with owner_engine.connect() as c:
        return {r[0]: (r[1] == "YES", r[2]) for r in c.execute(text(
            "select column_name, is_nullable, character_maximum_length from information_schema.columns "
            "where table_schema = 'public' and table_name = :t"), {"t": table})}


def _checked(name):
    """The values a check constraint allows, as the database holds it."""
    with owner_engine.connect() as c:
        definition = c.execute(text("select pg_get_constraintdef(oid) from pg_constraint where conname = :n"), {"n": name}).scalar_one()
    return set(re.findall(r"'([^']*)'", definition))


def test_the_models_match_what_the_migration_made():
    def shape(c):
        return c.nullable, c.type.length if isinstance(c.type, String) else None
    for table in TABLES:
        assert _db_columns(table) == {c.name: shape(c) for c in models.Base.metadata.tables[table].columns}, table
    instance = models.Base.metadata.tables["pbx_instance"].columns
    new = ("monitor", "monitor_database_url_sealed", "maintenance_until")
    assert {k: v for k, v in _db_columns("pbx_instance").items() if k in new} == {k: shape(instance[k]) for k in new}


def test_the_check_constraints_hold_the_rules_own_vocabularies():
    assert _checked("ck_problem_kind") == set(rules.KINDS)                         # emergency_route_down and the reserved fraud_breaker too
    assert _checked("ck_problem_audience") == set(rules.AUDIENCES) and _checked("ck_problem_whose") == set(rules.WHOSE)
    assert _checked("ck_problem_severity") == set(rules.SEVERITIES) >= {k.severity for k in rules.KINDS.values()}
    assert {k.audience for k in rules.KINDS.values()} <= set(rules.AUDIENCES) and {k.whose for k in rules.KINDS.values()} <= set(rules.WHOSE)
    assert _checked("ck_instance_health_state") == set(rules.INSTANCE_STATES)
    assert _checked("ck_endpoint_status_state") == _checked("ck_endpoint_status_remembered_state") == set(rules.ENDPOINT_STATES)
    assert _checked("ck_endpoint_status_reason") == set(rules.REASONS) == set(rules.OFFLINE_REASONS) | set(rules.UNKNOWN_REASONS)
    assert set(rules.UNKNOWN_REASONS) >= set(rules.HOLD_REASONS)
    assert _checked("ck_endpoint_setting_expect") == set(rules.EXPECT)
    assert _checked("ck_status_event_subject_type") == set(rules.SUBJECT_TYPES)
    # (tests/unit/test_monitor_timelines.py holds every cycle of every timeline to these tuples)


def test_the_endpoint_id_never_changes():
    """Stored rows, admins' expectations and Step 4's phones all hold it: uuid5 of phone system, kind and document key, in a fixed namespace."""
    ps = "0b5e8c1a-0000-4000-8000-0000000000a1"
    assert rules.endpoint_id(ps, "user", "ada") == "bc9d90dc-be68-5f3b-a95a-d0ed720d5325"
    assert rules.endpoint_id(ps, "door", "ada") == "81159a1b-05d3-5d23-a0fd-931db1e292bc"


def test_a_snapshot_stored_through_the_models_comes_back_equal():
    other = replace(ENDPOINT, id=rules.endpoint_id(PS, "door", "gate"), kind="door", doc_key="gate", extension="150", devices=(),
                    app_devices=(), companions=(), state="working", reason=None, removed_at=None)
    snap = replace(SNAP, endpoints={**SNAP.endpoints, other.id: other},
                   problems=SNAP.problems + (replace(SNAP.problems[0], id=None, kind="engine_down", subject=f"instance:{IID}", tenant_id=None,
                                                     site_id=None, audience="staff", closed_at=None, close_reason=None),))
    with SystemSession() as s:
        s.add(InstanceHealth(**store.health_columns(snap, at(60))))
        for ps in store.systems_of(snap):
            s.add(SystemStatus(phone_system_id=uuid.UUID(ps), tenant_id=uuid.UUID(TENANT), rules_state=store.system_state(snap, ps)))
        for e in snap.endpoints.values():
            s.add(EndpointStatus(**store.endpoint_columns(e)))
        for p in snap.problems:
            s.add(MonitorProblem(**store.problem_columns(p)))                    # a new one gets its id here
        s.commit()
    with SystemSession() as s:
        health = s.get(InstanceHealth, uuid.UUID(IID))
        loaded = store.load(IID, health.rules_state, s.execute(select(SystemStatus)).scalars().all(),
                            s.execute(select(EndpointStatus)).scalars().all(), s.execute(select(MonitorProblem)).scalars().all())
    assert (health.state, health.agent_ok, health.error, health.uptime_s) == ("engine_down", True, "TimeoutError", HEALTH.uptime_s)
    assert health.agent_version is None and health.profiles == [] and health.operations is None      # from a failure: nothing reported
    new = next(p for p in loaded.problems if p.subject == f"instance:{IID}")
    assert new.id is not None
    assert replace(loaded, problems=tuple(sorted((replace(p, id=None) if p is new else p for p in loaded.problems), key=lambda p: p.subject))) \
        == replace(snap, problems=tuple(sorted(snap.problems, key=lambda p: p.subject)))


def test_the_panes_columns_keep_what_the_latest_answer_said_through_a_failure():
    well = replace(SNAP, health=replace(HEALTH, last=replace(HEALTH.last, error=None), state="ok"))
    with SystemSession() as s:
        s.add(InstanceHealth(**store.health_columns(well, at(30))))
        s.commit()
    with SystemSession() as s:
        row = s.get(InstanceHealth, uuid.UUID(IID))
        for k, v in store.health_columns(replace(well, health=replace(well.health, last=rules.StatusRead.failed(at(60), "AgentTimeout"))),
                                         at(60)).items():
            setattr(row, k, v)
        s.commit()
    with SystemSession() as s:
        row = s.get(InstanceHealth, uuid.UUID(IID))
    assert (row.agent_ok, row.error, row.collected_at) == (False, "AgentTimeout", at(60))
    assert (row.agent_version, row.freeswitch, row.operations) == ("0.3.0", "FreeSWITCH Version 1.10.12", ["live", "status"])
    assert row.profiles == [{"name": "internal", "state": "RUNNING"}, {"name": "external", "state": "RUNNING"}]


def test_one_open_problem_per_kind_and_subject():
    def add(kind="site_offline", subject="site:x", closed=False):
        with SystemSession() as s:
            s.add(MonitorProblem(kind=kind, subject=subject, severity="error", whose="site", audience="customer", tenant_id=uuid.UUID(TENANT),
                                 cleared_at=at(0) if closed else None, closed_at=at(0) if closed else None))
            s.commit()
    add(closed=True)
    add()
    add(kind="phone_offline")                                                     # another kind on the same subject is its own problem
    with pytest.raises(IntegrityError):
        add()
    add(closed=True)                                                              # closed ones are history: any number
    with SystemSession() as s:
        assert len(s.execute(select(MonitorProblem)).scalars().all()) == 4


def _row(model, **values):
    """A row as the rules would write it (fresh ids and subject, so no key or open problem is shared), with `values` over it."""
    base = {
        MonitorProblem: lambda: dict(kind="site_offline", subject=f"site:{uuid.uuid4()}", severity="error", whose="site", audience="customer",
                                     tenant_id=uuid.uuid4()),
        EndpointStatus: lambda: dict(id=uuid.uuid4(), tenant_id=uuid.uuid4(), phone_system_id=uuid.uuid4(), site_id=uuid.uuid4(), kind="user",
                                     doc_key="ada", extension="101"),
        EndpointSetting: lambda: dict(phone_system_id=uuid.uuid4(), endpoint_id=uuid.uuid4(), tenant_id=uuid.uuid4()),
        InstanceHealth: lambda: dict(instance_id=uuid.uuid4()),
        StatusEvent: lambda: dict(subject_type="site", subject_id="x", to_state="ok"),
        MonitorState: lambda: dict(),
    }[model]()
    return model(**{**base, **values})


@pytest.mark.parametrize("model,values,check", [
    (MonitorProblem, {"kind": "pager_on_fire"}, "ck_problem_kind"),                       # a kind the rules do not have
    (MonitorProblem, {"tenant_id": None}, "ck_problem_customer_tenant"),                  # a customer row nobody would see
    (MonitorProblem, {"closed_at": at(0)}, "ck_problem_closed"),                          # closed but never cleared
    (MonitorProblem, {"whose": "nobody"}, "ck_problem_whose"),
    (MonitorProblem, {"audience": "everyone"}, "ck_problem_audience"),
    (MonitorProblem, {"severity": "fatal"}, "ck_problem_severity"),
    (MonitorProblem, {"acknowledged_at": at(0)}, "ck_problem_acknowledged"),                # acknowledged by nobody
    (MonitorProblem, {"acknowledged_by": uuid.uuid4()}, "ck_problem_acknowledged"),          # by someone, never
    (MonitorProblem, {"note": "ISP ticket 123"}, "ck_problem_acknowledged"),                # a note with no acknowledgement
    (EndpointStatus, {"state": "gone"}, "ck_endpoint_status_state"),
    (EndpointStatus, {"reason": "unplugged"}, "ck_endpoint_status_reason"),
    (EndpointStatus, {"kind": "app"}, "ck_endpoint_status_kind"),
    (EndpointStatus, {"pending_state": "working"}, "ck_endpoint_status_pending_state"),
    (EndpointStatus, {"remembered_state": "asleep"}, "ck_endpoint_status_remembered_state"),
    (EndpointSetting, {"expect": "sure"}, "ck_endpoint_setting_expect"),
    (InstanceHealth, {"state": "fine"}, "ck_instance_health_state"),
    (StatusEvent, {"subject_type": "phone"}, "ck_status_event_subject_type"),
    (MonitorState, {"id": 2}, "ck_monitor_state_single"),                                 # one row
])
def test_the_checks_refuse_what_the_rules_never_write(model, values, check):
    with SystemSession() as s:
        s.add(_row(model))                                                        # as the rules write it: taken
        s.commit()
    with SystemSession() as s:
        s.add(_row(model, **values))
        with pytest.raises(IntegrityError, match=check):
            s.commit()


def test_a_staff_row_needs_no_organization():
    with SystemSession() as s:
        s.add(_row(MonitorProblem, audience="staff", tenant_id=None, kind="engine_down", whose="photon"))
        s.commit()


def test_an_endpoint_is_one_row_per_phone_system_kind_and_document_key():
    spec = dict(tenant_id=uuid.UUID(TENANT), phone_system_id=uuid.UUID(PS), site_id=uuid.uuid4(), kind="user", doc_key="ada", extension="101")
    with SystemSession() as s:
        s.add(EndpointStatus(id=uuid.UUID(rules.endpoint_id(PS, "user", "ada")), **spec))
        s.commit()
    with SystemSession() as s:
        s.add(EndpointStatus(id=uuid.uuid4(), **spec))
        with pytest.raises(IntegrityError):
            s.commit()


def test_events_take_the_rules_events_and_number_themselves():
    with SystemSession() as s:
        for ev in (rules.Event(at(0), "endpoint", ENDPOINT.id, "working", "offline", "absent", TENANT, ENDPOINT.site_id),
                   rules.Event(at(1), "instance", IID, "ok", "engine_down", "profile internal not running " + "x" * 400)):
            s.add(StatusEvent(**store.event_columns(ev)))
        s.commit()
    with SystemSession() as s:
        rows = s.execute(select(StatusEvent).order_by(StatusEvent.id)).scalars().all()
    assert [r.id for r in rows] == [1, 2] and rows[0].tenant_id == uuid.UUID(TENANT) and rows[1].tenant_id is None
    assert len(rows[1].detail) == store.DETAIL_MAX and rows[0].at == at(0)


def test_a_new_instance_has_the_monitors_defaults():
    with SystemSession() as s:
        s.add(PbxInstance(name="engine-new", hostname="fusionpbx"))
        s.commit()
    with owner_engine.connect() as c:                                             # the database's own defaults, not the model's
        c.execute(text("insert into pbx_instance (id, name, hostname) values (gen_random_uuid(), 'engine-raw', 'fusionpbx')"))
        c.commit()
    with SystemSession() as s:
        for i in s.execute(select(PbxInstance)).scalars():
            assert (i.monitor, i.monitor_database_url_sealed, i.maintenance_until) == ({}, "", None), i.name
            assert MonitorSettings.from_json(i.monitor) == MonitorSettings()


def test_the_monitors_write_keeps_an_acknowledgement_and_the_notices_made_since_its_load(world):
    """The monitor writes back only what the rules change (store.problem_updates). An admin's acknowledgement (the API, as the person) and
    the notices (alerts, WP7, as the system), written between the monitor's load and its write, survive it: a kept problem's new words, its
    clearing and its close."""
    want = rules.Want("site_offline", f"site:{world.a1}", "Main office lost its connection.", at(0), tenant_id=world.a, site_id=world.a1,
                      instance_id=IID, data={"cause": "site"})

    def load():
        with SystemSession() as s:
            return [store.problem_from_row(r) for r in s.execute(select(MonitorProblem).where(MonitorProblem.closed_at.is_(None))).scalars()]

    def write(problems):
        with SystemSession() as s:
            s.execute(update(MonitorProblem), [store.problem_updates(p) for p in problems])
            s.commit()

    def notice(**values):
        with SystemSession() as s:
            s.execute(update(MonitorProblem).values(**values))
            s.commit()

    with SystemSession() as s:
        s.add(MonitorProblem(**store.problem_columns(rules.track([], [want], at(0)).opened[0])))
        s.commit()
    snap = load()                                                                 # the monitor's load
    with as_person(world.pid("a-owner")) as s:                                    # then the API: an acknowledgement
        assert s.execute(text("update problem set acknowledged_at = now(), acknowledged_by = :me, note = 'ISP ticket 123'"),
                         {"me": world.pid("a-owner")}).rowcount == 1
        s.commit()
    notice(notified_at=at(300))                                                   # and alerts: the start notice
    write(rules.track(snap, [replace(want, words="Main office is still offline.")], at(315)).kept)
    snap = load()
    notice(note="ISP ticket 124")                                                 # changed again meanwhile (as the system, for brevity)
    write(rules.track(snap, [], at(330)).cleared)
    snap = load()
    notice(recovery_notified_at=at(600))
    write(rules.track(snap, [], at(630)).closed)
    with SystemSession() as s:
        row = s.execute(select(MonitorProblem)).scalar_one()
    assert (row.words, row.last_seen_at, row.cleared_at, row.closed_at, row.close_reason) == (
        "Main office is still offline.", at(315), at(330), at(630), "recovered")
    assert (row.acknowledged_by, row.note, row.notified_at, row.recovery_notified_at) == (world.pid("a-owner"), "ISP ticket 124", at(300),
                                                                                          at(600))
    assert row.acknowledged_at is not None
