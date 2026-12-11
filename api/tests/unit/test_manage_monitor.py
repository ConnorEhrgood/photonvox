"""The operator's monitoring settings (app/manage.py `set-monitor`, `set-monitor-db`; docs/STEP5-PLAN.md WP3), with no database: the
arguments as they are read and refused, the commands' own steps against a stand-in session, and their refusal while migration 0015 (WP4)
has not added the columns. tests/api/test_monitor_connect.py runs them against Postgres once it has."""
import io
import json
import types
import uuid

import pytest
from sqlalchemy.sql import Insert, Select

from app import crypto, manage
from app.config import settings
from app.engine import service
from app.models import PbxInstance

HTC = "0b5e8c1a-0000-4000-8000-0000000000a1"


def settings_after(args, current=None, trunks=("htc",)):
    return manage.monitor_settings(list(args), current, set(trunks))


def test_each_setting_replaces_its_own_and_keeps_the_others():
    monitor, given = settings_after(["pinging=internal", "trunk=htc:htc", "app=apps", "live-every=15"])
    assert monitor == {"pinging_profiles": ["internal"], "trunk_profiles": {"htc": "htc"}, "app_profiles": ["apps"],
                       "required_profiles": ["internal"], "live_every_s": 15} and given == ["pinging", "trunk", "app", "live-every"]
    again, given = settings_after(["pinging=internal, external ,internal", "required=internal,htc"], monitor)
    assert again == {**monitor, "pinging_profiles": ["external", "internal"], "required_profiles": ["htc", "internal"]}
    assert given == ["pinging", "required"]
    emptied, _ = settings_after(["pinging=", "trunk=", "app="], again)
    assert emptied == {**again, "pinging_profiles": [], "trunk_profiles": {}, "app_profiles": []}
    assert settings_after([], None) == ({"pinging_profiles": [], "trunk_profiles": {}, "app_profiles": ["apps"],
                                         "required_profiles": ["internal"], "live_every_s": 15}, [])        # nothing given: shown, as stored
    assert settings_after(["live-every=10"])[0]["live_every_s"] == 10 and settings_after(["live-every=30"])[0]["live_every_s"] == 30
    two, _ = settings_after(["trunk=htc:htc,external:sip2"], trunks=("htc", "sip2"))
    assert two["trunk_profiles"] == {"external": "sip2", "htc": "htc"}


@pytest.mark.parametrize("args,refusal", [
    (["pinging"], "set-monitor takes"),
    (["ping=internal"], "set-monitor takes"),
    (["pinging=internal", "pinging=external"], "given twice"),
    (["pinging=Internal"], "not a SIP profile's name: Internal"),
    (["app=apps;reboot"], "not a SIP profile's name"),
    (["app=10.10.0.21"], "not a SIP profile's name"),
    (["required="], "at least one profile"),
    (["trunk=htc"], "<profile>:<trunk key>"),
    (["trunk=htc:htc,htc:htc"], "each profile once"),
    (["trunk=HTC:htc"], "<profile>:<trunk key>"),
    (["trunk=htc:sip9"], r"not a trunk of this instance \(its upstreams and own gateways: htc\)"),
    (["live-every=9"], "from 10 to 30"),
    (["live-every=31"], "from 10 to 30"),
    (["live-every=15s"], "from 10 to 30"),
    (["live-every=-15"], "from 10 to 30"),
])
def test_a_setting_that_cannot_be_stored_as_given_is_refused(args, refusal):
    """Strict where MonitorSettings.from_json is lenient: a typo is refused, never stored as nothing (a pinging profile that silently
    vanished would turn presence back to "registered")."""
    with pytest.raises(SystemExit, match=refusal):
        settings_after(args)


def test_an_instance_without_trunks_takes_no_trunk_profile():
    with pytest.raises(SystemExit, match="its upstreams and own gateways: none"):
        settings_after(["trunk=htc:htc"], trunks=())


@pytest.mark.parametrize("argv", [["set-monitor", "live-a", "pinging=internal"], ["set-monitor", "live-a"], ["set-monitor-db", "live-a"],
                                  ["set-monitor-db", "live-a", "off"]])
def test_the_commands_refuse_until_migration_0015_adds_the_columns(argv, monkeypatch):
    """On this build pbx_instance has neither column (WP4 adds them): nothing is read or written, and the operator is told why."""
    monkeypatch.setattr(manage, "SystemSession", FakeSession.refusing)            # any read of an instance would fail the test
    for column in ("monitor", "monitor_database_url_sealed"):
        if column in PbxInstance.__table__.columns:          # pragma: no cover - from WP4 on, tests/api/test_monitor_connect.py covers it
            pytest.skip("migration 0015 is on this build")
    with pytest.raises(SystemExit, match="migration 0015"):
        manage.main(argv, io.StringIO("postgresql+psycopg://photonvox_ro:pw@10.10.0.21/fusionpbx\n"), io.StringIO())


# ---- the commands' own steps, against a stand-in session (the columns as WP4 will add them) ----

class FakeSession:
    """Just enough of a Session for set-monitor and set-monitor-db: one instance found by name, audit rows kept, commits counted."""

    def __init__(self, instance):
        self.instance, self.audit, self.commits = instance, [], 0

    @staticmethod
    def refusing():
        return FakeSession(None)

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return False

    def execute(self, stmt):
        if isinstance(stmt, Select):
            assert self.instance is not None
            return types.SimpleNamespace(scalar_one=lambda: self.instance)
        assert isinstance(stmt, Insert)
        self.audit.append(stmt.compile().params)
        return None

    def commit(self):
        self.commits += 1


@pytest.fixture()
def world(monkeypatch):
    monkeypatch.setattr(settings, "secrets_key", "dGVzdC1zZWNyZXRzLWtleS1mb3ItcGhvdG9udm94LTA=")
    monkeypatch.setattr(manage, "_monitor_column", lambda name: None)
    i = types.SimpleNamespace(id=uuid.uuid4(), name="live-a", upstreams=[], own_gateways={"htc": HTC}, monitor={},
                              monitor_database_url_sealed="")
    session = FakeSession(i)
    monkeypatch.setattr(manage, "SystemSession", lambda: session)

    def run(*argv, stdin="", probe=None):
        out = io.StringIO()
        rc = manage.main(list(argv), io.StringIO(stdin), out, probe=probe)
        return rc, out.getvalue()
    return i, session, run


def test_set_monitor_stores_audits_and_shows(world):
    i, session, run = world
    rc, out = run("set-monitor", "live-a", "trunk=htc:htc", "pinging=internal")
    assert rc == 0 and json.loads(out) == {"instance": "live-a", "monitor": i.monitor}
    assert i.monitor["trunk_profiles"] == {"htc": "htc"} and i.monitor["pinging_profiles"] == ["internal"] and session.commits == 1
    assert session.audit[-1]["action"] == "instance.monitor_set" and session.audit[-1]["detail"]["given"] == ["trunk", "pinging"]
    rc, out = run("set-monitor", "live-a")                                       # shown, nothing written
    assert rc == 0 and json.loads(out)["monitor"] == i.monitor and session.commits == 1 and len(session.audit) == 1
    with pytest.raises(SystemExit, match="not a trunk of this instance"):
        run("set-monitor", "live-a", "trunk=htc:sip2")
    assert i.monitor["trunk_profiles"] == {"htc": "htc"} and session.commits == 1


def test_set_monitor_db_proves_the_login_seals_it_and_never_prints_it(world):
    i, session, run = world
    url = "postgresql+psycopg://photonvox_ro:Very-Secret-pw@10.10.0.21:5432/fusionpbx"
    proved = []
    rc, out = run("set-monitor-db", "live-a", stdin=url + "\n", probe=proved.append)
    assert rc == 0 and proved == [url] and json.loads(out) == {"instance": "live-a", "monitor_login": "photonvox_ro"}
    assert crypto.unseal(i.monitor_database_url_sealed) == url and "Very-Secret" not in out
    assert session.audit[-1]["action"] == "instance.monitor_login" and session.audit[-1]["detail"] == {"login": "photonvox_ro"}
    assert "Very-Secret" not in json.dumps(session.audit, default=str)
    rc, out = run("set-monitor-db", "live-a", "off")
    assert rc == 0 and i.monitor_database_url_sealed == "" and json.loads(out)["monitor_login"] == "the instance's own"


def test_a_login_that_does_not_work_is_never_kept_and_its_failure_never_shows_the_url(world):
    i, session, run = world
    url = "postgresql+psycopg://photonvox_ro:Very-Secret-pw@10.10.0.21/fusionpbx"

    def refused(given):
        raise RuntimeError(f"connection to {given} failed: password authentication failed")
    with pytest.raises(SystemExit) as e:
        run("set-monitor-db", "live-a", stdin=url + "\n", probe=refused)
    assert str(e.value) == "the monitor's login did not work (RuntimeError); nothing was kept" and e.value.__cause__ is None
    assert e.value.__suppress_context__ and i.monitor_database_url_sealed == "" and session.commits == 0
    for bad in ("", "postgres://x:y@h/db", "photonvox_ro"):
        with pytest.raises(SystemExit, match="goes on standard input"):
            run("set-monitor-db", "live-a", stdin=bad + "\n", probe=lambda u: pytest.fail("not proved"))
    for argv in (["set-monitor-db"], ["set-monitor-db", "live-a", "on"], ["set-monitor-db", "live-a", "off", "now"]):
        assert run(*argv)[0] == 2                                                 # not a form of the command: the usage
    assert session.commits == 0


def test_a_secret_typed_at_a_terminal_is_not_echoed(monkeypatch):
    import getpass
    import sys

    class Terminal(io.StringIO):
        def isatty(self):
            return True
    term = Terminal("echoed-line\n")
    monkeypatch.setattr(sys, "stdin", term)
    monkeypatch.setattr(getpass, "getpass", lambda prompt: " typed-unseen \n")
    assert manage._secret_line(term, "url: ") == "typed-unseen"
    assert manage._secret_line(io.StringIO("piped\nmore\n"), "url: ") == "piped"


def test_the_monitors_login_is_proved_by_reading_what_the_monitor_reads(monkeypatch, tmp_path):
    """service.probe_monitor_login: it connects and reads FusionPBX's extensions and call records, read only, or it raises."""
    import sqlalchemy
    from sqlalchemy.pool import NullPool
    real, seen = sqlalchemy.create_engine, []

    def fake(url, **kw):
        seen.append((url, kw))
        return real(f"sqlite:///{tmp_path}/engine.db", poolclass=NullPool)
    monkeypatch.setattr(sqlalchemy, "create_engine", fake)
    with pytest.raises(sqlalchemy.exc.OperationalError, match="no such table: v_extensions"):
        service.probe_monitor_login("postgresql+psycopg://photonvox_ro:pw@engine/fusionpbx")
    owner = real(f"sqlite:///{tmp_path}/engine.db")
    with owner.begin() as c:
        c.execute(sqlalchemy.text("create table v_extensions (extension text)"))
    with pytest.raises(sqlalchemy.exc.OperationalError, match="no such table: v_xml_cdr"):
        service.probe_monitor_login("postgresql+psycopg://photonvox_ro:pw@engine/fusionpbx")
    with owner.begin() as c:
        c.execute(sqlalchemy.text("create table v_xml_cdr (xml_cdr_uuid text)"))
    owner.dispose()
    service.probe_monitor_login("postgresql+psycopg://photonvox_ro:pw@engine/fusionpbx")
    url, kw = seen[-1]
    assert url.startswith("postgresql+psycopg://photonvox_ro") and kw["poolclass"] is NullPool
    assert kw["connect_args"]["connect_timeout"] == 5 and "default_transaction_read_only=on" in kw["connect_args"]["options"]
