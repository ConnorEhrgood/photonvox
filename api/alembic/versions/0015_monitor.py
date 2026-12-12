"""monitoring (docs/STEP5-PLAN.md §3.9, WP4): what the monitor last read of each engine (instance_health), of each phone system
(system_status) and of each phone (endpoint_status), the admins' expectation per phone (endpoint_setting), every state change
(status_event), the problems the rules open (problem), the monitor's own heartbeat (monitor_state); and on pbx_instance how the monitor
reads the engine (monitor), its own login there (monitor_database_url_sealed) and a staff maintenance window (maintenance_until). Expand
only: new tables, and new columns with defaults.

Revision ID: 0015
Revises: 0017

Step 5 holds 0015 and 0016 (A1 holds 0012-0014, a Step 4 session 0017): whoever merges second sets down_revision to the head it finds,
even when that head's number is higher (tests/api/test_migrations.py fails on two heads). Written against 0011 (A1's head then); Step 4's
0017 reached main first, so 0015 follows 0017: 0011, 0017, 0015. A migration already merged is never chained again: alembic would take the
ones moved in front of it as applied wherever it has run.

`rules_state` (instance_health, system_status) is what app/monitor/rules.py carries from one cycle to the next beyond the pane's columns
(STEP5-PLAN WP1 "What WP4 must store"), in app/monitor/store.py's shape: a restart of the monitor, a deploy or the advisory lock's handover
loses nothing.

Policies for `vox_app` (the API); the monitor writes everything as the system:
- instance_health is Photon staff's only, as pbx_instance is.
- system_status, endpoint_status and status_event are the organization's admins' and owners' to read (`_team`, as phone systems are), and on
  the tables with a site a person limited to some sites sees only theirs (the second line behind the routes' own site checks). A row with no
  organization (an engine's or a gateway's event) is staff's only.
- problem: customer rows as above; staff rows (audience staff, with or without an organization) staff's only. The app role may change only
  the acknowledgement (column-level UPDATE), only on an open row it can see, and only as itself: an acknowledgement says who made it, and
  withdrawn it is null all through (ck_problem_acknowledged holds the same for every writer). A closed problem is history.
- endpoint_setting: the admins' to read, add and change (never delete), only on their own organization's phone system, only for an endpoint
  the monitor has listed (endpoint_status) at one of their sites (vx_my_endpoint; an endpoint not listed yet is staff's), only as
  themselves; the app role may change only the expectation and who set it, when (column-level UPDATE). Its key holds the phone system, so
  a row made in one organization never takes another's endpoint id.
- monitor_state is the system's only: no app policy, no grant (tests/api/test_rls.py SYSTEM_ONLY).
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql as pg

revision = "0015"
down_revision = "0017"
branch_labels = None
depends_on = None

TEAM = "(tenant_id IN (SELECT vx_team_tenants()) OR vx_privileged())"
SITE = "(site_id IS NULL OR site_id IN (SELECT vx_my_sites()) OR vx_privileged())"
CUSTOMER = ("((audience = 'customer' AND tenant_id IN (SELECT vx_team_tenants()) AND (site_id IS NULL OR site_id IN (SELECT vx_my_sites()))) "
            "OR vx_privileged())")
OWN_SYSTEM = ("EXISTS (SELECT 1 FROM phone_system p WHERE p.id = endpoint_setting.phone_system_id "
              "AND p.tenant_id = endpoint_setting.tenant_id)")
# An endpoint of this phone system that the monitor has listed, at one of the person's sites (a person limited to some sites sets only
# theirs). The helper reads endpoint_status on the policy's behalf, as vx_my_sites() reads access, and says only yes or no.
MY_ENDPOINT = "(vx_privileged() OR vx_my_endpoint(phone_system_id, endpoint_id))"
FUNCTIONS = {
    "vx_my_endpoint(uuid, uuid)":
        "CREATE FUNCTION vx_my_endpoint(uuid, uuid) RETURNS boolean LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp "
        "AS $$ SELECT EXISTS (SELECT 1 FROM endpoint_status e WHERE e.phone_system_id = $1 AND e.id = $2 "
        "AND e.site_id IN (SELECT vx_my_sites())) $$",
}
OPEN = "closed_at IS NULL"
# An acknowledgement in the person's own name, or none at all (withdrawn): never anonymous, never a note without one.
AS_ME = ("((acknowledged_at IS NOT NULL AND acknowledged_by = vx_pid()) "
         "OR (acknowledged_at IS NULL AND acknowledged_by IS NULL AND note IS NULL))")
# table -> [(policy name, command, USING, WITH CHECK)], all for vox_app.
APP_POLICIES = {
    "instance_health": [("read", "SELECT", "vx_privileged()", None)],
    "system_status": [("team", "SELECT", TEAM, None)],
    "endpoint_status": [("team", "SELECT", f"{TEAM} AND {SITE}", None)],
    "endpoint_setting": [("team", "SELECT", f"{TEAM} AND {MY_ENDPOINT}", None),
                         ("team_insert", "INSERT", None, f"{TEAM} AND {OWN_SYSTEM} AND {MY_ENDPOINT} AND set_by = vx_pid()"),
                         ("team_update", "UPDATE", f"{TEAM} AND {MY_ENDPOINT}", f"{TEAM} AND set_by = vx_pid()")],
    "status_event": [("team", "SELECT", f"{TEAM} AND {SITE}", None)],
    "problem": [("team", "SELECT", CUSTOMER, None),
                ("acknowledge", "UPDATE", f"{CUSTOMER} AND {OPEN}", f"{CUSTOMER} AND {AS_ME}")],
    "monitor_state": [],
}
APP_GRANTS = {"instance_health": "SELECT", "system_status": "SELECT", "endpoint_status": "SELECT",
              "endpoint_setting": "SELECT, INSERT, UPDATE (expect, set_by, set_at)", "status_event": "SELECT",
              "problem": "SELECT, UPDATE (acknowledged_at, acknowledged_by, note)"}
SYSTEM_GRANTS = {t: "SELECT, INSERT, UPDATE, DELETE" for t in APP_POLICIES}

# The rules' own vocabularies (app/monitor/rules.py; tests/api/test_monitor_models.py holds them equal).
INSTANCE_STATES = ("unknown", "ok", "engine_down", "blind")
ENDPOINT_STATES = ("never_seen", "working", "working_unverified", "offline", "unknown", "removed")
ENDPOINT_REASONS = ("unreachable", "absent", "engine", "held", "stale", "blind")
EXPECT = ("auto", "yes", "no")
SUBJECT_TYPES = ("endpoint", "instance", "gateway", "site")
KINDS = ("site_offline", "phone_offline", "engine_down", "trunk_trouble", "emergency_route_down", "upstream_down", "engine_restarted",
         "monitoring_blind", "registrations_drop", "emergency_call", "emergency_address_invalid", "fraud_breaker")
AUDIENCES = ("customer", "staff")
WHOSE = ("phone", "site", "photon", "carrier", "config")
SEVERITIES = ("error", "warning")


def _in(column: str, values, nullable: bool = False) -> str:
    listed = f"{column} in ({', '.join(repr(v) for v in values)})"
    return f"{column} is null or {listed}" if nullable else listed


def upgrade() -> None:
    uuid_ = pg.UUID(as_uuid=True)
    now = sa.text("now()")
    ts = lambda name, **kw: sa.Column(name, sa.DateTime(timezone=True), **kw)  # noqa: E731
    empty_list, empty_object = sa.text("'[]'::jsonb"), sa.text("'{}'::jsonb")

    # How the monitor reads the engine (app/monitor/classify.py MonitorSettings, `manage set-monitor`): {pinging_profiles, trunk_profiles,
    # app_profiles, required_profiles, live_every_s}; empty: the defaults. Its own login on the engine (photonvox_ro, `manage
    # set-monitor-db`), sealed; empty: the instance's normal login. Staff's maintenance window: partner email held until then.
    op.add_column("pbx_instance", sa.Column("monitor", pg.JSONB, nullable=False, server_default=empty_object))
    op.add_column("pbx_instance", sa.Column("monitor_database_url_sealed", sa.Text, nullable=False, server_default=""))
    op.add_column("pbx_instance", ts("maintenance_until"))

    op.create_table(
        "instance_health",
        sa.Column("instance_id", uuid_, primary_key=True),
        ts("collected_at", nullable=False, server_default=now),
        sa.Column("state", sa.String(20), nullable=False, server_default="unknown"),
        ts("state_since"),
        sa.Column("agent_ok", sa.Boolean, nullable=False, server_default=sa.false()),
        sa.Column("error", sa.String(80)),
        sa.Column("agent_version", sa.String(20)),
        sa.Column("operations", pg.JSONB),
        sa.Column("freeswitch", sa.String(80)),
        sa.Column("uptime_s", sa.BigInteger),
        sa.Column("calls", sa.Integer),
        sa.Column("registrations", sa.Integer),
        sa.Column("profiles", pg.JSONB, nullable=False, server_default=empty_list),
        sa.Column("gateways", pg.JSONB, nullable=False, server_default=empty_list),
        sa.Column("rules_state", pg.JSONB, nullable=False, server_default=empty_object),
        sa.CheckConstraint(_in("state", INSTANCE_STATES), name="ck_instance_health_state"),
    )
    op.create_table(
        "system_status",
        sa.Column("phone_system_id", uuid_, primary_key=True),
        sa.Column("tenant_id", uuid_, nullable=False),
        ts("live_at"),
        sa.Column("live_ok", sa.Boolean, nullable=False, server_default=sa.false()),
        sa.Column("live_error", sa.String(80)),
        sa.Column("active_calls", sa.Integer),
        sa.Column("trunk_channels", pg.JSONB),
        sa.Column("carrier", pg.JSONB),
        ts("usage_at"),
        sa.Column("usage_error", sa.String(80)),
        sa.Column("usage", pg.JSONB, nullable=False, server_default=empty_object),
        sa.Column("rules_state", pg.JSONB, nullable=False, server_default=empty_object),
    )
    op.create_index("ix_system_status_tenant_id", "system_status", ["tenant_id"])
    op.create_table(
        "endpoint_status",
        sa.Column("id", uuid_, primary_key=True),
        sa.Column("tenant_id", uuid_, nullable=False),
        sa.Column("phone_system_id", uuid_, nullable=False),
        sa.Column("site_id", uuid_, nullable=False),
        sa.Column("kind", sa.String(10), nullable=False),
        sa.Column("doc_key", sa.String(40), nullable=False),
        sa.Column("extension", sa.String(10), nullable=False),
        sa.Column("name", sa.String(100), nullable=False, server_default=""),
        sa.Column("state", sa.String(20), nullable=False, server_default="never_seen"),
        sa.Column("reason", sa.String(20)),
        ts("state_since"),
        sa.Column("pending_state", sa.String(20)),
        ts("pending_since"),
        sa.Column("pending_reads", sa.Integer, nullable=False, server_default="0"),
        sa.Column("remembered_state", sa.String(20)),
        ts("remembered_since"),
        ts("first_seen_at"),
        ts("last_seen_at"),
        sa.Column("devices", pg.JSONB, nullable=False, server_default=empty_list),
        sa.Column("app_devices", pg.JSONB, nullable=False, server_default=empty_list),
        sa.Column("monitored", sa.Boolean, nullable=False, server_default=sa.false()),
        ts("removed_at"),
        sa.Column("pinged", sa.Boolean),
        sa.Column("expires_s", sa.Integer),
        sa.Column("companions", pg.JSONB, nullable=False, server_default=empty_list),
        sa.Column("engine_drop", sa.Boolean, nullable=False, server_default=sa.false()),
        ts("updated_at", nullable=False, server_default=now),
        sa.UniqueConstraint("phone_system_id", "kind", "doc_key", name="uq_endpoint_status_doc"),
        sa.CheckConstraint(_in("kind", ("user", "door")), name="ck_endpoint_status_kind"),
        sa.CheckConstraint(_in("state", ENDPOINT_STATES), name="ck_endpoint_status_state"),
        sa.CheckConstraint(_in("reason", ENDPOINT_REASONS, nullable=True), name="ck_endpoint_status_reason"),
        sa.CheckConstraint(_in("pending_state", ("offline",), nullable=True), name="ck_endpoint_status_pending_state"),
        sa.CheckConstraint(_in("remembered_state", ENDPOINT_STATES, nullable=True), name="ck_endpoint_status_remembered_state"),
    )
    op.create_index("ix_endpoint_status_tenant_id", "endpoint_status", ["tenant_id"])
    op.create_table(
        "endpoint_setting",
        sa.Column("phone_system_id", uuid_, primary_key=True),
        sa.Column("endpoint_id", uuid_, primary_key=True),
        sa.Column("tenant_id", uuid_, nullable=False),
        sa.Column("expect", sa.String(4), nullable=False, server_default="auto"),
        sa.Column("set_by", uuid_),
        ts("set_at", nullable=False, server_default=now),
        sa.CheckConstraint(_in("expect", EXPECT), name="ck_endpoint_setting_expect"),
    )
    op.create_index("ix_endpoint_setting_tenant_id", "endpoint_setting", ["tenant_id"])
    op.create_table(
        "status_event",
        sa.Column("id", sa.BigInteger, primary_key=True, autoincrement=True),
        ts("at", nullable=False, server_default=now),
        sa.Column("tenant_id", uuid_),
        sa.Column("site_id", uuid_),
        sa.Column("subject_type", sa.String(10), nullable=False),
        sa.Column("subject_id", sa.String(200), nullable=False),
        sa.Column("from_state", sa.String(20)),
        sa.Column("to_state", sa.String(20), nullable=False),
        sa.Column("detail", sa.String(300)),
        sa.CheckConstraint(_in("subject_type", SUBJECT_TYPES), name="ck_status_event_subject_type"),
    )
    op.create_index("ix_status_event_subject", "status_event", ["subject_type", "subject_id", sa.text("at DESC")])
    op.create_index("ix_status_event_tenant_id", "status_event", ["tenant_id", "at"])
    op.create_index("ix_status_event_at", "status_event", ["at"])            # the daily retention sweep (90 days)
    op.create_table(
        "problem",
        sa.Column("id", uuid_, primary_key=True),
        sa.Column("tenant_id", uuid_),
        sa.Column("site_id", uuid_),
        sa.Column("instance_id", uuid_),
        sa.Column("kind", sa.String(30), nullable=False),
        sa.Column("subject", sa.String(200), nullable=False),
        sa.Column("severity", sa.String(10), nullable=False),
        sa.Column("whose", sa.String(10), nullable=False),
        sa.Column("audience", sa.String(10), nullable=False),
        sa.Column("words", sa.Text, nullable=False, server_default=""),
        sa.Column("data", pg.JSONB, nullable=False, server_default=empty_object),
        ts("since"),
        ts("opened_at", nullable=False, server_default=now),
        ts("last_seen_at", nullable=False, server_default=now),
        ts("cleared_at"),
        ts("closed_at"),
        sa.Column("close_reason", sa.String(60)),
        ts("notified_at"),
        ts("recovery_notified_at"),
        ts("acknowledged_at"),
        sa.Column("acknowledged_by", uuid_),
        sa.Column("note", sa.String(500)),
        sa.CheckConstraint(_in("kind", KINDS), name="ck_problem_kind"),
        sa.CheckConstraint(_in("audience", AUDIENCES), name="ck_problem_audience"),
        sa.CheckConstraint(_in("whose", WHOSE), name="ck_problem_whose"),
        sa.CheckConstraint(_in("severity", SEVERITIES), name="ck_problem_severity"),
        # A customer row is an organization's (otherwise nobody would see it); a closed row was cleared first.
        sa.CheckConstraint("audience = 'staff' or tenant_id is not null", name="ck_problem_customer_tenant"),
        sa.CheckConstraint("closed_at is null or cleared_at is not null", name="ck_problem_closed"),
        # An acknowledgement says who made it; a note goes with one
        sa.CheckConstraint("(acknowledged_at is null) = (acknowledged_by is null) and (note is null or acknowledged_at is not null)",
                           name="ck_problem_acknowledged"),
    )
    # One open problem per subject and kind (§3.7)
    op.create_index("uq_problem_open", "problem", ["kind", "subject"], unique=True, postgresql_where=sa.text("closed_at IS NULL"))
    op.create_index("ix_problem_tenant_id", "problem", ["tenant_id"])
    op.create_index("ix_problem_instance_id", "problem", ["instance_id"])
    op.create_table(
        "monitor_state",
        sa.Column("id", sa.SmallInteger, primary_key=True, server_default="1"),
        ts("last_cycle_at"),
        ts("last_usage_at"),
        sa.Column("host", sa.String(120), nullable=False, server_default=""),
        sa.CheckConstraint("id = 1", name="ck_monitor_state_single"),
    )

    for create in FUNCTIONS.values():
        op.execute(create)
    for table, grants in APP_GRANTS.items():
        op.execute(f'GRANT {grants} ON "{table}" TO vox_app')
    for table, grants in SYSTEM_GRANTS.items():
        op.execute(f'GRANT {grants} ON "{table}" TO vox_system')
    op.execute("GRANT USAGE ON SEQUENCE status_event_id_seq TO vox_system")
    for table in SYSTEM_GRANTS:
        op.execute(f'ALTER TABLE "{table}" ENABLE ROW LEVEL SECURITY')
        op.execute(f'CREATE POLICY "{table}_system" ON "{table}" FOR ALL TO vox_system USING (true) WITH CHECK (true)')
    for table, pols in APP_POLICIES.items():
        for name, cmd, using, check in pols:
            clause = (f"USING ({using}) " if using else "") + (f"WITH CHECK ({check})" if check else "")
            op.execute(f'CREATE POLICY "{table}_{name}" ON "{table}" FOR {cmd} TO vox_app {clause}')


def downgrade() -> None:
    for table in reversed(list(SYSTEM_GRANTS)):
        op.execute(f'DROP TABLE IF EXISTS "{table}"')
    for name in FUNCTIONS:
        op.execute(f"DROP FUNCTION IF EXISTS {name}")
    op.drop_column("pbx_instance", "maintenance_until")
    op.drop_column("pbx_instance", "monitor_database_url_sealed")
    op.drop_column("pbx_instance", "monitor")
