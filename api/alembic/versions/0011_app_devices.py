"""the PhotonVox app's devices (docs/A1-PLAN.md §7, §8.1): which PhotonID person a phone user is (phone_user_link), the devices that call as a
phone user (app_device), QR pairing codes (pairing_code), what each phone system's gateway was last sent (gateway_push), and an instance's
gateway (pbx_instance.gateway, gateway_secret_sealed, gateway_status). Expand only: new tables, and new columns with defaults.

Revision ID: 0011
Revises: 0010

Policies for `vox_app` (the API):
- A link and a device are their person's to read (`_self`) and the organization's admins' and owners' (`_team`, as phone systems are). A
  person adds their own device, only on a line linked to them in an organization they belong to (`_self_insert`), and signs it out
  (`_self_update`); admins sign devices out (`_team_update`) but add none (a pairing is the system's). The app role may change only a
  device's revocation and label, never whose or which line it is (column-level UPDATE), and only while it is active: a signed-out device
  stays signed out (no app policy lets an UPDATE reach a row whose revoked_at is set).
- Pairing codes are the admins' (`_team`); redeeming one has no person, so it runs as the system.
- gateway_push is the system's only: no app policy, no grant (tests/api/test_rls.py SYSTEM_ONLY).
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql as pg

revision = "0011"
down_revision = "0010"
branch_labels = None
depends_on = None

TEAM = "(tenant_id IN (SELECT vx_team_tenants()) OR vx_privileged())"
SELF = "person_id = vx_pid()"
ACTIVE = "revoked_at IS NULL"
# The device's line is linked to this person in this organization (phone_user_link_self lets them read their own links).
LINKED = ("EXISTS (SELECT 1 FROM phone_user_link l WHERE l.phone_system_id = app_device.phone_system_id AND l.user_key = app_device.user_key "
          "AND l.tenant_id = app_device.tenant_id AND l.person_id = vx_pid())")
# table -> [(policy name, command, USING, WITH CHECK)], all for vox_app. Permissive policies for one command are OR'd together, so the UPDATE
# ones both need ACTIVE (an UPDATE, and a SELECT … FOR UPDATE, reaches only a row that passes one of them).
APP_POLICIES = {
    "phone_user_link": [("self", "SELECT", SELF, None), ("team", "ALL", TEAM, TEAM)],
    "app_device": [("self", "SELECT", SELF, None),
                   ("self_insert", "INSERT", None, f"{SELF} AND tenant_id IN (SELECT vx_my_tenants()) AND {LINKED}"),
                   ("self_update", "UPDATE", f"{SELF} AND {ACTIVE}", SELF),
                   ("team", "SELECT", TEAM, None),
                   ("team_update", "UPDATE", f"{TEAM} AND {ACTIVE}", TEAM)],
    "pairing_code": [("team", "ALL", TEAM, TEAM)],
    "gateway_push": [],
}
APP_GRANTS = {"phone_user_link": "SELECT, INSERT, UPDATE, DELETE",
              "app_device": "SELECT, INSERT, UPDATE (revoked_at, revoked_reason, revoked_by_label, label)",
              "pairing_code": "SELECT, INSERT, UPDATE"}
SYSTEM_GRANTS = {t: "SELECT, INSERT, UPDATE, DELETE" for t in APP_POLICIES}
REVOKED_REASONS = ("", "signed_out", "revoked", "user_removed", "person_removed", "access_removed", "link_removed", "org_removed", "idle")


def upgrade() -> None:
    uuid_ = pg.UUID(as_uuid=True)
    now = sa.text("now()")
    ts = lambda name, **kw: sa.Column(name, sa.DateTime(timezone=True), **kw)  # noqa: E731
    op.create_table(
        "phone_user_link",
        sa.Column("phone_system_id", uuid_, primary_key=True),
        sa.Column("user_key", sa.String(40), primary_key=True),
        sa.Column("tenant_id", uuid_, nullable=False),
        sa.Column("person_id", uuid_, nullable=False),
        sa.Column("linked_by", uuid_),
        sa.Column("linked_by_label", sa.String(320), nullable=False, server_default=""),
        ts("created_at", nullable=False, server_default=now),
    )
    op.create_index("ix_phone_user_link_tenant_id", "phone_user_link", ["tenant_id"])
    op.create_index("ix_phone_user_link_person_id", "phone_user_link", ["person_id"])
    reasons = ", ".join(f"'{r}'" for r in REVOKED_REASONS)
    op.create_table(
        "app_device",
        sa.Column("id", uuid_, primary_key=True),
        sa.Column("tenant_id", uuid_, nullable=False),
        sa.Column("phone_system_id", uuid_, nullable=False),
        sa.Column("user_key", sa.String(40), nullable=False),
        sa.Column("site_id", uuid_),
        sa.Column("person_id", uuid_),
        sa.Column("enrolled_via", sa.String(10), nullable=False),
        sa.Column("pairing_code_id", uuid_),
        sa.Column("public_key", sa.Text, nullable=False),
        sa.Column("key_sha256", sa.String(64), nullable=False),
        sa.Column("key_alg", sa.String(10), nullable=False, server_default="ES256"),
        sa.Column("platform", sa.String(10), nullable=False),
        sa.Column("model", sa.String(80), nullable=False, server_default=""),
        sa.Column("app_version", sa.String(40), nullable=False, server_default=""),
        sa.Column("label", sa.String(80), nullable=False, server_default=""),
        sa.Column("wake", sa.String(10), nullable=False, server_default="none"),
        sa.Column("push_token_sealed", sa.Text, nullable=False, server_default=""),
        ts("created_at", nullable=False, server_default=now),
        ts("last_seen_at"),
        ts("revoked_at"),
        sa.Column("revoked_reason", sa.String(20), nullable=False, server_default=""),
        sa.Column("revoked_by_label", sa.String(120), nullable=False, server_default=""),
        sa.UniqueConstraint("key_sha256", name="uq_app_device_key_sha256"),
        sa.CheckConstraint("platform in ('browser', 'desktop', 'ios', 'android')", name="ck_app_device_platform"),
        sa.CheckConstraint("enrolled_via in ('photonid', 'pairing')", name="ck_app_device_enrolled_via"),
        sa.CheckConstraint("wake in ('none')", name="ck_app_device_wake"),
        sa.CheckConstraint(f"revoked_reason in ({reasons})", name="ck_app_device_revoked_reason"),
        # A device enrolled with PhotonID is its person's; a paired one has no person and names its code. Revoked exactly when it says why.
        sa.CheckConstraint("(enrolled_via = 'photonid' AND person_id IS NOT NULL AND pairing_code_id IS NULL) OR "
                           "(enrolled_via = 'pairing' AND person_id IS NULL AND pairing_code_id IS NOT NULL)", name="ck_app_device_how"),
        sa.CheckConstraint("(revoked_at IS NULL) = (revoked_reason = '')", name="ck_app_device_revoked"),
    )
    op.create_index("ix_app_device_tenant_id", "app_device", ["tenant_id"])
    op.create_index("ix_app_device_person_id", "app_device", ["person_id"])
    op.create_index("ix_app_device_line", "app_device", ["phone_system_id", "user_key"])
    op.create_table(
        "pairing_code",
        sa.Column("id", uuid_, primary_key=True),
        sa.Column("tenant_id", uuid_, nullable=False),
        sa.Column("phone_system_id", uuid_, nullable=False),
        sa.Column("user_key", sa.String(40), nullable=False),
        sa.Column("code_mac", sa.String(64), nullable=False),
        sa.Column("hint", sa.String(2), nullable=False, server_default=""),
        sa.Column("created_by", uuid_),
        sa.Column("created_by_label", sa.String(320), nullable=False, server_default=""),
        ts("created_at", nullable=False, server_default=now),
        ts("expires_at", nullable=False),
        ts("used_at"),
        sa.Column("used_by_device_id", uuid_),
        ts("canceled_at"),
        sa.UniqueConstraint("code_mac", name="uq_pairing_code_code_mac"),
    )
    op.create_index("ix_pairing_code_tenant_id", "pairing_code", ["tenant_id"])
    op.create_table(
        "gateway_push",
        sa.Column("phone_system_id", uuid_, primary_key=True),
        sa.Column("tenant_id", uuid_, nullable=False),
        sa.Column("instance_id", uuid_, nullable=False),
        sa.Column("revision", sa.BigInteger, nullable=False, server_default="0"),
        sa.Column("pushed_revision", sa.BigInteger, nullable=False, server_default="0"),
        sa.Column("pushed_hash", sa.String(64), nullable=False, server_default=""),
        ts("pushed_at"),
        sa.Column("error", sa.String(300), nullable=False, server_default=""),
        ts("error_at"),
    )
    op.create_index("ix_gateway_push_tenant_id", "gateway_push", ["tenant_id"])
    # The instance's vox-gateway: {"kind": "http", "admin_url": "http://10.10.0.60:8782", "device_url": "wss://10.10.0.60:8443/v1/device"}, set
    # by `manage set-gateway` (P3); empty: the engine does not serve the app (A1 lands dormant). Its secret sealed; its last /v1/status.
    op.add_column("pbx_instance", sa.Column("gateway", pg.JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")))
    op.add_column("pbx_instance", sa.Column("gateway_secret_sealed", sa.Text, nullable=False, server_default=""))
    op.add_column("pbx_instance", sa.Column("gateway_status", pg.JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")))

    for table, grants in APP_GRANTS.items():
        op.execute(f'GRANT {grants} ON "{table}" TO vox_app')
    for table, grants in SYSTEM_GRANTS.items():
        op.execute(f'GRANT {grants} ON "{table}" TO vox_system')
    for table in SYSTEM_GRANTS:
        op.execute(f'ALTER TABLE "{table}" ENABLE ROW LEVEL SECURITY')
        op.execute(f'CREATE POLICY "{table}_system" ON "{table}" FOR ALL TO vox_system USING (true) WITH CHECK (true)')
    for table, pols in APP_POLICIES.items():
        for name, cmd, using, check in pols:
            clause = (f"USING ({using}) " if using else "") + (f"WITH CHECK ({check})" if check else "")
            op.execute(f'CREATE POLICY "{table}_{name}" ON "{table}" FOR {cmd} TO vox_app {clause}')


def downgrade() -> None:
    op.drop_column("pbx_instance", "gateway_status")
    op.drop_column("pbx_instance", "gateway_secret_sealed")
    op.drop_column("pbx_instance", "gateway")
    for table in reversed(list(SYSTEM_GRANTS)):
        op.execute(f'DROP TABLE IF EXISTS "{table}"')
