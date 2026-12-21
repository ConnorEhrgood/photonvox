"""Telnyx as a carrier PhotonVox talks to (docs/TELNYX.md): the carrier connection (the sealed API key and the ids of Telnyx's connection and
outbound profile), numbers ordered and given back through its API with their 911 registration, and a phone system that uses it for its
outside calls and 911.

Expand only: two new tables and defaulted or nullable columns on `held_number` and `phone_system_version`; every row that exists keeps its meaning (an HTC number is
`active`, with no 911 state of PhotonVox's own).

  carrier_connection     platform-wide, the system's own, like gdms_connection (0017): RLS on, one policy for vox_system, NO privilege and NO policy
                         for vox_app, so the API's role cannot read the sealed key. The staff routes open a system session for it.
  phone_system_carrier   the organization's phone system's carrier override, keyed by the ORGANIZATION (it survives removing the phone system and
                         building it again), in a table of its own and not a column on phone_system (the API's role may update that
                         table, so a column there could be written by a customer-facing bug). vox_app may only SELECT, and only the organization's
                         team and staff: service.context() runs in the API's sessions too (the routes that check a draft), and an override it could
                         not read would be ignored there and compile the instance's routes.
  phone_system_version   + carrier: the override the version was published under (None: the instance's routes), so the drift check and the put-back
                         after a failed publish rebuild the running version as it was published, whatever the override is now.
  held_number            + provider_ref, provider_order_ref, state, state_detail, monthly_cents, upfront_cents, ordered_at, ordered_by_label,
                         e911_status, e911_address_ref, e911_location_id, e911_address_hash, e911_at, e911_detail, checked_at. "Stale" is not stored: it is
                         computed from e911_address_hash (the address of an emergency location is replaced in place).

The downgrade drops both tables and the columns. It loses the carrier data: use it before the carrier is in real use.

Revision ID: 0024
Revises: 0023
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql as pg

revision = "0024"
down_revision = "0023"
branch_labels = None
depends_on = None

TEAM = "(tenant_id IN (SELECT vx_team_tenants()) OR vx_privileged())"
HELD_COLUMNS = ("provider_ref", "provider_order_ref", "state", "state_detail", "monthly_cents", "upfront_cents", "ordered_at", "ordered_by_label",
                "e911_status", "e911_address_ref", "e911_location_id", "e911_address_hash", "e911_at", "e911_detail", "checked_at")
HELD_CHECKS = ("ck_held_number_state", "ck_held_number_e911_status", "ck_held_number_e911_provider")


def upgrade() -> None:
    uuid_ = pg.UUID(as_uuid=True)
    now = sa.text("now()")

    def ts(name, **kw):
        return sa.Column(name, sa.DateTime(timezone=True), **kw)

    op.create_table(
        "carrier_connection",
        sa.Column("id", uuid_, primary_key=True),
        sa.Column("provider", sa.String(20), nullable=False, unique=True),
        sa.Column("api_key_sealed", sa.Text, nullable=False),
        sa.Column("gateway_key", sa.String(40), nullable=False, server_default="telnyx"),
        sa.Column("connection_id", sa.String(40), nullable=False),
        sa.Column("connection_name", sa.String(80), nullable=False, server_default=""),
        sa.Column("profile_id", sa.String(40), nullable=False),
        sa.Column("profile_name", sa.String(80), nullable=False, server_default=""),
        sa.Column("engine_address", sa.String(64), nullable=False, server_default=""),
        sa.Column("engine_port", sa.Integer, nullable=False, server_default="5080"),
        sa.Column("last_balance", pg.JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
        ts("last_ok_at"),
        sa.Column("last_error", sa.Text, nullable=False, server_default=""),
        ts("created_at", nullable=False, server_default=now),
        ts("updated_at", nullable=False, server_default=now),
        sa.CheckConstraint("provider in ('telnyx')", name="ck_carrier_connection_provider"),
    )
    op.create_table(
        "phone_system_carrier",
        sa.Column("tenant_id", uuid_, primary_key=True),
        sa.Column("provider", sa.String(20), nullable=False),
        sa.Column("routing", pg.JSONB, nullable=False),
        sa.Column("emergency_gateway", sa.String(60), nullable=False),
        sa.Column("note", sa.String(200), nullable=False, server_default=""),
        sa.Column("set_by_label", sa.String(320), nullable=False, server_default=""),
        ts("set_at", nullable=False, server_default=now),
        sa.CheckConstraint("provider in ('telnyx')", name="ck_phone_system_carrier_provider"),
    )

    for table in ("carrier_connection", "phone_system_carrier"):
        op.execute(f'GRANT SELECT, INSERT, UPDATE, DELETE ON "{table}" TO vox_system')
        op.execute(f'ALTER TABLE "{table}" ENABLE ROW LEVEL SECURITY')
        op.execute(f'CREATE POLICY "{table}_system" ON "{table}" FOR ALL TO vox_system USING (true) WITH CHECK (true)')
    op.execute('GRANT SELECT ON "phone_system_carrier" TO vox_app')
    op.execute(f'CREATE POLICY "phone_system_carrier_read" ON "phone_system_carrier" FOR SELECT TO vox_app USING {TEAM}')

    op.add_column("phone_system_version", sa.Column("carrier", pg.JSONB, nullable=True))

    # held_number already has its policies (0005): the new columns inherit them.
    op.add_column("held_number", sa.Column("provider_ref", sa.String(40), nullable=False, server_default=""))
    op.add_column("held_number", sa.Column("provider_order_ref", sa.String(40), nullable=False, server_default=""))
    op.add_column("held_number", sa.Column("state", sa.String(12), nullable=False, server_default="active"))
    op.add_column("held_number", sa.Column("state_detail", sa.String(300), nullable=False, server_default=""))
    op.add_column("held_number", sa.Column("monthly_cents", sa.Integer, nullable=True))
    op.add_column("held_number", sa.Column("upfront_cents", sa.Integer, nullable=True))
    op.add_column("held_number", ts("ordered_at", nullable=True))
    op.add_column("held_number", sa.Column("ordered_by_label", sa.String(320), nullable=False, server_default=""))
    op.add_column("held_number", sa.Column("e911_status", sa.String(14), nullable=False, server_default="none"))
    op.add_column("held_number", sa.Column("e911_address_ref", sa.String(40), nullable=False, server_default=""))
    op.add_column("held_number", sa.Column("e911_location_id", uuid_, nullable=True))
    op.add_column("held_number", sa.Column("e911_address_hash", sa.String(64), nullable=False, server_default=""))
    op.add_column("held_number", ts("e911_at", nullable=True))
    op.add_column("held_number", sa.Column("e911_detail", sa.String(300), nullable=False, server_default=""))
    op.add_column("held_number", ts("checked_at", nullable=True))
    op.create_check_constraint("ck_held_number_state", "held_number", "state in ('ordering', 'active', 'failed', 'releasing')")
    op.create_check_constraint("ck_held_number_e911_status", "held_number", "e911_status in ('none', 'provisioning', 'registered', 'failed')")
    op.create_check_constraint("ck_held_number_e911_provider", "held_number", "e911_status = 'none' OR provider_ref <> ''")


def downgrade() -> None:
    for name in HELD_CHECKS:
        op.drop_constraint(name, "held_number", type_="check")
    for column in reversed(HELD_COLUMNS):
        op.drop_column("held_number", column)
    op.drop_column("phone_system_version", "carrier")
    op.drop_table("phone_system_carrier")
    op.drop_table("carrier_connection")
