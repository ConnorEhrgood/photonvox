"""Hickory fully managed, stage 2 (branch hickory/full-management): the operator's controlled change of one hand-built extension's SIP password.

Expand only: one new table, `password_rotation`: the extension, where the rotation is (applying, done, restored, forgotten), the steps done, the MACs of the
phones it took off "adopted", and the old and new passwords **sealed** (so an undo can put the old one back exactly, and a run that stopped can go on).
The table is the system's own, like `gdms_connection` and `engine_secret`: the API's role has no grant and no policy on it. At most one live rotation
(applying or done) per extension, held by a partial unique index.

Revision ID: 0019
Revises: 0018
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql as pg

revision = "0019"
down_revision = "0018"
branch_labels = None
depends_on = None


def upgrade() -> None:
    uuid_ = pg.UUID(as_uuid=True)
    now = sa.text("now()")
    op.create_table(
        "password_rotation",
        sa.Column("id", uuid_, primary_key=True),
        sa.Column("tenant_id", uuid_, nullable=False),
        sa.Column("phone_system_id", uuid_, nullable=False),
        sa.Column("extension", sa.String(10), nullable=False),
        sa.Column("state", sa.String(20), nullable=False, server_default="applying"),
        sa.Column("steps", pg.JSONB, nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("old_sealed", sa.Text, nullable=False, server_default=""),
        sa.Column("new_sealed", sa.Text, nullable=False, server_default=""),
        sa.Column("gdms_account_id", sa.BigInteger),
        sa.Column("phones", pg.JSONB, nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("error", sa.Text, nullable=False, server_default=""),
        sa.Column("operator", sa.String(80), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=now),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=now),
        sa.CheckConstraint("state in ('applying', 'done', 'restored', 'forgotten')", name="ck_password_rotation_state"),
    )
    op.create_index("ix_password_rotation_tenant_id", "password_rotation", ["tenant_id"])
    op.create_index("uq_password_rotation_live", "password_rotation", ["phone_system_id", "extension"], unique=True,
                    postgresql_where=sa.text("state in ('applying', 'done')"))
    op.execute('GRANT SELECT, INSERT, UPDATE, DELETE ON "password_rotation" TO vox_system')
    op.execute('ALTER TABLE "password_rotation" ENABLE ROW LEVEL SECURITY')
    op.execute('CREATE POLICY "password_rotation_system" ON "password_rotation" FOR ALL TO vox_system USING (true) WITH CHECK (true)')


def downgrade() -> None:
    op.execute('DROP TABLE IF EXISTS "password_rotation" CASCADE')
