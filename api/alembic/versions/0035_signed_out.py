"""A person can be signed out everywhere (photonid docs/DIRECTORY.md, 6a)

PhotonID goes on renewing the tokens of a browser or phone that is signed in, whatever is done to the account there. So the PhotonID directory tells the products the moment a
person was signed out everywhere, and a token from a sign-in before it is refused (app/deps.py).

Additive: columns the release before this one neither reads nor writes.

Revision ID: 0035
Revises: 0034
"""
from alembic import op

revision = "0035"
down_revision = "0034"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE person ADD COLUMN signed_out_before timestamptz")
    # When the sign-in a device was enrolled with was made: signing its person out ends the ones from before it, and leaves alone a phone enrolled since.
    op.execute("ALTER TABLE app_device ADD COLUMN signed_in_at timestamptz")
    # What the release before this one pulled has no such moments, and the directory does not send them again: the first pull of this release starts from the beginning.
    op.execute("ALTER TABLE sync_state ADD COLUMN keeps_sign_outs boolean NOT NULL DEFAULT false")


def downgrade() -> None:
    op.execute("ALTER TABLE sync_state DROP COLUMN keeps_sign_outs")
    op.execute("ALTER TABLE app_device DROP COLUMN signed_in_at")
    op.execute("ALTER TABLE person DROP COLUMN signed_out_before")
