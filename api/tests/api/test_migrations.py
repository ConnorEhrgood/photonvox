"""Migrations undo exactly what they add (docs/A1-PLAN.md §8.1, P2; docs/STEP5-PLAN.md WP4 and WP7; Step 4's 0017): from head, downgrading
to the revision before 0016 leaves the schema 0015 made (0016 expands only: new tables and nullable columns), to the revision before 0015 the
schema it made (0015 expands only), to the revision before 0017 the schema that made (0017 expands only: new tables), to the revision before 0018
the schema 0016 made (0018 expands only: six columns), to the revision before 0019 the schema 0018 made (0019 expands only: one table), to the revision before 0020 the schema 0019 made (0020 expands only: two columns), to the revision before 0021 the schema 0020 made (0021 expands only: one column), to the revision before 0022 the schema 0021 made (0022 expands only: one column), to the revision before 0023 the schema 0022 made (0023 expands only: two columns, and widens `ck_app_device_wake` to allow `fcm`; the downgrade turns every pushed device back to `none`), to the revision before 0024 the schema 0023 made (0024 expands only: two tables, fifteen columns on `held_number` and one on `phone_system_version`, three checks; the downgrade loses the carrier data), `downgrade 0010` the
schema 0010 made (0011 expands only), and `upgrade head` brings back the same tables, columns, functions, grants and policies. These prove
each migration's downgrade exact; they are not production's rollback path for one step once a later migration is applied: `downgrade 0010`
now also drops 0017's, 0015's and 0016's tables, so A1's way back is its non-schema switches (A1-PLAN §16, "Kill switches"). Step 5's
alerts go back by a downgrade to 0015 while 0016 is the head (or by MONITOR_ALERTS=off, which sends nothing), and its monitoring by a
downgrade to the revision before 0015 (0017) once 0016 is undone.

And the chain itself: one head, each revision after the one before it, files named after their revisions, and every number up to the
highest either in the chain or held by work on another branch. The numbers are reserved, not an order: branches each chain their migration
to the head they saw, and whoever merges second chains theirs after the head they find, even when its number is lower (Step 5's 0015 after
Step 4's 0017; A1's 0012 after 0015, say; STEP5-PLAN §7), so the chain still has exactly one head after they merge. A migration already
merged is never chained again (MERGED): wherever it has run, alembic would take the ones moved in front of it as applied and skip them."""
from __future__ import annotations

import os
import shutil

import pytest
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import text

from app.db import engine, owner_engine, system_engine

# What each migration adds: its tables, its columns on tables older than it, and its functions.
ADDED = {
    "0035": ({"port_request", "port_order", "port_number", "port_document"}, set(), set()),
    "0034": ({"button_layout", "button_setting", "phone_buttons"}, set(), set()),
    "0033": ({"yealink_connection", "yealink_device", "yealink_move"}, {("phone", "vendor"), ("phone", "provision")}, set()),
    "0032": (set(), set(), set()),
    "0031": (set(), set(), set()),
    "0030": (set(), {("integration_token", "expires_at"), ("integration_token", "staff_told")}, set()),
    "0029": (set(), {("app_device_event", "line_ended_at")}, set()),
    "0028": ({"app_device_event"}, {("app_device", c) for c in ("push_token_sha256", "unwakeable_at", "ring_problems", "ring_checked_at")}, set()),
    "0027": (set(), {("phone_system", "put_back")}, set()),
    "0026": (set(), set(), set()),
    "0025": (set(), {("phone", c) for c in ("paging_allow", "paging_pushed_at", "paging_push_state", "paging_push_detail")}, set()),
    "0024": ({"carrier_connection", "phone_system_carrier"},
             {("held_number", c) for c in ("provider_ref", "provider_order_ref", "state", "state_detail", "monthly_cents", "upfront_cents", "ordered_at",
                                           "ordered_by_label", "e911_status", "e911_address_ref", "e911_location_id", "e911_address_hash", "e911_at",
                                           "e911_detail", "checked_at")} | {("phone_system_version", "carrier")}, set()),
    "0011": ({"phone_user_link", "app_device", "pairing_code", "gateway_push"},
             {("pbx_instance", "gateway"), ("pbx_instance", "gateway_secret_sealed"), ("pbx_instance", "gateway_status")}, set()),
    "0017": ({"gdms_connection", "gdms_site", "gdms_sip_server", "gdms_sip_account", "phone", "enrollment"}, set(), set()),
    "0015": ({"instance_health", "system_status", "endpoint_status", "endpoint_setting", "status_event", "problem", "monitor_state"},
             {("pbx_instance", "monitor"), ("pbx_instance", "monitor_database_url_sealed"), ("pbx_instance", "maintenance_until")},
             {"vx_my_endpoint"}),
    "0023": (set(), {("app_device", "push_updated_at"), ("app_device", "push_proof_t")}, set()),
    "0022": (set(), {("phone", "converted_at")}, set()),
    "0021": (set(), {("engine_object", "managed")}, set()),
    "0020": (set(), {("enrollment", "result"), ("password_rotation", "purpose")}, set()),
    "0019": ({"password_rotation"}, set(), set()),
    "0018": (set(), {("phone", "created_user"), ("phone", "location_confirmed"), ("gdms_sip_account", "origin"), ("enrollment", "with_user"),
            ("enrollment", "requested_by"), ("enrollment", "requested_by_label")}, set()),
    "0016": ({"alert_setting", "alert_mail"},
             {("problem", "staff_notified_at"), ("problem", "staff_recovery_notified_at"), ("system_status", "registrations")}, set()),
}
# A constraint a migration widened rather than added: (table, name) -> what the downgrade puts back, which differs from the schema at head by
# this alone. 0023 allows `wake = 'fcm'` (0011 allowed only 'none').
CHANGED = {# 0033 added a check on phone (which makes; the downgrade drops it).
           "0033": {("phone", "ck_phone_vendor")},
           # 0035 allows a transfer's three problems, and a number that is still with the old provider.
           "0035": {("problem", "ck_problem_kind"), ("held_number", "ck_held_number_state")},
           # 0032 allows emergency_second_way.
           "0032": {("problem", "ck_problem_kind")},
           # 0031 allows emergency_read_differs and carrier_balance_low.
           "0031": {("problem", "ck_problem_kind")},
           "0023": {("app_device", "ck_app_device_wake")},
           # 0026 allows two more problem kinds (carrier_key_refused, e911_lost).
           "0026": {("problem", "ck_problem_kind")},
           # 0027 allows one more (change_stuck), and lets vox_system read the revision (/readyz).
           "0027": {("problem", "ck_problem_kind"), ("alembic_version", "vox_system")},
           # 0028 allows app_dialer_failed.
           "0028": {("problem", "ck_problem_kind")},
           # 0024 added three checks on held_number (the downgrade drops them): not a widened rule, so they are listed to be left out of the comparison.
           "0024": {("held_number", "ck_held_number_state"), ("held_number", "ck_held_number_e911_status"), ("held_number", "ck_held_number_e911_provider")}}
# Numbers held by work on other branches (STEP5-PLAN §7; the BUILD-LOG): A1's 0012-0014 (Step 4's 0017 and Step 5's 0015 and 0016 have
# merged). Whoever merges second sets down_revision to the head they find, whatever its number; a number taken twice is two heads.
HELD_ELSEWHERE = {"0012", "0013", "0014"}
# Every revision merged on main, and the one it follows: never changed again. A merge adds its own line.
MERGED = {"0002": "0001", "0003": "0002", "0004": "0003", "0005": "0004", "0006": "0005", "0007": "0006", "0008": "0007", "0009": "0008",
          "0010": "0009", "0011": "0010", "0017": "0011", "0015": "0017", "0016": "0015"}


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
        "functions": "select proname, pg_get_function_identity_arguments(oid), prosecdef, coalesce(array_to_string(proconfig, ','), ''), "
                     "md5(prosrc) from pg_proc where pronamespace = 'public'::regnamespace",
        "rls": "select relname, relrowsecurity from pg_class where relnamespace = 'public'::regnamespace and relkind = 'r'",
    }
    with owner_engine.connect() as c:
        return {k: {tuple(r) for r in c.execute(text(sql))} for k, sql in q.items()}


def _version() -> str:
    with owner_engine.connect() as c:
        return c.execute(text("select version_num from alembic_version")).scalar_one()


def _chain(cfg=None):
    """The revisions, base first."""
    return list(reversed(list(ScriptDirectory.from_config(cfg or _cfg()).walk_revisions())))


def _check_chain(cfg):
    script = ScriptDirectory.from_config(cfg)
    assert len(script.get_heads()) == 1, f"more than one head: {script.get_heads()} (set down_revision to the head you merged onto)"
    chain = _chain(cfg)
    assert chain[0].revision == "0001" and chain[0].down_revision is None
    for before, rev in zip(chain, chain[1:]):
        assert rev.down_revision == before.revision, f"{rev.revision} follows {rev.down_revision}, not {before.revision}"
    for rev in chain:
        assert os.path.basename(rev.path).startswith(f"{rev.revision}_"), rev.path    # the file is named after its revision
    numbers = {r.revision for r in chain}
    gaps = {f"{n:04d}" for n in range(1, max(map(int, numbers)) + 1)} - numbers        # in any order: merges come in any order
    assert gaps <= HELD_ELSEWHERE, f"no migration has {sorted(gaps - HELD_ELSEWHERE)}, and no other branch holds them"
    files = [f for f in os.listdir(script.versions) if f.endswith(".py") and not f.startswith("__")]
    assert len(files) == len(chain), "a migration file outside the chain"
    return chain


def test_one_head_and_each_revision_follows_the_one_before_it():
    """Two branches that each chained to the same head leave two heads, and `upgrade head` refuses; the merge re-chains one of them."""
    _check_chain(_cfg())


def test_a_migration_merged_later_follows_the_head_even_when_its_number_is_lower(tmp_path):
    """STEP5-PLAN §7's merge order: a held number merged after a higher one follows it (A1's 0012 after Step 5's 0015, say). Checked on a
    copy of the scripts; nothing is run."""
    chain = _chain()
    head = chain[-1].revision
    lower = sorted(n for n in HELD_ELSEWHERE - {r.revision for r in chain} if n < head)
    if not lower:
        pytest.skip("every held number below the head has merged")
    shutil.copytree(ScriptDirectory.from_config(_cfg()).versions, tmp_path / "versions", ignore=shutil.ignore_patterns("__pycache__"))
    (tmp_path / "versions" / f"{lower[0]}_later.py").write_text(
        f'revision = "{lower[0]}"\ndown_revision = "{head}"\nbranch_labels = None\ndepends_on = None\n')
    cfg = _cfg()
    cfg.set_main_option("script_location", str(tmp_path))
    assert [r.revision for r in _check_chain(cfg)][-2:] == [head, lower[0]]


def test_a_merged_revision_still_follows_the_one_it_followed():
    follows = {r.revision: r.down_revision for r in _chain()}
    assert {rev: follows.get(rev) for rev in MERGED} == MERGED


def test_a_downgrade_never_deletes_the_kept_911_confirmations():
    with owner_engine.begin() as c:
        c.execute(text("insert into app_device_event (device_id, event_id, tenant_id, user_key, platform, type, at) values "
                       "(gen_random_uuid(), 'e1', gen_random_uuid(), 'u', 'android', 'emergency_notice', now())"))
    head = _version()
    try:
        with pytest.raises(RuntimeError, match="holds the 911 notices people confirmed"):
            command.downgrade(_cfg(), "0027")
        with owner_engine.connect() as c:
            assert c.execute(text("select count(*) from app_device_event")).scalar() == 1 and _version() == head
    finally:
        with owner_engine.begin() as c:
            c.execute(text("delete from app_device_event"))


def test_going_back_from_0033_takes_yealink_phones_out_and_leaves_grandstreams_alone():
    """The version before knows no other make: it would ask GDMS about them. The phones' extensions and users are elsewhere and stay."""
    phone = ("insert into phone (id, tenant_id, site_id, phone_system_id, mac, serial, state, created_by_label{c}) values "
             "(:i, gen_random_uuid(), gen_random_uuid(), gen_random_uuid(), :m, 'S', 'ready', 'x'{v})")
    ids = {"000B82000001": "11111111-1111-1111-1111-111111111111", "001565000001": "22222222-2222-2222-2222-222222222222"}
    with owner_engine.begin() as c:
        for mac, i in ids.items():
            other = mac.startswith("0015")
            c.execute(text(phone.format(c=", vendor" if other else "", v=", 'yealink'" if other else "")), {"i": i, "m": mac})
            c.execute(text("insert into enrollment (id, tenant_id, phone_id) values (gen_random_uuid(), gen_random_uuid(), :i)"), {"i": i})
        assert c.execute(text("select vendor from phone where mac = '000B82000001'")).scalar() == "grandstream"        # what an older version writes is one of GDMS's
    try:
        command.downgrade(_cfg(), "0032")
        with owner_engine.connect() as c:
            assert c.execute(text("select mac from phone")).scalars().all() == ["000B82000001"]
            assert [str(x) for x in c.execute(text("select phone_id from enrollment")).scalars()] == [ids["000B82000001"]]
    finally:
        command.upgrade(_cfg(), "head")
        for e in (engine, system_engine, owner_engine):
            e.dispose()
    with owner_engine.connect() as c:
        assert c.execute(text("select vendor, provision from phone")).all() == [("grandstream", {})]


def test_going_back_from_0035_is_refused_while_a_number_is_on_its_way():
    """The version before could keep such a row; a schema without the state could not."""
    with owner_engine.begin() as c:
        c.execute(text("insert into held_number (number, tenant_id, carrier, note, created_at, state) values ('+17245550142', gen_random_uuid(), 'telnyx', '', now(), 'porting')"))
    head = _version()
    try:
        with pytest.raises(Exception, match="numbers are still being moved in"):
            command.downgrade(_cfg(), "0034")
        assert _version() == head
    finally:
        with owner_engine.begin() as c:
            c.execute(text("delete from held_number"))


@pytest.mark.parametrize("undo", ["0035", "0034", "0033", "0032", "0031", "0030", "0029", "0028", "0027", "0026", "0025", "0024", "0023", "0022", "0021", "0020", "0019", "0018", "0016", "0015", "0017", "0011"])
def test_downgrading_undoes_exactly_what_each_migration_added_and_upgrading_brings_back_the_same_schema(undo, monkeypatch):
    """Undo `undo` and every revision after it in the chain (in chain order, not by number)."""
    monkeypatch.setenv("PGOPTIONS", "-c lock_timeout=20s")       # a connection some test left open fails this test, never hangs the suite
    for e in (engine, system_engine, owner_engine):
        e.dispose()
    chain = [r.revision for r in _chain()]
    target = chain[chain.index(undo) - 1]
    head, before = _version(), _schema()
    undone = [rev for rev in chain[chain.index(undo):] if rev in ADDED]
    tables = set().union(*(ADDED[r][0] for r in undone))
    columns = set().union(*(ADDED[r][1] for r in undone))
    functions = set().union(*(ADDED[r][2] for r in undone))
    changed = set().union(*(CHANGED.get(r, set()) for r in undone))
    assert tables <= {r[0] for r in before["rls"]} and columns <= {(r[0], r[1]) for r in before["columns"]}
    assert functions <= {r[0] for r in before["functions"]}
    command.downgrade(_cfg(), target)
    try:
        assert _version() == target
        down = _schema()
        assert not tables & {r[0] for r in down["rls"]}
        assert not columns & {(r[0], r[1]) for r in down["columns"]}
        assert not functions & {r[0] for r in down["functions"]}
        # Nothing else changed: what the target had is all still there, as it was.
        for kind, rows in down.items():
            kept = {r for r in before[kind] if r[0] not in tables | functions and (r[0], r[1]) not in columns | changed}
            assert {r for r in rows if (r[0], r[1]) not in changed} == kept, kind
        old = {r[1]: r[2] for r in down["constraints"] if (r[0], r[1]) in changed}
        assert all("none" in d and "fcm" not in d for n, d in old.items() if n == "ck_app_device_wake"), old               # the old rule is back: `wake in ('none')`
        assert all(("emergency_second_way" in d) is (undo in ("0033", "0034", "0035")) and ("carrier_balance_low" in d) is (undo >= "0032") and "fraud_breaker" in d and "port_late" not in d
                   for n, d in old.items() if n == "ck_problem_kind"), old
        assert all(("change_stuck" in d) is (undo in ("0028", "0029", "0030", "0031", "0032", "0033", "0034", "0035")) for n, d in old.items() if n == "ck_problem_kind"), old
        assert all(("e911_lost" in d and "carrier_key_refused" in d) is (undo in ("0027", "0028", "0029", "0030", "0031", "0032", "0033", "0034", "0035")) for n, d in old.items() if n == "ck_problem_kind"), old
        states = [r[2] for r in down["constraints"] if (r[0], r[1]) == ("held_number", "ck_held_number_state")]
        assert ("0024" in undone) is (not states) and not any("porting" in d for d in states)                      # 0024's checks are gone, 0035's state is
    finally:
        command.upgrade(_cfg(), "head")
        for e in (engine, system_engine, owner_engine):
            e.dispose()                     # no pooled connection keeps a statement prepared against the tables dropped and made again
    assert _version() == head and _schema() == before
