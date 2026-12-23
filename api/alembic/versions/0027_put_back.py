"""A failed publish whose put-back failed too is tried again, and Photon staff hear of changes that did not go through (December audit VOX-A-3);
and /readyz may read which migration the database is at (VOX-A-9).

Expand only:
  phone_system.put_back    NULL, or what is still to be put back on the engine: {version, since, tries, next_at} (app/engine/service.py). The
                           table's row policies and grants cover it. No row changes.
  ck_problem_kind          one more kind, `change_stuck`, staff's own (app/monitor/outbox.py).
  alembic_version          vox_system may read it (alembic's own table, one row: the revision).
Code before 0027 runs beside it: it never reads the column and never writes the kind.

The downgrade deletes the problems of the kind (the monitor before 0027 has no words for it), then takes both back.

Revision ID: 0027
Revises: 0026
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0027"
down_revision = "0026"
branch_labels = None
depends_on = None

OLD = ("site_offline", "phone_offline", "engine_down", "trunk_trouble", "emergency_route_down", "upstream_down", "engine_restarted",
       "monitoring_blind", "registrations_drop", "emergency_call", "emergency_address_invalid", "fraud_breaker", "carrier_key_refused", "e911_lost")
NEW = OLD + ("change_stuck",)


def _in(kinds) -> str:
    return f"kind in ({', '.join(repr(k) for k in kinds)})"


def upgrade() -> None:
    op.add_column("phone_system", sa.Column("put_back", postgresql.JSONB(), nullable=True))
    op.drop_constraint("ck_problem_kind", "problem", type_="check")
    op.create_check_constraint("ck_problem_kind", "problem", _in(NEW))
    op.execute("grant select on alembic_version to vox_system")


def downgrade() -> None:
    op.execute("revoke select on alembic_version from vox_system")
    op.execute("delete from problem where kind = 'change_stuck'")
    op.drop_constraint("ck_problem_kind", "problem", type_="check")
    op.create_check_constraint("ck_problem_kind", "problem", _in(OLD))
    op.drop_column("phone_system", "put_back")
