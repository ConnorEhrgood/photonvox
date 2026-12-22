"""Two problems the monitor opens for Telnyx (docs/TELNYX.md): `carrier_key_refused` and `e911_lost`, both staff's own (app/monitor/outbox.py).

Widens one rule, `ck_problem_kind`, to the two new kinds. No table, column, grant or row changes: every problem that exists keeps its meaning.

The downgrade deletes the problems of the two kinds (the monitor opens them again once it runs again), then puts the old rule back.

Revision ID: 0026
Revises: 0025
"""
from alembic import op

revision = "0026"
down_revision = "0025"
branch_labels = None
depends_on = None

OLD = ("site_offline", "phone_offline", "engine_down", "trunk_trouble", "emergency_route_down", "upstream_down", "engine_restarted",
       "monitoring_blind", "registrations_drop", "emergency_call", "emergency_address_invalid", "fraud_breaker")
NEW = OLD + ("carrier_key_refused", "e911_lost")


def _in(kinds) -> str:
    return f"kind in ({', '.join(repr(k) for k in kinds)})"


def upgrade() -> None:
    op.drop_constraint("ck_problem_kind", "problem", type_="check")
    op.create_check_constraint("ck_problem_kind", "problem", _in(NEW))


def downgrade() -> None:
    op.execute("delete from problem where kind in ('carrier_key_refused', 'e911_lost')")
    op.drop_constraint("ck_problem_kind", "problem", type_="check")
    op.create_check_constraint("ck_problem_kind", "problem", _in(OLD))
