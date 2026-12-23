"""A fake staging engine for engine/tests/test_a1_scripts.py and test_a1_gateway.py: the commands the A1 scripts run on CT 610 (fs_cli, ss,
systemctl, iptables, iptables-restore, iptables-save, nft, fail2ban-client, apt-get, apt-mark, dpkg-query, sleep) and the runner's scp to it,
played from one JSON state file. SQL goes to a real, throwaway PostgreSQL (conftest.py); fs_cli reads the `apps` profile from it, as FreeSWITCH
reads FusionPBX's tables through sofia.conf.lua. vox-gateway is the real binary the tests build: `systemctl restart vox-gateway` runs its
`-check` over the installed settings and credentials, and the service is active only if they pass.

Each tool is a small script in the test's remote bin/ that calls main(<tool>). Every call is logged to $FAKE_LOG as one line:
"<tool> <args joined by spaces>".
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys

STATE, ROOT, LOG = os.environ.get("FAKE_STATE", ""), os.environ.get("FAKE_ROOT", ""), os.environ.get("FAKE_LOG", "")


def load() -> dict:
    with open(STATE) as f:
        return json.load(f)


def save(s: dict) -> None:
    with open(STATE + ".new", "w") as f:
        json.dump(s, f, indent=1)
    os.replace(STATE + ".new", STATE)


def log(tool: str, args: list[str]) -> None:
    with open(LOG, "a") as f:
        f.write(tool + " " + " ".join(args) + "\n")


def cache_file(s: dict) -> str:
    return os.path.join(ROOT, "var/cache/fusionpbx", f"{s['hostname']}.configuration.sofia.conf")


def apps_from_db(hostname: str) -> dict | None:
    """The apps profile as FreeSWITCH would build it from FusionPBX's rows: sofia.conf.lua takes an enabled profile whose hostname is
    FreeSWITCH's, null or empty, and its enabled settings."""
    import psycopg
    with psycopg.connect(dbname="fusionpbx", client_encoding="utf8") as c:
        rows = c.execute("select s.sip_profile_setting_name, s.sip_profile_setting_value from v_sip_profile_settings s "
                         "join v_sip_profiles p using (sip_profile_uuid) where p.sip_profile_name = 'apps' and p.sip_profile_enabled "
                         "and (p.sip_profile_hostname = %s or coalesce(p.sip_profile_hostname, '') = '') "
                         "and s.sip_profile_setting_enabled", (hostname,)).fetchall()
    if not rows:
        return None
    st = dict(rows)
    ws, wss = st.get("ws-binding"), st.get("wss-binding")
    norm = lambda b: None if b is None else (b if not b.startswith(":") else st.get("sip-ip", "") + b)   # noqa: E731
    return {"sip": [st.get("sip-ip"), int(st.get("sip-port", "5060"))], "ws": norm(ws), "wss": norm(wss),
            "codecs_in": st.get("inbound-codec-prefs", ""), "codecs_out": st.get("outbound-codec-prefs", ""), "regs": 0}


def start_profiles(s: dict) -> None:
    """What a FreeSWITCH (re)start brings up: the base profiles, and apps if the database has it and the cache is not stale."""
    s["running"] = {k: v for k, v in s["base_profiles"].items()}
    if not os.path.exists(cache_file(s)):
        p = apps_from_db(s["hostname"])
        if p:
            s["running"]["apps"] = p


def fs_cli(args: list[str]) -> int:
    s = load()
    cmd = args[1] if len(args) >= 2 and args[0] == "-x" else " ".join(args)
    log("fs_cli", [cmd])
    out = ""
    if cmd == "hostname":
        out = s["hostname"] + "\n"
    elif cmd == "sofia status":
        out = "                     Name\t   Type\t                                       Data\tState\n" + "=" * 90 + "\n"
        for name, p in sorted(s["running"].items()):      # mod_sofia.c cmd_status: "%25s\t%s\t  %40s\t%s (%u)\n"
            out += f"{name:>25}\tprofile\t  {'sip:mod_sofia@%s:%s' % tuple(p['sip']):>40}\tRUNNING (0)\n"
        out += "=" * 90 + f"\n{len(s['running'])} profiles 0 aliases\n"
    elif cmd.startswith("sofia status profile "):
        name = cmd.split()[3]
        p = s["running"].get(name)
        if p is None:
            out = "Invalid Profile!\n"
        else:
            # mod_sofia.c (v1.10, cmd_profile status): Ext-RTP-IP, Ext-SIP-IP, TLS-URL, TLS-BIND-URL, WS-BIND-URL and WSS-BIND-URL are
            # printed only when set (no TLS here, so never the TLS keys); the external RTP address is spelled "Ext-RTP-IP".
            lines = [("Name", name), ("RTP-IP", s["rtp_ip"])] + ([("Ext-RTP-IP", s["ext_rtp_ip"])] if s.get("ext_rtp_ip") else []) + [
                     ("SIP-IP", p["sip"][0]), ("URL", f"sip:mod_sofia@{p['sip'][0]}:{p['sip'][1]}"),
                     ("BIND-URL", f"sip:mod_sofia@{p['sip'][0]}:{p['sip'][1]};maddr={p['sip'][0]};transport=udp,tcp")] + (
                     [("WS-BIND-URL", f"sip:mod_sofia@{p['ws']};transport=ws")] if p.get("ws") else []) + (
                     [("WSS-BIND-URL", f"sips:mod_sofia@{p['wss']};transport=wss")] if p.get("wss") else []) + [
                     ("CODECS IN", p.get("codecs_in", "")), ("CODECS OUT", p.get("codecs_out", "")), ("REGISTRATIONS", str(p.get("regs", 0)))]
            out = "=" * 60 + "\n" + "".join(f"{k:<17}\t{v}\n" for k, v in lines) + "=" * 60 + "\n"
    elif cmd == "sofia status gateway":
        out = "Profile::Gateway-Name\tData\tState\tIB Calls(F/T)\tOB Calls(F/T)\n" + "=" * 60 + "\n"
        for g in s.get("gateways", []):
            out += f"external::{g}\tsip:photonvox@10.10.0.80:5070\tNOREG\t0/0\t0/0\n"
        out += "=" * 60 + "\n"
    elif cmd == "sofia xmlstatus gateway":      # the gateways the last rescan loaded (s["loaded"]); s["answers"]: the carrier answers pings
        s["loaded"] = [g for g in s.get("loaded", []) if g.get("dying") != 0]
        for g in s["loaded"]:
            if "dying" in g:
                g["dying"] -= 1
        save(s)
        out = "<gateways>\n"
        for g in s.get("loaded", []):
            ok = s.get("answers", True) or not g["ping"]
            out += (f"  <gateway>\n    <name>{g['uuid']}</name>\n    <profile>{g['profile']}</profile>\n    <password>canary-trunk</password>\n"
                    f"    <pingfreq>{g['ping']}</pingfreq>\n    <state>NOREG</state>\n    <status>{'UP' if ok else 'DOWN'}</status>\n"
                    f"    <pingtime>{'12.50' if ok and g['ping'] else '0.00'}</pingtime>\n  </gateway>\n")
        out += "</gateways>\n"
    elif cmd == "show channels count":
        out = f"\n{s.get('channels', 0)} total.\n"
    elif cmd == "reloadacl":
        out = "+OK acl reloaded\n"
    elif cmd == "reloadxml":
        out = "+OK [Success]\n"
    elif cmd.startswith("sofia profile "):
        _, _, name, action = cmd.split()[:4]
        if action == "start":
            p = None if (os.path.exists(cache_file(s)) or s.get("fail_start")) else apps_from_db(s["hostname"]) if name == "apps" else None
            if p is None:
                out = f"Reload XML [Success]\nFailure starting {name}\n"
            else:
                s["running"][name] = p
                out = f"Reload XML [Success]\n{name} started successfully\n"
        elif action == "stop":
            if s.get("stop_hangs"):
                out = f"stopping: {name}\n"
            else:
                out = f"stopping: {name}\n" if s["running"].pop(name, None) else "Invalid Profile!\n"
        elif action == "rescan":       # what the rescan reads: FusionPBX's cached sofia.conf when there is one, else the database
            import psycopg
            with psycopg.connect(dbname="fusionpbx", client_encoding="utf8") as c:
                acl = [r[0] for r in c.execute(
                    "select s.sip_profile_setting_value from v_sip_profile_settings s join v_sip_profiles p using (sip_profile_uuid) "
                    "where p.sip_profile_name = %s and s.sip_profile_setting_enabled and s.sip_profile_setting_name = 'apply-candidate-acl'",
                    (name,)).fetchall()]
                s["loaded"] = [g for g in s.get("loaded", []) if g["profile"] != name] + [
                    {"uuid": str(r[0]), "profile": name, "ping": int(r[1] or 0)} for r in c.execute(
                        "select gateway_uuid, ping from v_gateways where profile = %s and enabled order by gateway", (name,)).fetchall()]
            s.setdefault("rescans", []).append({"profile": name, "stale_cache": os.path.exists(cache_file(s)), "candidate_acl": acl})
            out = "+OK scan complete\n"
        elif action == "killgw":
            # FreeSWITCH only marks it and takes it away on its next round, 0.7 s later on staging (2026-12-23): two more reads still list it.
            for g in s.get("loaded", []):
                if g["uuid"] == cmd.split()[4]:
                    g["dying"] = 2
            out = "+OK gateway marked for deletion.\n"
        else:
            out = f"-ERR fake fs_cli does not do {action}\n"
    elif cmd in ("show registrations count", "show calls count"):
        n = s["calls"] if "calls" in cmd else sum(p.get("regs", 0) for p in s["running"].values())
        out = f"\n{n} total.\n\n"
    elif cmd == "show registrations":
        out = "".join(f"9001,spike.vox.test,…\n" for _ in range(s.get("spike_registrations", 0))) + "\n"
    elif cmd == "module_exists mod_opus":
        out = "true" if s["opus"] else "false"
    elif cmd == "load mod_opus":
        s["opus"] = True
        out = "+OK Reloading XML\n+OK\n"
    elif cmd == "show codec":
        out = "type,name,ikey\ncodec,PCMU,CORE_PCM_MODULE\n" + ("codec,OPUS (STANDARD),mod_opus\n" if s["opus"] else "") + "\n"  # OPUS as FreeSWITCH 1.11.1 prints it (read on CT 610, L1)
    elif cmd == "global_getvar xml_disable_dtd":        # FreeSWITCH prints a variable's value without a newline
        out = s.get("dtd") or "-ERR no reply\n"
    elif cmd == "global_getvar global_codec_prefs":
        out = "G722,PCMU,PCMA,OPUS"
    elif cmd.startswith("originate "):
        out = "-ERR NORMAL_TEMPORARY_FAILURE\n"
    else:
        out = f"-ERR fake fs_cli: unknown command {cmd}\n"
    save(s)
    sys.stdout.write(out)
    return 0


def ss(args: list[str]) -> int:
    log("ss", args)
    s = load()
    rows = []
    for name, p in s["running"].items():
        a, port = p["sip"]
        rows += [("udp", "UNCONN", f"{a}:{port}", "freeswitch"), ("tcp", "LISTEN", f"{a}:{port}", "freeswitch")]
        for b in (p.get("ws"), p.get("wss")):
            if b:
                rows.append(("tcp", "LISTEN", b, "freeswitch"))
    if s["services"].get("vox-gateway") == "active":   # the gateway's two listeners, as its settings name them (or as a test moves them)
        env = gateway_env()
        for local in [env.get("VOX_GATEWAY_ADMIN_LISTEN"), env.get("VOX_GATEWAY_PUBLIC_LISTEN")] + s.get("gateway_extra_listen", []):
            if local:
                rows.append(("tcp", "LISTEN", local, "vox-gateway"))
    if s["services"].get("coturn") == "active":
        ip, dtls = "0.0.0.0", True
        conf = os.path.join(ROOT, "etc/turnserver.conf")
        if os.path.exists(conf):
            for line in open(conf):
                if line.startswith("listening-ip="):
                    ip = line.strip().split("=", 1)[1]
                if line.strip() == "no-dtls":            # 4.6.1 with this line binds no UDP 5349 (built and run on the runner, 2026-12-22)
                    dtls = False
        rows += [("udp", "UNCONN", f"{ip}:3478", "turnserver"), ("tcp", "LISTEN", f"{ip}:3478", "turnserver"),
                 ("tcp", "LISTEN", f"{ip}:5349", "turnserver")] + ([("udp", "UNCONN", f"{ip}:5349", "turnserver")] if dtls else [])
    rows += [tuple(r) for r in s.get("extra_listeners", [])]
    for n, state, local, proc in rows:
        print(f"{n:<5} {state:<6} 0      4096      {local:>22}      0.0.0.0:*    users:((\"{proc}\",pid=4242,fd=7))")
    return 0


def gateway_env() -> dict:
    """/etc/vox-gateway.env as systemd's EnvironmentFile= reads it (KEY=value lines; the installer writes no quotes)."""
    path = os.path.join(ROOT, "etc/vox-gateway.env")
    if not os.path.exists(path):
        return {}
    return dict(ln.rstrip("\n").split("=", 1) for ln in open(path) if "=" in ln and not ln.startswith("#"))


def gateway_start(s: dict) -> str:
    """What systemd would do: the unit must be in place, then the binary it names runs; here its -check, over the settings in the unit's
    EnvironmentFile and the credentials its LoadCredential= lines name (the real files under the fake root)."""
    unit = os.path.join(ROOT, "etc/systemd/system/vox-gateway.service")
    binary = os.path.join(ROOT, "opt/vox-gateway/vox-gateway")
    if not os.path.exists(unit) or not os.access(binary, os.X_OK):
        return "failed"
    creds = os.path.join(ROOT, "etc/vox-gateway/credentials")
    loaded = [ln.split("=", 1)[1].split(":", 1)[0] for ln in open(unit) if ln.startswith("LoadCredential=")]
    dropin = os.path.join(ROOT, "etc/systemd/system/vox-gateway.service.d/previous-secret.conf")
    if os.path.exists(dropin):
        loaded.append("previous-secret")
    if os.path.exists(os.path.join(ROOT, "etc/systemd/system/vox-gateway.service.d/fcm-service-account.conf")):
        loaded.append("fcm-service-account")
    if not all(os.path.exists(os.path.join(creds, c)) for c in loaded):
        return "failed"                       # systemd refuses to start a unit whose LoadCredential= file is missing
    # systemd's copy of the credentials: only what the unit loads (a file the unit does not name is not the gateway's to see)
    run = os.path.join(ROOT, "run/credentials/vox-gateway.service")
    shutil.rmtree(run, ignore_errors=True)
    os.makedirs(run)
    for c in loaded:
        shutil.copy(os.path.join(creds, c), os.path.join(run, c))
    env = {**gateway_env(), "CREDENTIALS_DIRECTORY": run, "STATE_DIRECTORY": "/var/lib/vox-gateway", "RUNTIME_DIRECTORY": "/run/vox-gateway"}
    r = subprocess.run([binary, "-check"], env=env, capture_output=True, text=True)
    sha = hashlib.sha256(open(binary, "rb").read()).hexdigest()
    # A test can make a build fail when it starts although its -check passes (a listener address the host does not have, a sandbox option
    # the container refuses): `gateway_fails_at_start` lists such builds by SHA-256.
    ok = r.returncode == 0 and sha not in s.get("gateway_fails_at_start", [])
    s.setdefault("gateway_starts", []).append({"sha256": sha, "ok": ok, "credentials": sorted(loaded)})
    return "active" if ok else "failed"


def unit_setting(name: str, default: str) -> str:
    unit = os.path.join(ROOT, "etc/systemd/system/vox-gateway.service")
    found = [ln.strip().split("=", 1)[1] for ln in open(unit) if ln.startswith(name + "=")] if os.path.exists(unit) else []
    return found[-1] if found else default


def gateway_systemd_start(s: dict) -> int:
    """systemd's start of vox-gateway, with the unit's start limit (systemd.unit(5)): every start counts, manual ones too, and once
    StartLimitBurst starts fall within StartLimitIntervalSec the unit is refused (start-limit-hit) until `reset-failed`. A failed start
    under Restart=on-failure is retried every RestartSec; no time passes here, so the retries run out at once, as they have by the time
    anyone reads the failure (five starts in about 25 s). The interval never ends here either: only reset-failed lifts the limit."""
    burst = int(unit_setting("StartLimitBurst", "5"))
    if s.get("gateway_start_limit_hit"):
        print("Job for vox-gateway.service failed because the start limit was hit (systemctl reset-failed vox-gateway lifts it).",
              file=sys.stderr)
        s["services"]["vox-gateway"] = "failed"
        return 1
    window = s.setdefault("gateway_start_window", [])
    if len(window) >= burst:
        s["gateway_start_limit_hit"] = True
        s["services"]["vox-gateway"] = "failed"
        print("Job for vox-gateway.service failed because the start limit was hit.", file=sys.stderr)
        return 1
    window.append(len(s.get("gateway_starts", [])))
    state = gateway_start(s)
    if state == "failed" and unit_setting("Restart", "no") == "on-failure":
        while len(window) < burst:                    # the retries, RestartSec apart
            window.append(len(s.get("gateway_starts", [])))
            if gateway_start(s) == "active":
                state = "active"
                break
        else:
            s["gateway_start_limit_hit"] = True
    s["services"]["vox-gateway"] = state
    return 0 if state == "active" else 1


def systemctl(args: list[str]) -> int:
    log("systemctl", args)
    s = load()
    rc = 0
    if args[:1] == ["is-active"]:
        print(s["services"].get(args[1], "inactive"))
        rc = 0 if s["services"].get(args[1]) == "active" else 3
    elif args[:1] == ["reset-failed"]:
        unit = args[1].removesuffix(".service")
        if unit == "vox-gateway":
            s.pop("gateway_start_limit_hit", None)
            s["gateway_start_window"] = []
        if s["services"].get(unit) == "failed":
            s["services"][unit] = "inactive"
    elif args[:1] in (["restart"], ["start"]) and args[1].removesuffix(".service") == "vox-gateway":
        rc = gateway_systemd_start(s)
    elif args[:1] in (["restart"], ["start"]):
        unit = args[1].removesuffix(".service")
        s["services"][unit] = "active"
        if unit == "freeswitch":
            s["restarts"] = s.get("restarts", 0) + 1
            s["fail_start"] = False
            start_profiles(s)
    save(s)
    return rc


def iptables(args: list[str]) -> int:
    log("iptables", args)
    s = load()
    nat = args[:2] == ["-t", "nat"]
    if nat:                                     # the nat table (P12: CT 600's photonvox-a1-turn-local line); its chains' policy is ACCEPT
        args = args[2:]
        chains = s.setdefault("iptables_nat", {"PREROUTING": [], "INPUT": [], "OUTPUT": [], "POSTROUTING": []})
    else:
        chains = s["iptables"]
    counted = args[:1] == ["-v"]                # -v -S: with the packets each rule has seen, which grow from look to look while state["traffic"] is set
    if counted:
        args = args[1:]
        s["packets"] = s.get("packets", 7) + bool(s.get("traffic"))
        save(s)
    op, chain, rest = (args + [None, None])[0], (args + [None, None])[1], args[2:]
    if op == "-S":
        for c in ([chain] if chain else list(chains)):
            if c not in chains:
                print(f"iptables: No chain/target/match by that name.", file=sys.stderr)
                return 1
            print(f"-P {c} ACCEPT" if nat else f"-P {c} DROP" if c == "INPUT" else f"-N {c}")
            for r in chains[c]:
                print(r.replace(" -j ", f" -c {s['packets']} 420 -j ") if counted else r)
        return 0
    if op == "-C":
        return 0 if f"-A {chain} " + " ".join(rest) in chains[chain] else 1
    if op == "-I":
        pos, rule = int(rest[0]), f"-A {chain} " + " ".join(rest[1:])
        chains[chain].insert(pos - 1, rule)
    elif op == "-A":
        chains[chain].append(f"-A {chain} " + " ".join(rest))
    elif op == "-D":
        rule = f"-A {chain} " + " ".join(rest)
        if rule not in chains[chain]:
            print("iptables: Bad rule (does a matching rule exist in that chain?).", file=sys.stderr)
            return 1
        chains[chain].remove(rule)
    else:
        print(f"fake iptables: {op} not played", file=sys.stderr)
        return 2
    save(s)
    return 0


def iptables_restore(args: list[str]) -> int:
    log("iptables-restore", args)
    text = sys.stdin.read()
    s = load()
    if args != ["--test"]:
        print("fake iptables-restore: only --test is ever expected", file=sys.stderr)
        return 1
    ok = not s.get("restore_refuses") and all(
        not ln.strip() or ln.startswith(("*", ":", "-A ", "-I ", "COMMIT", "#")) for ln in text.splitlines()) and "COMMIT" in text
    return 0 if ok else 1


def iptables_save(args: list[str]) -> int:
    log("iptables-save", args)
    print("fake iptables-save: never to be run on the engine", file=sys.stderr)
    return 1


def nft(args: list[str]) -> int:
    log("nft", args)
    s = load()
    s["nft_packets"] = s.get("nft_packets", 0) + 1
    save(s)
    n = s["nft_packets"]
    print("table inet vox_guard {\n\tchain out {\n\t\ttype filter hook output priority filter; policy accept;")
    for c in ("HTC trunk: never from staging", "no SIP to public addresses", "no SIP over IPv6 to public addresses"):
        print(f'\t\tcounter packets {n} bytes {n * 60} drop comment "{c}"')
    print("\t}\n}")
    return 0


def fail2ban_client(args: list[str]) -> int:
    log("fail2ban-client", args)
    jails = load()["jails"]
    if args == ["status"]:
        print(f"Status\n|- Number of jail:\t{len(jails)}\n`- Jail list:\t{', '.join(jails)}")
    elif args[:1] == ["status"]:
        j = jails[args[1]]
        print(f"Status for the jail: {args[1]}\n|- Filter\n`- Actions\n   |- Currently banned:\t{len(j['banned'])}\n"
              f"   `- Banned IP list:\t{' '.join(j['banned'])}")
    elif args[:1] == ["get"] and args[2] == "ignoreself":
        print("True" if jails[args[1]]["ignoreself"] else "False")
    elif args[:1] == ["get"] and args[2] == "ignoreip":
        ips = jails[args[1]]["ignoreip"]
        print("These IP addresses/networks are ignored:\n" + "\n".join(f"|- {i}" for i in ips) if ips else "No IP address/network is ignored")
    return 0


def apt_get(args: list[str]) -> int:
    log("apt-get", args)
    s = load()
    if "install" in args and "coturn" in args:
        held = os.path.exists(os.path.join(ROOT, "usr/sbin/policy-rc.d"))
        s["coturn_installed"] = True
        s["policy_rc_d_at_install"] = held
        conf = os.path.join(ROOT, "etc/turnserver.conf")
        if not os.path.exists(conf):
            os.makedirs(os.path.dirname(conf), exist_ok=True)
            with open(conf, "w") as f:
                f.write("# the package's stock configuration: no authentication, every interface\n#listening-port=3478\n")
        if not held:
            s["services"]["coturn"] = "active"     # the package starts its service unless policy-rc.d says no
        save(s)
    return 0


def apt_mark(args: list[str]) -> int:
    log("apt-mark", args)
    s = load()
    if args[:1] == ["hold"]:
        s.setdefault("held", []).extend(a for a in args[1:] if a not in s.get("held", []))
        save(s)
    return 0


def dpkg_query(args: list[str]) -> int:
    log("dpkg-query", args)
    if load().get("coturn_installed") and args[-1] == "coturn":
        # As dpkg says it: a held package's status begins with `hold` (staging, 2026-12-23: the second run took it for not installed).
        sys.stdout.write(("hold" if "coturn" in load().get("held", []) else "install") + " ok installed")
        return 0
    return 1


def scp(args: list[str]) -> int:
    """The runner's scp to the engine: [-q] [-i key] [-o option] <file> <user@host>:<path>. A test can make the copy arrive damaged."""
    rest, i = [], 0
    while i < len(args):
        if args[i] in ("-i", "-o", "-P"):
            i += 2
            continue
        if not args[i].startswith("-"):
            rest.append(args[i])
        i += 1
    src, dest = rest
    path = dest.split(":", 1)[1]
    for a, b in (("/etc/", "etc/"), ("/opt/", "opt/"), ("/root/", "root/")):
        if path.startswith(a):
            path = os.path.join(ROOT, b + path[len(a):])
            break
    else:
        print(f"fake scp: {path} is not under a folder the fake engine has", file=sys.stderr)
        return 1
    log("scp", [path])
    shutil.copy(src, path)
    if load().get("scp_damages"):
        with open(path, "ab") as f:
            f.write(b"\0")
    return 0


def sleep(args: list[str]) -> int:
    """No time passes. A test can make the gateway idle after so many sleeps (its heartbeat then shows no call)."""
    s = load()
    s["sleeps"] = s.get("sleeps", 0) + 1
    if s.get("idle_after_sleeps") == s["sleeps"]:
        path = os.path.join(ROOT, "run/vox-gateway/status.json")
        st = json.load(open(path))
        st["calls"]["active"] = st["calls"]["setup"] = 0
        with open(path, "w") as f:
            json.dump(st, f)
    save(s)
    return 0


TOOLS = {"fs_cli": fs_cli, "ss": ss, "systemctl": systemctl, "iptables": iptables, "iptables-restore": iptables_restore,
         "iptables-save": iptables_save, "nft": nft, "fail2ban-client": fail2ban_client, "apt-get": apt_get, "apt-mark": apt_mark,
         "dpkg-query": dpkg_query, "scp": scp, "sleep": sleep}


def main(tool: str) -> None:
    sys.exit(TOOLS[tool](sys.argv[1:]))
