"""The two settings FreeSWITCH 1.11.5 leaves off (docs/ENGINE-UPGRADE.md, 1c): app-sound.sh, the new-engine build, and the settings that must
stay off. The SQL runs on conftest.py's PostgreSQL; FreeSWITCH is a folder of variables."""
from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent.parent
SCRIPT = REPO / "engine/live/app-sound.sh"
BOTH = {"ice_verify_message_integrity": "true", "rtp_dtls_client_cert_verify_mode": "fingerprint"}
OFF = ("rtp_auto_adjustment_wait_for_advertised_ms", "rtp_packet_not_advertised_reject_threshold", "rtp_secure_media_inbound")
INCLUDE = '<include>\n  <X-PRE-PROCESS cmd="set" data="domain=x"/>\n</include>\n'


class Box:
    def __init__(self, tmp: Path, db):
        self.tmp, self.db = tmp, db
        self.vars, self.lib, self.running = tmp / "vars.xml", tmp / "lib.so", tmp / "running"
        self.vars.write_text(INCLUDE)
        self.lib.write_bytes(b"\x00".join(n.encode() for n in BOTH))
        self.running.mkdir()
        bin_ = tmp / "bin"
        bin_.mkdir()
        for name, body in {
            "runuser": 'while [ "$1" != -- ]; do shift; done; shift; exec "$@"', "hostname": "echo fusionpbx-a",
            "fs_cli": f'set -- $2; f="{self.running}/${{2%%=*}}"; case $1 in global_getvar) cat "$f" 2> /dev/null || echo "-ERR no reply" ;; '
                      'global_setvar) v=${2#*=}; if [ -n "$v" ]; then printf %s "$v" > "$f"; else rm -f "$f"; fi; echo +OK ;; esac',
        }.items():
            (bin_ / name).write_text("#!/bin/bash\n" + body + "\n")
            (bin_ / name).chmod(0o755)

    def run(self, *args: str) -> tuple[int, str]:
        r = subprocess.run(["bash", str(SCRIPT), *args], capture_output=True, text=True, timeout=60, env={
            **os.environ, **self.db.env, "PATH": f"{self.tmp / 'bin'}:{os.environ['PATH']}", "VARS_XML": str(self.vars), "SWITCH_LIB": str(self.lib),
            "PHOTON_CHANGES": str(self.tmp / "changes")})
        return r.returncode, r.stdout + r.stderr

    def state(self) -> tuple[dict, dict, str]:
        return (dict(self.db("select var_name, var_value from v_vars where var_name = any(%s)", ([*BOTH, *OFF],))),
                {p.name: p.read_text() for p in self.running.iterdir()}, self.vars.read_text())


@pytest.fixture
def box(tmp_path, db):
    return Box(tmp_path, db)


def test_both_go_on_and_off_again_everywhere_and_twice_is_once(box):
    code, out = box.run("check")
    assert code == 0 and out.count("off   ") == 2
    for _ in range(2):
        code, out = box.run("apply", "--target", "fusionpbx-a")
        assert code == 0 and out.count("now and after a restart") == 2, out
    rows, running, text = box.state()
    assert rows == running == BOTH and text.count("ice_verify") == text.count("rtp_dtls") == 1 and text.endswith("</include>\n")
    kept = list((box.tmp / "changes").glob("app-sound-*/vars.xml"))                         # each run its own: the first copy is never written over
    assert len(kept) == 2 and INCLUDE in [p.read_text() for p in kept]
    code, out = box.run("undo", "--target", "fusionpbx-a")
    assert code == 0 and box.state() == ({}, {}, INCLUDE), out


def test_a_run_cut_off_half_way_is_seen_and_finished(box):
    box.db("insert into v_vars (var_uuid, var_name, var_value, var_command, var_enabled) values (gen_random_uuid(), 'ice_verify_message_integrity', 'true', 'set', true)")
    code, out = box.run("check")
    assert code == 1 and "FAIL  ice_verify_message_integrity: 'true' in FusionPBX's rows, '' in vars.xml, '' in the running engine" in out
    assert box.run("apply", "--target", "fusionpbx-a")[0] == 0 and box.state()[0] == BOTH


def test_it_refuses_the_wrong_machine_an_old_freeswitch_and_somebody_elses_value(box):
    for args, want in [(("apply",), "usage"), (("apply", "--target", "vox-staging"), "this is fusionpbx-a, not vox-staging")]:
        code, out = box.run(*args)
        assert code != 0 and want in out
    box.lib.write_bytes(b"xml_disable_dtd")
    code, out = box.run("apply", "--target", "fusionpbx-a")
    assert code == 1 and "older than 1.11.2" in out
    box.lib.write_bytes(b" ".join(n.encode() for n in BOTH))
    box.db("insert into v_vars (var_uuid, var_name, var_value, var_command, var_enabled) values (gen_random_uuid(), 'rtp_dtls_client_cert_verify_mode', 'full', 'set', true)")
    code, out = box.run("apply", "--target", "fusionpbx-a")
    assert code == 1 and "set rtp_dtls_client_cert_verify_mode to 'full'" in out and box.state()[1] == {} and box.state()[2] == INCLUDE


def test_a_new_engine_gets_the_same_two_and_never_the_ones_that_must_stay_off(db, tmp_path):
    build = (REPO / "engine/staging/build.sh").read_text()
    block = re.search(r"^# >>> app sound.*?^# <<< app sound$", build, re.M | re.S).group(0)
    assert build.index("# <<< app sound") < build.index("systemctl restart freeswitch")                     # FreeSWITCH reads vars.xml at its start
    v = tmp_path / "vars.xml"
    for before in (INCLUDE, '<X-PRE-PROCESS cmd="set" data="x=1" />\n'):                                    # the template, and as FusionPBX writes it
        db("delete from v_vars where var_name = any(%s)", (list(BOTH),))
        v.write_text(before)
        for _ in range(2):
            r = subprocess.run(["dash", "-c", "set -eu\npg() { psql -d fusionpbx -qtAX -v ON_ERROR_STOP=1 \"$@\"; }\n" + block], capture_output=True, text=True,
                               env={**os.environ, **db.env, "VARS_XML": str(v)})
            assert r.returncode == 0, r.stderr
        assert dict(db("select var_name, var_value from v_vars where var_name = any(%s) and var_enabled and var_command = 'set'", (list(BOTH),))) == BOTH
        assert [v.read_text().count(f'<X-PRE-PROCESS cmd="set" data="{n}={x}" />') for n, x in BOTH.items()] == [1, 1]
    files = [p for d in ("engine", "scripts", "agent", "api/app") for p in (REPO / d).rglob("*") if p.suffix in (".sh", ".sql", ".py", ".env", ".conf", ".tmpl") and "tests" not in p.parts]
    assert len(files) > 100
    for p in files:                                                                                         # nothing of ours sets one of the others
        for name in OFF:
            assert not re.search(rf"(global_setvar|data=\\?\"|')\s*{name}\s*=", p.read_text(errors="replace")), (p, name)
