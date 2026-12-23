"""An end date for integration tokens (December audit VOX-A-13; app/tokens.py, app/token_age.py).

Expand only, on integration_token:
  expires_at    when the token stops working; NULL for the ones made before this, which keep working and are shown with a warning.
  staff_told    what Photon staff's daily summary last said of it (unused, ending, ended), so each is said once; '' for nothing.
Code before 0030 runs beside it: it makes tokens without an end and lets an ended one in.

Revision ID: 0030
Revises: 0029
"""
import sqlalchemy as sa
from alembic import op

revision = "0030"
down_revision = "0029"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("integration_token", sa.Column("expires_at", sa.DateTime(timezone=True)))
    op.add_column("integration_token", sa.Column("staff_told", sa.String(20), nullable=False, server_default=""))


def downgrade() -> None:
    op.drop_column("integration_token", "staff_told")
    op.drop_column("integration_token", "expires_at")
