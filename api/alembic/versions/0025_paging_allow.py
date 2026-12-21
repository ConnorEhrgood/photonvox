"""A paging speaker's allow list is kept on its phone (docs/GDMS.md "Paging speakers").

Expand only, four columns with defaults and no backfill, on `phone` (its row policies and the app role's grants are the table's, so they cover them):
  paging_allow         the numbers the speaker answers by itself, [{number, name}]; '[]' for every phone that exists
  paging_pushed_at     when GDMS last accepted the list; NULL
  paging_push_state    '' never sent, 'pushed', 'failed'
  paging_push_detail   why the last send failed, in a sentence; ''
Nothing changes by this migration: no phone has a list, none is sent anything.

Revision ID: 0025
Revises: 0024
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0025"
down_revision = "0024"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("phone", sa.Column("paging_allow", postgresql.JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")))
    op.add_column("phone", sa.Column("paging_pushed_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("phone", sa.Column("paging_push_state", sa.String(12), nullable=False, server_default=""))
    op.add_column("phone", sa.Column("paging_push_detail", sa.String(300), nullable=False, server_default=""))


def downgrade() -> None:
    for c in ("paging_push_detail", "paging_push_state", "paging_pushed_at", "paging_allow"):
        op.drop_column("phone", c)
