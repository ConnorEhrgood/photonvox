"""A device that can be woken by push (A3, docs/A3-ANDROID.md, ARCHITECTURE decision 22; docs/A1-PLAN.md §7.3, §8.1): app_device.wake is `none` or
`fcm`, and an FCM device has its registration token (sealed, in the `push_token_sealed` column 0011 already made) and the time of the push proof that
set it.

Expand only: one constraint widened, two columns added with defaults.
  ck_app_device_wake          now `wake in ('none', 'fcm')` (0011 allowed only `none`). Every row that exists is `none`, so no row changes.
  app_device.push_updated_at  when the token was last set (enrollment, pairing, or POST /devices/v1/self/push); NULL until then.
  app_device.push_proof_t     the `t` of the newest push proof accepted for the device (unix seconds), 0 until one is: a proof is accepted only
                              for a later t, so a captured request cannot put an older token back (contract/calling/v1 README "Signing strings").

No policy or grant changes: the app role may still change only a device's revocation and label (0011); the device's own routes write as the
system, which holds every column.

Its number follows 0022, the head when it was written (the lead's brief named 0018, which phones took first); whoever merges second chains theirs
after the head they find (tests/api/test_migrations.py).

Revision ID: 0023
Revises: 0022
"""
import sqlalchemy as sa
from alembic import op

revision = "0023"
down_revision = "0022"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_constraint("ck_app_device_wake", "app_device", type_="check")
    op.create_check_constraint("ck_app_device_wake", "app_device", "wake in ('none', 'fcm')")
    op.add_column("app_device", sa.Column("push_updated_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("app_device", sa.Column("push_proof_t", sa.BigInteger, nullable=False, server_default="0"))


def downgrade() -> None:
    op.drop_column("app_device", "push_proof_t")
    op.drop_column("app_device", "push_updated_at")
    # A device woken by push goes back to waking nothing, and its token is dropped with it.
    op.execute("UPDATE app_device SET wake = 'none', push_token_sealed = '' WHERE wake <> 'none'")
    op.drop_constraint("ck_app_device_wake", "app_device", type_="check")
    op.create_check_constraint("ck_app_device_wake", "app_device", "wake in ('none')")
