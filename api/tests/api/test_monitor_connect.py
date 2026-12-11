"""The monitor's connections against Postgres (docs/STEP5-PLAN.md §3.2, WP3): `service.connect_monitor` gives read-only sessions under its own
name, with its own statement timeout, its sealed login where one is set, at most one connection per instance at a time, each cut after its
hold, none left open after the block. And the operator's
`set-monitor` / `set-monitor-db` on the real schema: refused until migration 0015 (WP4) adds their columns, stored and audited once it has.
The test database stands in for an engine's: what is checked is how the monitor connects, not what it reads."""
from __future__ import annotations

import io
import json
import os
import threading
import uuid

import pytest
from sqlalchemy import select, text

from app import crypto, manage
from app.db import SystemSession, owner_engine
from app.engine import service
from app.engine.agent import MonitorAgent, NoAgentError
from app.models import AuditLog, PbxInstance

COLUMNS = {"monitor", "monitor_database_url_sealed"} <= set(PbxInstance.__table__.columns.keys())


def instance(url=None, monitor_url=None, agent=None):
    i = PbxInstance(id=uuid.uuid4(), name=f"engine-{uuid.uuid4().hex[:6]}", hostname="fusionpbx",
                    database_url_sealed=crypto.seal(url or os.environ["SYSTEM_DATABASE_URL"]), agent=agent or {"kind": "none"},
                    agent_secret_sealed=crypto.seal("s" * 40) if agent else "")
    if monitor_url is not None:
        i.monitor_database_url_sealed = crypto.seal(monitor_url) if monitor_url else ""     # migration 0015's column (WP4); getattr until then
    return i


def monitor_connections(expect: int = 0, within: float = 2) -> int:
    """The monitor's connections open on the database now. A backend leaves pg_stat_activity a moment after its client closes, so a count
    different from `expect` is looked at again for up to `within` seconds."""
    import time
    deadline = time.monotonic() + within
    while True:
        with owner_engine.connect() as c:
            n = c.execute(text("select count(*) from pg_stat_activity where application_name = 'photonvox-monitor'")).scalar()
        if n == expect or time.monotonic() > deadline:
            return n
        time.sleep(0.05)


def test_the_monitors_sessions_are_read_only_named_and_closed_after_the_block():
    with service.connect_monitor(instance()) as (eng, agent):
        assert isinstance(agent, service.NoAgent)
        with pytest.raises(NoAgentError):
            agent.status()
        with eng.connect() as c:
            row = c.execute(text("select current_user, current_setting('default_transaction_read_only'), "
                                 "current_setting('application_name'), current_setting('lock_timeout'), "
                                 "current_setting('statement_timeout'), current_setting('client_connection_check_interval')")).one()
            assert tuple(row) == ("vox_system", "on", "photonvox-monitor", "5s", "10s", "2s")       # whatever the role sets
            assert monitor_connections(1) == 1
            with pytest.raises(Exception, match="read-only transaction"):
                c.execute(text("create table monitor_was_here (a int)"))
        assert monitor_connections() == 0                                  # no pool: closed as soon as it is released
    assert monitor_connections() == 0


def test_the_sealed_monitoring_login_is_used_where_one_is_set():
    with service.connect_monitor(instance(monitor_url=os.environ["DATABASE_URL"],
                                          agent={"kind": "http", "url": "http://10.2.1.21:8781"})) as (eng, agent):
        with eng.connect() as c:
            assert c.execute(text("select current_user")).scalar() == "vox_app"
        assert isinstance(agent, MonitorAgent) and agent.url == "http://10.2.1.21:8781"
    with service.connect_monitor(instance(monitor_url="")) as (eng, _agent):                 # empty: the instance's own login
        with eng.connect() as c:
            assert c.execute(text("select current_user")).scalar() == "vox_system"


def test_one_engine_connection_per_instance_however_many_blocks_ask(monkeypatch):
    monkeypatch.setattr(service, "MONITOR_DB_CONNECT_S", 0.3)
    one, two = instance(), instance()
    with service.connect_monitor(one) as (eng, _a), eng.connect():
        with service.connect_monitor(one) as (again, _b):
            with pytest.raises(service.EngineBusy):
                again.connect()
        with service.connect_monitor(two) as (other, _c), other.connect():       # another instance has its own
            assert monitor_connections(2) == 2
        assert monitor_connections(1) == 1
        got = []
        waiter = threading.Thread(target=lambda: got.append(_connect_once(one)))
        monkeypatch.setattr(service, "MONITOR_DB_CONNECT_S", 5)
        waiter.start()
    waiter.join(10)                                                         # the first gave its connection back: the waiting one got it
    assert got == ["vox_system"] and monitor_connections() == 0


def _connect_once(i):
    with service.connect_monitor(i) as (eng, _a), eng.connect() as c:
        return c.execute(text("select current_user")).scalar()


def test_an_engine_that_refuses_the_login_gives_the_slot_back(monkeypatch):
    monkeypatch.setattr(service, "MONITOR_DB_CONNECT_S", 0.3)
    bad = os.environ["SYSTEM_DATABASE_URL"].replace("systemtestpassword", "wrongpassword")
    i = instance(url=bad)
    for _ in range(2):                                                      # the second try is refused by Postgres again, not by the slot
        with service.connect_monitor(i) as (eng, _a):
            with pytest.raises(Exception, match="password authentication failed"):
                eng.connect()
    assert monitor_connections() == 0


def test_a_connection_still_busy_after_its_hold_is_cut_and_the_server_ends_its_query(monkeypatch):
    """Review round 1: a connection of the monitor's is cut MONITOR_DB_HOLD_S after it opened (made 1 s here), however long its query
    would run; the read fails at once, the instance's slot comes back, and the database ends the orphaned query itself within a few
    seconds (client_connection_check_interval), not at its statement timeout."""
    import time
    import sqlalchemy
    monkeypatch.setattr(service, "MONITOR_DB_HOLD_S", 1)
    i = instance()
    started = time.monotonic()
    with pytest.raises(sqlalchemy.exc.OperationalError):
        with service.connect_monitor(i) as (eng, _a), eng.connect() as c:
            c.execute(text("select pg_sleep(8)"))
    assert 0.9 <= time.monotonic() - started < 3
    started = time.monotonic()
    assert _connect_once(i) == "vox_system" and time.monotonic() - started < 1      # the slot is free
    assert monitor_connections(0, within=5) == 0                                   # the cut query ended long before its 8 s


def test_a_login_that_cannot_read_fusionpbx_is_not_proved():
    """The test database has no FusionPBX tables, so a working login still fails the proof; the message is the kind only in manage."""
    with pytest.raises(Exception, match="v_extensions"):
        service.probe_monitor_login(os.environ["SYSTEM_DATABASE_URL"])
    assert monitor_connections() == 0


def run(*argv, stdin="", probe=None):
    out = io.StringIO()
    rc = manage.main(list(argv), io.StringIO(stdin), out, probe=probe)
    return rc, out.getvalue()


@pytest.mark.skipif(COLUMNS, reason="migration 0015 is on this build: the commands store (the test below)")
def test_the_operators_commands_refuse_until_migration_0015():
    run("add-instance", "live-a", "fusionpbx", "htc=0b5e8c1a-0000-4000-8000-0000000000a1",
        stdin="postgresql+psycopg://photonvox_rw:x@10.10.0.21/fusionpbx\n")
    for argv in (["set-monitor", "live-a", "pinging=internal"], ["set-monitor-db", "live-a", "off"]):
        with pytest.raises(SystemExit, match="migration 0015"):
            run(*argv, stdin="postgresql+psycopg://photonvox_ro:x@10.10.0.21/fusionpbx\n")
    with SystemSession() as s:
        assert [a.action for a in s.execute(select(AuditLog)).scalars()] == ["instance.added"]


@pytest.mark.skipif(not COLUMNS, reason="pbx_instance.monitor comes with migration 0015 (STEP5-PLAN WP4)")
def test_the_operators_commands_store_and_audit():                         # pragma: no cover - runs from WP4 on
    run("add-instance", "live-a", "fusionpbx", "htc=0b5e8c1a-0000-4000-8000-0000000000a1",
        stdin="postgresql+psycopg://photonvox_rw:x@10.10.0.21/fusionpbx\n")
    rc, out = run("set-monitor", "live-a", "pinging=internal", "trunk=htc:htc", "live-every=15")
    assert rc == 0 and json.loads(out)["monitor"]["trunk_profiles"] == {"htc": "htc"}
    url = "postgresql+psycopg://photonvox_ro:Very-Secret-pw@10.10.0.21/fusionpbx"
    rc, out = run("set-monitor-db", "live-a", stdin=url + "\n", probe=lambda u: None)
    assert rc == 0 and "Very-Secret" not in out
    with SystemSession() as s:
        i = s.execute(select(PbxInstance).where(PbxInstance.name == "live-a")).scalar_one()
        assert i.monitor["pinging_profiles"] == ["internal"] and crypto.unseal(i.monitor_database_url_sealed) == url
        actions = [a.action for a in s.execute(select(AuditLog)).scalars()]
        assert "instance.monitor_set" in actions and "instance.monitor_login" in actions
