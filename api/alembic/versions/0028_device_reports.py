"""What a phone tells about itself (December audit APP-2, APP-4, APP-5, APP-7; contract/calling/v1 README "What a device tells vox-api about itself").

Expand only:
  app_device_event                 a new table: the 911 notice a person confirmed, and 911 dialed in the app (POST /devices/v1/self/report). Once per
                                   (device, event id). The system's own: the API's role has no grant and no policy on it.
  app_device.push_token_sha256     SHA-256 of the push token, to find the other devices that hold the same one; '' until it is worked out.
  app_device.unwakeable_at         since when the gateway cannot wake the device by push (GET /v1/devices/unwakeable); NULL when it can, or is not known.
  app_device.ring_problems         what the phone last said keeps it from ringing; '[]'
  app_device.ring_checked_at       and when it said so (its clock, never later than ours); NULL until it has.
  ck_problem_kind                  one more kind, `app_dialer_failed`, staff's own (app/monitor/outbox.py).
Code before 0028 runs beside it: it reads none of these, writes its rows with the defaults and never writes the kind.

The downgrade drops all of it: THE KEPT 911 CONFIRMATIONS WOULD GO WITH THE TABLE. Never in production (docs/DEPLOY.md, the way back): it refuses
while the table holds anything.

Revision ID: 0028
Revises: 0027
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql as pg

revision = "0028"
down_revision = "0027"
branch_labels = None
depends_on = None

OLD = ("site_offline", "phone_offline", "engine_down", "trunk_trouble", "emergency_route_down", "upstream_down", "engine_restarted",
       "monitoring_blind", "registrations_drop", "emergency_call", "emergency_address_invalid", "fraud_breaker", "carrier_key_refused", "e911_lost",
       "change_stuck")
NEW = OLD + ("app_dialer_failed",)
COLUMNS = ("ring_checked_at", "ring_problems", "unwakeable_at", "push_token_sha256")


def _in(kinds) -> str:
    return f"kind in ({', '.join(repr(k) for k in kinds)})"


def upgrade() -> None:
    uuid_ = pg.UUID(as_uuid=True)
    ts = lambda name, **kw: sa.Column(name, sa.DateTime(timezone=True), **kw)  # noqa: E731
    op.create_table(
        "app_device_event",
        sa.Column("device_id", uuid_, primary_key=True),
        sa.Column("event_id", sa.String(40), primary_key=True),
        sa.Column("tenant_id", uuid_, nullable=False),
        sa.Column("person_id", uuid_),
        sa.Column("user_key", sa.String(40), nullable=False),
        sa.Column("platform", sa.String(10), nullable=False),
        sa.Column("app_version", sa.String(40), nullable=False, server_default=""),
        sa.Column("type", sa.String(40), nullable=False),
        sa.Column("data", pg.JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
        ts("at", nullable=False),
        ts("received_at", nullable=False, server_default=sa.text("now()")),
    )
    op.create_index("ix_app_device_event_tenant_id", "app_device_event", ["tenant_id"])
    op.create_index("ix_app_device_event_received_at", "app_device_event", ["received_at"])
    op.execute('GRANT SELECT, INSERT, UPDATE, DELETE ON "app_device_event" TO vox_system')
    op.execute('ALTER TABLE "app_device_event" ENABLE ROW LEVEL SECURITY')
    op.execute('CREATE POLICY "app_device_event_system" ON "app_device_event" FOR ALL TO vox_system USING (true) WITH CHECK (true)')
    op.add_column("app_device", sa.Column("push_token_sha256", sa.String(64), nullable=False, server_default=""))
    op.add_column("app_device", ts("unwakeable_at"))
    op.add_column("app_device", sa.Column("ring_problems", pg.JSONB, nullable=False, server_default=sa.text("'[]'::jsonb")))
    op.add_column("app_device", ts("ring_checked_at"))
    op.drop_constraint("ck_problem_kind", "problem", type_="check")
    op.create_check_constraint("ck_problem_kind", "problem", _in(NEW))


def downgrade() -> None:
    if op.get_bind().execute(sa.text('SELECT 1 FROM "app_device_event" LIMIT 1')).first():
        raise RuntimeError("not downgraded: app_device_event holds the 911 notices people confirmed and the 911 calls their phones reported, and this would "
                           "delete them. The version before 0028 runs with this schema as it is: only start its images (docs/DEPLOY.md, the way back)")
    op.execute("delete from problem where kind = 'app_dialer_failed'")
    op.drop_constraint("ck_problem_kind", "problem", type_="check")
    op.create_check_constraint("ck_problem_kind", "problem", _in(OLD))
    for c in COLUMNS:
        op.drop_column("app_device", c)
    op.execute('DROP TABLE IF EXISTS "app_device_event" CASCADE')
