"""GATE A1a's proposal files for the live engine (docs/DEPLOY.md "Proposed for GATE A1a"; A1-PLAN §16; P12, 2026-12-12), run against the
fake engine (conftest.py) made to look like CT 600: its vox-agent's accept for 8781 from 10.2.1.5 on wg-mgmt instead of staging's anchors,
FreeSWITCH's media address 10.10.0.21 and a public address in front of it. These scripts run ON the engine (from /root/photon-changes), so
the tests run them here directly with the fake engine's tools first on PATH and its files named in the environment. Nothing reaches a host;
none of these files has run anywhere real.
"""
from __future__ import annotations

import json
import shutil
import stat
import subprocess
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent
sys.path.insert(0, str(REPO / "engine"))
import apps_profile as ap  # noqa: E402

MEDIA, PUBLIC = "10.10.0.21", "198.51.100.21"
AGENT_LINE = "-A INPUT -s 10.2.1.5/32 -i wg-mgmt -p tcp -m tcp --dport 8781 -j ACCEPT"
LIVE_LINES = [
    "-A INPUT -s 10.2.1.5/32 -i wg-mgmt -p tcp -m tcp --dport 8782 -m comment --comment photonvox-a1-gateway-admin -j ACCEPT",
    "-A INPUT -p tcp -m tcp --dport 8443 -m comment --comment photonvox-a1-devices -j ACCEPT",
    "-A INPUT -p tcp -m multiport --dports 3478,5349 -m comment --comment photonvox-a1-turn -j ACCEPT",
    "-A INPUT -p udp -m udp --dport 3478 -m comment --comment photonvox-a1-turn -j ACCEPT",
    f"-A INPUT -d {MEDIA}/32 -i lo -p udp -m udp --sport 49152:49407 ! --dport 16384:32768 -m comment --comment photonvox-a1-turn-relay -j DROP",
]
NAT_LINES = [   # coturn's relay ports to anything at the public address; FreeSWITCH's RTP range to coturn's relayed (public) address
    f"-A OUTPUT -d {PUBLIC}/32 -p udp -m udp --sport 49152:49407 -m comment --comment photonvox-a1-turn-local -j DNAT --to-destination {MEDIA}",
    f"-A OUTPUT -d {PUBLIC}/32 -p udp -m udp --sport 16384:32768 --dport 49152:49407 -m comment --comment photonvox-a1-turn-local -j DNAT "
    f"--to-destination {MEDIA}",
]


def live_like(engine) -> dict:
    """The fake engine as CT 600: rules.v4 and the live INPUT chain carry vox-agent's 8781 accept where staging has its two anchors."""
    rules = engine.root / "etc/iptables/rules.v4"
    text = [ln for ln in rules.read_text().splitlines() if "5432,8780" not in ln]
    text.insert(next(i for i, ln in enumerate(text) if ln.startswith("-A INPUT")), AGENT_LINE)
    rules.write_text("\n".join(text) + "\n")
    s = engine.state()
    live = [ln for ln in s["iptables"]["INPUT"] if "5432,8780" not in ln]
    live.insert(0, AGENT_LINE)
    s["iptables"]["INPUT"] = live
    s["rtp_ip"] = MEDIA
    engine.write_state(s)
    return {**engine.env, "PATH": f"{engine.rbin}:{engine.env['PATH']}", "RULES_V4": str(rules), "MEDIA_IP": MEDIA,
            "SWITCH_CONF": str(engine.root / "etc/freeswitch/autoload_configs/switch.conf.xml"),
            "TURN_CONF": str(engine.root / "etc/turnserver.conf")}


def run(env: dict, script: str, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["bash", str(REPO / script), *args], env=env, capture_output=True, text=True, timeout=120)


# ---------------------------------------------------------------------------------------------------------------- a1-firewall.sh

def test_live_firewall_puts_its_lines_after_vox_agents_accept_and_the_nat_line_in_both(engine):
    env = live_like(engine)
    before = (engine.root / "etc/iptables/rules.v4").read_text()
    r = run(env, "engine/live/a1-firewall.sh", "check")
    assert r.returncode == 0 and r.stdout.count("not live, not saved") == 5, r.stdout + r.stderr
    assert (engine.root / "etc/iptables/rules.v4").read_text() == before and not [c for c in engine.calls("iptables") if c.split()[1] in ("-I", "-D", "-A")]
    r = run(env, "engine/live/a1-firewall.sh", "apply", PUBLIC)
    assert r.returncode == 0, r.stdout + r.stderr
    live = engine.state()["iptables"]["INPUT"]
    at = live.index(AGENT_LINE)
    assert live[at + 1:at + 6] == LIVE_LINES and live.index(LIVE_LINES[-1]) < live.index("-A INPUT -i lo -j ACCEPT")
    assert engine.state()["iptables_nat"]["OUTPUT"] == NAT_LINES and "live: 7 line(s) inserted" in r.stdout
    saved = (engine.root / "etc/iptables/rules.v4").read_text().splitlines()
    assert saved[saved.index(AGENT_LINE) + 1:saved.index(AGENT_LINE) + 6] == LIVE_LINES
    nat = saved[saved.index("*nat"):]
    assert nat[-3:] == [*NAT_LINES, "COMMIT"] and nat[1].startswith("# photonvox-a1:") and saved.count("*filter") == 1
    backups = list((engine.root / "etc/iptables").glob("rules.v4.bak-a1-*"))
    assert len(backups) == 1 and backups[0].read_text() == before
    assert not engine.calls("iptables-save")
    # Again: nothing changes.
    engine.clear_log()
    r = run(env, "engine/live/a1-firewall.sh", "apply", PUBLIC)
    assert r.returncode == 0 and "rules.v4: already as wanted" in r.stdout and "live: 0 line(s) inserted" in r.stdout, r.stdout
    assert not [c for c in engine.calls("iptables") if c.split()[1] in ("-I", "-D", "-A") or c.split()[1:3] == ["-t", "nat"] and c.split()[3] != "-S"
                and c.split()[3] != "-C"]


def test_the_proposal_files_fit_together_coturn_installs_behind_nat_after_the_live_firewall(engine):
    """engine/coturn/install.sh --external-ip finds what engine/live/a1-firewall.sh apply <public ip> wrote: the relay drop line for the
    media address before the lo accept and the two local delivery lines, live and saved."""
    env = live_like(engine)
    before = (engine.root / "etc/iptables/rules.v4").read_text()
    (engine.root / "etc/coturn/tls").mkdir(parents=True)
    for f in ("turn.crt", "turn.key"):
        (engine.root / "etc/coturn/tls" / f).write_text("-----BEGIN TEST-----\n")
    key = str(engine.tmp / "key")
    args = [f"root@{MEDIA}", key, MEDIA, MEDIA, "--external-ip", PUBLIC]
    assert engine.run("engine/coturn/install.sh", *args).returncode != 0          # no firewall lines yet: refused, nothing installed
    assert not engine.state().get("coturn_installed")
    assert run(env, "engine/live/a1-firewall.sh", "apply").returncode == 0
    r = engine.run("engine/coturn/install.sh", *args)                             # the drop line, but no local delivery line
    assert r.returncode != 0 and "photonvox-a1-turn-local" in r.stderr, r.stdout + r.stderr
    assert run(env, "engine/live/a1-firewall.sh", "apply", PUBLIC).returncode == 0
    r = engine.run("engine/coturn/install.sh", *args)
    assert r.returncode == 0, r.stdout + r.stderr
    conf = (engine.root / "etc/turnserver.conf").read_text()
    assert f"external-ip={PUBLIC}/{MEDIA}" in conf and f"allowed-peer-ip={PUBLIC}" in conf
    r = run(env, "engine/live/a1-firewall.sh", "check")
    assert f"coturn behind NAT (external-ip={PUBLIC} in" in r.stdout and "2 of its 2 nat lines live and saved" in r.stdout, r.stdout
    assert f"coturn behind NAT (external-ip={PUBLIC}): its nat lines live: 2 of 2\n" in run(env, "engine/live/a1-check.sh").stdout
    # While coturn relies on them, the nat lines stay: undo refuses while coturn runs (the drop line must stay too), and apply refuses
    # anything but the address coturn names (P12 review: a bare apply, as staging's takes, once took them away and exited 0).
    r = run(env, "engine/live/a1-firewall.sh", "undo")
    assert r.returncode == 1 and "coturn runs" in r.stderr
    rules = (engine.root / "etc/iptables/rules.v4").read_text()
    for bad in ([], ["198.51.100.99"]):
        r = run(env, "engine/live/a1-firewall.sh", "apply", *bad)
        assert r.returncode == 1 and f"external-ip={PUBLIC}" in r.stderr and "nothing changed" in r.stderr, (bad, r.stdout + r.stderr)
        assert engine.state()["iptables_nat"]["OUTPUT"] == NAT_LINES and (engine.root / "etc/iptables/rules.v4").read_text() == rules
    s = engine.state()
    s["services"]["coturn"] = "inactive"                                       # stopped, not removed: its configuration still names it
    engine.write_state(s)
    assert run(env, "engine/live/a1-firewall.sh", "apply").returncode == 1
    r = run(env, "engine/live/a1-firewall.sh", "apply", PUBLIC)                  # the same address: nothing to change
    assert r.returncode == 0 and "rules.v4: already as wanted" in r.stdout and "live: 0 line(s) inserted" in r.stdout, r.stdout + r.stderr
    # Stopped, undo takes every A1 line out of both, the nat lines too, and rules.v4 is the file before A1 again: the *nat table that
    # apply made is gone with its last line (boot's iptables-restore never flushed a nat table before).
    r = run(env, "engine/live/a1-firewall.sh", "undo")
    assert r.returncode == 0, r.stdout + r.stderr
    assert not [ln for ln in engine.state()["iptables"]["INPUT"] if "photonvox-a1-" in ln] and engine.state()["iptables_nat"]["OUTPUT"] == []
    assert (engine.root / "etc/iptables/rules.v4").read_text() == before


def test_the_live_firewalls_nat_lines_go_into_a_nat_table_already_there_and_undo_leaves_it(engine):
    """A rules.v4 that already has a *nat table of its own: apply adds the two lines before its COMMIT, undo takes only them away."""
    env = live_like(engine)
    f = engine.root / "etc/iptables/rules.v4"
    f.write_text(f.read_text() + "*nat\n:PREROUTING ACCEPT [0:0]\n:INPUT ACCEPT [0:0]\n:OUTPUT ACCEPT [0:0]\n:POSTROUTING ACCEPT [0:0]\n"
                 "-A POSTROUTING -s 10.10.9.0/24 -o eth0 -j MASQUERADE\nCOMMIT\n")
    before = f.read_text()
    assert run(env, "engine/live/a1-firewall.sh", "apply", PUBLIC).returncode == 0
    saved = f.read_text().splitlines()
    assert saved.count("*nat") == 1 and saved[-4:] == ["-A POSTROUTING -s 10.10.9.0/24 -o eth0 -j MASQUERADE", *NAT_LINES, "COMMIT"]
    assert not [ln for ln in saved if ln.startswith("# photonvox-a1:")]
    assert run(env, "engine/live/a1-firewall.sh", "undo").returncode == 0
    assert f.read_text() == before


def test_the_live_firewalls_nat_lines_touch_only_what_coturn_and_freeswitch_exchange(engine):
    """The nat lines match UDP for the public address from coturn's relay ports (to any port: the drop line decides), and from FreeSWITCH's
    RTP range to the relay ports, nothing else (P12 review): FreeSWITCH's SIP or media to a phone that shows the public address is not
    redirected. The RTP range is switch.conf.xml's."""
    env = live_like(engine)
    (engine.root / "etc/freeswitch/autoload_configs/switch.conf.xml").write_text(
        '<settings>\n    <param name="rtp-start-port" value="20000"/>\n    <param name="rtp-end-port" value="30000"/>\n</settings>\n')
    assert run(env, "engine/live/a1-firewall.sh", "apply", PUBLIC).returncode == 0
    nat = engine.state()["iptables_nat"]["OUTPUT"]
    assert [ln.split(" -m comment ")[0] for ln in nat] == [
        f"-A OUTPUT -d {PUBLIC}/32 -p udp -m udp --sport 49152:49407", f"-A OUTPUT -d {PUBLIC}/32 -p udp -m udp --sport 20000:30000 --dport 49152:49407"]
    assert all(ln.endswith(f"--comment photonvox-a1-turn-local -j DNAT --to-destination {MEDIA}") for ln in nat)


def test_live_firewall_refuses_without_its_anchor_or_with_it_after_the_lo_accept(engine):
    env = live_like(engine)
    for bad in (["apply", "10.1.2.3"], ["apply", "127.0.0.1"], ["apply", "x"], ["apply", PUBLIC, "more"], ["start"], []):
        assert run(env, "engine/live/a1-firewall.sh", *bad).returncode == 2, bad
    s = engine.state()
    live = s["iptables"]["INPUT"]
    live.remove(AGENT_LINE)
    live.append(AGENT_LINE)                                                           # after "-A INPUT -i lo -j ACCEPT"
    engine.write_state(s)
    r = run(env, "engine/live/a1-firewall.sh", "apply", PUBLIC)
    assert r.returncode == 1 and "comes after" in r.stderr
    live.remove(AGENT_LINE)
    engine.write_state(s)
    r = run(env, "engine/live/a1-firewall.sh", "apply", PUBLIC)
    assert r.returncode == 1 and "no accept for 8781" in r.stderr
    assert not list((engine.root / "etc/iptables").glob("rules.v4.bak-a1-*"))
    assert not [ln for ln in engine.state()["iptables"]["INPUT"] if "photonvox-a1-" in ln]


# ---------------------------------------------------------------------------------------------------------------- apps-profile.sh

def changes_folder(engine) -> Path:
    """/root/photon-changes on the engine: the live script with the render and its template beside it, as DEPLOY.md's copy step puts them."""
    d = engine.root / "root/photon-changes"
    d.mkdir(parents=True, exist_ok=True)
    for src in ("engine/live/apps-profile.sh", "engine/apps_profile.py", "engine/apps-profile.sql.tmpl"):
        shutil.copy(REPO / src, d / Path(src).name)
    runuser = engine.rbin / "runuser"
    runuser.write_text('#!/bin/bash\n[ "$1" = -u ] && shift 2\n[ "$1" = -- ] && shift\nexec "$@"\n')
    runuser.chmod(0o755)
    return d


def live_profile_env(engine) -> dict:
    return {**live_like(engine), "CACHE_DIR": str(engine.root / "var/cache/fusionpbx"), "WAIT": "1"}


def test_live_apps_profile_renders_for_production_starts_without_a_restart_and_undoes(engine):
    d, env = changes_folder(engine), live_profile_env(engine)
    script = str(d / "apps-profile.sh")
    r = subprocess.run(["bash", script, "check"], env=env, capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "(production)" in r.stdout and "apply-candidate-acl" in r.stdout and "wan.auto" in r.stdout
    assert (d / "apps-profile.sql").exists() and "wan.auto" in (d / "apps-profile.sql").read_text()
    assert engine.db("select count(*) from v_sip_profiles where sip_profile_name = 'apps'") == [(0,)]
    assert not [c for c in engine.calls("fs_cli") if "start" in c or "reloadxml" in c]
    r = subprocess.run(["bash", script, "apply"], env=env, capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "started without a FreeSWITCH restart" in r.stdout and "FAIL" not in r.stdout
    assert engine.db("select sip_profile_setting_value from v_sip_profile_settings s join v_sip_profiles p using (sip_profile_uuid) "
                     "where p.sip_profile_name = 'apps' and s.sip_profile_setting_name = 'apply-candidate-acl'") == [("wan.auto",)]
    assert not [c for c in engine.calls("systemctl") if "restart" in c] and not [c for c in engine.calls("fs_cli") if "restart" in c]
    backups = list(d.glob("apps-profile.bak-a1-*.json"))
    assert len(backups) == 1 and stat.S_IMODE(backups[0].stat().st_mode) == 0o600 and json.loads(backups[0].read_text())["internal"]
    r = subprocess.run(["bash", script, "verify"], env=env, capture_output=True, text=True, timeout=120)
    assert r.returncode == 0 and "ok    candidate ACL is wan.auto" in r.stdout, r.stdout
    r = subprocess.run(["bash", script, "undo"], env=env, capture_output=True, text=True, timeout=120)
    assert r.returncode == 0 and "removed: apps profiles left 0, photonvox-local rows left 0" in r.stdout, r.stdout + r.stderr


def test_live_apps_profile_never_restarts_freeswitch(engine):
    """On CT 600 a FreeSWITCH restart drops every call and needs a window Connor names: the script prints the command and stops, and
    has no option that runs it."""
    d, env = changes_folder(engine), live_profile_env(engine)
    engine.change(fail_start=True)
    r = subprocess.run(["bash", str(d / "apps-profile.sh"), "apply"], env=env, capture_output=True, text=True, timeout=120)
    assert r.returncode == 1 and "did not start" in r.stderr and "window" in r.stderr, r.stdout + r.stderr
    assert not [c for c in engine.calls("systemctl") if "restart" in c] and "restarts" not in engine.state()
    for args in (["apply", "--restart"], ["check", "x"], ["start"], []):
        assert subprocess.run(["bash", str(d / "apps-profile.sh"), *args], env=env, capture_output=True).returncode == 2, args


def test_the_live_scripts_are_listed_parse_and_are_executable():
    for s in ("engine/live/a1-firewall.sh", "engine/live/apps-profile.sh", "engine/live/a1-check.sh"):
        p = REPO / s
        assert p.stat().st_mode & 0o111, s
        assert subprocess.run(["bash", "-n", str(p)], capture_output=True).returncode == 0, s
        assert "GATE A1a" in p.read_text() and "NEVER run" not in p.read_text(), s                # they ran on 2026-12-20 (docs/LIVE-A.md)


def test_the_production_render_is_wan_auto_and_otherwise_staging_s():
    from test_a1_scripts import internal_state
    st = internal_state("production")
    prod, stg = dict(ap.plan(st, "production")), dict(ap.plan(st, "staging"))
    assert prod["apply-candidate-acl"] == "wan.auto" and {k: v for k, v in prod.items() if k != "apply-candidate-acl"} == \
        {k: v for k, v in stg.items() if k != "apply-candidate-acl"}
    assert prod["ext-rtp-ip"] == "203.0.113.20" and prod["ext-sip-ip"] == "127.0.0.1"         # media advertises the public address


# ---------------------------------------------------------------------------------------------------------------- a1-check.sh

def test_the_live_check_reads_only_and_says_what_gate_a1a_needs(engine):
    env = live_like(engine)
    engine.change(ext_rtp_ip=PUBLIC)
    d = changes_folder(engine)
    rules = (engine.root / "etc/iptables/rules.v4").read_text()
    shutil.copy(REPO / "engine/live/a1-check.sh", d / "a1-check.sh")
    engine.clear_log()
    r = subprocess.run(["bash", str(d / "a1-check.sh")], env=env, capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stdout + r.stderr
    for want in ("== ports A1 takes", "all free", "== dial strings", "== Opus", "vox-agent's 8781 accept: 2 (line)", "in that order: good",
                 "sip-auth-fail holds 127.0.0.1: no", "clear of the relay ports", "== snmpd", "== capacity",
                 f"registrations from the public address {PUBLIC} (0 expected): 0", "coturn: no external-ip (no nat line needed)"):
        assert want in r.stdout, (want, r.stdout)
    # Nothing changed: no iptables write, no fs_cli command but reads, rules.v4 as it was.
    assert not [c for c in engine.calls("iptables") if set(c.split()[1:]) & {"-I", "-D", "-A"}]
    assert not [c for c in engine.calls("fs_cli") if any(w in c for w in ("start", "stop", "load", "reloadxml", "rescan", "originate"))]
    assert (engine.root / "etc/iptables/rules.v4").read_text() == rules
    assert all(c.split()[1] in ("is-active", "show", "status") for c in engine.calls("systemctl"))


def test_the_live_checks_dial_string_is_the_one_app_only_was_made_from():
    """a1-check.sh compares the engine's domain dial string with staging's (SPIKES §2e); PhotonVox's app-only dial string is that one with
    the profile changed, so the two may not drift apart."""
    sys.path.insert(0, str(REPO / "api"))
    from app.engine.fusionpbx import APP_DIAL_STRING
    text = (REPO / "engine/live/a1-check.sh").read_text()
    default = text.split("DEFAULT_DIAL='", 1)[1].split("'", 1)[0]
    assert default.replace("sofia_contact(*/", "sofia_contact(apps/") == APP_DIAL_STRING


# ---------------------------------------------------------------------------------------------------------------- the settings files

def test_the_live_coturn_configuration_is_the_installers_render():
    """engine/live/coturn-live.conf (for review) is exactly what engine/coturn/install.sh writes behind NAT, the public address left as
    a placeholder: the installer, not the file, is what runs."""
    r = subprocess.run(["bash", str(REPO / "engine/coturn/install.sh"), "--print-config", MEDIA, MEDIA, "--external-ip", PUBLIC],
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    want = r.stdout.replace(PUBLIC, "<public ip>").replace("<host>", MEDIA)
    text = (REPO / "engine/live/coturn-live.conf").read_text()
    body = "\n".join(ln for ln in text.splitlines() if not ln.startswith("## ")) + "\n"
    assert body == want
    assert not [ln for ln in text.splitlines() if ln.startswith("static-auth-secret")]      # the secret is the installer's, on the engine
