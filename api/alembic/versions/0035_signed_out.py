"""A person can be signed out everywhere (photonid docs/DIRECTORY.md, 6a)

PhotonID goes on renewing the tokens of a browser or phone that is signed in, whatever is done to the account there. So the PhotonID directory tells the products the moment a
person was signed out everywhere, and a token from a sign-in before it is refused (app/deps.py).

Additive: a column the release before this one neither reads nor writes.

Revision ID: 0035
Revises: 0031
"""
from alembic import op

revision = "0035"
down_revision = "0031"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE person ADD COLUMN signed_out_before timestamptz")


def downgrade() -> None:
    op.execute("ALTER TABLE person DROP COLUMN signed_out_before")
