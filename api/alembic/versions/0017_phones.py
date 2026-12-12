"""Step 4 (the demo slice): Photon's GDMS connection, the GDMS sites, SIP servers and SIP accounts PhotonVox made, phones and their enrollments

Its number: A1 takes 0011-0014 and Step 5 0015-0016 (docs/A1-PLAN.md, docs/STEP5-PLAN.md). Written on branch s4/enroll against 0010; merged
to main after 0011 (A1's app devices), so it revises 0011. A migration that merges after it revises 0017, whatever its number
(tests/api/test_migrations.py makes sure there is one head). Expand only: new tables.

Policies for `vox_app` (the API): phones and enrollments are the organization's admins' and owners' (`vx_team_tenants()`) and Photon staff's,
who list, add and mark them (routes narrow to the sites a person reaches); the worker (`vox_system`) runs the steps. The GDMS records are read
only for the API. The connection (GDMS's client secret, the password's hash) has no app policy at all: only the system reads it.

Revision ID: 0017
Revises: 0011
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql as pg

revision = "0017"
down_revision = "0011"
branch_labels = None
depends_on = None

TEAM = "(tenant_id IN (SELECT vx_team_tenants()) OR vx_privileged())"
APP_POLICIES = {
    "gdms_connection": [],
    "gdms_site": [("read", "SELECT", TEAM, None)],
    "gdms_sip_server": [("read", "SELECT", TEAM, None)],
    "gdms_sip_account": [("read", "SELECT", TEAM, None)],
    "phone": [("read", "SELECT", TEAM, None), ("add", "INSERT", None, TEAM), ("change", "UPDATE", TEAM, TEAM)],
    "enrollment": [("read", "SELECT", TEAM, None), ("add", "INSERT", None, TEAM)],
}
APP_GRANTS = {"gdms_site": "SELECT", "gdms_sip_server": "SELECT", "gdms_sip_account": "SELECT", "phone": "SELECT, INSERT, UPDATE",
              "enrollment": "SELECT, INSERT"}


def upgrade() -> None:
    uuid_ = pg.UUID(as_uuid=True)
    now = sa.text("now()")

    def ts(name, **kw):
        return sa.Column(name, sa.DateTime(timezone=True), **kw)

    op.create_table(
        "gdms_connection",
        sa.Column("id", uuid_, primary_key=True),
        sa.Column("name", sa.String(40), nullable=False, unique=True),
        sa.Column("host", sa.String(120), nullable=False),
        sa.Column("api_version", sa.String(10), nullable=False, server_default="v1.0.0"),
        sa.Column("client_id", sa.String(120), nullable=False),
        sa.Column("client_secret_sealed", sa.Text, nullable=False),
        sa.Column("username", sa.String(200), nullable=False),
        sa.Column("password_hash_sealed", sa.Text, nullable=False),
        sa.Column("org_id", sa.BigInteger),
        sa.Column("root_site_id", sa.BigInteger),
        sa.Column("notify_token_hash", sa.String(64), nullable=False, server_default=""),
        ts("last_ok_at"),
        sa.Column("last_error", sa.Text, nullable=False, server_default=""),
        ts("created_at", nullable=False, server_default=now),
    )
    op.create_table(
        "gdms_site",
        sa.Column("id", uuid_, primary_key=True),
        sa.Column("tenant_id", uuid_, nullable=False),
        sa.Column("connection_id", uuid_, nullable=False),
        sa.Column("site_id", uuid_),
        sa.Column("gdms_site_id", sa.BigInteger, nullable=False),
        sa.Column("name", sa.String(80), nullable=False, server_default=""),
        ts("created_at", nullable=False, server_default=now),
    )
    op.create_index("ix_gdms_site_tenant_id", "gdms_site", ["tenant_id"])
    # One node per (connection, organization, site); the organization's own node has no site.
    op.create_index("uq_gdms_site_node", "gdms_site", ["connection_id", "tenant_id", sa.text("coalesce(site_id, '00000000-0000-0000-0000-000000000000'::uuid)")],
                    unique=True)
    op.create_table(
        "gdms_sip_server",
        sa.Column("phone_system_id", uuid_, primary_key=True),
        sa.Column("connection_id", uuid_, primary_key=True),
        sa.Column("tenant_id", uuid_, nullable=False),
        sa.Column("gdms_server_id", sa.BigInteger, nullable=False),
        sa.Column("server", sa.String(200), nullable=False),
        ts("created_at", nullable=False, server_default=now),
    )
    op.create_index("ix_gdms_sip_server_tenant_id", "gdms_sip_server", ["tenant_id"])
    op.create_table(
        "gdms_sip_account",
        sa.Column("phone_system_id", uuid_, primary_key=True),
        sa.Column("extension", sa.String(10), primary_key=True),
        sa.Column("connection_id", uuid_, primary_key=True),
        sa.Column("tenant_id", uuid_, nullable=False),
        sa.Column("gdms_account_id", sa.BigInteger, nullable=False),
        sa.Column("secret_hash", sa.String(64), nullable=False, server_default=""),
        sa.Column("display_name", sa.String(100), nullable=False, server_default=""),
        ts("updated_at", nullable=False, server_default=now),
    )
    op.create_index("ix_gdms_sip_account_tenant_id", "gdms_sip_account", ["tenant_id"])
    op.create_table(
        "phone",
        sa.Column("id", uuid_, primary_key=True),
        sa.Column("tenant_id", uuid_, nullable=False),
        sa.Column("site_id", uuid_, nullable=False),
        sa.Column("phone_system_id", uuid_, nullable=False),
        sa.Column("mac", sa.String(12), nullable=False),
        sa.Column("serial", sa.String(40), nullable=False),
        sa.Column("model", sa.String(40), nullable=False, server_default=""),
        sa.Column("user_key", sa.String(40)),
        sa.Column("extension", sa.String(10)),
        sa.Column("state", sa.String(20), nullable=False, server_default="enrolling"),
        sa.Column("adopted", sa.Boolean, nullable=False, server_default=sa.false()),
        sa.Column("gdms", pg.JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
        ts("gdms_checked_at"),
        ts("status_due_at"),
        ts("online_at"),
        sa.Column("registered", sa.Boolean),
        ts("registered_at"),
        sa.Column("error_code", sa.String(40), nullable=False, server_default=""),
        sa.Column("error", sa.Text, nullable=False, server_default=""),
        sa.Column("created_by", uuid_),
        sa.Column("created_by_label", sa.String(320), nullable=False, server_default=""),
        ts("created_at", nullable=False, server_default=now),
        ts("removed_at"),
        sa.CheckConstraint("state in ('enrolling', 'ready', 'failed', 'removing', 'removed')", name="ck_phone_state"),
        sa.CheckConstraint("mac ~ '^[0-9A-F]{12}$'", name="ck_phone_mac"),
    )
    op.create_index("ix_phone_tenant_id", "phone", ["tenant_id"])
    op.create_index("uq_phone_live_mac", "phone", ["mac"], unique=True, postgresql_where=sa.text("state <> 'removed'"))
    op.create_table(
        "enrollment",
        sa.Column("id", uuid_, primary_key=True),
        sa.Column("tenant_id", uuid_, nullable=False),
        sa.Column("phone_id", uuid_, nullable=False),
        sa.Column("kind", sa.String(10), nullable=False, server_default="add"),
        sa.Column("state", sa.String(20), nullable=False, server_default="queued"),
        sa.Column("steps", pg.JSONB, nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("wait_version", sa.Integer),
        sa.Column("attempts", sa.Integer, nullable=False, server_default="0"),
        ts("next_try_at", nullable=False, server_default=now),
        sa.Column("error_code", sa.String(40), nullable=False, server_default=""),
        sa.Column("error", sa.Text, nullable=False, server_default=""),
        ts("created_at", nullable=False, server_default=now),
        ts("updated_at", nullable=False, server_default=now),
        sa.CheckConstraint("kind in ('add', 'remove')", name="ck_enrollment_kind"),
        sa.CheckConstraint("state in ('queued', 'done', 'failed')", name="ck_enrollment_state"),
    )
    op.create_index("ix_enrollment_tenant_id", "enrollment", ["tenant_id"])
    op.create_index("ix_enrollment_phone_id", "enrollment", ["phone_id"])

    for table, grants in APP_GRANTS.items():
        op.execute(f'GRANT {grants} ON "{table}" TO vox_app')
    for table in APP_POLICIES:
        op.execute(f'GRANT SELECT, INSERT, UPDATE, DELETE ON "{table}" TO vox_system')
        op.execute(f'ALTER TABLE "{table}" ENABLE ROW LEVEL SECURITY')
        op.execute(f'CREATE POLICY "{table}_system" ON "{table}" FOR ALL TO vox_system USING (true) WITH CHECK (true)')
    for table, pols in APP_POLICIES.items():
        for name, cmd, using, check in pols:
            clause = (f"USING ({using}) " if using else "") + (f"WITH CHECK ({check})" if check else "")
            op.execute(f'CREATE POLICY "{table}_{name}" ON "{table}" FOR {cmd} TO vox_app {clause}')


def downgrade() -> None:
    for table in reversed(list(APP_POLICIES)):
        op.execute(f'DROP TABLE IF EXISTS "{table}" CASCADE')
