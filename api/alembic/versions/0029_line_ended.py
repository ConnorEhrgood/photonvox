"""When the person who confirmed the 911 notice no longer had the line (December audit VOX-A-11; app/retention.py).

Expand only: `app_device_event.line_ended_at`, set on `emergency_notice` rows by the monitor's daily clean-up the first time it finds the line gone, and
cleared when the person has it again. The period such a record is kept counts from it. Code before 0029 runs beside it and leaves it NULL (kept).

The downgrade drops the column: counting starts again, so records are kept longer, never shorter.

Revision ID: 0029
Revises: 0028
"""
import sqlalchemy as sa
from alembic import op

revision = "0029"
down_revision = "0028"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("app_device_event", sa.Column("line_ended_at", sa.DateTime(timezone=True)))


def downgrade() -> None:
    op.drop_column("app_device_event", "line_ended_at")
