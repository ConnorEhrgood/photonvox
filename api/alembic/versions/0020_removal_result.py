"""A removal resets the phone and kills its password (branch phones/reset-on-remove): where its outcome is kept.

Expand only, two columns that default to what runs now:
  enrollment.result          the removal's outcome as it happens (the factory reset asked for and what was seen of it; what became of the phone's password)
                             and the operator's own options for it; `{}` for every enrollment that exists.
  password_rotation.purpose  `takeover` (the operator's controlled change of a hand-built extension's password, which every existing row is) or `removal`
                             (the new password of an extension whose phone was removed): the same table, the same one-live-rotation-per-extension index.

Its number follows 0019 (the head on main when it was written); whoever merges second chains theirs after the head they find
(tests/api/test_migrations.py).

Revision ID: 0020
Revises: 0019
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql as pg

revision = "0020"
down_revision = "0019"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("enrollment", sa.Column("result", pg.JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")))
    op.add_column("password_rotation", sa.Column("purpose", sa.String(10), nullable=False, server_default="takeover"))


def downgrade() -> None:
    op.drop_column("password_rotation", "purpose")
    op.drop_column("enrollment", "result")
