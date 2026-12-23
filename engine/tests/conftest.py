"""Fixtures for engine/tests: a throwaway PostgreSQL holding the FusionPBX 5.5.12 tables the A1 scripts touch (columns as FusionPBX's
app_config.php defines them; seeded with staging's internal profile as SPIKES §2e read it), and a fake engine: the scripts' ssh and scp run
here, with the engine's /etc, /var/cache, /root, /opt, /usr/sbin/policy-rc.d and vox-gateway's /run and /var/lib folders moved under
tmp_path and its tools played by fake_engine.py. Nothing reaches a host. `gw_engine` is the same fake without the database (vox-gateway's
installer reads none).
"""
from __future__ import annotations

import glob
import json
import os
import random
import shutil
import subprocess
import sys
import tempfile
import uuid
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent

# FusionPBX 5.5.12's internal profile (app/switch/resources/conf/sip_profiles/internal.xml.noload) as the install wrote it, with spike 2a's
# two changes on staging (SPIKES §2a, §2e): wss-binding :7443 switched on, and apply-candidate-acl rfc1918.auto added. name|value|enabled
INTERNAL = """rtp-digit-delay|40|f
media-option|resume-media-on-hold|f
media-option|bypass-media-after-att-xfer|f
user-agent-string|FreeSWITCH|t
debug|0|t
shutdown-on-fail|true|f
sip-trace|no|t
sip-capture|no|t
presence-proto-lookup|true|f
liberal-dtmf|true|f
watchdog-enabled|no|t
watchdog-step-timeout|30000|t
watchdog-event-timeout|30000|t
log-auth-failures|false|t
forward-unsolicited-mwi-notify|false|t
context|public|t
rfc2833-pt|101|t
enable-rfc-5626|true|f
sip-port|5060|t
dialplan|XML|t
dtmf-duration|2000|t
inbound-codec-prefs|$${global_codec_prefs}|t
outbound-codec-prefs|$${global_codec_prefs}|t
rtp-timer-name|soft|t
rtp-ip|$${local_ip_v4}|t
sip-ip|$${local_ip_v4}|t
hold-music|$${hold_music}|t
apply-nat-acl|nat.auto|t
cid-in-1xx|false|f
enable-timer|false|t
apply-inbound-acl|providers|t
local-network-acl|localnet.auto|t
apply-register-acl|providers|f
dtmf-type|rfc2833|t
record-path|$${recordings_dir}|t
record-template|${domain_name}/archive/${strftime(%Y)}/${strftime(%b)}/${strftime(%d)}/${uuid}.${record_ext}|t
manage-presence|true|t
presence-probe-on-register|true|t
manage-shared-appearance|true|t
dbname|share_presence|f
presence-hosts|$${domain},$${local_ip_v4}|t
presence-privacy|$${presence_privacy}|t
multiple-registrations|contact|f
inbound-codec-negotiation|generous|t
all-reg-options-ping|true|t
nat-options-ping|true|t
sip-options-respond-503-on-busy|true|t
sip-messages-respond-200-ok|true|t
sip-subscribe-respond-200-ok|true|t
tls|$${internal_ssl_enable}|t
tls-only|false|t
tls-bind-params|transport=tls|t
tls-sip-port|5061|t
tls-cert-dir|$${internal_ssl_dir}|t
tls-passphrase||t
tls-verify-date|false|t
tls-verify-policy|none|t
tls-verify-depth|2|t
tls-verify-in-subjects||t
tls-version|$${sip_tls_version}|t
tls-ciphers|$${sip_tls_ciphers}|f
accept-blind-reg|true|f
accept-blind-auth|true|f
nonce-ttl|60|t
auth-calls|true|t
auth-subscriptions|true|t
inbound-reg-force-matching-username|true|t
auth-all-packets|false|t
ext-rtp-ip|$${external_rtp_ip}|t
ext-sip-ip|$${external_sip_ip}|t
media_timeout|300|t
media_hold_timeout|1800|t
vad|in|t
vad|out|f
vad|both|t
ws-binding|:5066|f
wss-binding|:7443|t
NDLB-force-rport|safe|t
challenge-realm|auto_to|t
auto-rtp-bugs|~|f
timer-T4|4000|t
auto-invite-100|false|t
track-calls|false|t
apply-candidate-acl|rfc1918.auto|t"""

PROFILES = {   # name -> (sip-port, sip-ip, extra settings): the other three FusionPBX profiles, enough to be there
    "external": ("5080", "$${local_ip_v4}", [("apply-inbound-acl", "providers"), ("auth-calls", "true")]),
    "internal-ipv6": ("5060", "$${local_ip_v6}", [("apply-inbound-acl", "providers")]),
    "external-ipv6": ("5080", "$${local_ip_v6}", [("apply-inbound-acl", "providers")]),
}
SCHEMA = """
create table v_sip_profiles (sip_profile_uuid uuid primary key, sip_profile_name text, sip_profile_hostname text, sip_profile_enabled boolean,
  sip_profile_description text, insert_date timestamptz, insert_user uuid, update_date timestamptz, update_user uuid);
create table v_sip_profile_settings (sip_profile_setting_uuid uuid primary key, sip_profile_uuid uuid, sip_profile_setting_name text,
  sip_profile_setting_value text, sip_profile_setting_enabled boolean, sip_profile_setting_description text, insert_date timestamptz,
  insert_user uuid, update_date timestamptz, update_user uuid);
create table v_sip_profile_domains (sip_profile_domain_uuid uuid primary key, sip_profile_uuid uuid, sip_profile_domain_name text,
  sip_profile_domain_alias text, sip_profile_domain_parse text, insert_date timestamptz, insert_user uuid, update_date timestamptz, update_user uuid);
create table v_sofia_global_settings (sofia_global_setting_uuid uuid primary key, global_setting_name text, global_setting_value text,
  global_setting_enabled boolean, global_setting_description text);
create table v_vars (var_uuid uuid primary key, var_category text, var_name text, var_value text, var_command text, var_hostname text,
  var_enabled boolean, var_order numeric, var_description text, insert_date timestamptz, insert_user uuid, update_date timestamptz, update_user uuid);
create table v_access_controls (access_control_uuid uuid primary key, access_control_name text, access_control_default text,
  access_control_description text, insert_date timestamptz, insert_user uuid, update_date timestamptz, update_user uuid);
create table v_access_control_nodes (access_control_node_uuid uuid primary key, access_control_uuid uuid, node_type text, node_cidr text,
  node_description text, insert_date timestamptz, insert_user uuid, update_date timestamptz, update_user uuid);
create table v_modules (module_uuid uuid primary key, module_label text, module_name text, module_category text, module_order numeric,
  module_enabled boolean, module_default_enabled boolean, module_description text, insert_date timestamptz, insert_user uuid,
  update_date timestamptz, update_user uuid);
create table v_gateways (gateway_uuid uuid primary key, domain_uuid uuid, gateway text, proxy text, username text, password text, distinct_to boolean,
  register boolean, expire_seconds numeric, retry_seconds numeric, ping numeric, ping_min numeric, ping_max numeric, contact_in_ping boolean,
  caller_id_in_from boolean, supress_cng boolean, sip_cid_type text, channels numeric, context text, profile text, enabled boolean, description text,
  insert_date timestamptz, insert_user uuid, update_date timestamptz, update_user uuid);
create table v_fax (fax_uuid uuid primary key, domain_uuid uuid, fax_extension text);
create table v_dialplans (dialplan_uuid uuid primary key, domain_uuid uuid, dialplan_context text, dialplan_name text, dialplan_xml text);
create table v_dialplan_details (dialplan_detail_uuid uuid primary key, domain_uuid uuid, dialplan_uuid uuid, dialplan_detail_type text,
  dialplan_detail_data text);
create table v_domains (domain_uuid uuid primary key, domain_name text, domain_enabled boolean);
create table v_extensions (extension_uuid uuid primary key, domain_uuid uuid, extension text, password text, user_context text,
  number_alias text, follow_me_uuid uuid);
create table v_extension_users (extension_user_uuid uuid primary key, domain_uuid uuid, extension_uuid uuid, user_uuid uuid);
create table v_extension_settings (extension_setting_uuid uuid primary key, domain_uuid uuid, extension_uuid uuid, extension_setting_type text,
  extension_setting_name text, extension_setting_value text, extension_setting_enabled boolean);
create table v_follow_me (follow_me_uuid uuid primary key, domain_uuid uuid, follow_me_enabled text);
create table v_follow_me_destinations (follow_me_destination_uuid uuid primary key, domain_uuid uuid, follow_me_uuid uuid, follow_me_destination text);
create table v_ring_group_destinations (ring_group_destination_uuid uuid primary key, domain_uuid uuid, ring_group_uuid uuid, destination_number text);
create table v_voicemails (voicemail_uuid uuid primary key, domain_uuid uuid, voicemail_id text, voicemail_password text);
create table v_voicemail_options (voicemail_option_uuid uuid primary key, domain_uuid uuid, voicemail_uuid uuid, voicemail_option_digits text);
create table v_voicemail_messages (voicemail_message_uuid uuid primary key, domain_uuid uuid, voicemail_uuid uuid, caller_id_number text);
create table v_voicemail_destinations (voicemail_destination_uuid uuid primary key, domain_uuid uuid, voicemail_uuid uuid, voicemail_uuid_copy uuid);
create table v_voicemail_greetings (voicemail_greeting_uuid uuid primary key, domain_uuid uuid, voicemail_id text, greeting_id numeric);
create table v_xml_cdr (xml_cdr_uuid uuid primary key, domain_uuid uuid, extension_uuid uuid, caller_id_number text);
create table v_xml_cdr_extensions (xml_cdr_extension_uuid uuid primary key, xml_cdr_uuid uuid, extension_uuid uuid);
create table v_call_block (call_block_uuid uuid primary key, domain_uuid uuid, extension_uuid uuid, call_block_number text);
create view v_extension_view as select extension_uuid, extension from v_extensions;
"""
# What hangs off each seeded extension, in FusionPBX 5.5's tables: what its extension delete removes with the extension (users, settings,
# follow me, ring group destinations, the voicemail box and its rows) and what it leaves (call records, call blocks).
DEPENDENTS = ("v_extension_users", "v_extension_settings", "v_follow_me", "v_follow_me_destinations", "v_ring_group_destinations",
              "v_voicemails", "v_voicemail_options", "v_voicemail_messages", "v_voicemail_destinations", "v_voicemail_greetings")
KEPT = ("v_xml_cdr", "v_xml_cdr_extensions", "v_call_block")
GATEWAY = "895b6ff4-0000-4000-8000-000000000001"
SPIKE_DOMAIN, OTHER_DOMAIN = "5b1d0000-0000-4000-8000-000000000001", "5b1d0000-0000-4000-8000-000000000002"


def _seed(c) -> None:
    c.execute(SCHEMA)
    internal = str(uuid.uuid4())
    c.execute("insert into v_sip_profiles values (%s, 'internal', null, true, 'The Internal profile', now())", (internal,))
    for line in INTERNAL.splitlines():
        n, v, e = line.split("|")
        c.execute("insert into v_sip_profile_settings (sip_profile_setting_uuid, sip_profile_uuid, sip_profile_setting_name, "
                  "sip_profile_setting_value, sip_profile_setting_enabled) values (gen_random_uuid(), %s, %s, %s, %s)",
                  (internal, n, None if v == "~" else v, e == "t"))
    c.execute("insert into v_sip_profile_domains values (gen_random_uuid(), %s, 'all', 'false', 'false', now())", (internal,))
    for name, (port, ip, extra) in PROFILES.items():
        p = str(uuid.uuid4())
        c.execute("insert into v_sip_profiles values (%s, %s, null, true, '', now())", (p, name))
        for n, v in [("sip-port", port), ("sip-ip", ip)] + extra:
            c.execute("insert into v_sip_profile_settings (sip_profile_setting_uuid, sip_profile_uuid, sip_profile_setting_name, "
                      "sip_profile_setting_value, sip_profile_setting_enabled) values (gen_random_uuid(), %s, %s, %s, true)", (p, n, v))
    c.execute("insert into v_sofia_global_settings values (gen_random_uuid(), 'log-level', '0', true, '')")
    for n in ("disable_system_api_commands", "disable_system_app_commands"):
        c.execute("insert into v_vars (var_uuid, var_category, var_name, var_value, var_command, var_enabled) "
                  "values (gen_random_uuid(), 'Security', %s, 'true', 'set', true)", (n,))
    for name, nodes in (("rfc1918", ["10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"]), ("providers", ["10.10.0.80/32"])):
        a = str(uuid.uuid4())
        c.execute("insert into v_access_controls values (%s, %s, 'deny', '', now())", (a, name))
        for cidr in nodes:
            c.execute("insert into v_access_control_nodes values (gen_random_uuid(), %s, 'allow', %s, '', now())", (a, cidr))
    c.execute("insert into v_modules values (gen_random_uuid(), 'Opus', 'mod_opus', 'Codecs', 400, false, false, 'OPUS', now())")
    c.execute("insert into v_modules values (gen_random_uuid(), 'G.723.1', 'mod_g723_1', 'Codecs', 400, true, true, '', now())")
    c.execute("insert into v_gateways values (%s, null, 'sipp-upstream', '10.10.0.80:5070')", (GATEWAY,))
    c.execute("insert into v_domains values (%s, 'spike.vox.test', true), (%s, 'adapter.vox.test', true)", (SPIKE_DOMAIN, OTHER_DOMAIN))
    for dom, ext in [(SPIKE_DOMAIN, e) for e in list(range(9001, 9012)) + [1001]] + [(OTHER_DOMAIN, 9001)]:
        x, fm, vm, cdr = (str(uuid.uuid4()) for _ in range(4))
        c.execute("insert into v_extensions values (%s, %s, %s, %s, 'ctx', null, %s)", (x, dom, str(ext), f"canary-sip-{ext}", fm))
        c.execute("insert into v_extension_users values (gen_random_uuid(), %s, %s, gen_random_uuid())", (dom, x))
        c.execute("insert into v_extension_settings values (gen_random_uuid(), %s, %s, 'var', 'record_pin', %s, true), "
                  "(gen_random_uuid(), %s, %s, 'var', 'hold_music', 'local_stream://default', true)", (dom, x, f"canary-setting-{ext}", dom, x))
        c.execute("insert into v_follow_me values (%s, %s, 'false')", (fm, dom))
        c.execute("insert into v_follow_me_destinations values (gen_random_uuid(), %s, %s, '5551234')", (dom, fm))
        c.execute("insert into v_ring_group_destinations values (gen_random_uuid(), %s, gen_random_uuid(), %s)", (dom, str(ext)))
        c.execute("insert into v_voicemails values (%s, %s, %s, %s)", (vm, dom, str(ext), f"canary-pin-{ext}"))
        c.execute("insert into v_voicemail_options values (gen_random_uuid(), %s, %s, '1')", (dom, vm))
        c.execute("insert into v_voicemail_messages values (gen_random_uuid(), %s, %s, '2155550100')", (dom, vm))
        c.execute("insert into v_voicemail_destinations values (gen_random_uuid(), %s, %s, gen_random_uuid())", (dom, vm))
        c.execute("insert into v_voicemail_greetings values (gen_random_uuid(), %s, %s, 1)", (dom, str(ext)))
        c.execute("insert into v_xml_cdr values (%s, %s, %s, '2155550100')", (cdr, dom, x))
        c.execute("insert into v_xml_cdr_extensions values (gen_random_uuid(), %s, %s)", (cdr, x))
        c.execute("insert into v_call_block values (gen_random_uuid(), %s, %s, '2155550199')", (dom, x))
    # Box 1001 copies its messages to the spike's box 9001: FusionPBX's box delete removes that row too (voicemail_uuid_copy).
    c.execute("insert into v_voicemail_destinations select gen_random_uuid(), a.domain_uuid, a.voicemail_uuid, b.voicemail_uuid "
              "from v_voicemails a join v_voicemails b using (domain_uuid) where a.domain_uuid = %s and a.voicemail_id = '1001' "
              "and b.voicemail_id = '9001'", (SPIKE_DOMAIN,))


@pytest.fixture(scope="session")
def pg_cluster():
    bindir = next((d for d in sorted(glob.glob("/usr/lib/postgresql/*/bin"), reverse=True) if os.path.exists(f"{d}/initdb")), None)
    if bindir is None:
        pytest.skip("no PostgreSQL server here (initdb): the SQL tests need one; the runner has PostgreSQL 15")
    base = tempfile.mkdtemp(prefix="vpg-")
    data = f"{base}/data"
    env = {**os.environ, "PGHOST": base, "PGPORT": "5432", "PGUSER": "pg"}
    subprocess.run([f"{bindir}/initdb", "-D", data, "-U", "pg", "--auth=trust", "-E", "SQL_ASCII", "--locale=C"], check=True,
                   capture_output=True)
    subprocess.run([f"{bindir}/pg_ctl", "-D", data, "-l", f"{base}/log", "-w", "-o",
                    f"-k {base} -p 5432 -c listen_addresses='' -c fsync=off -c synchronous_commit=off", "start"], check=True,
                   capture_output=True)
    import psycopg
    with psycopg.connect(host=base, port=5432, user="pg", dbname="postgres", autocommit=True) as c:
        c.execute("create database fpbx_template")
    with psycopg.connect(host=base, port=5432, user="pg", dbname="fpbx_template") as c:
        _seed(c)
    # Every engine has these two since 2026-12-22 (docs/ENGINE-CHAT-OFF.md): the rows are the kit's own SQL.
    for f in ("chat_off.sql", "dtd_row.sql"):
        subprocess.run(["psql", "-d", "fpbx_template", "-qtAX", "-v", "ON_ERROR_STOP=1", "-f", str(REPO / "engine/live/chat-off" / f)],
                       env=env, check=True, capture_output=True)
    yield {"env": {"PGHOST": base, "PGPORT": "5432", "PGUSER": "pg"}, "host": base}
    subprocess.run([f"{bindir}/pg_ctl", "-D", data, "-m", "immediate", "stop"], capture_output=True)
    shutil.rmtree(base, ignore_errors=True)


@pytest.fixture
def db(pg_cluster):
    """A fresh `fusionpbx` database for each test; returns a function running one SQL statement and returning its rows."""
    import psycopg
    with psycopg.connect(host=pg_cluster["host"], port=5432, user="pg", dbname="postgres", autocommit=True) as c:
        c.execute("drop database if exists fusionpbx")
        c.execute("create database fusionpbx template fpbx_template")

    def q(sql: str, params=None):
        with psycopg.connect(host=pg_cluster["host"], port=5432, user="pg", dbname="fusionpbx", autocommit=True, client_encoding="utf8") as c:
            cur = c.execute(sql, params)
            return cur.fetchall() if cur.description else []
    q.env = pg_cluster["env"]
    return q


RULES_V4 = [
    "*filter", ":INPUT DROP [0:0]", ":FORWARD DROP [0:0]", ":OUTPUT ACCEPT [0:0]", ":sip-auth-fail - [0:0]", ":sip-auth-ip - [0:0]",
    "-A INPUT -s 10.10.0.80/32 -p tcp -m multiport --dports 5432,8780 -m comment --comment \"PhotonVox from LXC 800\" -j ACCEPT",
    "-A INPUT -s 10.2.1.5/32 -i wg-mgmt -p tcp -m multiport --dports 5432,8780 -m comment --comment \"production demo over mgmtnet\" -j ACCEPT",
    "-A INPUT -j sip-auth-ip", "-A INPUT -j sip-auth-fail", "-A INPUT -i lo -j ACCEPT",
    "-A INPUT -m state --state RELATED,ESTABLISHED -j ACCEPT",
    "-A INPUT -p udp -m udp --dport 5060:5091 -m string --string \"friendly-scanner\" --algo bm --icase -j DROP",
    "-A INPUT -p tcp -m tcp --dport 22 -j ACCEPT", "-A INPUT -p tcp -m tcp --dport 80 -j ACCEPT", "-A INPUT -p tcp -m tcp --dport 443 -j ACCEPT",
    "-A INPUT -p tcp -m tcp --dport 7443 -j ACCEPT", "-A INPUT -p tcp -m tcp --dport 5060:5091 -j ACCEPT",
    "-A INPUT -p udp -m udp --dport 5060:5091 -j ACCEPT", "-A INPUT -p udp -m udp --dport 16384:32768 -j ACCEPT",
    "-A INPUT -p icmp -m icmp --icmp-type 8 -j ACCEPT", "-A INPUT -p udp -m udp --dport 1194 -j ACCEPT", "COMMIT",
]
MODULES = """<configuration name="modules.conf" description="Modules">
\t<modules>

\t\t<!-- Codecs -->
\t\t<load module="mod_g723_1"/>
\t\t<!-- <load module="mod_opus"/> -->

\t</modules>
</configuration>
"""
SH = "#!/bin/bash\n"


class Engine:
    """The fake engine: run(script, *args) runs a repository script as the lead would, with ssh landing here."""

    def __init__(self, tmp: Path, db=None):
        self.tmp, self.db = tmp, db
        # The engine's address as the scripts see it: a loopback address of its own (all of 127/8 is this machine), so the runner-side
        # probe of 8782 in staging-check.sh reaches nothing here, and test runs side by side never answer each other's probes.
        rnd = random.Random(str(tmp))
        self.host = f"127.{rnd.randint(1, 254)}.{rnd.randint(1, 254)}.{rnd.randint(2, 254)}"
        self.root, self.home = tmp / "engine", tmp / "home"
        self.state_file, self.log_file = tmp / "state.json", tmp / "calls.log"
        for d in ("etc/iptables", "etc/freeswitch/autoload_configs", "var/cache/fusionpbx", "root", "usr/sbin", "etc/coturn", "opt",
                  "etc/systemd/system", "run", "var/lib"):
            (self.root / d).mkdir(parents=True)
        self.home.mkdir()
        (self.root / "etc/iptables/rules.v4").write_text("\n".join(RULES_V4) + "\n")
        (self.root / "etc/freeswitch/autoload_configs/modules.conf.xml").write_text(MODULES)
        (self.root / "etc/freeswitch/autoload_configs/switch.conf.xml").write_text(
            '<configuration name="switch.conf">\n  <settings>\n    <!-- <param name="rtp-start-port" value="16384"/> -->\n  </settings>\n'
            '</configuration>\n')
        # FusionPBX's cached sofia.conf from before (no apps profile in it): a start that reads it fails, as a stale copy did in SPIKES §2a.
        (self.root / "var/cache/fusionpbx/vox-staging.configuration.sofia.conf").write_text("<document>stale</document>\n")
        live = ["-A INPUT -j sip-auth-ip", "-A INPUT -j sip-auth-fail"] + [r for r in RULES_V4 if r.startswith("-A INPUT ")]
        base = {
            "internal": {"sip": ["10.10.0.60", 5060], "ws": None, "wss": "10.10.0.60:7443", "codecs_in": "G722,PCMU,PCMA,OPUS",
                         "codecs_out": "G722,PCMU,PCMA,OPUS", "regs": 22},
            "external": {"sip": ["10.10.0.60", 5080], "ws": None, "wss": None, "codecs_in": "G722,PCMU,PCMA", "codecs_out": "G722,PCMU,PCMA",
                         "regs": 0},
        }
        self.write_state({
            "hostname": "vox-staging", "base_profiles": base, "running": json.loads(json.dumps(base)), "calls": 2, "opus": False,
            "dtd": "true", "rtp_ip": "10.10.0.60", "ext_rtp_ip": "10.10.0.60", "gateways": [GATEWAY],
            "services": {"freeswitch": "active", "coturn": "inactive"},
            "iptables": {"INPUT": live, "sip-auth-fail": [], "sip-auth-ip": []},
            "jails": {"fusionpbx": {"banned": ["198.51.100.7"], "ignoreself": True, "ignoreip": []},
                      "sshd": {"banned": [], "ignoreself": False, "ignoreip": ["127.0.0.1/8", "::1"]}},
            "extra_listeners": [["tcp", "LISTEN", "0.0.0.0:22", "sshd"], ["tcp", "LISTEN", "10.10.0.60:5432", "postgres"],
                                ["tcp", "LISTEN", "10.10.0.60:8780", "python3"], ["tcp", "LISTEN", "127.0.0.1:8021", "freeswitch"]],
        })
        self.bin, self.rbin = tmp / "bin", tmp / "rbin"
        self.bin.mkdir()
        self.rbin.mkdir()
        self._tool(self.bin / "ssh", SH + r'''cmd="${@: -1}"
rw() { sed -e "s#/etc/#$FAKE_ROOT/etc/#g" -e "s#/var/cache/#$FAKE_ROOT/var/cache/#g" -e "s#/root/#$FAKE_ROOT/root/#g" \
          -e "s#/usr/sbin/policy-rc.d#$FAKE_ROOT/usr/sbin/policy-rc.d#g" -e "s#/opt/#$FAKE_ROOT/opt/#g" \
          -e "s#/run/vox-gateway#$FAKE_ROOT/run/vox-gateway#g" -e "s#/var/lib/vox-gateway#$FAKE_ROOT/var/lib/vox-gateway#g"; }
cmd=$(printf '%s' "$cmd" | rw)
printf 'ssh %s\n' "${cmd//$'\n'/ \\n }" >> "$FAKE_LOG"
export PATH="$FAKE_RBIN:$PATH"
if [[ $cmd == "bash -s"* ]]; then rw | bash -c "$cmd"; else bash -c "$cmd"; fi
''')
        # scp [-q] [-i key] [-o opt] <file> <user@host>:<path>: the copy lands under the fake root (fake_engine.scp).
        self._tool(self.bin / "scp", f"#!{sys.executable}\nimport sys\nsys.path.insert(0, {str(HERE)!r})\nimport fake_engine\n"
                                     f"fake_engine.main('scp')\n")
        for name in ("fs_cli", "ss", "systemctl", "iptables", "iptables-restore", "iptables-save", "nft", "fail2ban-client", "apt-get",
                     "apt-mark", "dpkg-query", "sleep"):
            self._tool(self.rbin / name, f"#!{sys.executable}\nimport sys\nsys.path.insert(0, {str(HERE)!r})\nimport fake_engine\n"
                                         f"fake_engine.main({name!r})\n")
        self._tool(self.rbin / "sudo", SH + '[ "$1" = -u ] && shift 2\nexec "$@"\n')
        for name in ("chown", "timeout"):
            self._tool(self.rbin / name, SH + "exit 0\n")
        self.env = {**os.environ, **(db.env if db is not None else {}), "PATH": f"{self.bin}:{os.environ['PATH']}", "HOME": str(self.home),
                    "FAKE_ROOT": str(self.root), "FAKE_RBIN": str(self.rbin), "FAKE_STATE": str(self.state_file),
                    "FAKE_LOG": str(self.log_file), "STAGING": f"root@{self.host}", "KEY": str(tmp / "key"), "WAIT": "1",
                    "MEDIA_IP": "10.10.0.60", "STATE_DIR": str(tmp / "state-dir")}

    @staticmethod
    def _tool(path: Path, text: str) -> None:
        path.write_text(text)
        path.chmod(0o755)

    def state(self) -> dict:
        return json.loads(self.state_file.read_text())

    def write_state(self, s: dict) -> None:
        self.state_file.write_text(json.dumps(s, indent=1))

    def change(self, **kw) -> None:
        s = self.state()
        s.update(kw)
        self.write_state(s)

    def calls(self, tool: str | None = None) -> list[str]:
        lines = self.log_file.read_text().splitlines() if self.log_file.exists() else []
        return [ln for ln in lines if tool is None or ln.split(" ", 1)[0] == tool]

    def clear_log(self) -> None:
        self.log_file.write_text("")

    def run(self, script: str, *args: str, env: dict | None = None, timeout: int = 120) -> subprocess.CompletedProcess:
        return subprocess.run(["bash", str(REPO / script), *args], env={**self.env, **(env or {})}, capture_output=True, text=True,
                              timeout=timeout)


@pytest.fixture
def engine(tmp_path, db):
    return Engine(tmp_path, db)


@pytest.fixture
def gw_engine(tmp_path):
    """The fake engine without the database: for vox-gateway's installer, which reads none (runs where PostgreSQL's server is missing)."""
    return Engine(tmp_path)
