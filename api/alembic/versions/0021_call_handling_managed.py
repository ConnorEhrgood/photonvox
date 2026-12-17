"""Call handling (branch callrules/w1): what the last publish wrote in the columns call rules manage.

Expand only, one nullable column:
  engine_object.managed  per FusionPBX row, the columns call handling manages on it (the ring time, the call forwards) and the value written in each,
                         as JSON; NULL for every row that exists today. A setting that is cleared puts a managed column back to what it was before, and
                         only where the engine still holds the value written (docs/CALL-HANDLING-PLAN.md §5).

Revision ID: 0021
Revises: 0020
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql as pg

revision = "0021"
down_revision = "0020"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("engine_object", sa.Column("managed", pg.JSONB, nullable=True))


def downgrade() -> None:
    op.drop_column("engine_object", "managed")
