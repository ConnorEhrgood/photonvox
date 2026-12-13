"""Hickory fully managed, stage 1 (branch hickory/full-management): enrolling phones on a phone system taken over in place, and removing what an
enrollment added.

Expand only: two columns on `phone` (`created_user`: the enrollment added the user too; `location_confirmed`: the person adding it confirmed the
phone sits at the site's 911 address), `origin` on `gdms_sip_account` (`created` by PhotonVox, or `existing` in GDMS before it), and `with_user` on
`enrollment` (a removal that also removes the user its phone's enrollment added), and `requested_by` / `requested_by_label` on `enrollment` (who asked for a
removal: the removal's publish and audit records name them, not the person who added the phone). Every column has a default or may be empty, so nothing that runs now notices.

Its number follows 0016 (the head on main when it was written); whoever merges second chains theirs after the head they find
(tests/api/test_migrations.py).

Revision ID: 0018
Revises: 0016
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0018"
down_revision = "0016"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("phone", sa.Column("created_user", sa.Boolean, nullable=False, server_default=sa.false()))
    op.add_column("phone", sa.Column("location_confirmed", sa.Boolean, nullable=False, server_default=sa.false()))
    op.add_column("gdms_sip_account", sa.Column("origin", sa.String(10), nullable=False, server_default="created"))
    op.add_column("enrollment", sa.Column("with_user", sa.Boolean, nullable=False, server_default=sa.false()))
    op.add_column("enrollment", sa.Column("requested_by", postgresql.UUID(as_uuid=True), nullable=True))
    op.add_column("enrollment", sa.Column("requested_by_label", sa.String(320), nullable=False, server_default=""))


def downgrade() -> None:
    op.drop_column("enrollment", "requested_by_label")
    op.drop_column("enrollment", "requested_by")
    op.drop_column("enrollment", "with_user")
    op.drop_column("gdms_sip_account", "origin")
    op.drop_column("phone", "location_confirmed")
    op.drop_column("phone", "created_user")
