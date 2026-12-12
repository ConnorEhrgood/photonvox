"""Migrations undo exactly what they add (docs/A1-PLAN.md §8.1, P2): from head, `downgrade 0010` leaves the schema 0010 made (migrations 0011
and 0017 expand only), and `upgrade head` brings back the same tables, columns, grants and policies. Production's way back from A1 is `alembic
downgrade 0010` (§16, "Kill switches"), so this is proven on every run. Branches each chain their migration to the head they saw; the
chain must still have exactly one head after they merge."""
from __future__ import annotations

import os

from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import text

from app.db import engine, owner_engine, system_engine

ADDED_TABLES = {"phone_user_link", "app_device", "pairing_code", "gateway_push",                                 # 0011
                "gdms_connection", "gdms_site", "gdms_sip_server", "gdms_sip_account", "phone", "enrollment"}       # 0017
ADDED_COLUMNS = {("pbx_instance", "gateway"), ("pbx_instance", "gateway_secret_sealed"), ("pbx_instance", "gateway_status")}


def _cfg() -> Config:
    root = os.path.join(os.path.dirname(__file__), "..", "..")
    cfg = Config(os.path.join(root, "alembic.ini"))
    cfg.set_main_option("script_location", os.path.join(root, "alembic"))
    return cfg


def _schema():
    """Everything a migration sets that the app relies on: columns with their types and defaults, constraints, indexes, grants and policies."""
    q = {
        "columns": "select table_name, column_name, data_type, is_nullable, coalesce(column_default, '') from information_schema.columns "
                   "where table_schema = 'public'",
        "constraints": "select conrelid::regclass::text, conname, pg_get_constraintdef(oid) from pg_constraint where connamespace = 'public'::regnamespace",
        "indexes": "select tablename, indexname, indexdef from pg_indexes where schemaname = 'public'",
        "grants": "select table_name, grantee, privilege_type from information_schema.role_table_grants where table_schema = 'public' "
                  "and grantee in ('vox_app', 'vox_system')",
        "column_grants": "select table_name, column_name, grantee, privilege_type from information_schema.column_privileges "
                         "where table_schema = 'public' and grantee = 'vox_app'",
        "policies": "select tablename, policyname, cmd, roles::text, coalesce(qual, ''), coalesce(with_check, '') from pg_policies where schemaname = 'public'",
        "rls": "select relname, relrowsecurity from pg_class where relnamespace = 'public'::regnamespace and relkind = 'r'",
    }
    with owner_engine.connect() as c:
        return {k: {tuple(r) for r in c.execute(text(sql))} for k, sql in q.items()}


def test_one_head():
    """Two branches that each chained to the same head leave two heads, and `upgrade head` refuses; the merge re-chains one of them."""
    script = ScriptDirectory.from_config(_cfg())
    assert len(script.get_heads()) == 1, script.get_heads()
    assert [r.revision for r in script.walk_revisions(base="0010", head="heads")][-1] == "0010"


def _version() -> str:
    with owner_engine.connect() as c:
        return c.execute(text("select version_num from alembic_version")).scalar_one()


def test_0011_and_0017_downgrade_to_0010_and_upgrades_again_to_the_same_schema(monkeypatch):
    monkeypatch.setenv("PGOPTIONS", "-c lock_timeout=20s")       # a connection some test left open fails this test, never hangs the suite
    for e in (engine, system_engine, owner_engine):
        e.dispose()
    head, before = _version(), _schema()
    assert ADDED_TABLES <= {r[0] for r in before["rls"]}
    command.downgrade(_cfg(), "0010")
    try:
        assert _version() == "0010"
        down = _schema()
        assert not ADDED_TABLES & {r[0] for r in down["rls"]}
        assert not ADDED_COLUMNS & {(r[0], r[1]) for r in down["columns"]}
        # Nothing else changed: what 0010 had is all still there, as it was.
        for kind, rows in down.items():
            kept = {r for r in before[kind] if r[0] not in ADDED_TABLES and (r[0], r[1]) not in ADDED_COLUMNS}
            assert rows == kept, kind
    finally:
        command.upgrade(_cfg(), "head")
        for e in (engine, system_engine, owner_engine):
            e.dispose()                     # no pooled connection keeps a statement prepared against the tables dropped and made again
    assert _version() == head and _schema() == before
