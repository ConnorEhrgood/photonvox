"""Row-level security, tested at the database: these tests query the tables directly, with no tenant filter, the way a route that forgot one would.
Whatever the application code does, the database must still show each person only what is theirs."""
import uuid

import pytest
from sqlalchemy import func, select, text, update
from sqlalchemy.exc import DBAPIError, ProgrammingError

from app import audit, rls
from app.db import SessionLocal
from app.models import Access, AuditLog, Person, Site, Tenant
from tests.api.conftest import as_person


def ids(s, model, col="id"):
    return {str(getattr(r, col)) for r in s.execute(select(model)).scalars()}


# ---- the shape of the schema ----

def test_the_app_and_system_logins_are_restricted_roles(db):
    for url_role in ("vox_app", "vox_system"):
        r = db.execute(text("select rolsuper, rolbypassrls, rolcreatedb, rolcreaterole from pg_roles where rolname = :n"), {"n": url_role}).one()
        assert tuple(r) == (False, False, False, False), url_role
    with SessionLocal() as s:
        assert s.execute(text("select current_user")).scalar() == "vox_app"
    assert db.execute(text("select current_user")).scalar() == "vox_system"


def test_every_table_has_row_level_security_and_a_policy_for_the_system_role(db):
    rows = db.execute(text("select c.relname, c.relrowsecurity from pg_class c join pg_namespace n on n.oid = c.relnamespace "
                           "where n.nspname = 'public' and c.relkind = 'r'")).all()
    unprotected = sorted(n for n, on in rows if not on)
    assert unprotected == ["alembic_version"], f"a new table needs row-level security: {unprotected}"
    pols = {(t, r) for t, r in db.execute(text("select tablename, unnest(roles)::text from pg_policies where schemaname = 'public'")).all()}
    for table, _ in rows:
        if table != "alembic_version":
            assert (table, "vox_system") in pols, f"{table} has no policy for vox_system"


# What the app role may see of each table, by design: tables with no policy for it are the system's own.
# The API never reads SIP passwords or GDMS's credentials; audio is the worker's; what each gateway was sent is the worker's (docs/A1-PLAN.md
# §8.1); the monitor's heartbeat is the monitor's and the worker's (docs/STEP5-PLAN.md §3.9: the Platform pane reads its lag through the system).
SYSTEM_ONLY = {"sync_state", "alembic_version", "engine_secret", "speech_audio", "gateway_push", "gdms_connection", "monitor_state", "password_rotation", "carrier_connection",
               "app_device_event",
               "port_request", "port_order", "port_number", "port_document",       # numbers on their way in: an account number, a PIN, a signed letter (docs/PORTING.md)
               "yealink_device", "yealink_move", "yealink_connection"}      # Yealink phones' own addresses and passwords (docs/YEALINK.md)


def test_every_table_either_has_an_app_policy_or_is_deliberately_system_only(db):
    names = {r[0] for r in db.execute(text("select relname from pg_class c join pg_namespace n on n.oid = c.relnamespace where n.nspname = 'public' and c.relkind = 'r'"))}
    with_app_policy = {t for (t,) in db.execute(text("select distinct tablename from pg_policies where schemaname = 'public' and 'vox_app' = any(roles::text[])"))}
    assert names - with_app_policy == SYSTEM_ONLY


def test_every_table_with_a_tenant_column_is_covered_by_tenant_scoped_policies(db):
    tenant_tables = {r[0] for r in db.execute(text("select table_name from information_schema.columns where table_schema = 'public' and column_name = 'tenant_id'"))}
    assert {"site", "access", "audit_log"} <= tenant_tables
    for t in sorted(tenant_tables - SYSTEM_ONLY):
        using = " ".join(q or "" for (q,) in db.execute(text("select coalesce(qual, '') || ' ' || coalesce(with_check, '') from pg_policies "
                                                              "where schemaname = 'public' and tablename = :t and 'vox_app' = any(roles::text[])"), {"t": t}))
        assert "vx_" in using, f"{t}: a tenant table whose app policies do not call the tenant helpers"


# ---- who sees what ----

def test_a_session_that_has_not_said_who_it_is_sees_nothing(world):
    with SessionLocal() as s:
        for model in (Tenant, Site, Person, Access, AuditLog):
            assert s.execute(select(model)).first() is None, model.__name__


def test_the_app_role_cannot_read_the_syncs_own_table(world):
    with SessionLocal() as s:
        with pytest.raises(ProgrammingError):          # no privilege at all, not just no rows
            s.execute(text("select * from sync_state"))


def test_an_owner_sees_only_their_own_organization(world):
    with as_person(world.pid("a-owner")) as s:
        assert ids(s, Tenant) == {world.a}
        assert ids(s, Site) == {world.a1, world.a2}
    with as_person(world.pid("b-owner")) as s:
        assert ids(s, Tenant) == {world.b}
        assert ids(s, Site) == {world.b1}


def test_a_partner_technician_sees_every_customer_of_the_partner_and_nothing_else(world, fake):
    other = fake.add_org("Elm Ltd")                      # another partner's customer
    fake.add_site(other, "elm-hq", "HQ")
    from tests.api.conftest import pull
    assert pull(fake).ok
    with as_person(world.pid("tech")) as s:
        assert ids(s, Tenant) == {world.a, world.b}
        assert ids(s, Site) == {world.a1, world.a2, world.b1}


def test_a_stranger_sees_nothing_and_nobody_else(world):
    with as_person(world.pid("stranger")) as s:
        for model in (Tenant, Site, Access, AuditLog):
            assert s.execute(select(model)).first() is None, model.__name__
        assert ids(s, Person) == {world.people["stranger"]}          # themselves only


def test_a_site_limited_person_sees_only_their_sites_even_with_no_filter(world):
    with as_person(world.pid("a-admin-s1")) as s:
        assert ids(s, Site) == {world.a1}
    with as_person(world.pid("a-user-s2")) as s:
        assert ids(s, Site) == {world.a2}
    with as_person(world.pid("a-user")) as s:
        assert ids(s, Site) == {world.a1, world.a2}


def test_only_admins_and_owners_can_see_colleagues(world):
    team = {world.people[k] for k in ("a-owner", "a-admin", "a-admin-s1", "a-user", "a-user-s2", "tech")}
    for who in ("a-owner", "a-admin", "a-admin-s1"):
        with as_person(world.pid(who)) as s:
            assert ids(s, Person) == team, who
            assert {str(a.person_id) for a in s.execute(select(Access)).scalars()} == team, who
    with as_person(world.pid("tech")) as s:                                      # the integrator: both customers' people
        assert ids(s, Person) == team | {world.people["b-owner"]}
    for who in ("a-user", "a-user-s2"):
        with as_person(world.pid(who)) as s:
            assert ids(s, Person) == {world.people[who]}, who
            assert {str(a.person_id) for a in s.execute(select(Access)).scalars()} == {world.people[who]}, who


def test_an_expired_grant_stops_showing_the_organization_immediately(world, db):
    db.execute(text("update access set expires_at = now() - interval '1 minute' where person_id = :p"), {"p": world.people["a-admin"]})
    db.commit()
    with as_person(world.pid("a-admin")) as s:
        assert s.execute(select(Tenant)).first() is None
        assert s.execute(select(Site)).first() is None
        assert ids(s, Person) == {world.people["a-admin"]}          # no colleagues either
        assert len(s.execute(select(Access)).all()) == 1               # their own row, so /me can say it has lapsed


def test_the_app_role_cannot_write_the_directory_copy(world):
    for sql in ("insert into tenant (id, name) values (gen_random_uuid(), 'x')", "update tenant set name = 'hijacked'", "delete from tenant",
                "update site set name = 'x'", "update access set role = 'owner'", "update person set is_platform_admin = true", "update person set is_staff = true", "delete from access"):
        with as_person(world.pid("a-owner")) as s:
            with pytest.raises(ProgrammingError):
                s.execute(text(sql))


# ---- the audit log ----

def test_the_audit_log_is_append_only_and_owner_readable(world, db):
    me = world.pid("a-admin")
    with as_person(me) as s:
        audit.record(s, actor_id=me, actor_label="A Admin", actor_source="direct", action="test.write", tenant_id=uuid.UUID(world.a))
        s.commit()
        assert s.execute(select(AuditLog)).first() is None                    # an admin wrote it but cannot read the log back
        for sql in ("update audit_log set action = 'x'", "delete from audit_log"):
            with pytest.raises(ProgrammingError):
                s.execute(text(sql))
            s.rollback()
    with as_person(world.pid("a-owner")) as s:
        assert [e.action for e in s.execute(select(AuditLog)).scalars()] == ["test.write"]
    with as_person(world.pid("b-owner")) as s:
        assert s.execute(select(AuditLog)).first() is None
    for sql in ("update audit_log set action = 'x'", "delete from audit_log"):             # not even the system role can rewrite history
        with pytest.raises(ProgrammingError):
            db.execute(text(sql))
        db.rollback()


def test_nobody_can_write_audit_rows_as_someone_else_or_into_another_organization(world):
    with as_person(world.pid("a-admin")) as s:
        with pytest.raises(DBAPIError):
            audit.record(s, actor_id=world.pid("a-owner"), actor_label="x", actor_source="direct", action="forged", tenant_id=uuid.UUID(world.a))
    with as_person(world.pid("a-admin")) as s:
        with pytest.raises(DBAPIError):
            audit.record(s, actor_id=world.pid("a-admin"), actor_label="x", actor_source="direct", action="into-b", tenant_id=uuid.UUID(world.b))


# ---- platform staff ----

def test_platform_staff_see_that_organizations_exist_but_not_inside_them(world):
    with as_person(world.pid("staff"), platform_admin=True) as s:
        assert ids(s, Tenant) == {world.a, world.b}
        for model in (Site, Access):
            assert s.execute(select(model)).first() is None, model.__name__
        # Of the audit log, only platform-level rows (no organization: the directory's staff changes) and none of an organization's.
        rows = s.execute(select(AuditLog)).scalars().all()
        assert rows and {r.tenant_id for r in rows} == {None} and {r.action for r in rows} == {"directory.staff_flags"}
    with as_person(world.pid("staff"), platform_admin=False) as s:            # the flag is the session's, not the person's: no flag, no privilege
        assert s.execute(select(Tenant)).first() is None


def test_the_context_survives_a_commit(world):
    with as_person(world.pid("a-owner")) as s:
        s.execute(select(Tenant)).all()
        s.commit()
        assert ids(s, Tenant) == {world.a}              # a new transaction re-applies who we are


def test_setting_who_you_are_applies_to_the_transaction_already_open(world):
    s = SessionLocal()
    assert s.execute(select(Tenant)).first() is None             # a transaction is now open, as nobody
    rls.as_person(s, world.pid("a-owner"))
    assert ids(s, Tenant) == {world.a}                           # and the very next statement already sees as the owner
    s.close()


# ---- monitoring (migration 0015; docs/STEP5-PLAN.md §3.9) ----

class Watched:
    """What the monitor wrote for Cedar Works (A: sites a1, a2) and Birch Co (B: b1) on one engine, as the system: endpoints, phone systems,
    events and problems of each, the engine's own rows (staff's), and expectations each organization's admins set (A's at both sites)."""

    def __init__(self, world):
        from app.models import (EndpointSetting, EndpointStatus, InstanceHealth, MonitorProblem, MonitorState, PhoneSystem, StatusEvent,
                                SystemStatus)
        from app.db import SystemSession
        self.instance = uuid.uuid4()
        a, b = uuid.UUID(world.a), uuid.UUID(world.b)
        self.ps = {"a": uuid.uuid4(), "b": uuid.uuid4()}
        self.ep = {k: uuid.uuid4() for k in ("a1", "a2", "b1")}
        where = {"a1": (a, self.ps["a"], world.a1), "a2": (a, self.ps["a"], world.a2), "b1": (b, self.ps["b"], world.b1)}
        with SystemSession() as s:
            for org, t in (("a", a), ("b", b)):
                s.add(PhoneSystem(id=self.ps[org], tenant_id=t, instance_id=self.instance, domain_name=f"{org}.vox.test", domain_uuid=uuid.uuid4()))
                s.add(SystemStatus(phone_system_id=self.ps[org], tenant_id=t, live_ok=True, active_calls=1))
            for k, (t, ps, site) in where.items():
                s.add(EndpointStatus(id=self.ep[k], tenant_id=t, phone_system_id=ps, site_id=uuid.UUID(site), kind="user", doc_key=k,
                                     extension="101", name=k, state="working"))
                s.add(StatusEvent(tenant_id=t, site_id=uuid.UUID(site), subject_type="endpoint", subject_id=str(self.ep[k]),
                                  from_state="never_seen", to_state="working"))
            s.add(StatusEvent(tenant_id=a, site_id=uuid.UUID(world.a1), subject_type="site", subject_id=world.a1, to_state="ok"))
            s.add(StatusEvent(subject_type="instance", subject_id=str(self.instance), to_state="ok"))            # the platform's
            s.add(StatusEvent(subject_type="gateway", subject_id="htc", from_state="up", to_state="down"))
            problems = [("site_offline", f"site:{world.a1}", "customer", a, world.a1), ("phone_offline", f"endpoint:{self.ep['a2']}", "customer", a, world.a2),
                        ("engine_down", f"engine:{self.instance}:{a}", "customer", a, None), ("trunk_trouble", f"trunk:{b}", "customer", b, None),
                        ("engine_down", f"instance:{self.instance}", "staff", None, None),
                        ("monitoring_blind", f"system:{self.ps['a']}", "staff", a, None)]                       # staff's, though A's
            for kind, subject, audience, t, site in problems:
                s.add(MonitorProblem(kind=kind, subject=subject, audience=audience, whose="photon", severity="error", words=kind,
                                     tenant_id=t, site_id=uuid.UUID(site) if site else None, instance_id=self.instance))
            s.add(InstanceHealth(instance_id=self.instance, state="ok", agent_ok=True))
            s.add(MonitorState(last_cycle_at=None, host="monitor-1"))
            s.add(EndpointSetting(phone_system_id=self.ps["a"], endpoint_id=self.ep["a1"], tenant_id=a, expect="yes", set_by=world.pid("a-admin")))
            s.add(EndpointSetting(phone_system_id=self.ps["a"], endpoint_id=self.ep["a2"], tenant_id=a, expect="no", set_by=world.pid("a-owner")))
            s.add(EndpointSetting(phone_system_id=self.ps["b"], endpoint_id=self.ep["b1"], tenant_id=b, expect="no", set_by=world.pid("b-owner")))
            s.commit()
        self.tenant = {"a": a, "b": b}

    def endpoint(self, org, site):
        """Another endpoint the monitor has listed, with no expectation yet."""
        from app.db import SystemSession
        from app.models import EndpointStatus
        ep = uuid.uuid4()
        with SystemSession() as s:
            s.add(EndpointStatus(id=ep, tenant_id=self.tenant[org], phone_system_id=self.ps[org], site_id=uuid.UUID(site), kind="user",
                                 doc_key=str(ep)[:8], extension="102", name="new"))
            s.commit()
        return ep

    def seen(self, s):
        q = lambda sql: {str(v) for (v,) in s.execute(text(sql))}  # noqa: E731
        ep = {str(v): k for k, v in self.ep.items()}
        ps = {str(v): k for k, v in self.ps.items()}
        return {
            "endpoints": {ep[i] for i in q("select id from endpoint_status")},
            "systems": {ps[i] for i in q("select phone_system_id from system_status")},
            "events": {ep.get(i, i) for i in q("select subject_id from status_event")},
            "problems": {k for k in q("select kind || ' ' || audience || ' ' || coalesce(site_id::text, '-') from problem")},
            "health": q("select instance_id from instance_health"),
            "settings": {ep.get(i, i) for i in q("select endpoint_id from endpoint_setting")},
        }


@pytest.fixture()
def watched(world):
    return Watched(world)


def test_monitoring_rows_are_seen_by_their_organizations_admins_and_by_site(world, watched):
    a1, a2, inst = world.a1, world.a2, str(watched.instance)
    a_problems = {f"site_offline customer {a1}", f"phone_offline customer {a2}", "engine_down customer -"}
    a_seen = {"endpoints": {"a1", "a2"}, "systems": {"a"}, "events": {"a1", "a2", a1}, "problems": a_problems, "health": set(),
              "settings": {"a1", "a2"}}
    b_seen = {"endpoints": {"b1"}, "systems": {"b"}, "events": {"b1"}, "problems": {"trunk_trouble customer -"}, "health": set(),
              "settings": {"b1"}}
    nothing = {k: set() for k in a_seen}
    expected = {
        "a-owner": a_seen, "a-admin": a_seen,
        # A person limited to site a1: that site's rows and the organization's own (no site); not a2's. Their organization's phone system
        # is theirs whole; an expectation is its endpoint's site's (vx_my_endpoint reads the endpoint's site as the monitor last wrote it).
        "a-admin-s1": {**a_seen, "endpoints": {"a1"}, "events": {"a1", a1}, "problems": {f"site_offline customer {a1}", "engine_down customer -"},
                       "settings": {"a1"}},
        "a-user": nothing, "a-user-s2": nothing,                                  # the pane is the admins' and owners' (users: NotForYou)
        "b-owner": b_seen,
        "tech": {k: a_seen[k] | b_seen[k] for k in a_seen},                       # the integrator: both customers
        "stranger": nothing,
    }
    for who, want in expected.items():
        with as_person(world.pid(who)) as s:
            assert watched.seen(s) == want, who
    # Photon staff: everything, the platform's rows (an engine's and a gateway's events, staff problems, the engine's health) included
    with as_person(world.pid("staff"), platform_admin=True) as s:
        got = watched.seen(s)
    assert got["events"] == a_seen["events"] | b_seen["events"] | {inst, "htc"} and got["health"] == {inst}
    assert got["problems"] == a_problems | b_seen["problems"] | {"engine_down staff -", "monitoring_blind staff -"}
    assert got["endpoints"] == got["settings"] == {"a1", "a2", "b1"} and got["systems"] == {"a", "b"}
    with as_person(world.pid("staff"), platform_admin=False) as s:                # the flag is the session's: none, nothing
        assert watched.seen(s) == nothing


def test_the_app_role_cannot_write_what_the_monitor_owns_nor_read_its_heartbeat(world, watched):
    writes = ["insert into endpoint_status (id, tenant_id, phone_system_id, site_id, kind, doc_key, extension) "
              f"values (gen_random_uuid(), '{world.a}', '{watched.ps['a']}', '{world.a1}', 'user', 'x', '199')",
              "update endpoint_status set state = 'offline'", "delete from endpoint_status",
              "update system_status set active_calls = 0", "delete from system_status",
              "update instance_health set state = 'blind'", "delete from instance_health",
              "insert into status_event (subject_type, subject_id, to_state) values ('site', 'x', 'ok')", "delete from status_event",
              "insert into problem (id, kind, subject, severity, whose, audience, tenant_id) "
              f"values (gen_random_uuid(), 'site_offline', 'site:x', 'error', 'site', 'customer', '{world.a}')",
              "update problem set words = 'nothing to see'", "update problem set closed_at = now(), cleared_at = now()",
              "update problem set notified_at = now()", "delete from problem", "delete from endpoint_setting",
              "update endpoint_setting set tenant_id = tenant_id", "update endpoint_setting set phone_system_id = phone_system_id",
              "select * from monitor_state"]
    for who, admin in (("a-owner", False), ("staff", True)):
        for sql in writes:
            with as_person(world.pid(who), platform_admin=admin) as s:
                with pytest.raises(ProgrammingError):                            # not allowed at all: the grants
                    s.execute(text(sql))


def test_an_acknowledgement_reaches_only_a_problem_the_person_sees_and_only_as_themselves(world, watched):
    def ack(who, kind, admin=False, by=None):
        with as_person(world.pid(who), platform_admin=admin) as s:
            n = s.execute(text("update problem set acknowledged_at = now(), acknowledged_by = :by, note = 'ISP ticket 123' where kind = :k"),
                          {"by": by or world.pid(who), "k": kind}).rowcount
            s.commit()
            return n
    assert ack("a-admin-s1", "phone_offline") == 0                               # site a2's: not theirs
    assert ack("a-admin-s1", "engine_down") == 1                                  # the organization's own (A's customer row only)
    assert ack("a-owner", "site_offline") == 1 and ack("b-owner", "site_offline") == 0
    assert ack("a-owner", "trunk_trouble") == 0 and ack("a-owner", "monitoring_blind") == 0     # B's; staff's though A's
    assert ack("a-user", "site_offline") == 0
    with pytest.raises(DBAPIError):                                              # never in someone else's name
        ack("a-owner", "phone_offline", by=world.pid("a-admin"))
    assert ack("staff", "monitoring_blind", admin=True) == 1
    from app.db import SystemSession
    from app.models import MonitorProblem
    with SystemSession() as s:
        rows = {(p.kind, p.audience): p for p in s.execute(select(MonitorProblem)).scalars()}
    assert rows[("site_offline", "customer")].acknowledged_by == world.pid("a-owner") and rows[("site_offline", "customer")].note == "ISP ticket 123"
    assert rows[("phone_offline", "customer")].acknowledged_by is None and rows[("trunk_trouble", "customer")].acknowledged_at is None


def test_an_acknowledgement_always_says_who_and_a_closed_problem_is_history(world, watched):
    def change(who, sql, kind="site_offline"):
        with as_person(world.pid(who)) as s:
            n = s.execute(text(f"update problem set {sql} where kind = :k"), {"me": world.pid(who), "k": kind}).rowcount
            s.commit()
            return n

    def row(kind="site_offline"):
        from app.db import SystemSession
        from app.models import MonitorProblem
        with SystemSession() as s:
            p = s.execute(select(MonitorProblem).where(MonitorProblem.kind == kind)).scalar_one()
            return p.acknowledged_at is not None, p.acknowledged_by, p.note
    assert change("a-owner", "acknowledged_at = now(), acknowledged_by = :me, note = 'ISP ticket 123'") == 1
    for anonymous in ("acknowledged_at = now(), acknowledged_by = null, note = 'nothing to see'",      # an acknowledgement by nobody
                      "acknowledged_by = null", "note = 'nothing to see', acknowledged_by = null",
                      "acknowledged_at = null, acknowledged_by = null"):                              # a note left with no acknowledgement
        with pytest.raises(DBAPIError):
            change("a-admin", anonymous)
    assert row() == (True, world.pid("a-owner"), "ISP ticket 123")
    # Anyone who may acknowledge it may take it over or withdraw it, always as themselves (the route audits which)
    assert change("a-admin", "acknowledged_at = now(), acknowledged_by = :me, note = 'ISP ticket 124'") == 1
    assert row() == (True, world.pid("a-admin"), "ISP ticket 124")
    assert change("a-owner", "acknowledged_at = null, acknowledged_by = null, note = null") == 1
    assert row() == (False, None, None)
    # A closed problem is history: nobody changes its acknowledgement or its note, staff included
    from app.db import SystemSession
    from app.models import MonitorProblem
    with SystemSession() as s:
        s.execute(update(MonitorProblem).where(MonitorProblem.kind == "phone_offline").values(
            cleared_at=func.now(), closed_at=func.now(), close_reason="recovered", acknowledged_at=func.now(),
            acknowledged_by=world.pid("a-owner"), note="ISP ticket 123"))
        s.commit()
    assert change("a-owner", "acknowledged_at = now(), acknowledged_by = :me, note = 'rewritten'", kind="phone_offline") == 0
    assert change("a-owner", "acknowledged_at = null, acknowledged_by = null, note = null", kind="phone_offline") == 0
    with as_person(world.pid("staff"), platform_admin=True) as s:
        assert s.execute(text("update problem set note = 'rewritten', acknowledged_by = :me where kind = 'phone_offline'"),
                         {"me": world.pid("staff")}).rowcount == 0
    assert row("phone_offline") == (True, world.pid("a-owner"), "ISP ticket 123")


def test_an_expectation_is_set_only_for_the_persons_own_endpoints_and_only_as_themselves(world, watched):
    """An expectation is the organization's admins', on their own phone system, for an endpoint the monitor has listed there, at a site the
    person may reach (a person limited to some sites sets only theirs: setting "no" closes a phone's problems), as themselves."""
    def add(who, org, ps, endpoint, by=None, admin=False):
        with as_person(world.pid(who), platform_admin=admin) as s:
            try:
                s.execute(text("insert into endpoint_setting (phone_system_id, endpoint_id, tenant_id, expect, set_by) "
                               "values (:ps, :ep, :t, 'yes', :by)"),
                          {"ps": watched.ps[ps], "ep": endpoint, "t": watched.tenant[org], "by": by or world.pid(who)})
                s.commit()
            except DBAPIError:
                return False
        return True
    a1, a2, b1 = (watched.endpoint(org, site) for org, site in (("a", world.a1), ("a", world.a2), ("b", world.b1)))
    assert not add("a-admin", "a", "a", a1, by=world.pid("a-owner"))              # in someone else's name
    assert not add("a-admin", "b", "b", b1)                                       # another organization
    assert not add("a-admin", "a", "b", b1)                                       # its own organization, another's phone system
    assert not add("a-admin", "a", "a", watched.ep["b1"])                         # another organization's endpoint under its own phone system
    assert not add("a-admin", "a", "a", uuid.uuid4())                             # an endpoint the monitor has not listed
    assert not add("a-user", "a", "a", a1)                                        # not an admin
    assert not add("a-admin-s1", "a", "a", a2)                                    # a site the person may not reach
    assert add("a-admin-s1", "a", "a", a1) and add("a-admin", "a", "a", a2) and add("b-owner", "b", "b", b1)
    assert add("staff", "a", "a", uuid.uuid4(), admin=True)                       # staff: any endpoint of the phone system, listed or not

    def change(who, ps, endpoint, by=None):
        with as_person(world.pid(who)) as s:
            n = s.execute(text("update endpoint_setting set expect = 'no', set_by = :by, set_at = now() where phone_system_id = :ps "
                               "and endpoint_id = :ep"), {"by": by or world.pid(who), "ps": watched.ps[ps], "ep": endpoint}).rowcount
            s.commit()
            return n
    assert change("a-admin-s1", "a", watched.ep["a1"]) == 1 and change("a-admin-s1", "a", watched.ep["a2"]) == 0      # a2: not theirs
    assert change("a-admin", "b", watched.ep["b1"]) == 0 and change("b-owner", "b", watched.ep["b1"]) == 1
    with pytest.raises(DBAPIError):                                               # an update in someone else's name is refused too
        change("a-owner", "a", watched.ep["a1"], by=world.pid("a-admin"))
