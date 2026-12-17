"""A database shaped like FusionPBX's, for tests: the builder's own tables and columns (from a build of the sample), the columns phone users set
that PhotonVox must leave alone, and the instance-wide tables. In a schema of its own on the test database."""
from __future__ import annotations

import os

from sqlalchemy import create_engine, text

from app.engine import fusionpbx
from app.engine.fusionpbx import KEYS, TABLES, Target
from tests.unit.test_compiler import plan

SCHEMA = "fpbx_test"
EXTRA = {"v_extensions": "forward_all_enabled boolean, do_not_disturb text, number_alias text, update_user uuid"}   # set by phone users (feature codes) or by
# hand (an alias), never by PhotonVox on their own. The forwards on no answer and on busy are PhotonVox's only for an extension whose call rules name them
# (docs/CALL-HANDLING-PLAN.md); they are columns of every FusionPBX extension.
for _c in ("forward_no_answer_enabled boolean", "forward_no_answer_destination text", "forward_busy_enabled boolean", "forward_busy_destination text"):
    EXTRA["v_extensions"] += ", " + _c


def _type(col, values):
    if col.endswith("_uuid"):
        return "uuid"
    v = next((x for x in values if x is not None), None)
    return {bool: "boolean", int: "numeric", list: "json", dict: "json"}.get(type(v), "text")


def create():
    e = create_engine(os.environ["MIGRATE_DATABASE_URL"], connect_args={"options": f"-c search_path={SCHEMA}"})
    sample = fusionpbx.build(plan(), Target("0b5e8c1a-0000-4000-8000-000000000001", "0b5e8c1a-0000-4000-8000-0000000000d0",
                                            {"htc": "0b5e8c1a-0000-4000-8000-0000000000a1", "upstream-b": "0b5e8c1a-0000-4000-8000-0000000000a2"}))
    with e.begin() as c:
        c.execute(text(f"drop schema if exists {SCHEMA} cascade; create schema {SCHEMA}"))
        for t in TABLES:
            cols = {}
            for r in sample.rows[t]:
                for k in r:
                    cols.setdefault(k, []).append(r[k])
            cols.setdefault("forward_user_not_registered_destination", [None])
            body = ", ".join(f"{k} {_type(k, v)}" + (" primary key" if k == KEYS[t] else "") for k, v in cols.items())
            extra = (", " + EXTRA[t]) if t in EXTRA else ""
            c.execute(text(f"create table {t} ({body}{extra}, insert_date timestamptz, update_date timestamptz)"))
        c.execute(text("alter table v_dialplans alter column app_uuid type uuid using app_uuid::uuid"))
        # Columns FusionPBX's own standard dial plans fill and PhotonVox's never do (a new domain's rows: app/engine/defaults.py).
        c.execute(text("alter table v_dialplans add column hostname text, add column dialplan_destination text"))
        c.execute(text("alter table v_dialplan_details add column dialplan_detail_break text"))
        c.execute(text("create table v_domains (domain_uuid uuid primary key, domain_name text, domain_enabled boolean, domain_description text, "
                       "insert_date timestamptz, update_date timestamptz)"))
        c.execute(text("create table v_gateways (gateway_uuid uuid primary key, domain_uuid uuid, gateway text, username text, password text, "
                       "proxy text, register boolean, expire_seconds numeric, retry_seconds numeric, distinct_to boolean, caller_id_in_from boolean, "
                       "supress_cng boolean, contact_in_ping boolean, channels numeric, context text, profile text, enabled boolean, description text, "
                       "insert_date timestamptz, update_date timestamptz)"))
        c.execute(text("create table v_default_settings (default_setting_uuid uuid primary key, default_setting_category text, "
                       "default_setting_subcategory text, default_setting_name text, default_setting_value text, default_setting_enabled boolean, "
                       "default_setting_description text)"))
        for sub in ("smtp_host", "smtp_port", "smtp_secure", "smtp_auth", "smtp_username", "smtp_from"):     # an install has these, not all
            c.execute(text("insert into v_default_settings values (gen_random_uuid(), 'email', :s, 'text', '', false, '')"), {"s": sub})
        c.execute(text("create table v_access_controls (access_control_uuid uuid primary key, access_control_name text)"))
        c.execute(text("create table v_access_control_nodes (access_control_node_uuid uuid primary key, access_control_uuid uuid, node_type text, "
                       "node_cidr text, node_description text, insert_date timestamptz, update_date timestamptz)"))
    return e


# FusionPBX's call records as the monitor reads them (docs/STEP5-PLAN.md WP5): the dashboard's columns (tests/api/test_dashboard_api.py makes
# the same first sixteen, in this order, when it finds none) and those PhotonConsole's usage queries read (start_stamp, end_stamp, last_app,
# last_arg); network_addr is there as on an engine, but withheld from PhotonVox's logins (GATE 1c) and never read.
CALL_RECORDS = ("create table v_xml_cdr (xml_cdr_uuid uuid primary key, domain_uuid uuid, direction text, leg text, caller_id_number text, "
                "caller_destination text, destination_number text, start_epoch numeric, answer_epoch numeric, end_epoch numeric, billsec numeric, "
                "status text, missed_call boolean, voicemail_message boolean, extension_uuid uuid, hangup_cause text, start_stamp timestamptz, "
                "end_stamp timestamptz, last_app text, last_arg text, network_addr text)")


def create_call_records(e):
    """The schema extended with v_xml_cdr, for the monitor's tests (tests/api/test_monitor_collector.py, test_monitor_usage_sql.py)."""
    with e.begin() as c:
        c.execute(text("drop table if exists v_xml_cdr"))
        c.execute(text(CALL_RECORDS))


WITHHELD = {"v_xml_cdr": "network_addr", "v_extensions": "password"}     # as engine/live/gate-1c.sql withholds them from photonvox_ro


def reader(e, name: str, password: str = "readerpassword0123456789") -> str:
    """A login that reads the schema as the monitor's login on an engine does (photonvox_ro, GATE 1c): every table, but not the withheld
    columns, with this schema as its search path (the monitor's connection options cannot set one). Made again on each call, since the
    schema's grants go with it. Returns its URL (on the test database's own host)."""
    from sqlalchemy.engine import make_url
    with e.begin() as c:
        if not c.execute(text("select 1 from pg_roles where rolname = :n"), {"n": name}).scalar():
            c.execute(text(f"create role {name} login password '{password}'"))
        c.execute(text(f"alter role {name} set search_path = {SCHEMA}"))
        c.execute(text(f"grant usage on schema {SCHEMA} to {name}"))
        c.execute(text(f"grant select on all tables in schema {SCHEMA} to {name}"))
        for table, column in WITHHELD.items():
            cols = [r[0] for r in c.execute(text("select column_name from information_schema.columns where table_schema = :s and table_name = :t "
                                                 "and column_name <> :c"), {"s": SCHEMA, "t": table, "c": column})]
            c.execute(text(f"revoke select on {table} from {name}"))
            c.execute(text(f"grant select ({', '.join(cols)}) on {table} to {name}"))
    return make_url(os.environ["MIGRATE_DATABASE_URL"]).set(username=name, password=password).render_as_string(hide_password=False)


def writer(e, name: str, password: str = "writerpassword0123456789") -> str:
    """A login that reads as `reader` does and may also update `v_extensions`: what photonvox_rw is on an engine where the password-read function is not installed
    (gate-rw.sql grants updates, gate-1c.sql withholds the password column). A statement that reads the password column fails for it, so a test run as this login
    proves the statement needs no such read. Returns its URL."""
    create_call_records(e)                                      # (`reader` withholds a column of it too)
    url = reader(e, name, password)
    with e.begin() as c:
        c.execute(text(f"grant update on v_extensions to {name}"))
    return url


def drop(e):
    with e.begin() as c:
        c.execute(text(f"drop schema {SCHEMA} cascade"))
    e.dispose()
