"""engine/live/gate-rw-commands.sh (December audit, VOX-B-16): the engine's database refuses a command from PhotonVox's write role, and takes every
row PhotonVox and FusionPBX's standard features really write. On a throwaway PostgreSQL, the script itself through the fake engine's runuser."""
from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
NINE = ("v_extensions", "v_voicemails", "v_destinations", "v_ivr_menus", "v_ivr_menu_options", "v_ring_groups", "v_ring_group_destinations",
        "v_dialplans", "v_dialplan_details")
MANAGED, OTHER = "5b1d0000-0000-4000-8000-0000000000aa", "5b1d0000-0000-4000-8000-0000000000bb"
CONTRACT = json.loads((REPO / "api/app/engine/defaults/fusionpbx-5.5.12.json").read_text())


def written():
    """Every row the golden phone systems and FusionPBX 5.5.12's standard features hold, as (table, row)."""
    for f in sorted((REPO / "api/tests/golden").glob("*.rows.json")):
        rows = json.loads(f.read_text())["rows"]
        for r in ([(t, x) for t, xs in rows.items() for x in xs] if isinstance(rows, dict) else [(x["table"], x.get("row", x)) for x in rows]):
            yield r
    for dp in CONTRACT["dialplans"]:
        yield "v_dialplans", dp["row"]
        for d in dp["details"]:
            yield "v_dialplan_details", d


def text(v):
    return v if v is None or isinstance(v, str) else json.dumps(v)


@pytest.fixture
def rw(engine, tmp_path):
    """The nine tables with the columns PhotonVox writes, the role, the managed list with one domain; returns (run the script, write as the role)."""
    import psycopg
    (engine.rbin / "runuser").write_text('#!/bin/bash\nwhile [ "$1" != -- ]; do shift; done; shift; exec "$@"\n')
    (engine.rbin / "runuser").chmod(0o755)
    rows = [(t, {k: text(v) for k, v in r.items()}) for t, r in written() if t in NINE]
    cols = {t: sorted({k for tt, r in rows for k in r if tt == t} | {"domain_uuid", "dialplan_name", "dialplan_uuid", "extension"} - {
        "dialplan_name" if t != "v_dialplans" else ""}) for t in NINE}
    for c, t in (("dial_string", "v_extensions"), ("destination_actions", "v_destinations"), ("destination_number", "v_ring_group_destinations"),
                 ("ring_group_forward_destination", "v_ring_groups"), ("dialplan_context", "v_dialplans")):
        cols[t] = sorted({*cols[t], c})
    for t in NINE:
        engine.db(f"drop table if exists {t} cascade")
        engine.db(f"create table {t} ({', '.join(f'{c} ' + ('uuid' if c in ('domain_uuid', 'dialplan_uuid') else 'text') for c in cols[t])})")
    engine.db("do $$ begin create role photonvox_rw; exception when duplicate_object then null; end $$")
    for t in (*NINE, "v_domains"):
        engine.db(f"grant all on {t} to photonvox_rw")
    engine.db("create table photonvox_managed_domain (domain_uuid uuid primary key, kind text, added_at timestamptz default now())")
    engine.db("insert into photonvox_managed_domain values (%s, 'adopted')", (MANAGED,))
    engine.db("insert into v_domains values (%s, 'managed.vox.test', true), (%s, 'other.vox.test', true)", (MANAGED, OTHER))
    engine.db("insert into v_extensions (domain_uuid, extension) values (%s, '101')", (MANAGED,))

    def run(*args):
        r = subprocess.run(["bash", str(REPO / "engine/live/gate-rw-commands.sh"), *args], capture_output=True, text=True, timeout=120,
                           env={**engine.env, "PATH": f"{engine.rbin}:{os.environ['PATH']}", "PHOTON_CHANGES": str(REPO / "engine/live")})
        return r.returncode, r.stdout + r.stderr

    def put(*pairs, role="photonvox_rw"):
        """The rows written as the role, each kept or not on its own; the ones refused, with the reason the engine gave."""
        out = []
        with psycopg.connect(host=engine.db.env["PGHOST"], port=5432, user="pg", dbname="fusionpbx", client_encoding="utf8") as c:
            c.execute(f"set role {role}") if role else None
            for table, row in pairs:
                row = {k: text(v) for k, v in row.items() if k not in ("domain_uuid", "dialplan_uuid")}
                cs = ["domain_uuid", *row]
                try:
                    with c.transaction():
                        c.execute(f"insert into {table} ({', '.join(cs)}) values ({', '.join(['%s'] * len(cs))})", [MANAGED, *row.values()])
                except psycopg.errors.RaiseException as e:
                    out.append((table, row, str(e).split(": ", 1)[1]))
        return out
    return run, put, rows, engine


def test_every_row_that_is_really_written_passes_and_the_script_says_so(rw):
    run, put, rows, engine = rw
    assert put(*rows, role=None) == []
    code, out = run("check")
    assert code == 0 and "ok    none of them is refused" in out, out
    assert int(out.split("looked at: ")[1].split()[0]) == len(rows) + 1 > 800                    # and it did look at them
    code, out = run("apply")
    assert code == 0 and "FAIL" not in out and "triggers: 9 (9)" in out, out
    assert put(*rows) == []                                                                       # as the role, with the rules on
    assert engine.db("select count(*) from v_dialplans where dialplan_xml like '%%sleep%%'")[0][0] > 0
    code, out = run("undo")
    assert code == 0 and "triggers left 0" in out and engine.db("select count(*) from pg_proc where proname like 'photonvox%%'")[0][0] == 0


def xml(*actions, more=""):
    return {"dialplan_name": "x", "dialplan_context": "managed.vox.test", "dialplan_xml":
            f'<extension name="x"><condition field="destination_number" expression="^x$">{"".join(actions)}{more}</condition></extension>'}


def act(app, data):
    return f'<action application="{app}" data="{data}"/>'


REFUSED = [
    ("v_dialplans", xml(act("system", "touch /tmp/x"))),
    ("v_dialplans", xml(act("SyStem", "x"))),
    ("v_dialplans", xml(act("s&#121;stem", "x"))),
    ("v_dialplans", xml(act(" system", "x"))),
    ("v_dialplans", xml("<action data='x' application = 'system'></action>")),
    ("v_dialplans", xml('<anti-action application="bgsystem" data="x"/>')),
    ("v_dialplans", xml(act("lua", "~os.execute('x')"))),
    ("v_dialplans", xml(act("lua", "/var/lib/freeswitch/recordings/x.lua"))),
    ("v_dialplans", xml(act("lua", "page.lua.x"))),
    ("v_dialplans", xml(act("lua", "app.lua ../../../tmp/x"))),
    ("v_dialplans", xml(act("socket", "198.51.100.1:8084 async full"))),
    ("v_dialplans", xml(act("limit_execute", "hash a b 1 system x"))),
    ("v_dialplans", xml(act("set", "x=${system(id)}"))),
    ("v_dialplans", xml(act("set", "x=$&#123;system id}"))),
    ("v_dialplans", xml(act("eval", "${luarun ~os.execute('x')}"))),
    ("v_dialplans", xml(act("set", "x=${sys${empty}tem(id)}"))),
    ("v_dialplans", xml(act("set", "api_on_answer=system id"))),
    ("v_dialplans", xml(act("export", "nolocal:execute_on_answer_2=system::id"))),
    ("v_dialplans", xml(act("export", "nolocal:execute_on_answer=${what} id"))),
    ("v_dialplans", xml(act("set", "execute_on_ring[0]=lua ~x"))),
    ("v_dialplans", xml(act("set", "bridge_pre_execute_bleg_app=system"))),
    ("v_dialplans", xml(act("set", "execute_on_answer=execute_extension system:id inline"))),
    ("v_dialplans", xml(act("bridge", "loopback/app=system:id/default/inline"))),
    ("v_dialplans", xml(act("bridge", "{api_on_answer='bgapi system id'}sofia/gateway/x/1"))),
    ("v_dialplans", xml(act("transfer", "'system:id' inline"))),
    ("v_dialplans", xml(act("execute_extension", "answer,sleep:1 inline"))),
    ("v_dialplans", xml(act("set", "a=api_hangup"), act("set", "${a}_hook=lua ~os.execute('x')"))),              # in two steps
    ("v_dialplans", xml(act("export", "nolocal:${a}=lua ~x"))),
    ("v_dialplans", xml(act("set", "${sip_h_X-Any}"))),
    ("v_dialplans", xml(act("multiset", "a=1 ${b}=lua"))),
    ("v_dialplans", xml(act("set", "a=lua:~os.execute('x') inline"), act("transfer", "${a} XML x"))),
    ("v_dialplans", xml(act("set", "transfer_after_bridge=system:id:inline"))),
    ("v_dialplans", xml(act("bind_digit_action", "x,*1,exec:system,id"))),
    ("v_dialplans", xml(act("bind_digit_action", "x,*1,api:lua,~os.execute('x')"))),
    ("v_dialplans", xml(act("bind_meta_app", "1 b s system::id"))),
    ("v_dialplans", xml(act("playback", "shell_stream:///bin/sh"))),
    ("v_dialplans", {"dialplan_xml": '<extension name="x"><condition field="${system(id)}" expression="^x$"/></extension>'}),
    ("v_dialplans", {"dialplan_xml": '<!DOCTYPE x [<!ENTITY s "system">]><extension name="x"/>'}),
    ("v_dialplans", {"dialplan_xml": '<extension name="x"><!-- --><condition/></extension>'}),
    ("v_dialplans", {"dialplan_xml": '<extension name="x"><X-PRE-PROCESS cmd="exec" data="id"/></extension>'}),
    ("v_dialplans", {"dialplan_xml": '<extension name="x"><action application="system" data="id">'}),
    ("v_dialplan_details", {"dialplan_detail_tag": "action", "dialplan_detail_type": "system", "dialplan_detail_data": "id"}),
    ("v_dialplan_details", {"dialplan_detail_tag": "anti-action", "dialplan_detail_type": "lua", "dialplan_detail_data": "~x"}),
    ("v_dialplan_details", {"dialplan_detail_tag": "condition", "dialplan_detail_type": "${system(id)}", "dialplan_detail_data": "x"}),
    ("v_ivr_menus", {"ivr_menu_exit_app": "system", "ivr_menu_exit_data": "id"}),
    ("v_ivr_menu_options", {"ivr_menu_option_action": "menu-exec-app", "ivr_menu_option_param": "system id"}),
    ("v_ivr_menu_options", {"ivr_menu_option_action": "menu-exec-app", "ivr_menu_option_param": " transfer system:id inline"}),
    ("v_ring_groups", {"ring_group_timeout_app": "system", "ring_group_timeout_data": "id"}),
    ("v_ring_groups", {"ring_group_forward_destination": "loopback/app=system:id"}),
    ("v_ring_group_destinations", {"destination_number": "{execute_on_answer=system id}user/1"}),
    ("v_destinations", {"destination_app": "lua", "destination_data": "~x"}),
    ("v_destinations", {"destination_actions": json.dumps([{"destination_app": "transfer", "destination_data": "1 XML x"}, {"destination_app": "system", "destination_data": "id"}])}),
    ("v_extensions", {"dial_string": "{api_on_answer='system id'}user/1"}),
    ("v_extensions", {"effective_caller_id_name": "${system id}"}),
    ("v_extensions", {"effective_caller_id_name": "Ben ${hostname}"}),
    ("v_extensions", {"effective_caller_id_name": "Ben $\\{hostname}"}),
    ("v_extensions", {"effective_caller_id_name": "Ben &#36;{hostname}"}),
    ("v_extensions", {"directory_first_name": "Ben &#x24;{hostname}"}),
    ("v_extensions", {"directory_first_name": "Ben &$#36;{hostname}"}),
]
ALLOWED = [
    ("v_dialplans", xml(act("set", "effective_caller_id_name=Sound System"), act("set", "effective_caller_id_name=System: Front"), act("set", "effective_caller_id_name=system"))),
    ("v_dialplans", xml(act("transfer", "100 XML system.vox.test"), act("transfer", "100 XML java"))),
    ("v_dialplans", xml(act("set", r"api_on_answer=log NOTICE PhotonVox-door domain=system.vox.test door=200 call=${uuid} answered=\\\${strepoch()}"))),
    ("v_dialplans", xml(act("lua", "app.lua ring_groups"), act("lua", "page.lua"), act("hangup", ""), "<action application='answer'/>")),
    ("v_extensions", {"effective_caller_id_name": "Smith & Sons #2, A$AP (Front)", "directory_first_name": "Lobby {2}"}),
    ("v_ring_groups", {"ring_group_name": "Sound System", "ring_group_timeout_app": "transfer", "ring_group_timeout_data": "*99100 XML system"}),
    ("v_dialplan_details", {"dialplan_detail_tag": "condition", "dialplan_detail_type": "destination_number", "dialplan_detail_data": "^system$"}),
]


def test_a_command_is_refused_from_the_write_role_only_and_a_word_is_a_word(rw):
    run, put, rows, engine = rw
    assert put(*REFUSED) == []                                                                    # today: the database takes it
    assert run("check")[0] == 1 and "v_dialplans x: system" in run("check")[1]                    # and check finds it
    assert run("apply")[0] == 1 and "nothing was changed" in run("apply")[1]
    for t in NINE:
        engine.db(f"delete from {t}")
    assert run("apply")[0] == 0
    assert [r for r in REFUSED if not put(r)] == []
    assert put(*ALLOWED) == []
    assert put(*REFUSED, role=None) == []                                                         # FusionPBX's own login writes as before
    assert run("apply")[0] == 1 and run("verify")[0] == 0 and run("undo")[0] == 0 and run("undo")[0] == 0
    assert put(*REFUSED) == []


def test_a_row_that_was_there_can_still_be_changed_in_its_other_columns(rw):
    """A hand-made row with a refused action: PhotonVox may still switch it off, and may not write a new one like it."""
    import psycopg
    run, put, rows, engine = rw
    assert run("apply")[0] == 0
    put(REFUSED[0], role=None)
    with psycopg.connect(host=engine.db.env["PGHOST"], port=5432, user="pg", dbname="fusionpbx", autocommit=True) as c:
        c.execute("set role photonvox_rw")
        assert c.execute("update v_dialplans set dialplan_name = 'y' where domain_uuid = %s", (MANAGED,)).rowcount == 1
        with pytest.raises(psycopg.errors.RaiseException):
            c.execute("update v_dialplans set dialplan_xml = replace(dialplan_xml, 'touch', 'rm')")
