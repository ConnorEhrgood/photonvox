"""Two more of staff's problem kinds (December audit): `emergency_read_differs` (VOX-B-15: after a publish, a way to dial 911 would not go through PhotonVox's
emergency route on the engine) and `carrier_balance_low` (OPS-10: the Telnyx balance is low).

Widens one rule, `ck_problem_kind`. No table, column, grant or row changes. Code before 0031 runs beside it and never writes these kinds; it does not know them
either, so before going back to it their rows are deleted (docs/DEPLOY.md, the way back).

Revision ID: 0031
Revises: 0030
"""
from alembic import op

revision = "0031"
down_revision = "0030"
branch_labels = None
depends_on = None

OLD = ("site_offline", "phone_offline", "engine_down", "trunk_trouble", "emergency_route_down", "upstream_down", "engine_restarted",
       "monitoring_blind", "registrations_drop", "emergency_call", "emergency_address_invalid", "fraud_breaker", "carrier_key_refused", "e911_lost",
       "change_stuck", "app_dialer_failed")
ADDED = ("emergency_read_differs", "carrier_balance_low")


def _in(kinds) -> str:
    return f"kind in ({', '.join(repr(k) for k in kinds)})"


def upgrade() -> None:
    op.drop_constraint("ck_problem_kind", "problem", type_="check")
    op.create_check_constraint("ck_problem_kind", "problem", _in(OLD + ADDED))


def downgrade() -> None:
    op.execute(f"delete from problem where {_in(ADDED)}")
    op.drop_constraint("ck_problem_kind", "problem", type_="check")
    op.create_check_constraint("ck_problem_kind", "problem", _in(OLD))
