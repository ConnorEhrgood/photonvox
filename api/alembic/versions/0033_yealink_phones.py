"""Yealink phones (docs/YEALINK.md): which make a phone is, and the address, credentials and keys of each Yealink phone's own settings files.

Its number: 0032 is held by feature/911-backup, which was written beside this one. Whoever merges second sets `down_revision` to the head they find.

`phone.vendor` says who manages a phone's settings: `grandstream` (GDMS; every row there was before, by the default) or `yealink` (PhotonVox's own files).
`phone.provision` holds what may be shown of a Yealink phone (when it last fetched its files, its firmware, whether Yealink's redirect service knows it);
it stays empty for a Grandstream phone, whose `gdms` column is as it was. Three new tables hold secrets, so the API's role has no policy on them (only the
system reads them, as `gdms_connection` and `engine_secret`): `yealink_device` (a phone's address and credentials, sealed), `yealink_move` (the one address a
previous provider puts into a site's phones, open for a few days), `yealink_connection` (Photon's account at Yealink, and the firmware staff chose).

Expand only. Code before 0033 never writes another vendor. It doesn't know them either: it would take a Yealink phone for one of GDMS's. So the downgrade
deletes Yealink phones' rows; their extensions and users stay (docs/YEALINK.md, "The way back").

Revision ID: 0033
Revises: 0031
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql as pg

revision = "0033"
down_revision = "0031"
branch_labels = None
depends_on = None

TABLES = ("yealink_connection", "yealink_device", "yealink_move")


def upgrade() -> None:
    uuid_ = pg.UUID(as_uuid=True)
    now = sa.text("now()")

    def ts(name, **kw):
        return sa.Column(name, sa.DateTime(timezone=True), **kw)

    op.add_column("phone", sa.Column("vendor", sa.String(20), nullable=False, server_default="grandstream"))
    op.add_column("phone", sa.Column("provision", pg.JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")))
    op.create_check_constraint("ck_phone_vendor", "phone", "vendor in ('grandstream', 'yealink')")

    op.create_table(
        "yealink_connection",
        sa.Column("name", sa.String(40), primary_key=True),
        sa.Column("host", sa.String(120), nullable=False, server_default=""),
        sa.Column("client_id", sa.String(200), nullable=False, server_default=""),
        sa.Column("client_secret_sealed", sa.Text, nullable=False, server_default=""),
        sa.Column("firmware", pg.JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
        ts("last_ok_at"),
        sa.Column("last_error", sa.Text, nullable=False, server_default=""),
        ts("created_at", nullable=False, server_default=now),
    )
    op.create_table(
        "yealink_device",
        sa.Column("phone_id", uuid_, primary_key=True),
        sa.Column("tenant_id", uuid_, nullable=False),
        sa.Column("token_hash", sa.String(64), nullable=False),
        sa.Column("token_sealed", sa.Text, nullable=False),
        sa.Column("username", sa.String(32), nullable=False),
        sa.Column("password_sealed", sa.Text, nullable=False),
        sa.Column("admin_password_sealed", sa.Text, nullable=False),
        sa.Column("keys", pg.JSONB),
        ts("first_fetch_at"),
        ts("last_fetch_at"),
        sa.Column("last_address", sa.String(64), nullable=False, server_default=""),
        ts("refused_at"),
        ts("handed_at"),
        sa.Column("handed_address", sa.String(64), nullable=False, server_default=""),
        ts("closed_at"),
        ts("cleared_at"),
        ts("created_at", nullable=False, server_default=now),
    )
    op.create_index("uq_yealink_device_token_hash", "yealink_device", ["token_hash"], unique=True)
    op.create_index("ix_yealink_device_tenant_id", "yealink_device", ["tenant_id"])
    op.create_table(
        "yealink_move",
        sa.Column("id", uuid_, primary_key=True),
        sa.Column("tenant_id", uuid_, nullable=False),
        sa.Column("site_id", uuid_, nullable=False),
        sa.Column("token_hash", sa.String(64), nullable=False),
        sa.Column("token_sealed", sa.Text, nullable=False),
        sa.Column("username", sa.String(32), nullable=False),
        sa.Column("password_sealed", sa.Text, nullable=False),
        ts("expires_at", nullable=False),
        ts("closed_at"),
        sa.Column("created_by", uuid_),
        sa.Column("created_by_label", sa.String(320), nullable=False, server_default=""),
        ts("created_at", nullable=False, server_default=now),
    )
    op.create_index("uq_yealink_move_token_hash", "yealink_move", ["token_hash"], unique=True)
    op.create_index("ix_yealink_move_tenant_id", "yealink_move", ["tenant_id"])
    # One open address per site: opening another closes the one before.
    op.create_index("uq_yealink_move_open_site", "yealink_move", ["site_id"], unique=True, postgresql_where=sa.text("closed_at is null"))
    for table in TABLES:
        op.execute(f'GRANT SELECT, INSERT, UPDATE, DELETE ON "{table}" TO vox_system')
        op.execute(f'ALTER TABLE "{table}" ENABLE ROW LEVEL SECURITY')
        op.execute(f'CREATE POLICY "{table}_system" ON "{table}" FOR ALL TO vox_system USING (true) WITH CHECK (true)')


def downgrade() -> None:
    for table in reversed(TABLES):
        op.execute(f'DROP TABLE IF EXISTS "{table}" CASCADE')
    op.execute("delete from enrollment where phone_id in (select id from phone where vendor <> 'grandstream')")
    op.execute("delete from phone where vendor <> 'grandstream'")
    op.drop_constraint("ck_phone_vendor", "phone", type_="check")
    op.drop_column("phone", "provision")
    op.drop_column("phone", "vendor")
