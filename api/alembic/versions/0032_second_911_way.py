"""One more of staff's problem kinds: `emergency_second_way` (docs/911-SECOND-WAY-OUT.md, part 2: a carrier did not take a 911 call, so it went out the second
way, or neither carrier took it).

Widens one rule, `ck_problem_kind`. No table, column, grant or row changes. Code before 0032 runs beside it and never writes this kind; it does not know it
either, so before going back to it its rows are deleted (docs/DEPLOY.md, the way back).

Revision ID: 0032
Revises: 0031
"""
from alembic import op

revision = "0032"
down_revision = "0031"
branch_labels = None
depends_on = None

OLD = ("site_offline", "phone_offline", "engine_down", "trunk_trouble", "emergency_route_down", "upstream_down", "engine_restarted",
       "monitoring_blind", "registrations_drop", "emergency_call", "emergency_address_invalid", "fraud_breaker", "carrier_key_refused", "e911_lost",
       "change_stuck", "app_dialer_failed", "emergency_read_differs", "carrier_balance_low")
ADDED = ("emergency_second_way",)


def _in(kinds) -> str:
    return f"kind in ({', '.join(repr(k) for k in kinds)})"


def upgrade() -> None:
    op.drop_constraint("ck_problem_kind", "problem", type_="check")
    op.create_check_constraint("ck_problem_kind", "problem", _in(OLD + ADDED))


def downgrade() -> None:
    op.execute(f"delete from problem where {_in(ADDED)}")
    op.drop_constraint("ck_problem_kind", "problem", type_="check")
    op.create_check_constraint("ck_problem_kind", "problem", _in(OLD))
