"""SIP text messages and XML DTDs off on every engine (docs/ENGINE-CHAT-OFF.md; live since 2026-12-22): the kit that did it, the block that
puts both in a newly built or restored engine, and the checks that notice an engine without them. The SQL runs on the throwaway
PostgreSQL of conftest.py; nothing reaches a host."""
from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(REPO / "engine"))
import apps_profile as ap  # noqa: E402
from test_a1_scripts import _psql, _read  # noqa: E402

KIT = REPO / "engine/live/chat-off"
BUILDERS = ("engine/staging/build.sh", "engine/scratch/install.sh", "engine/live/restore_engine.sh")
FILES = {"backup.sh", "chat_del.sql", "chat_off.sql", "chat_true.sql", "dtd_del.sql", "dtd_row.sql", "dtdcheck.sh", "read.sh", "render.sh",
         "rescan.sh", "textprobe.py", "varcheck.sh"}
CHAT = "sip_profile_setting_name = 'enable-chat'"


def block(script: str) -> str:
    m = re.search(r"^# >>> engine settings.*?^# <<< engine settings$", (REPO / script).read_text(), re.M | re.S)
    assert m, f"{script} has no engine settings block"
    return m.group(0)


def bare(db) -> None:
    """An engine as FusionPBX installs it: neither setting."""
    db(f"delete from v_sip_profile_settings where {CHAT}")
    db("delete from v_vars where var_name = 'xml_disable_dtd'")


def test_the_kit_is_whole_and_the_document_names_each_file_with_its_checksum():
    import hashlib
    assert {p.name for p in KIT.iterdir()} == FILES
    doc = (REPO / "docs/ENGINE-CHAT-OFF.md").read_text()
    for name in FILES:
        assert f"{hashlib.sha256((KIT / name).read_bytes()).hexdigest()}  {name}" in doc, name
    for p in KIT.glob("*.sh"):
        assert subprocess.run(["bash", "-n", str(p)], capture_output=True).returncode == 0, p
    compile((KIT / "textprobe.py").read_text(), "textprobe.py", "exec")


def test_no_kit_file_restarts_anything():
    for p in KIT.iterdir():
        code = "\n".join(ln for ln in p.read_text().splitlines() if not ln.lstrip().startswith(("#", '"""')))
        assert not re.search(r"systemctl|fsctl|sofia profile \S+ (restart|stop|start)", code), p.name


def test_the_kits_sql_goes_there_and_back(db):
    bare(db)
    run = lambda f: _psql(db, (KIT / f).read_text()).stdout.split()                         # noqa: E731
    assert run("chat_off.sql") == [f"{n}|enable-chat|false|t" for n in ("external", "external-ipv6", "internal", "internal-ipv6")]
    assert "Security|xml_disable_dtd|true|set|t" in run("dtd_row.sql")
    run("chat_off.sql"), run("dtd_row.sql")                                               # again: nothing twice
    assert db(f"select count(*) from v_sip_profile_settings where {CHAT}") == [(4,)]
    assert run("chat_true.sql") == ["external|true", "external-ipv6|true", "internal|true", "internal-ipv6|true"]
    assert run("chat_del.sql")[-1] == "left|0" and run("dtd_del.sql")[-1] == "left|0"


@pytest.mark.parametrize("script", BUILDERS)
def test_every_builder_has_the_same_block_with_the_kits_statements(script):
    b = block(script)
    assert b == block(BUILDERS[0])
    for f in ("chat_off.sql", "dtd_row.sql"):
        inserted = re.search(r"^insert into .*?;$", (KIT / f).read_text(), re.M | re.S).group(0)
        assert inserted in b, f
    rest = (REPO / script).read_text().replace(b, "")
    assert re.search(r"^engine_settings (pg|psql)", rest, re.M), f"{script} never calls it"


VARS = {
    "as FusionPBX writes it (no closing tag)": '<X-PRE-PROCESS cmd="set" data="disable_system_app_commands=true" />\n',
    "the template (an include)": '<include>\n  <X-PRE-PROCESS cmd="set" data="default_password=x"/>\n</include>\n',
}


@pytest.mark.parametrize("shell", ["dash", "bash"])
@pytest.mark.parametrize("before", VARS.values(), ids=VARS.keys())
def test_the_block_puts_both_settings_in_a_new_engine_once(db, tmp_path, shell, before):
    import os
    bare(db)
    db("insert into v_sip_profiles values (gen_random_uuid(), 'htc', null, true, '', now())")
    vars_xml = tmp_path / "vars.xml"
    vars_xml.write_text(before)
    script = "set -eu\n" + block(BUILDERS[0]) + "\nengine_settings psql -d fusionpbx -qX -v ON_ERROR_STOP=1\n"
    for _ in range(2):
        r = subprocess.run([shell, "-c", script], env={**os.environ, **db.env, "VARS_XML": str(vars_xml)}, capture_output=True, text=True)
        assert r.returncode == 0, r.stderr
    st = _read(db)
    assert all(ok for ok, _ in ap.verify_engine(st)), st["chat"]
    assert ["htc", ["false"]] in st["chat"] and len(st["chat"]) == 5
    after = vars_xml.read_text().splitlines()
    line = '<X-PRE-PROCESS cmd="set" data="xml_disable_dtd=true" />'
    assert after.count(line) == 1 and [ln for ln in after if ln != line] == before.splitlines()
    assert after[-1] in (line, "</include>")                                              # never after the closing tag


def test_the_checks_notice_an_engine_without_them(db):
    good = _read(db)
    assert all(ok for ok, _ in ap.verify_engine(good))
    for change, want in [
        (f"delete from v_sip_profile_settings where {CHAT} and sip_profile_uuid = (select sip_profile_uuid from v_sip_profiles where sip_profile_name = 'external')", "external"),
        (f"update v_sip_profile_settings set sip_profile_setting_enabled = false where {CHAT} and sip_profile_uuid = (select sip_profile_uuid from v_sip_profiles where sip_profile_name = 'internal')", "internal"),
        (f"update v_sip_profile_settings set sip_profile_setting_value = 'true' where {CHAT} and sip_profile_uuid = (select sip_profile_uuid from v_sip_profiles where sip_profile_name = 'internal-ipv6')", "internal-ipv6"),
        ("insert into v_sip_profiles values (gen_random_uuid(), 'second-carrier', null, true, '', now())", "second-carrier"),
        ("update v_vars set var_enabled = false where var_name = 'xml_disable_dtd'", "XML DTDs"),
    ]:
        db(change)
        failed = [what for ok, what in ap.verify_engine(_read(db)) if not ok]
        assert any(want in what for what in failed), (change, failed)
    assert not all(ok for ok, _ in ap.verify_engine({}))                                   # nothing read is no pass


@pytest.mark.parametrize("dtd", ["", "false"])
def test_staging_check_and_the_live_check_look_at_every_profile_and_at_the_engine(engine, dtd):
    ok = engine.run("scripts/staging-check.sh").stdout
    assert "ok    SIP text messages are off on every enabled SIP profile" in ok and "ok    XML DTDs are off, now and after a restart" in ok
    engine.db(f"delete from v_sip_profile_settings where {CHAT} and sip_profile_uuid = (select sip_profile_uuid from v_sip_profiles where sip_profile_name = 'external')")
    engine.change(dtd=dtd)
    r = engine.run("scripts/staging-check.sh")
    assert r.returncode == 1 and "FAIL  SIP text messages are ON (no enable-chat=false) on: external" in r.stdout
    assert "FAIL  XML DTDs are not off for good" in r.stdout
    # verify, for apps: the database's half and the running engine's
    out = json.loads(json.dumps(_read(engine.db)))
    assert not all(good for good, _ in ap.verify_engine(out))


def test_a_fax_server_is_seen_and_the_database_refuses_a_new_one(engine, tmp_path):
    """DEP-6: with FusionPBX 5.5.12 a fax number lets a caller run commands (CVE-2026-151154). No engine has one, and nobody may add one."""
    import os
    php = tmp_path / "fpbx/core/software/resources/classes/software.php"
    php.parent.mkdir(parents=True)
    php.write_text("return '5.5.12';\n")
    (engine.rbin / "runuser").write_text('#!/bin/bash\nwhile [ "$1" != -- ]; do shift; done; shift; exec "$@"\n')
    (engine.rbin / "runuser").chmod(0o755)

    def run(*args):
        r = subprocess.run(["bash", str(REPO / "engine/live/no-fax.sh"), *args], capture_output=True, text=True, timeout=30,
                           env={**engine.env, "PATH": f"{engine.rbin}:{os.environ['PATH']}", "FUSIONPBX": str(tmp_path / "fpbx")})
        return r.returncode, r.stdout + r.stderr
    add = "insert into v_fax values (gen_random_uuid(), null, '900')"
    assert "ok    no fax server" in engine.run("scripts/staging-check.sh").stdout
    code, out = run("check")
    assert code == 1 and "a new one is NOT refused (FusionPBX 5.5.12)" in out
    for _ in range(2):                                                                  # again: nothing changes
        code, out = run("apply")
        assert code == 0 and "ok    a new one is refused" in out, out
    import psycopg
    with pytest.raises(psycopg.errors.RaiseException, match="CVE-2026-151154"):
        engine.db(add)
    assert run("check")[0] == 0 and run("undo")[0] == 1                                 # not while the flaw is there
    php.write_text("return '5.7.2';\n")
    assert run("undo")[0] == 0 and run("check")[0] == 0
    engine.db(add)
    php.write_text("return '5.5.12';\n")
    code, out = run("apply")
    assert code == 1 and "1 fax server(s) on this engine" in out and "nothing was changed" in out
    r = engine.run("scripts/staging-check.sh")
    assert r.returncode == 1 and "FAIL  1 fax server(s)" in r.stdout


def test_every_profile_of_the_live_like_engine_is_in_the_read_only_check(engine):
    import os
    import shutil
    from test_a1_live import changes_folder, live_like
    env = live_like(engine)
    d = changes_folder(engine)
    shutil.copy(REPO / "engine/live/a1-check.sh", d / "a1-check.sh")
    run = lambda: subprocess.run(["bash", str(d / "a1-check.sh")], env={**os.environ, **env}, capture_output=True, text=True, timeout=120).stdout  # noqa: E731
    out = run()
    assert "without enable-chat=false (none expected): none" in out and "in the engine (true expected): true; rows that keep it (1 expected): 1" in out
    engine.db(f"delete from v_sip_profile_settings where {CHAT}")
    assert "(none expected): external,external-ipv6,internal,internal-ipv6" in run()


@pytest.mark.parametrize("target", ["staging", "production"])
def test_the_apps_render_has_chat_off_whatever_internal_says(target):
    """apps is made from internal's rows. An internal without the row, or with chat on, must not give an apps profile with chat on."""
    from test_a1_scripts import TEMPLATE, inserted_settings, internal_state
    base = internal_state(target)
    for extra in ([], [["enable-chat", "true"]], [["enable-chat", "false"]]):
        rows = inserted_settings(ap.render({**base, "internal": base["internal"] + extra}, target, TEMPLATE))
        assert [v for n, v in rows if n == "enable-chat"] == ["false"]
    good = [[n, v, True] for n, v in ap.plan(base, target)]
    st = {**base, "apps_profiles": [{"enabled": True, "hostname": base["hostname"]}], "apps_domains": [["all", "false", "false"]],
          "guard": [[ap.GUARD_LIST, "deny", "allow", ap.GUARD_CIDR]]}
    assert all(ok for ok, _ in ap.verify_db({**st, "apps": good}, target))
    failed = [what for ok, what in ap.verify_db({**st, "apps": [r for r in good if r[0] != "enable-chat"]}, target) if not ok]
    assert len(failed) == 1 and "enable-chat" in failed[0], failed
