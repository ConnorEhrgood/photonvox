"""Moving numbers in from another provider (docs/PORTING.md): a held number that is on its way (`porting`), the transfers with their orders at Telnyx, numbers and
papers, and staff's three problems about them.

Expand only. Two rules are widened and four tables are new; no existing row, column, grant or policy changes, and nothing writes any of it while NUMBER_TRANSFERS is
off.
  held_number.state   also allows `porting`: the number is still with the old provider. Code before 0035 uses `active` numbers only as a caller ID on Telnyx's routes and
                      for 911, and none held through Telnyx on other routes, so it leaves these alone and the documents that name them stay valid
  problem.kind        also allows port_attention, port_not_ready and port_late. Code before 0035 doesn't know them: their rows go before going back to it
                      (docs/DEPLOY.md, the way back)
  port_request        one transfer: whose, the details of the account at the old provider (the account number and the PIN sealed, also those that were corrected since), the day, the old provider's record
  port_order          its orders at Telnyx: one transfer can be several
  port_number         its numbers; a number is in one open transfer at most
  port_document       its papers; the signed letter itself is kept, sealed (47 CFR 64.1120(a)(1)(ii): two years at least)
The four tables are the system's own, as `carrier_connection` is (0024): the API's role has NO privilege on them.

The downgrade drops the tables with the signed letters in them, and refuses while a number is still `porting`.

Revision ID: 0035
Revises: 0034
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql as pg

revision = "0035"
down_revision = "0034"
branch_labels = None
depends_on = None

TABLES = ("port_request", "port_order", "port_number", "port_document")
STATES = ("draft", "waiting", "attention", "confirmed", "moving", "canceling", "done", "canceled")
HELD_OLD = ("ordering", "active", "failed", "releasing")
KINDS_OLD = ("site_offline", "phone_offline", "engine_down", "trunk_trouble", "emergency_route_down", "upstream_down", "engine_restarted",
             "monitoring_blind", "registrations_drop", "emergency_call", "emergency_address_invalid", "fraud_breaker", "carrier_key_refused", "e911_lost",
             "change_stuck", "app_dialer_failed", "emergency_read_differs", "carrier_balance_low", "emergency_second_way")
KINDS_ADDED = ("port_attention", "port_not_ready", "port_late")


def _in(column, values) -> str:
    return f"{column} in ({', '.join(repr(v) for v in values)})"


def _rule(table, name, column, values) -> None:
    op.drop_constraint(name, table, type_="check")
    op.create_check_constraint(name, table, _in(column, values))


def upgrade() -> None:
    uuid_ = pg.UUID(as_uuid=True)
    now = sa.text("now()")

    def ts(name, **kw):
        return sa.Column(name, sa.DateTime(timezone=True), **kw)

    def words(name, n):
        return sa.Column(name, sa.String(n), nullable=False, server_default="")

    _rule("held_number", "ck_held_number_state", "state", HELD_OLD + ("porting",))
    _rule("problem", "ck_problem_kind", "kind", KINDS_OLD + KINDS_ADDED)
    op.create_table(
        "port_request",
        sa.Column("id", uuid_, primary_key=True),
        sa.Column("tenant_id", uuid_, nullable=False),
        sa.Column("state", sa.String(12), nullable=False, server_default="draft"),
        words("note", 200),
        sa.Column("created_by", uuid_),
        words("created_by_label", 320),
        ts("created_at", nullable=False, server_default=now),
        sa.Column("holder", pg.JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("account_number_sealed", sa.Text, nullable=False, server_default=""),
        sa.Column("pin_sealed", sa.Text, nullable=False, server_default=""),
        sa.Column("replaced_sealed", pg.JSONB, nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("scope", pg.JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
        ts("details_at"),
        ts("day_wished"),
        sa.Column("untold", sa.Boolean, nullable=False, server_default=sa.false()),
        sa.Column("record_state", sa.String(8), nullable=False, server_default="none"),
        words("record_ref", 40),
        ts("record_asked_at"),
        words("record_detail", 300),
        sa.Column("record", pg.JSONB),
        sa.Column("record_account_sealed", sa.Text, nullable=False, server_default=""),
        ts("submitted_at"),
        words("submitted_by_label", 320),
        ts("cancel_asked_at"),
        words("cancel_asked_by_label", 320),
        ts("closed_at"),
        ts("checked_at"),
        words("error", 400),
        ts("busy_until"),
        sa.Column("comments", pg.JSONB, nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.CheckConstraint(_in("state", STATES), name="ck_port_request_state"),
        sa.CheckConstraint(_in("record_state", ("none", "asked", "got", "failed")), name="ck_port_request_record_state"),
    )
    op.create_index("ix_port_request_tenant_id", "port_request", ["tenant_id"])
    op.create_table(
        "port_order",
        sa.Column("id", uuid_, primary_key=True),
        sa.Column("request_id", uuid_, nullable=False),
        sa.Column("ref", sa.String(40), nullable=False, unique=True),
        words("status", 40),
        sa.Column("problems", pg.JSONB, nullable=False, server_default=sa.text("'[]'::jsonb")),
        ts("problem_since"),
        ts("day_wished"),
        ts("day_confirmed"),
        words("support_key", 60),
        words("letter_ref", 40),
        words("bill_ref", 40),
        ts("sent_at"),
        ts("created_at", nullable=False, server_default=now),
    )
    op.create_index("ix_port_order_request_id", "port_order", ["request_id"])
    op.create_table(
        "port_number",
        sa.Column("id", uuid_, primary_key=True),
        sa.Column("request_id", uuid_, nullable=False),
        sa.Column("order_id", uuid_),
        sa.Column("number", sa.String(16), nullable=False),
        sa.Column("state", sa.String(12), nullable=False, server_default="draft"),
        sa.Column("open", sa.Boolean, nullable=False, server_default=sa.true()),
        ts("arrived_at"),
        sa.CheckConstraint(_in("state", STATES), name="ck_port_number_state"),
        sa.CheckConstraint("open = (state not in ('done', 'canceled'))", name="ck_port_number_open"),
    )
    op.create_index("ix_port_number_request_id", "port_number", ["request_id"])
    op.create_index("uq_port_number_open", "port_number", ["number"], unique=True, postgresql_where=sa.text("open"))
    op.create_table(
        "port_document",
        sa.Column("id", uuid_, primary_key=True),
        sa.Column("request_id", uuid_, nullable=False),
        sa.Column("kind", sa.String(8), nullable=False),
        words("name", 120),
        sa.Column("content_type", sa.String(40), nullable=False),
        sa.Column("size", sa.Integer, nullable=False),
        sa.Column("sha256", sa.String(64), nullable=False),
        sa.Column("signed_on", sa.Date),
        sa.Column("sealed", sa.LargeBinary),
        sa.Column("uploaded_by", uuid_),
        words("uploaded_by_label", 320),
        ts("uploaded_at", nullable=False, server_default=now),
        sa.CheckConstraint(_in("kind", ("letter", "bill")), name="ck_port_document_kind"),
        sa.CheckConstraint("kind <> 'letter' OR (sealed IS NOT NULL AND signed_on IS NOT NULL)", name="ck_port_document_letter"),
    )
    op.create_index("ix_port_document_request_id", "port_document", ["request_id"])

    for table in TABLES:
        op.execute(f'GRANT SELECT, INSERT, UPDATE, DELETE ON "{table}" TO vox_system')
        op.execute(f'ALTER TABLE "{table}" ENABLE ROW LEVEL SECURITY')
        op.execute(f'CREATE POLICY "{table}_system" ON "{table}" FOR ALL TO vox_system USING (true) WITH CHECK (true)')


def downgrade() -> None:
    op.execute("DO $$ BEGIN IF EXISTS (SELECT 1 FROM held_number WHERE state = 'porting') THEN "
               "RAISE EXCEPTION 'numbers are still being moved in (held_number.state = porting): finish or cancel their transfers first'; END IF; END $$")
    for table in reversed(TABLES):
        op.drop_table(table)
    op.execute(f"delete from problem where {_in('kind', KINDS_ADDED)}")
    _rule("problem", "ck_problem_kind", "kind", KINDS_OLD)
    _rule("held_number", "ck_held_number_state", "state", HELD_OLD)
