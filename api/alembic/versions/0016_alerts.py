"""alerts (docs/STEP5-PLAN.md §3.7 and §3.9, WP7): each organization's alert settings (alert_setting: per site the confirm time, the per-phone
alert, open hours only and a snooze; up to 5 extra addresses; personal opt-outs), the outbox and recent-alerts list (alert_mail: one row per
email, recorded before it is sent), Photon staff's own notices on a problem beside the organization's (problem.staff_notified_at,
staff_recovery_notified_at), and the PhotonConsole feed's per-extension registration figures (system_status.registrations, WP5 as built:
filled by the monitor from each `live` read, served by WP10's feed). Expand only: new tables, and new nullable columns.

Revision ID: 0016
Revises: 0015

Step 5 holds 0015 and 0016 (A1 holds 0012-0014, Step 4 0017): whoever merges second sets down_revision to the head it finds, even when that
head's number is higher (tests/api/test_migrations.py fails on two heads). Written on `lead`, whose head is 0015 (0011, 0017, 0015).

Policies for `vox_app` (the API); the monitor writes alert_mail and the notices as the system:
- alert_setting is the organization's admins' and owners' (`_team`) to read, add and change (never delete), only in their own name
  (`updated_by`); the app role may change only the settings and who changed them, when (column-level UPDATE). Which sites a person limited
  to some sites may change is the route's check (the sites are keys of one JSON object).
- alert_mail is the system's to write. Its admins and owners read their organization's rows (`_team`); a row with no organization (an
  email to Photon staff, or one email covering several organizations) is staff's only. Which of the organization's rows a person limited
  to some sites sees is the route's choice (one email can cover several sites).
- problem: the notices are the system's; the app role's grant on problem is unchanged (it may change only the acknowledgement, 0015).
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql as pg

revision = "0016"
down_revision = "0015"
branch_labels = None
depends_on = None

TEAM = "(tenant_id IN (SELECT vx_team_tenants()) OR vx_privileged())"
# table -> [(policy name, command, USING, WITH CHECK)], all for vox_app.
APP_POLICIES = {
    "alert_setting": [("team", "SELECT", TEAM, None),
                      ("team_insert", "INSERT", None, f"{TEAM} AND updated_by = vx_pid()"),
                      ("team_update", "UPDATE", TEAM, f"{TEAM} AND updated_by = vx_pid()")],
    "alert_mail": [("team", "SELECT", TEAM, None)],
}
APP_GRANTS = {"alert_setting": "SELECT, INSERT, UPDATE (sites, extra_emails, optouts, updated_by, updated_at)", "alert_mail": "SELECT"}
SYSTEM_GRANTS = {t: "SELECT, INSERT, UPDATE, DELETE" for t in APP_POLICIES}

# app/alerts.py's own vocabularies (tests/api/test_alerts_api.py holds them equal).
EVENTS = ("start", "recovery", "digest")
STATUSES = ("queued", "sent", "skipped", "failed")
AUDIENCES = ("partner", "staff")


def _in(column: str, values) -> str:
    return f"{column} in ({', '.join(repr(v) for v in values)})"


def upgrade() -> None:
    uuid_ = pg.UUID(as_uuid=True)
    now = sa.text("now()")
    ts = lambda name, **kw: sa.Column(name, sa.DateTime(timezone=True), **kw)  # noqa: E731
    empty_list, empty_object = sa.text("'[]'::jsonb"), sa.text("'{}'::jsonb")

    # {site id: {confirm_min, phone_offline_min, open_hours_only, snoozed_until}}; extra_emails: at most 5 addresses; optouts: person ids
    op.create_table(
        "alert_setting",
        sa.Column("tenant_id", uuid_, primary_key=True),
        sa.Column("sites", pg.JSONB, nullable=False, server_default=empty_object),
        sa.Column("extra_emails", pg.JSONB, nullable=False, server_default=empty_list),
        sa.Column("optouts", pg.JSONB, nullable=False, server_default=empty_list),
        sa.Column("updated_by", uuid_),
        ts("updated_at", nullable=False, server_default=now),
    )
    op.create_table(
        "alert_mail",
        sa.Column("id", uuid_, primary_key=True),
        sa.Column("tenant_id", uuid_),
        sa.Column("audience", sa.String(10), nullable=False),
        sa.Column("event", sa.String(10), nullable=False),
        sa.Column("problem_ids", pg.ARRAY(uuid_), nullable=False, server_default=sa.text("'{}'")),
        sa.Column("to_person_id", uuid_),
        sa.Column("to_address", sa.String(320), nullable=False, server_default=""),
        sa.Column("subject", sa.String(200), nullable=False, server_default=""),
        sa.Column("body", sa.Text, nullable=False, server_default=""),
        sa.Column("exempt", sa.Boolean, nullable=False, server_default=sa.false()),
        sa.Column("status", sa.String(10), nullable=False),
        sa.Column("reason", sa.String(200)),
        sa.Column("reference", sa.String(200)),
        sa.Column("tries", sa.Integer, nullable=False, server_default="0"),
        ts("next_at"),
        ts("created_at", nullable=False, server_default=now),
        ts("sent_at"),
        sa.CheckConstraint(_in("audience", AUDIENCES), name="ck_alert_mail_audience"),
        sa.CheckConstraint(_in("event", EVENTS), name="ck_alert_mail_event"),
        sa.CheckConstraint(_in("status", STATUSES), name="ck_alert_mail_status"),
    )
    op.create_index("ix_alert_mail_tenant_id", "alert_mail", ["tenant_id", "created_at"])
    op.create_index("ix_alert_mail_queued", "alert_mail", ["created_at"], postgresql_where=sa.text("status = 'queued'"))
    op.create_index("ix_alert_mail_created_at", "alert_mail", ["created_at"])          # the ceilings look back an hour and a day
    op.create_index("ix_alert_mail_problem_ids", "alert_mail", ["problem_ids"], postgresql_using="gin")
    # Photon staff's notices of a problem, beside the organization's (notified_at, recovery_notified_at, 0015): each audience has its own
    # timing (§3.7: engine and carrier problems reach staff at once and partners after 5 minutes).
    op.add_column("problem", ts("staff_notified_at"))
    op.add_column("problem", ts("staff_recovery_notified_at"))
    # The PhotonConsole feed's per-extension registration figures from the latest `live` read (WP5 as built): {extension: {registered,
    # fixed, soft, app}}; null until filled, and when that read failed.
    op.add_column("system_status", sa.Column("registrations", pg.JSONB))

    for table, grants in APP_GRANTS.items():
        op.execute(f'GRANT {grants} ON "{table}" TO vox_app')
    for table, grants in SYSTEM_GRANTS.items():
        op.execute(f'GRANT {grants} ON "{table}" TO vox_system')
    for table in SYSTEM_GRANTS:
        op.execute(f'ALTER TABLE "{table}" ENABLE ROW LEVEL SECURITY')
        op.execute(f'CREATE POLICY "{table}_system" ON "{table}" FOR ALL TO vox_system USING (true) WITH CHECK (true)')
    for table, pols in APP_POLICIES.items():
        for name, cmd, using, check in pols:
            clause = (f"USING ({using}) " if using else "") + (f"WITH CHECK ({check})" if check else "")
            op.execute(f'CREATE POLICY "{table}_{name}" ON "{table}" FOR {cmd} TO vox_app {clause}')


def downgrade() -> None:
    op.drop_column("system_status", "registrations")
    op.drop_column("problem", "staff_recovery_notified_at")
    op.drop_column("problem", "staff_notified_at")
    for table in reversed(list(SYSTEM_GRANTS)):
        op.execute(f'DROP TABLE IF EXISTS "{table}"')
