"""scripts/inventory/setup.sh and compare.sh (VOX-B-9, December audit 2026-12-22): the read-only record of what an engine has, and its
comparison. The machine is a folder and conftest.py's PostgreSQL; the real engine is never read by a test."""
from __future__ import annotations

import hashlib
import os
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent.parent
SETUP, COMPARE = REPO / "scripts/inventory/setup.sh", REPO / "scripts/inventory/compare.sh"
AGENT = "VOX_AGENT_SECRET=canary-agent\nVOX_AGENT_BIND=10.10.0.21:8781\n# a comment\nVOX_AGENT_OPERATIONS=status,live\nVOX_AGENT_DOMAINS=spike.vox.test,customer.example\n"
RULES = ["-P INPUT DROP", "-A INPUT -s 10.2.1.5/32 -p tcp --dport 8781 -j ACCEPT", "-A INPUT -i lo -j ACCEPT", "-A INPUT -d 203.0.113.9/32 -j DROP"]
STATUS = "  Name\t Type\tData\tState\n internal\tprofile\tsip:x\tRUNNING (3)\n htc\tprofile\tsip:y\tRUNNING (0)\n"


class Machine:
    def __init__(self, tmp: Path, db):
        self.tmp, self.root, self.bin = tmp, tmp / "engine", tmp / "bin"
        self.db = db
        for name, text in {
            "etc/debian_version": "12.15\n", "etc/vox-agent.env": AGENT, "etc/vox-gateway/credentials/turn-secret": "canary-turn\n",
            "etc/vox-gateway.env": "VOX_GATEWAY_PUBLIC_NAMES=gw.example.test:8443\n", "opt/vox-agent/vox_agent.py": 'VERSION = "0.6.0"  # x\n',
            "etc/turnserver.conf": "listening-ip=10.10.0.21\nexternal-ip=203.0.113.9/10.10.0.21\nno-cli\nstatic-auth-secret=canary-turn\nuser=x:canary-user\n",
            "etc/freeswitch/vars.xml": '<X-PRE-PROCESS cmd="set" data="xml_disable_dtd=true" />\n', "etc/default/freeswitch": 'DAEMON_OPTS="-nonat"\n',
            "etc/freeswitch/autoload_configs/modules.conf.xml": '<load module="mod_sofia"/>\n<!-- <load module="mod_verto"/> -->\n',
            "etc/freeswitch/directory/default/x.xml": "<user id=\"9\"/>\n", "etc/iptables/rules.v4": "x\n", "root/photon-changes/gate-rw.sh": "x\n",
            "etc/systemd/system/vox-agent.service.d/live.conf": "x\n", "etc/postgresql/18/main/pg_hba.conf": "# c\nhost all photon_ro 10.10.0.11/32 md5\n",
            "var/www/fusionpbx/core/software/resources/classes/software.php": "  return '5.5.12';\n",
        }.items():
            p = self.root / name
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(text)
        self.bin.mkdir()
        self.fake = {"iptables": "\n".join(RULES), "status": STATUS, "dtd": "true"}
        self.write()

    def write(self) -> None:
        for name, text in self.fake.items():
            (self.tmp / name).write_text(text)
        q = f'cat "{self.tmp}'
        for name, body in {
            "runuser": 'while [ "$1" != -- ]; do shift; done; shift; exec "$@"', "hostname": "echo fusionpbx", "dpkg-query": "printf 1.2.3",
            "systemctl": '[ "$1" = show ] && echo always || echo active', "nft": 'echo "table inet filter"',
            "iptables": f'case "$*" in "-S INPUT") {q}/iptables";; *) echo "-P X ACCEPT";; esac',
            "fs_cli": f'case "$2" in "sofia status") {q}/status";; version) echo "FreeSWITCH Version 1.11.1";; *disable_dtd) {q}/dtd";; esac',
            "ss": 'printf "tcp LISTEN 0 5 10.10.0.21:8781 0.0.0.0:* users:((\\"python3\\",pid=1,fd=2))\\nudp UNCONN 0 0 10.10.0.21:$((20000 + RANDOM % 9000)) 0.0.0.0:* users:((\\"freeswitch\\",pid=$RANDOM,fd=3))\\n"',
            "fail2ban-client": "printf 'Status\\n`- Jail list:\\tsshd, fusionpbx\\n'",
        }.items():
            (self.bin / name).write_text("#!/bin/bash\n" + body + "\n")
            (self.bin / name).chmod(0o755)

    def report(self, name: str) -> Path:
        self.write()
        r = subprocess.run(["bash", "-s"], stdin=SETUP.open(), capture_output=True, text=True, timeout=120,
                           env={**os.environ, **self.db.env, "PATH": f"{self.bin}:{os.environ['PATH']}", "SETUP_ROOT": str(self.root)})
        assert r.returncode == 0, r.stderr
        assert "canary" not in r.stdout + r.stderr and "203.0.113" not in r.stdout
        assert "customer.example" not in r.stdout and "Customer Church" not in r.stdout and "spike.vox.test" not in r.stdout       # the report goes into git, and customers' domains don't
        p = self.tmp / name
        p.write_text(r.stdout)
        return p


def compare(new: Path, old: Path) -> tuple[int, str]:
    r = subprocess.run(["bash", str(COMPARE), str(new), str(old)], capture_output=True, text=True, timeout=30)
    return r.returncode, r.stdout + r.stderr


@pytest.fixture
def machine(tmp_path, db):
    db("create table if not exists v_fax (fax_uuid uuid)")
    db("alter table v_destinations add column destination_type text") if db("select to_regclass('v_destinations') is not null")[0][0] else \
        db("create table v_destinations (destination_uuid uuid, destination_type text)")
    db("alter table v_dialplans add column dialplan_order numeric, add column dialplan_enabled boolean")
    db("insert into v_sip_profile_settings values (gen_random_uuid(), (select sip_profile_uuid from v_sip_profiles where sip_profile_name = 'internal'), 'ping-mean-interval', '60', true, '', now()), "
       "(gen_random_uuid(), (select sip_profile_uuid from v_sip_profiles where sip_profile_name = 'internal'), 'all-reg-options-ping', 'true', true, '', now())")
    db("insert into v_access_controls (access_control_uuid, access_control_name, access_control_default) values ('5b1d0000-0000-4000-8000-0000000000c1', 'photonvox-sites', 'deny')")
    db("insert into v_access_control_nodes (access_control_node_uuid, access_control_uuid, node_type, node_cidr, node_description) values "
       "(gen_random_uuid(), '5b1d0000-0000-4000-8000-0000000000c1', 'allow', '203.0.113.7/32', 'Customer Church')")
    return Machine(tmp_path, db)


def test_the_same_machine_gives_the_same_report_and_every_change_is_named(machine):
    first = machine.report("a")
    text = first.read_text()
    for want in ("version.fusionpbx: 5.5.12", "version.vox_agent: 0.6.0", "vox-agent.env.VOX_AGENT_SECRET: (set)", "vox-agent.env.VOX_AGENT_OPERATIONS: status,live",
                 "vox-agent.env.VOX_AGENT_DOMAINS: " + ",".join(hashlib.md5(d.encode()).hexdigest()[:8] for d in ("spike.vox.test", "customer.example")),
                 "coturn.conf.external-ip: <public>/10.10.0.21", "coturn.conf.no-cli: (present)", "coturn.conf.user: (set)", "vox-gateway.credential.turn-secret: ",
                 "profile.internal.enable-chat: false", "profile.internal.tls-passphrase: (set)", "freeswitch.xml_disable_dtd: true", "freeswitch.profile.htc: RUNNING",
                 "freeswitch.stock_default_user: none", "fax.servers: 0", "gateway.sipp-upstream: ", "firewall.input.004: -A INPUT -d <public>/32 -j DROP",
                 "listen.tcp_10.10.0.21:8781: python3", "fail2ban.sshd: jail", "access_list.photonvox-sites.<public>/32: allow ", "file./opt/vox-agent/vox_agent.py: "):
        assert want in text, (want, text)
    assert "profile.internal.ping-mean-interval: 60" in text and "profile.internal.all-reg-options-ping: true" in text                # no secret, though `pin` is in it
    assert "!not read" not in text and "freeswitch.module.mod_verto" not in text and text.splitlines()[-1].startswith("end: ")
    code, out = compare(machine.report("b"), first)                      # calls come and go (ss above answers another audio port each time)
    assert code == 0 and "the same: " in out, out
    # somebody works on the engine
    (machine.root / "etc/vox-agent.env").write_text(AGENT.replace("status,live", "status,live,backup"))
    machine.db("insert into v_sip_profile_settings values (gen_random_uuid(), (select sip_profile_uuid from v_sip_profiles where sip_profile_name = 'internal'), "
               "'apply-register-acl', 'providers', true, '', now())")
    machine.db("delete from v_vars where var_name = 'xml_disable_dtd'")
    machine.db("insert into v_fax values (gen_random_uuid())")
    machine.fake["iptables"] = "\n".join([RULES[0], "-A INPUT -p tcp --dport 22 -j ACCEPT", *RULES[1:]])
    code, out = compare(machine.report("c"), first)
    assert code == 1 and "5 differences" in out, out
    for want in ("vox-agent.env.VOX_AGENT_OPERATIONS: status,live  ->  status,live,backup", "profile.internal.apply-register-acl: providers",
                 "variable.xml_disable_dtd: true", "fax.servers: 0  ->  1", "firewall.input rule [-A INPUT -p tcp --dport 22 -j ACCEPT]: present"):
        assert want in out, (want, out)                                  # one rule more at the top is one difference, not one for each rule after it
    machine.fake["iptables"] = "\n".join([RULES[0], RULES[2], RULES[1], RULES[3]])
    (machine.root / "etc/vox-agent.env").write_text(AGENT)
    code, out = compare(machine.report("d"), first)
    assert code == 1 and "ORDER of the firewall's rules changed\n  firewall.input" in out, out


def test_what_could_not_be_read_is_never_the_same_nor_taken_away(machine):
    first = machine.report("a")
    machine.fake["status"], machine.fake["dtd"] = "[ERROR] fs_cli.c: Error Connecting\n", ""
    (machine.bin / "iptables").unlink()
    new = machine.report("b")
    assert "freeswitch.profile: !not read" in new.read_text() and "freeswitch.xml_disable_dtd: !not read" in new.read_text()
    code, out = compare(new, first)
    assert code == 1 and "NOT READ in the new report" in out and "TAKEN AWAY" not in out, out
    code, out = compare(new, new)                                        # not even against itself
    assert code == 1, out
    code, out = compare(first, new)
    assert code == 1 and "NOT READ in the saved report, read now" in out and "ADDED" not in out, out


def test_a_report_that_is_not_whole_gives_no_answer(machine, tmp_path):
    first = machine.report("a")
    lines = first.read_text().splitlines(keepends=True)
    cut, twice, other = tmp_path / "cut", tmp_path / "twice", tmp_path / "other"
    cut.write_text("".join(lines[:-5]))
    twice.write_text("".join([*lines[:-1], lines[1], f"end: {len(lines) - 1} lines\n"]))
    other.write_text("some other file\n")
    for bad, want in ((cut, "cut short"), (twice, "the same name twice"), (other, "not a report"), (tmp_path / "nowhere", "No such file")):
        for a, b in ((bad, first), (first, bad)):
            code, out = compare(a, b)
            assert code == 2 and want in out and "the same:" not in out, (want, out)


def test_it_only_reads(machine):
    """Every command that could change something is a fake that notes how it was called; the machine's files and tables are the same afterward."""
    def state() -> tuple:
        files = {str(p): (p.read_bytes(), p.stat().st_mtime_ns) for p in machine.root.rglob("*") if p.is_file()}
        tables = [t for (t,) in machine.db("select tablename from pg_tables where schemaname = 'public' order by 1")]
        return files, {t: machine.db(f"select count(*), coalesce(max(xmin::text::bigint), 0) from {t}") for t in tables}
    machine.write()
    before = state()
    calls = machine.tmp / "called"
    write = machine.write

    def noted() -> None:
        write()
        for p in machine.bin.iterdir():
            p.write_text(p.read_text().replace("#!/bin/bash\n", f'#!/bin/bash\necho "{p.name} $*" >> "{calls}"\n', 1))
    machine.write = noted
    machine.report("a")
    assert state() == before
    allowed = ("runuser -u postgres -- psql ", "hostname ", "dpkg-query -W ", "systemctl is-active ", "systemctl is-enabled ", "systemctl show freeswitch -p Restart ",
               "nft -s list tables ", "iptables -S ", "iptables -t nat -S ", "ss -H -lntup ", "fail2ban-client status ", "fs_cli -x sofia status ",
               "fs_cli -x version ", "fs_cli -x global_getvar xml_disable_dtd ")
    said = set(calls.read_text().splitlines())
    assert len(said) > 20 and not [c for c in said if not (c + " ").startswith(allowed)]
    assert "default_transaction_read_only=on" in SETUP.read_text()
