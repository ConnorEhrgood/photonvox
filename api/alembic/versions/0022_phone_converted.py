"""A converted phone is marked (branch hickory/normal-tenant): the operator's `gdms manage-phones --apply` sets it, nothing else does.

Expand only, one nullable column with no default and no backfill:
  phone.converted_at  when the phone's extension password was taken over by `manage-phones` and the phone stopped being "adopted" (app/phones/convert.py).
                      NULL for every phone that exists, so nothing changes by this migration: an adopted phone stays adopted and is refused as before, and a phone
                      that was converted earlier (none is, on production: nothing has been converted there) is not marked and is treated as it was.

Its number follows 0021 (the head on main when it was written); whoever merges second chains theirs after the head they find
(tests/api/test_migrations.py).

Revision ID: 0022
Revises: 0021
"""
import sqlalchemy as sa
from alembic import op

revision = "0022"
down_revision = "0021"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("phone", sa.Column("converted_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    op.drop_column("phone", "converted_at")
