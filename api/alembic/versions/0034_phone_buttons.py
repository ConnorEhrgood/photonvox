"""The buttons on desk phones (docs/PHONE-BUTTONS.md): the layouts people make, two choices of the organization about them, and what each phone was given.

Its number: 0032 is feature/911-backup's and 0033 feature/yealink's, written beside this one. They are merged in that order, 0032, 0033, 0034: whoever merges
this one then sets `down_revision` to "0033" (to the head they find).

Expand only, three new tables; no existing table, row or phone changes, and nothing writes them while PHONE_BUTTONS is off.
  button_layout   one row per saved version of one layout (everybody's, a site's, a phone model's, a person's); a version is never changed, the newest counts
  button_setting  one row per phone system: whether people may change their own buttons, and who nobody may watch. No row: no, and nobody
  phone_buttons   one row per phone that somebody put buttons on: what was confirmed for it, how it is getting there, and what it last had. No row: PhotonVox
                  never sent this phone a button and doesn't know what is on it
The API's role reads them for the organization's admins and owners, and Photon staff; it adds versions but can't change or delete one.

Revision ID: 0034
Revises: 0031
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql as pg

revision = "0034"
down_revision = "0031"
branch_labels = None
depends_on = None

TEAM = "(tenant_id IN (SELECT vx_team_tenants()) OR vx_privileged())"
APP_POLICIES = {
    "button_layout": [("read", "SELECT", TEAM, None), ("add", "INSERT", None, TEAM)],
    "button_setting": [("read", "SELECT", TEAM, None), ("add", "INSERT", None, TEAM), ("change", "UPDATE", TEAM, TEAM)],
    "phone_buttons": [("read", "SELECT", TEAM, None), ("add", "INSERT", None, TEAM), ("change", "UPDATE", TEAM, TEAM)],
}
APP_GRANTS = {"button_layout": "SELECT, INSERT", "button_setting": "SELECT, INSERT, UPDATE", "phone_buttons": "SELECT, INSERT, UPDATE"}


def upgrade() -> None:
    uuid_ = pg.UUID(as_uuid=True)
    now = sa.text("now()")

    def ts(name, **kw):
        return sa.Column(name, sa.DateTime(timezone=True), **kw)

    op.create_table(
        "button_layout",
        sa.Column("id", uuid_, primary_key=True),
        sa.Column("tenant_id", uuid_, nullable=False),
        sa.Column("phone_system_id", uuid_, nullable=False),
        sa.Column("scope", sa.String(10), nullable=False),
        sa.Column("ref", sa.String(60), nullable=False, server_default=""),
        sa.Column("number", sa.Integer, nullable=False),
        sa.Column("buttons", pg.JSONB, nullable=False),
        sa.Column("note", sa.String(200), nullable=False, server_default=""),
        sa.Column("created_by", uuid_),
        sa.Column("created_by_label", sa.String(320), nullable=False, server_default=""),
        ts("created_at", nullable=False, server_default=now),
        sa.CheckConstraint("scope in ('org', 'site', 'model', 'person')", name="ck_button_layout_scope"),
        sa.CheckConstraint("(scope = 'org') = (ref = '')", name="ck_button_layout_ref"),
    )
    op.create_index("ix_button_layout_tenant_id", "button_layout", ["tenant_id"])
    op.create_index("uq_button_layout_version", "button_layout", ["phone_system_id", "scope", "ref", "number"], unique=True)
    op.create_table(
        "button_setting",
        sa.Column("phone_system_id", uuid_, primary_key=True),
        sa.Column("tenant_id", uuid_, nullable=False),
        sa.Column("own_buttons", sa.Boolean, nullable=False, server_default=sa.false()),
        sa.Column("private_people", pg.JSONB, nullable=False, server_default=sa.text("'[]'::jsonb")),
        ts("updated_at", nullable=False, server_default=now),
    )
    op.create_index("ix_button_setting_tenant_id", "button_setting", ["tenant_id"])
    op.create_table(
        "phone_buttons",
        sa.Column("phone_id", uuid_, primary_key=True),
        sa.Column("tenant_id", uuid_, nullable=False),
        sa.Column("phone_system_id", uuid_, nullable=False),
        sa.Column("keys", pg.JSONB, nullable=False),
        sa.Column("digest", sa.String(64), nullable=False),
        sa.Column("replaced_unknown", sa.Boolean, nullable=False, server_default=sa.false()),
        sa.Column("approved_by", uuid_),
        sa.Column("approved_by_label", sa.String(320), nullable=False, server_default=""),
        ts("approved_at", nullable=False, server_default=now),
        sa.Column("state", sa.String(10), nullable=False, server_default="waiting"),
        sa.Column("why", sa.String(20), nullable=False, server_default=""),
        sa.Column("detail", sa.String(300), nullable=False, server_default=""),
        sa.Column("tries", sa.Integer, nullable=False, server_default="0"),
        ts("next_try_at"),
        ts("sent_at"),
        sa.Column("seen_before", sa.String(40), nullable=False, server_default=""),
        sa.Column("modules", sa.Integer, nullable=False, server_default="0"),
        sa.Column("on_phone", pg.JSONB),
        sa.Column("on_phone_digest", sa.String(64), nullable=False, server_default=""),
        ts("done_at"),
        sa.CheckConstraint("state in ('waiting', 'sent', 'done', 'failed', 'stopped')", name="ck_phone_buttons_state"),
    )
    op.create_index("ix_phone_buttons_tenant_id", "phone_buttons", ["tenant_id"])
    op.create_index("ix_phone_buttons_next_try_at", "phone_buttons", ["next_try_at"])

    for table, grants in APP_GRANTS.items():
        op.execute(f'GRANT {grants} ON "{table}" TO vox_app')
    for table, pols in APP_POLICIES.items():
        op.execute(f'GRANT SELECT, INSERT, UPDATE, DELETE ON "{table}" TO vox_system')
        op.execute(f'ALTER TABLE "{table}" ENABLE ROW LEVEL SECURITY')
        op.execute(f'CREATE POLICY "{table}_system" ON "{table}" FOR ALL TO vox_system USING (true) WITH CHECK (true)')
        for name, cmd, using, check in pols:
            clause = (f"USING ({using}) " if using else "") + (f"WITH CHECK ({check})" if check else "")
            op.execute(f'CREATE POLICY "{table}_{name}" ON "{table}" FOR {cmd} TO vox_app {clause}')


def downgrade() -> None:
    for table in reversed(list(APP_POLICIES)):
        op.execute(f'DROP TABLE IF EXISTS "{table}" CASCADE')
