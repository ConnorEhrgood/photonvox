"""engine/live/switch-precheck.sh and switch-aftercheck.sh (docs/ENGINE-UPGRADE.md, part 1): what the FreeSWITCH swap is planned with. The machine is a
folder, PostgreSQL is conftest.py's, FreeSWITCH answers from files."""
from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import pytest

LIVE = Path(__file__).resolve().parent.parent / "live"
VERSION = "FreeSWITCH Version 1.11.1-release+git~20260526T204126Z~c2c59645f6~64bit (git c2c5964 2026-05-26 20:41:26Z 64bit)\n"
TRUNK, PROBE = "0b7c1a52-0000-4000-8000-00000000c0de", "0b7c1a52-0000-4000-8000-00000000c0df"
MODULES = ("mod_sofia.so", "mod_opus.so")


def gateway(uid: str, ping: str = "") -> str:
    return f'<gateway name="{uid}"><param name="password" value="canary-trunk"/>{f"<param name={chr(34)}ping{chr(34)} value={chr(34)}{ping}{chr(34)}/>" if ping else ""}</gateway>'


class Machine:
    def __init__(self, tmp: Path, db):
        self.tmp, self.db, self.root, self.fs = tmp, db, tmp / "engine", tmp / "fs"
        for name, text in {"etc/os-release": 'PRETTY_NAME="Debian GNU/Linux 12"\nVERSION_ID="12"\n', "proc/77/cmdline": "/usr/bin/freeswitch\0-u\0www-data\0-nonat\0",
                           "etc/freeswitch/vars.xml": '<X-PRE-PROCESS cmd="set" data="external_sip_ip=autonat:203.0.113.9" />\n',
                           **{f"usr/lib/freeswitch/mod/{m}": "" for m in MODULES}}.items():
            p = self.root / name
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(text)
        self.fs.mkdir()
        self.say(**{"version": VERSION, "status": "UP 0 years, 3 days\n", "show channels count": "\n0 total.\n", "global_getvar xml_disable_dtd": "true",
                    "sofia status": "  internal\tprofile\tsip:x\tRUNNING (2)\n  htc\tprofile\tsip:y\tRUNNING (0)\n  htc::g\tgateway\tsip:z\tNOREG\n",
                    "sofia status profile internal": "Ext-SIP-IP  \t203.0.113.9\n", "sofia status profile htc": "Ext-SIP-IP  \t203.0.113.9\n",
                    "show modules": "".join(f"api,x,mod_x,/usr/lib/freeswitch/mod/{m}\n" for m in MODULES)})
        self.phones("udp", "udp")
        self.trunks(gateway(TRUNK))
        self.log = tmp / "freeswitch.log"
        self.log.write_text("2099-01-01 10:00:00.1 99% [ERR] sofia.c:7 canceled 5550100\n")
        self.bin = tmp / "bin"
        self.bin.mkdir()
        for name, body in {
            "runuser": 'while [ "$1" != -- ]; do shift; done; shift; exec "$@"', "hostname": "echo fusionpbx-a", "free": "echo 'Mem: 4000 1 1 1 1 3000'",
            "df": "printf 'x\\nx 1 1 9000 1 /\\n'", "dpkg": '[ "$1" = --print-architecture ] && echo amd64; exit 0', "pgrep": "echo 77", "ps": "echo 100000",
            "systemctl": 'case $1 in show) echo "2026-12-20 10:00:00 UTC";; cat) echo "ExecStart=/usr/bin/freeswitch";; is-active) echo active;; esac',
            "fs_cli": f'cat "{self.fs}/$2" 2> /dev/null || echo "-ERR no reply"',
        }.items():
            (self.bin / name).write_text("#!/bin/bash\n" + body + "\n")
            (self.bin / name).chmod(0o755)
        self.pack(*MODULES)
        db("delete from v_gateways")
        db("alter table v_dialplans add column dialplan_enabled boolean default true")

    def say(self, **answers: str) -> None:
        for k, v in answers.items():
            (self.fs / k).write_text(v)

    def phones(self, *protos: str) -> None:
        self.say(**{"show registrations as json": json.dumps({"row_count": len(protos), "rows": [
            {"reg_user": str(101 + i), "realm": "church.example", "network_proto": p} for i, p in enumerate(protos)]}),
            "sofia xmlstatus profile internal reg": "".join(f"<registration><contact>sip:x@192.168.1.5</contact><network-ip>203.0.113.7</network-ip></registration>" for _ in protos)})

    def trunks(self, *gateways: str) -> None:
        self.say(**{"xml_locate configuration configuration name sofia.conf": '<profile name="htc"><gateways>' + "".join(gateways) + "</gateways></profile>"})

    def pack(self, *modules: str) -> None:
        d = self.tmp / "pack/usr/lib/freeswitch/mod"
        subprocess.run(["rm", "-rf", str(self.tmp / "pack")], check=True)
        d.mkdir(parents=True)
        for m in modules:
            (d / m).write_text("")
        subprocess.run(["tar", "-C", str(self.tmp / "pack"), "-czf", str(self.tmp / "switch.tar.gz"), "usr"], check=True)

    def run(self, script: str, *args: str) -> tuple[int, str]:
        r = subprocess.run(["bash", str(LIVE / script), *args], capture_output=True, text=True, timeout=60, env={
            **os.environ, **self.db.env, "PATH": f"{self.bin}:{os.environ['PATH']}", "SWITCH_ROOT": str(self.root), "SWITCH_LOG": str(self.log)})
        assert "canary" not in r.stdout + r.stderr, "a trunk's password was printed"
        return r.returncode, r.stdout + r.stderr

    def pre(self) -> tuple[int, str]:
        return self.run("switch-precheck.sh", str(self.tmp / "switch.tar.gz"))


@pytest.fixture
def m(tmp_path, db):
    return Machine(tmp_path, db)


def test_an_engine_like_the_rehearsed_one_passes(m):
    code, out = m.pre()
    assert code == 0 and "ok    nothing here differs from what was rehearsed" in out and "STOP" not in out and "LOOK" not in out, out
    assert "autonat:<address>" in out and "203.0.113" not in out and "phones registered, by transport: {'udp': 2}" in out and "2 of 2" in out and "none is pinged" in out


def test_phones_on_tcp_or_tls_are_said_and_do_not_stop_it(m):
    m.phones("udp", "tcp", "tls")
    code, out = m.pre()
    assert code == 0 and "LOOK: 2 phone(s) on TCP or TLS" in out and "do not ring until they connect again by themselves" in out, out


def test_everything_that_was_not_rehearsed_stops_it(m):
    def stops(want: str) -> None:
        code, out = m.pre()
        assert code == 1 and any(ln.startswith("STOP: ") and want in ln for ln in out.splitlines()) and "nothing here differs" not in out, (want, out)
    line = m.root / "proc/77/cmdline"
    keep = line.read_text()
    line.write_text("/usr/bin/freeswitch\0-u\0www-data\0")
    stops("without -nonat")
    line.write_text(keep)
    for name, text, want in [
        ("version", "FreeSWITCH Version 1.10.12-release\n", "not the 1.11.1 build"), ("global_getvar xml_disable_dtd", "-ERR no reply", "DTDs are not off"),
        ("global_getvar rtp_auto_adjustment_wait_for_advertised_ms", "3000", "rtp_auto_adjustment_wait_for_advertised_ms=3000"),
        ("global_getvar rtp_secure_media_inbound", "false", "rtp_secure_media_inbound=false"),
        ("show registrations as json", "[ERROR] fs_cli.c", "registrations could not be read"),
        ("xml_locate configuration configuration name sofia.conf", "-ERR", "trunks could not be read"),
        ("show modules", "api,x,mod_x,/usr/lib/freeswitch/mod/mod_bcg729.so\n", "not in the package: mod_bcg729.so"),
    ]:
        f = m.fs / name
        before = f.read_text() if f.exists() else None
        f.write_text(text)
        stops(want)
        f.unlink() if before is None else f.write_text(before)
    vars_ = m.root / "etc/freeswitch/vars.xml"
    keep = vars_.read_text()
    vars_.write_text(keep.replace("autonat:203.0.113.9", "stun:stun.example"))
    stops("STUN")
    vars_.write_text(keep)
    (m.root / "usr/lib/freeswitch/mod/mod_own.so").write_text("")
    stops("module files here that the package does not have (somebody added them): mod_own.so")
    (m.root / "usr/lib/freeswitch/mod/mod_own.so").unlink()
    m.db("update v_sip_profile_settings set sip_profile_setting_value = 'true' where sip_profile_setting_name = 'enable-chat'")
    stops("text messages or DTDs are not off")


def test_a_pinged_trunk_stops_it_and_a_probe_does_not(m):
    m.trunks(gateway(TRUNK, "30"))
    code, out = m.pre()
    assert code == 1 and f"STOP: trunk {TRUNK} is pinged" in out and "911 included" in out, out
    m.trunks(gateway(TRUNK), gateway(PROBE, "30"))
    m.db("insert into v_gateways (gateway_uuid, gateway, ping, enabled, description) values (%s, 'htc-probe', 30, true, 'PhotonVox probe: only asks')", (PROBE,))
    code, out = m.pre()
    assert code == 0 and f"{PROBE} is a probe" in out, out
    m.db("insert into v_dialplans (dialplan_uuid, dialplan_name, dialplan_xml) values (gen_random_uuid(), 'x', %s)", (f"sofia/gateway/{PROBE}/1",))
    assert m.pre()[0] == 1


def test_the_state_after_is_compared_with_the_one_before(m):
    d = m.tmp / "changes"
    code, out = m.run("switch-aftercheck.sh", "1.11.1", str(d))
    assert code == 0 and "as the state before" in out and d.stat().st_mode & 0o077 == 0 and (d / "before.phones").read_text() == "101@church.example udp\n102@church.example udp\n"
    m.say(version=VERSION.replace("1.11.1", "1.11.5"))
    code, out = m.run("switch-aftercheck.sh", "1.11.5", str(d))
    assert code == 0 and out.count(": as before") == 3 and "[ERR] sofia.c:N canceled N" in out and "5550100" not in out, out
    assert m.run("switch-aftercheck.sh", "1.11.1", str(d))[0] == 1                            # another version than expected
    m.phones("udp")
    m.say(**{"sofia status": "  internal\tprofile\tsip:x\tRUNNING (1)\n"})
    code, out = m.run("switch-aftercheck.sh", "1.11.5", str(d))
    assert code == 1 and "LOOK  phones: changed" in out and "< 102@church.example udp" in out and "LOOK  trunks: changed" in out and "< htc profile RUNNING" in out, out
