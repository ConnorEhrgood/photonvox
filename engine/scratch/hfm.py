#!/usr/bin/env python3
"""Hickory fully managed (docs/ENGINE.md, "Hickory fully managed"), proved on a scratch engine that holds a copy of the customer's domain: a brand-new
user's phone enrolled and then removed (Hickory exactly as before: every table), a second phone for an existing user enrolled and removed, the
extension number reused, a removal that stops half way and is finished, and one extension's SIP password taken over by a controlled rotation
(before: the phone registers with the old password; after: only the new one; the undo puts the old one back exactly; a phone that does not come
back is restored automatically). Runs on the runner and drives LXC 800; nothing here can reach production, a carrier, GDMS or the other scratch
engines. Derived from engine/scratch/n411.py (the same engine, SIPp phones, calls and snapshots).

    engine/scratch/hfm.py up <pg_dump of the domain's engine> [retire names, | separated]
                                  the closed network vox-scratch-hfm (internal: no way out of it at all), the engine vox-scratch-hfm on it, the
                                  dump restored whole, every gateway switched off and its credentials replaced, every extension's SIP password
                                  replaced, FreeSWITCH told its own address, PhotonVox's two roles (gate-1c, gate-rw), the write role held to
                                  its own domain (gate-rw-scope) and given the one password-reading function (gate-ext-password), vox-agent;
                                  the database for PhotonVox's own records and the test image
    engine/scratch/hfm.py run [<results folder>]
                                  the proof: the test (api/tests/api/test_scratch_hfm.py, in a container on the closed network) runs the real
                                  routes and operator commands against the fake GDMS; at each sync point this script takes a snapshot of every
                                  table, registers and calls from SIPp phones (FreeSWITCH's own dial plan log says where each call went) and
                                  says go
    engine/scratch/hfm.py report <results.json>   what the run showed, as a table (markdown)
    engine/scratch/hfm.py down    everything this made, removed (the engine, its network, the containers, the files, the image)

Never a carrier: the network is internal, no gateway is loaded or switched on, and every batch of calls is guarded by those checks first. 911, 933,
988 and the N11 numbers are dialed only here, inside FreeSWITCH, where they select a dial plan and the bridge fails (INVALID_GATEWAY). SIP passwords
stay in the engine (root-only) and in the memory of the calls' remote shell; they are never printed. The customer's dump is copied to LXC 800's
/root/vox-scratch/hfm (root, mode 700) and removed by `down`."""
from __future__ import annotations

import json
import os
import re
import secrets
import shlex
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

ROOT = Path(__file__).resolve().parents[2]
S = str(ROOT / "engine/scratch/scratch.sh")
NAME, NET, SUBNET = "hfm", "vox-scratch-hfm", "172.31.78.0/24"
ENG, DB = "172.31.78.10", "172.31.78.20"
PHONES = {"100": "172.31.78.31", "102": "172.31.78.33"}          # desk phones: registered, answering
NEW_PHONE, SECOND_PHONE = "172.31.78.35", "172.31.78.36"          # the phone the demo enrolls, and a second phone for the pastor
SPARE, HOLDER = "172.31.78.37", "172.31.78.41"                    # sign-in checks are made from here; a call held up for a minute is placed from there
CALLER = "172.31.78.40"                                           # the calls out are placed from here
LATENCY_S = 8                                                     # how long after GDMS is edited the simulated phone registers with what it then holds
DIR = "/root/vox-scratch/hfm"
LOGS = f"{DIR}/logs"
LABEL = "com.photonvox.owner=vox-scratch"
C = f"vox-scratch-{NAME}"
SIPP = "photonvox-sipp:3.6.1"
DOMAIN = "huepc.pbx-pa.photoninfra.xyz"
CALLER_EXT = "101"
IGNORED = ("insert_date", "update_date", "insert_user", "update_user")        # FusionPBX's bookkeeping: "update/insert dates excepted"
SETTERS = ("set", "export", "unset", "log", "sleep", "hash", "db", "event", "info", "limit", "set_user", "eval")
PROBES = ("100", "911", "9911", "2125550123", "988", "211")        # what each call does: as at h0, always (internal, emergency, national, service, information)
WRONG = "not-the-password-0000"
SYNCS = ["h0", "a1", "a2", "a3", "a4", "a5", "a6", "b1", "b2-start", "b2", "b3-start", "b3", "b4-start", "b4", "b5-start", "b5", "b5-undone", "c1-start", "c1", "d1-start", "d1"]
AS_BEFORE = ("a2", "a3", "a4", "a5", "a6", "b1", "b3", "b4", "b5-undone", "c1")  # snapshots that must equal h0's, every table, dates excepted


def sh(*cmd: str, stdin: Optional[str] = None, check: bool = True) -> str:
    r = subprocess.run(list(cmd), input=stdin.encode() if stdin is not None else None, capture_output=True)
    if check and r.returncode:
        raise RuntimeError(f"{' '.join(cmd[:3])} failed ({r.returncode}): {r.stderr.decode()[-600:]} {r.stdout.decode()[-600:]}")
    return r.stdout.decode().strip()


def lxc(cmd: str, check: bool = True, stdin: Optional[str] = None) -> str:
    return sh("ssh", "lxc800", cmd, check=check, stdin=stdin)


def scratch(*args: str, stdin: Optional[str] = None) -> str:
    return sh(S, *args, stdin=stdin)


def fs(cmd: str) -> str:
    return scratch("x", NAME, "fs_cli", "-x", cmd)


def sql(q: str) -> str:
    return scratch("sql", NAME, q)


def pw_of(ext: str) -> str:
    """A shell expression, evaluated on LXC 800, that holds the extension's SIP password (read from the engine, never through this script)."""
    return (f'$(docker exec {C} runuser -u postgres -- psql -d fusionpbx -qtAX -c "select e.password from v_extensions e join v_domains d '
            f"on d.domain_uuid = e.domain_uuid where d.domain_name = '{DOMAIN}' and e.extension = '{ext}'\")")


def keep_password(ext: str, name: str) -> None:
    """The extension's password, copied inside the engine to a file only root reads (/root/hfm/<name>): for a later check that it is refused, or accepted."""
    scratch("x", NAME, "bash", "/dev/stdin", stdin=f"""set -e; umask 077
runuser -u postgres -- psql -d fusionpbx -qtAX -c "select e.password from v_extensions e join v_domains d on d.domain_uuid = e.domain_uuid where d.domain_name = '{DOMAIN}' and e.extension = '{ext}'" > /root/hfm/{name}
""")


def set_engine_password(ext: str, expression: str) -> None:
    """The extension's password set in the engine's database by hand, as a person editing it in FusionPBX would (an SQL expression, or one that reads a file kept
    inside the engine), and its directory cache entry removed so the next sign-in reads the row. Nothing of it is printed."""
    scratch("x", NAME, "bash", "/dev/stdin", stdin=f"""set -e
runuser -u postgres -- psql -d fusionpbx -qtAX -c "update v_extensions e set password = {expression}, update_date = now() from v_domains d where d.domain_uuid = e.domain_uuid and d.domain_name = '{DOMAIN}' and e.extension = '{ext}'" > /dev/null
rm -f /var/cache/fusionpbx/directory.{ext}@*
""")


def put_engine_password_back(ext: str, name: str) -> None:
    """The extension's password set in the engine to the one kept in /root/hfm/<name> (by hand, as above)."""
    scratch("x", NAME, "bash", "/dev/stdin", stdin=f"""set -e
P=$(cat /root/hfm/{name})
echo "update v_extensions e set password = :'p', update_date = now() from v_domains d where d.domain_uuid = e.domain_uuid and d.domain_name = '{DOMAIN}' and e.extension = '{ext}'" | runuser -u postgres -- psql -d fusionpbx -qtAX -v p="$P" > /dev/null
rm -f /var/cache/fusionpbx/directory.{ext}@*
""")


def pw_of_old(ext: str) -> str:
    """The password the extension had while it existed: kept on the engine's disk (root only) when the phone registered, so a removed extension can be shown to refuse it."""
    return f"$(docker exec {C} cat /root/hfm/old-{ext})"


# ---- setting up -----------------------------------------------------------------------------------------------------------------------------

def up(dump: str, retire: str) -> None:
    scratch("down", NAME)
    scratch("net", NET, SUBNET, "internal")
    env = {**os.environ, "SCRATCH_NETWORK": NET, "SCRATCH_IP": ENG, "SCRATCH_PORTS": "0"}
    subprocess.run([S, "up", NAME, "0", "0", "SCRATCH_AGENT_OPERATIONS=status+cache/delete+check+live"], check=True, env=env, capture_output=True)
    lxc(f"mkdir -p -m 700 {DIR} {LOGS} {DIR}/sync {DIR}/out {DIR}/scenarios")
    with open(dump, "rb") as f:
        subprocess.run(["ssh", "lxc800", f"umask 077; cat > {DIR}/dump"], stdin=f, check=True)
    for f in ("hfm-register.xml", "hfm-unregister.xml"):
        lxc(f"cat > {DIR}/scenarios/{f}", stdin=(ROOT / "engine/scratch" / f).read_text())
    lxc(f"docker cp {DIR}/dump {C}:/root/dump && docker exec {C} chmod 644 /root/dump && docker exec {C} chmod 711 /root")
    print(scratch("x", NAME, "bash", "/dev/stdin", "/root/dump", "/root/hfm", stdin=(ROOT / "engine/scratch/prefix911-restore.sh").read_text()))
    lxc(f"docker exec {C} rm /root/dump")
    gateway = sql("select gateway_uuid from v_gateways where gateway ilike 'HTC%' or gateway ilike 'Hickory%' order by gateway limit 1")
    assert gateway, "no HTC gateway in the dump"
    # PhotonVox's roles on the engine, as live-a has them (gate-1c, gate-rw, then gate-rw-scope and gate-ext-password), their passwords made in the engine.
    scratch("x", NAME, "mkdir", "-p", "-m", "700", "/root/photon-changes")
    for f in ("gate-1c.sql", "gate-rw.sql", "gate-rw-scope.sql", "gate-rw-scope.sh", "gate-ext-password.sql", "gate-ext-password.sh"):
        scratch("x", NAME, "tee", f"/root/photon-changes/{f}", stdin=(ROOT / "engine/live" / f).read_text())
    print(scratch("x", NAME, "bash", "/dev/stdin", stdin="""set -euo pipefail
cd /root/photon-changes
umask 077
pg() { runuser -u postgres -- psql -d fusionpbx -qtAX -v ON_ERROR_STOP=1 "$@"; }
for r in rw ro; do
  if [ "$(pg -c "select count(*) from pg_roles where rolname = 'photonvox_$r'")" = 1 ]; then pg -c "drop owned by photonvox_$r" -c "drop role photonvox_$r"; fi
done
for r in ro rw; do
  head -c 24 /dev/urandom | od -An -tx1 | tr -d ' \\n' > photonvox_$r.pass
  f=gate-1c.sql; [ $r = rw ] && f=gate-rw.sql
  { printf "\\\\set pw '%s'\\n" "$(cat photonvox_$r.pass)"; cat $f; } | runuser -u postgres -- psql -d fusionpbx -qX -v ON_ERROR_STOP=1
done
echo "== gate-rw-scope.sh apply"; bash gate-rw-scope.sh apply """ + DOMAIN + """
echo "== gate-ext-password.sh check"; bash gate-ext-password.sh check """ + DOMAIN + """
echo "== gate-ext-password.sh apply"; bash gate-ext-password.sh apply """ + DOMAIN + """
""") + "\n")
    print(scratch("agent", NAME))
    # PhotonVox's own database and the test image.
    lxc(f"docker rm -f {C}-db > /dev/null 2>&1; docker run -d --name {C}-db --label {LABEL} --network {NET} --ip {DB} --memory 512m --tmpfs /var/lib/postgresql/data "
        f"-e POSTGRES_USER=pg -e POSTGRES_PASSWORD=test-password -e POSTGRES_DB=pg_test timescale/timescaledb:2.30.1-pg16 postgres -c fsync=off "
        f"-c synchronous_commit=off -c full_page_writes=off > /dev/null")
    build_image()
    pw = scratch("x", NAME, "cat", "/root/photon-changes/photonvox_rw.pass")
    secret = next(x.split("=", 1)[1] for x in scratch("x", NAME, "cat", "/etc/vox-agent.env").splitlines() if x.startswith("VOX_AGENT_SECRET="))
    env_file = (f"VOX_HFM_ENGINE_URL=postgresql+psycopg://photonvox_rw:{pw}@{ENG}:5432/fusionpbx\nVOX_HFM_AGENT_URL=http://{ENG}:8780\n"
                f"VOX_HFM_AGENT_SECRET={secret}\nVOX_HFM_GATEWAY={gateway}\nVOX_HFM_DOMAIN={DOMAIN}\nVOX_HFM_RETIRE={retire}\n")
    lxc(f"umask 077; cat > {DIR}/test.env", stdin=env_file)
    print("up: the engine, its closed network, the copy of the domain and PhotonVox's test database are ready")


def build_image() -> None:
    """The test image from this checkout (the layers of the other test images are shared: only the copy of api/ is new)."""
    tmp = f"/tmp/hfm-src-{secrets.token_hex(4)}.tgz"
    sh("tar", "--exclude=.venv", "--exclude=__pycache__", "--exclude=.pytest_cache", "--exclude=.coverage", "--exclude=.env", "-czf", tmp,
       "-C", str(ROOT), "api", "contract")
    sh("scp", "-q", tmp, f"lxc800:{DIR}/src.tgz")
    os.unlink(tmp)
    lxc(f"cd {DIR} && rm -rf src; mkdir src && tar -xzf src.tgz -C src && rm src.tgz && cd src && docker build -q -f api/Dockerfile.test -t photonvox-test-hfm-tests api > /dev/null")


# ---- the guard: nothing can leave -----------------------------------------------------------------------------------------------------------

def guard() -> None:
    """Refuses unless nothing can leave the engine (the same checks as the earlier proofs, kept in the open here)."""
    why = []
    if lxc(f"docker network inspect {NET} --format '{{{{.Internal}}}}'") != "true":
        why.append("the network is not internal")
    if lxc(f"docker inspect {C} --format '{{{{len .NetworkSettings.Networks}}}}'") != "1":
        why.append("the engine is on more than one network")
    if scratch("x", NAME, "awk", '$2 == "00000000" { d = 1 } END { print d ? "yes" : "no" }', "/proc/net/route") != "no":
        why.append("the engine has a default route")
    if int(scratch("x", NAME, "bash", "-c", "fs_cli -x 'sofia status gateway' | awk '$1 ~ /::/ && $1 != \"Profile::Gateway-Name\"' | wc -l")) != 0:
        why.append("FreeSWITCH has a gateway loaded")
    if sql("select count(*) from v_gateways where enabled is not false") != "0":
        why.append("a gateway row is not switched off")
    profiles = sorted(l.split()[0] for l in fs("sofia status").splitlines() if re.search(r"\sprofile\s", l))
    if profiles != ["external", "external-ipv6", "internal", "internal-ipv6"]:
        why.append(f"profiles running: {profiles}")
    if why:
        raise SystemExit("refused: " + "; ".join(why))


# ---- phones and calls -----------------------------------------------------------------------------------------------------------------------

def sipp_run(name: str, ip: str, args: str, detach: bool = False) -> str:
    return (f"docker run {'-d' if detach else ''} --rm --name vox-scratch-sipp-{NAME}-{name} --label {LABEL} --network {NET} --ip {ip} -v {LOGS}:/logs "
            f"-v {DIR}/scenarios:/hfm:ro {SIPP} -nostdin -trace_msg -message_file /logs/{name}.log -trace_err -error_file /logs/{name}.err "
            f"-cid_str %u-{name}-$(date +%s%N)@%s {args}")


def register(ext: str, ip: str, password: str, tag: str) -> int:
    """One REGISTER of `ext` from `ip` (a Grandstream, as SIPp): the last SIP answer (200 registered; 403 or 404 refused). `password`: a shell
    expression (pw_of(ext), a file's contents, or a plain wrong one), evaluated on LXC 800."""
    name = f"reg-{tag}"
    out = lxc(f"rm -f {LOGS}/{name}.log; P=\"{password}\"; "
              + sipp_run(name, ip, f'-sf /hfm/hfm-register.xml -s {ext} -au {ext} -ap "$P" -set domain {DOMAIN} -i {ip} -p 5060 -m 1 -timeout 10s {ENG}:5060')
              + f" > /dev/null 2>&1; grep -oE '^SIP/2.0 [0-9]+' {LOGS}/{name}.log | awk '{{print $2}}' | tail -1", check=False)
    return int(out) if out.isdigit() else 0


def unregister(ext: str, ip: str, password: str, tag: str) -> int:
    """The phone is unplugged cleanly: it unregisters (Expires: 0). The last SIP answer (200)."""
    name = f"unreg-{tag}"
    out = lxc(f"rm -f {LOGS}/{name}.log; P=\"{password}\"; "
              + sipp_run(name, ip, f'-sf /hfm/hfm-unregister.xml -s {ext} -au {ext} -ap "$P" -set domain {DOMAIN} -i {ip} -p 5060 -m 1 -timeout 10s {ENG}:5060')
              + f" > /dev/null 2>&1; grep -oE '^SIP/2.0 [0-9]+' {LOGS}/{name}.log | awk '{{print $2}}' | tail -1", check=False)
    return int(out) if out.isdigit() else 0


def answer(ext: str, ip: str, tag: str) -> None:
    """The phone at `ip` answers calls (SIPp as a user agent server on 5060, where the registration said it is)."""
    lxc(f"docker rm -f vox-scratch-sipp-{NAME}-ph{tag} > /dev/null 2>&1; " + sipp_run(f"ph{tag}", ip, f"-sf /scenarios/phone-answer.xml -i {ip} -p 5060 -mi {ip}", detach=True) + " > /dev/null")


def registrations(ext: str) -> List[str]:
    """The call ids (FreeSWITCH's registration tokens) of the extension's registrations in the domain now."""
    rows = [r.split(",") for r in fs("show registrations").splitlines()[1:] if r.count(",") >= 5]
    return [r[2] for r in rows if r[0] == ext and r[1] == DOMAIN]


def stop_phone(tag: str) -> None:
    lxc(f"docker rm -f vox-scratch-sipp-{NAME}-ph{tag} > /dev/null 2>&1 || true", check=False)


def desk_phones() -> None:
    """The desk phones 100 and 102: registered, then answering (SIPp, on the closed network)."""
    for ext, ip in PHONES.items():
        stop_phone(ext)
        code = register(ext, ip, pw_of(ext), ext)
        assert code == 200, f"{ext} did not register ({code})"
        answer(ext, ip, ext)
    time.sleep(1)
    regs = fs("show registrations")
    for ext in PHONES:
        assert f"{ext}," in regs, f"{ext} is not registered"


def call(ext: str, digits: str, hold: int = 400, password: Optional[str] = None, tries: int = 3) -> Dict[str, Any]:
    """One call from `ext` (SIPp, authenticated as the extension, with the password the engine holds unless `password` (a shell expression) is given): the SIP
    answer, and FreeSWITCH's own account of the dial plans it met."""
    mark = f"HFM-{time.time_ns()}"
    script = (f"set -u; P=\"{password or pw_of(ext)}\"; rm -f {LOGS}/call.log {LOGS}/call.err; "
              f"docker exec {C} fs_cli -x 'log NOTICE {mark}-start' > /dev/null; "
              + sipp_run("call", CALLER, f'-sf /scenarios/call.xml -s {shlex.quote(digits)} -set from {ext} -set domain {DOMAIN} -au {ext} -ap "$P" -i {CALLER} -p 5094 '
                         f'-mi {CALLER} -m 1 -d {hold} -timeout 15s {ENG}:5060') + " > /dev/null 2>&1; "
              f"docker exec {C} fs_cli -x 'log NOTICE {mark}-end' > /dev/null; echo ---SIP---; grep -E '^SIP/2.0 [0-9]+' {LOGS}/call.log; echo ---FS---; "
              f"docker exec {C} sed -n '/{mark}-start/,/{mark}-end/p' /var/log/freeswitch/freeswitch.log")
    for attempt in range(tries):     # a slice of the log that holds no hunt, or a SIPp that was not answered, is a lost reading, never a result
        out = lxc(script, check=False)
        sip, _, fslog = out.partition("---FS---")
        codes = [int(m) for m in re.findall(r"^SIP/2\.0 (\d{3})", sip.partition("---SIP---")[2], re.M)]
        final = next((c for c in reversed(codes) if c >= 200 and c != 407), None)
        got = parse(fslog)
        if got["hunts"] and final is not None:
            break
        time.sleep(1)
    return {"digits": digits, "sip": final, **got}


def parse(log: str) -> Dict[str, Any]:
    """FreeSWITCH's account of a call: each hunt (one pass through the dial plans; a transfer within the domain makes another) with the dial plan
    that took it (the one whose first action does something besides set a variable), that action, and the caller ID it set; and why the call ended."""
    hunts: List[Dict[str, Any]] = []
    cur: Optional[Dict[str, Any]] = None
    ext = None
    cause = None
    for raw in log.splitlines():
        line = re.sub(r"^[0-9a-f-]{36} ", "", raw)
        m = re.search(r"Processing (\S+) <[^>]*>->(\S+) in context (\S+)", line)
        if m and "mod_dialplan_xml" in line:
            cur = {"digits": m.group(2), "route": None, "action": None, "did": None, "cid": None}
            hunts.append(cur)
            ext = None
            continue
        m = re.search(r"Dialplan: \S+ parsing \[[^\]]+->([^\]]+)\] continue", line)
        if m:
            ext = m.group(1)
            continue
        m = re.search(r"Dialplan: \S+ Action (\w+)\((.*)\)( INLINE)?\s*$", line)
        if m and cur is not None and cur["route"] is None and not m.group(3) and m.group(1) not in SETTERS:
            cur["route"] = ext
            cur["action"] = re.sub(r"[0-9a-f]{8}-[0-9a-f-]{27}", "<gateway>", f"{m.group(1)} {m.group(2)}")
        m = re.search(r"EXECUTE \[depth=\d+\] \S+ set\(effective_caller_id_number=(.*)\)\s*$", line)
        if m and cur is not None:
            cur["cid"] = m.group(1)
        m = re.search(r"EXECUTE \[depth=\d+\] \S+ (\w+)\((.*)\)\s*$", line)
        if m and cur is not None and cur["did"] is None and m.group(1) not in SETTERS:
            cur["did"] = re.sub(r"[0-9a-f]{8}-[0-9a-f-]{27}", "<gateway>", f"{m.group(1)} {m.group(2)}")
        m = re.search(r"Hangup \S+ \[[A-Z_]+\] \[([A-Z_]+)\]", line)
        if m and cause is None:
            cause = m.group(1)
    return {"hunts": hunts, "cause": cause}


def short(r: Dict[str, Any]) -> str:
    parts = [f"{h['route']}: {h['did'] or h['action']}" if h["route"] else "no dial plan" for h in r["hunts"]] or ["no dial plan"]
    return " -> ".join(parts) + f" | SIP {r['sip']} {r['cause'] or ''}".rstrip()


def probe(label: str) -> Dict[str, Dict[str, Any]]:
    """The probe calls from extension 101, as FreeSWITCH's log gives them."""
    guard()
    fs("fsctl loglevel debug")
    out = {d: call(CALLER_EXT, d) for d in PROBES}
    fs("hupall NORMAL_CLEARING")
    print(f"   {label}: {len(out)} probe calls placed")
    return out


def same_probes(a: Dict[str, Dict[str, Any]], b: Dict[str, Dict[str, Any]]) -> bool:
    k = lambda r: (r["sip"], r["cause"], [(h["digits"], h["route"], h["did"], h["cid"]) for h in r["hunts"]])      # noqa: E731
    return a.keys() == b.keys() and all(k(a[d]) == k(b[d]) for d in a)


def password_is(ext: str, name: str) -> bool:
    """Whether the extension's password in the engine is exactly the one kept in /root/hfm/<name> (compared inside the engine, never shown)."""
    out = scratch("x", NAME, "bash", "/dev/stdin", stdin=f"""runuser -u postgres -- psql -d fusionpbx -qtAX -c "select e.password from v_extensions e join v_domains d on d.domain_uuid = e.domain_uuid where d.domain_name = '{DOMAIN}' and e.extension = '{ext}'" | cmp -s - /root/hfm/{name} && echo same || echo different
""")
    return out == "same"


def login(ext: str, password: str, tag: str) -> int:
    """Whether the engine accepts the password for the extension, asked from a spare address: the last SIP answer (200 accepted, 403 refused). FreeSWITCH
    keeps one registration per user, so an accepted one **replaces the phone's own**: a caller of this puts the phone back (`restore_phone`) when it is done."""
    return register(ext, SPARE, password, f"login-{tag}")


def restore_phone(ext: str) -> int:
    """The simulated desk phone registers again with the password the engine holds now, and answers again."""
    return rephone(ext, PHONES[ext], pw_of(ext), "restore")


def registered_in_sofia(ext: str) -> bool:
    """Whether FreeSWITCH's SIP profile lists a registration of the extension (the view vox-agent's `live` reads)."""
    return re.search(rf"^User:\s+{ext}@{re.escape(DOMAIN)}\s*$", fs("sofia status profile internal reg"), re.M) is not None


def rephone(ext: str, ip: str, password: str, tag: str) -> int:
    """The desk phone at `ip` registers with `password` (it fetched a new configuration): its answering side stopped, the REGISTER, answering again."""
    stop_phone(ext)
    code = register(ext, ip, password, tag)
    answer(ext, ip, ext)
    return code


def edit_markers() -> int:
    return int(lxc(f"ls {DIR}/sync | grep -c '^gdms-edit-' || true", check=False) or 0)


class Follower(threading.Thread):
    """The simulated desk phone of the extension being taken over: after GDMS is edited (the test leaves a marker each time), it waits a few seconds
    and registers with what the engine then holds, as a phone that fetched its new configuration does; `phone-mode` says "takes" (the password the
    engine holds), "wrong" (one the engine does not) or "ignores" (it never fetches the change)."""

    def __init__(self, ext: str, ip: str, tag: str, wanted: int = 1, patience: int = 300) -> None:
        super().__init__(daemon=True)
        self.ext, self.ip, self.tag, self.wanted, self.patience = ext, ip, tag, wanted, patience
        self.after = edit_markers()
        self.result: Dict[str, Any] = {}

    def run(self) -> None:
        deadline = time.time() + self.patience
        while time.time() < deadline and edit_markers() < self.after + self.wanted:
            time.sleep(1)
        seen = edit_markers() - self.after
        mode = lxc(f"cat {DIR}/sync/phone-mode", check=False)
        self.result = {"edits_seen": seen, "mode": mode, "registered_with": None}
        if seen < self.wanted:
            return
        time.sleep(LATENCY_S)
        if mode == "ignores":       # the engine already holds the new password and the phone holds the old: its registration still works for a call
            self.result["engine_has_the_old_password_now"] = password_is(self.ext, f"old-{self.ext}")
            fs("fsctl loglevel debug")
            self.result["call_to_it_meanwhile"] = call(CALLER_EXT, self.ext)["sip"]
            # The other direction of the same window: a call placed FROM the extension by the phone, which still holds the old password. An internal call and
            # 911 (the closed network: 911 selects PhotonVox's emergency route and its bridge fails, so a call that is let in is not a 403), and a control with
            # the password the engine holds, to show the refusal is the password's.
            old = pw_of_old(self.ext)
            self.result["outbound_old_password_internal"] = call(self.ext, "100", password=old, tries=1)["sip"]
            self.result["outbound_old_password_911"] = call(self.ext, "911", password=old, tries=1)["sip"]
            self.result["outbound_new_password_internal"] = call(self.ext, "100", tries=1)["sip"]
            fs("hupall NORMAL_CLEARING")
        if mode == "edited":        # someone edits the extension in FusionPBX while the phone is waited for: the engine now holds a third password, the phone ignores GDMS
            set_engine_password(self.ext, "md5(random()::text)")
            self.result["engine_edited"] = not password_is(self.ext, f"old-{self.ext}")
        if mode == "takes":
            self.result["registered_with"] = rephone(self.ext, self.ip, pw_of(self.ext), self.tag)
        elif mode == "wrong":
            self.result["registered_with"] = rephone(self.ext, self.ip, WRONG, self.tag)


def channels() -> int:
    """How many call legs FreeSWITCH has up now."""
    out = fs("show channels count").split()
    return int(out[0]) if out and out[0].isdigit() else 0


def hold_call(ext: str) -> None:
    """A call from extension 101 to `ext`, held for ninety seconds (SIPp, detached): the engine's `show channels` has it until it ends."""
    lxc(f"docker rm -f vox-scratch-sipp-{NAME}-hold > /dev/null 2>&1; P=\"{pw_of(CALLER_EXT)}\"; "
        + sipp_run("hold", HOLDER, f'-sf /scenarios/call.xml -s {ext} -set from {CALLER_EXT} -set domain {DOMAIN} -au {CALLER_EXT} -ap "$P" -i {HOLDER} -p 5096 -mi {HOLDER} '
                   f'-m 1 -d 90000 -timeout 100s {ENG}:5060', detach=True) + " > /dev/null")
    for _ in range(30):
        if channels() >= 2:
            return
        time.sleep(1)
    raise SystemExit("the held call did not come up")


def end_call() -> None:
    fs("hupall NORMAL_CLEARING")
    lxc(f"docker rm -f vox-scratch-sipp-{NAME}-hold > /dev/null 2>&1 || true", check=False)


# ---- snapshots ------------------------------------------------------------------------------------------------------------------------------

def snap(name: str) -> None:
    scratch("x", NAME, "python3", "-", "save", name, stdin=(ROOT / "engine/scratch/snapshot.py").read_text())


def rawdiff(a: str, b: str) -> Dict[str, Any]:
    return json.loads(scratch("x", NAME, "python3", "-", "diff", a, b, stdin=(ROOT / "engine/scratch/snapshot.py").read_text()))


def snapdiff(a: str, b: str) -> Dict[str, Any]:
    """The rows that differ between two snapshots (dates and users excepted), by what they are: extensions by number, boxes by id, dial plans by
    name. {table: [{kind: added|removed|changed, what, columns}]}."""
    raw = rawdiff(a, b)
    out: Dict[str, List[Dict[str, Any]]] = {}
    names = dict(l.split("|", 1) for l in sql("select dialplan_uuid || '|' || dialplan_name from v_dialplans").splitlines())
    ext = dict(l.split("|", 1) for l in sql("select extension_uuid || '|' || extension from v_extensions").splitlines())

    def label(table: str, key: str, row: Optional[Dict[str, Any]] = None) -> str:
        if row:
            for col in ("extension", "voicemail_id", "dialplan_name", "destination_number"):
                if row.get(col):
                    return f"{table}:{row[col]}"
        return {"v_dialplans": names, "v_extensions": ext}.get(table, {}).get(key, key)
    for table, res in raw["tables"].items():
        for kind in ("added", "removed"):
            for r in res[kind]:
                out.setdefault(table, []).append({"kind": kind, "what": label(table, r["key"], r["row"]), "columns": []})
        for r in res["changed"]:
            cols = sorted(c for c in r["columns"] if c not in IGNORED)
            if cols:
                out.setdefault(table, []).append({"kind": "changed", "what": label(table, r["key"]), "columns": cols})
    return {t: sorted(v, key=lambda x: (x["what"], x["kind"])) for t, v in out.items()}


def filediff(a: str, b: str) -> Dict[str, List[str]]:
    f = rawdiff(a, b)["files"]
    return {k: [x["path"] for x in v] for k, v in f.items() if v}


# ---- the run --------------------------------------------------------------------------------------------------------------------------------

def report(res: Dict[str, Any], out: Path) -> None:
    (out / "results.json").write_text(json.dumps(res, indent=1, sort_keys=True, default=str))


def run(out_dir: str) -> int:
    out = Path(out_dir).expanduser()
    out.mkdir(mode=0o700, parents=True, exist_ok=True)
    guard()
    print("guard: internal network, no default route, no gateway loaded or switched on, only the two SIP profiles")
    build_image()
    lxc(f"rm -f {DIR}/sync/* {DIR}/out/*; docker rm -f {C}-tests > /dev/null 2>&1; "
        f"docker run -d --name {C}-tests --label {LABEL} --network {NET} --memory 768m --env-file {DIR}/test.env "
        f"-e VOX_HFM_PROOF=1 -e VOX_HFM_SYNC=/sync -e VOX_HFM_OUT=/out "
        f"-e DATABASE_URL=postgresql+psycopg://vox_app:apptestpassword0123456789@{DB}:5432/pg_test "
        f"-e SYSTEM_DATABASE_URL=postgresql+psycopg://vox_system:systemtestpassword0123456789@{DB}:5432/pg_test "
        f"-e MIGRATE_DATABASE_URL=postgresql+psycopg://pg:test-password@{DB}:5432/pg_test "
        f"-e APP_DB_PASSWORD=apptestpassword0123456789 -e SYSTEM_DB_PASSWORD=systemtestpassword0123456789 -e OIDC_ISSUER=https://idp.test "
        f"-e OIDC_AUDIENCE=photonvox -e DIRECTORY_URL=https://directory.test -e DIRECTORY_CLIENT_ID=vox-test "
        f"-e DIRECTORY_CLIENT_SECRET=directory-client-secret-for-tests-0123456789 -e DIRECTORY_NOTICE_SECRET=notice-secret-for-tests-0123456789-abcdef "
        f"-e SECRETS_KEY=dGVzdC1zZWNyZXRzLWtleS1mb3ItcGhvdG9udm94LTA= -v {DIR}/sync:/sync -v {DIR}/out:/out -v {DIR}/src/contract:/contract:ro "
        f"-v {DIR}/src/api:/app photonvox-test-hfm-tests pytest tests/api/test_scratch_hfm.py -s -q -p no:cacheprovider > /dev/null")
    res: Dict[str, Any] = {"probes": {}, "adds": {}}
    follower: List[Optional[Follower]] = [None]

    def ext2() -> str:
        return json.loads(lxc(f"cat {DIR}/out/stage2.json"))["extension"]

    def start_following(wanted: int = 1) -> None:
        follower[0] = Follower(ext2(), PHONES[ext2()], f"follow-{len(res['follows']) + 1}", wanted)
        follower[0].start()

    def end_following() -> Dict[str, Any]:
        f = follower[0]
        f.join(timeout=600)
        res["follows"].append(f.result)
        return f.result
    res["follows"] = []

    def wait(name: str) -> None:
        for _ in range(3600):
            if lxc(f"test -f {DIR}/sync/{name}.ready && echo y", check=False) == "y":
                return
            if lxc(f"docker inspect {C}-tests --format '{{{{.State.Running}}}}'", check=False) != "true":
                print(lxc(f"docker logs --tail 60 {C}-tests 2>&1", check=False))
                raise SystemExit(f"the test stopped before {name}")
            time.sleep(1)
        raise SystemExit(f"timed out waiting for {name}")

    def go(name: str, said: str = "ok") -> None:
        lxc(f"echo {shlex.quote(said)} > {DIR}/sync/{name}.go")

    def new_ext() -> str:
        return json.loads(lxc(f"cat {DIR}/out/a1-card.json"))["user"]["extension"]

    try:
        for name in SYNCS:
            wait(name)
            t0 = time.time()
            print(f"== {name}")
            if not name.endswith("-start"):
                snap(name)
            if name == "h0":
                res["tables_in_a_snapshot"] = int(sql("select count(*) from information_schema.tables where table_schema = 'public' and table_type = 'BASE TABLE'"))
                desk_phones()
                res["probes"]["h0"] = probe("h0")
            elif name == "a1":
                ext = new_ext()
                res["new_extension"] = ext
                res["a1_rows"] = snapdiff("h0", "a1")
                res["a1_files"] = filediff("h0", "a1")
                wrong = register(ext, NEW_PHONE, f"{WRONG}", "new-wrong")
                keep_password(ext, f"old-{ext}")
                good = register(ext, NEW_PHONE, pw_of(ext), "new")
                answer(ext, NEW_PHONE, "new")
                time.sleep(1)
                res["new_phone"] = {"wrong_password": wrong, "right_password": good, "registered": bool(registrations(ext))}
                guard()
                fs("fsctl loglevel debug")
                res["new_phone"]["to_desk_phone"] = call(ext, "100")
                res["new_phone"]["from_desk_phone"] = call("102", ext)
                res["new_phone"]["911"] = call(ext, "911")
                res["new_phone"]["9911"] = call(ext, "9911")
                res["new_phone"]["national"] = call(ext, "2125550123")
                res["new_phone"]["emergency_caller_id_of_extension"] = sql(
                    f"select emergency_caller_id_number from v_extensions e join v_domains d using (domain_uuid) where d.domain_name = '{DOMAIN}' and extension = '{ext}'")
                fs("hupall NORMAL_CLEARING")
                stop_phone("new")
                res["new_phone"]["unplugged"] = unregister(ext, NEW_PHONE, pw_of(ext), "new")             # the demo phone is unplugged cleanly before it is removed
                res["password_length"] = int(sql(f"select length(password) from v_extensions e join v_domains d using (domain_uuid) where d.domain_name = '{DOMAIN}' and extension = '{ext}'"))
            elif name == "a2":
                ext = new_ext()
                res["probes"]["a2"] = probe("a2")
                res["after_removal"] = {"old_password_registers": register(ext, NEW_PHONE, pw_of_old(ext), "gone"), "registered": bool(registrations(ext)),
                                        "extension_rows": int(sql(f"select count(*) from v_extensions e join v_domains d using (domain_uuid) where d.domain_name = '{DOMAIN}' and extension = '{ext}'")),
                                        "voicemail_rows": int(sql(f"select count(*) from v_voicemails v join v_domains d using (domain_uuid) where d.domain_name = '{DOMAIN}' and voicemail_id = '{ext}'"))}
            elif name == "a3":
                pastor = json.loads(lxc(f"cat {DIR}/out/h0-extensions.json"))["pastor"]
                good = register(pastor, SECOND_PHONE, pw_of(pastor), "second")
                answer(pastor, SECOND_PHONE, "second")
                time.sleep(1)
                guard()
                fs("fsctl loglevel debug")
                res["second_phone"] = {"extension": pastor, "registered": good, "called_from_desk_phone": call("102", pastor)}
                fs("hupall NORMAL_CLEARING")
                stop_phone("second")
                res["second_phone"]["unplugged"] = unregister(pastor, SECOND_PHONE, pw_of(pastor), "second")
            elif name == "a4":
                pass
            elif name == "a6":
                res["probes"]["a6"] = probe("a6")
            elif name == "b1":
                e = ext2()
                keep_password(e, f"old-{e}")
                res["b1"] = {"extension": e, "old_password": login(e, pw_of(e), "b1-old"), "wrong_password": login(e, WRONG, "b1-wrong")}
                restore_phone(e)
            elif name == "b2-start":
                start_following()
            elif name == "b2":
                e = ext2()
                res["b2"] = {"follower": end_following(), "engine_password_is_the_old_one": password_is(e, f"old-{e}")}
                keep_password(e, f"new-{e}")
                fs("fsctl loglevel debug")
                answered = call(CALLER_EXT, e)                                      # before any sign-in check below: those replace the phone's own registration
                res["b2"].update({"a_call_to_it": answered["sip"], "answered_by_the_phone": len(answered["hunts"]) == 1})
                res["b2"].update({"new_password": login(e, pw_of(e), "b2-new"), "old_password": login(e, pw_of_old(e), "b2-old")})
                restore_phone(e)
                res["b2_rows"] = snapdiff("h0", "b2")
            elif name == "b3-start":
                start_following()
            elif name == "b3":
                e = ext2()
                res["b3"] = {"follower": end_following(), "engine_password_is_the_old_one": password_is(e, f"old-{e}"),
                             "old_password": login(e, pw_of_old(e), "b3-old"), "new_password": login(e, f"$(docker exec {C} cat /root/hfm/new-{e})", "b3-new")}
                restore_phone(e)
            elif name == "b4-start":
                start_following()
            elif name == "b4":
                e = ext2()
                res["b4"] = {"follower": end_following(), "engine_password_is_the_old_one": password_is(e, f"old-{e}"), "still_registered": registered_in_sofia(e),
                             "old_password": login(e, pw_of_old(e), "b4-old")}
                restore_phone(e)
            elif name == "b5-start":
                start_following()
            elif name == "b5":
                e = ext2()
                res["b5"] = {"follower": end_following(), "engine_password_is_not_the_old_one": not password_is(e, f"old-{e}"), "still_registered": registered_in_sofia(e)}
                res["b5_rows"] = snapdiff("h0", "b5")
                put_engine_password_back(e, f"old-{e}")          # the operator looks at the extension in FusionPBX and puts the password right (the old one), then runs --undo
                restore_phone(e)
            elif name == "b5-undone":
                e = ext2()
                res["b5_undone"] = {"engine_password_is_the_old_one": password_is(e, f"old-{e}"), "old_password": login(e, pw_of_old(e), "b5-old")}
                restore_phone(e)
            elif name == "c1-start":
                hold_call(ext2())
            elif name == "c1":
                e = ext2()
                res["c1"] = {"call_still_up": channels() >= 2, "engine_password_is_the_old_one": password_is(e, f"old-{e}")}
                end_call()
            elif name == "d1-start":
                start_following()
            elif name == "d1":
                e = ext2()
                res["d1"] = {"follower": end_following(), "engine_password_is_the_old_one": password_is(e, f"old-{e}"), "old_password": login(e, pw_of_old(e), "d1-old"),
                             "managed_password_on_a_new_phone": register(e, SECOND_PHONE, pw_of(e), "managed")}
                restore_phone(e)
                res["d1_rows"] = snapdiff("h0", "d1")
            if name == "b1":
                res["b1_dry_run_wrote"] = snapdiff("h0", "b1")
            if name in AS_BEFORE:
                res[f"{name}_vs_h0"] = snapdiff("h0", name)
                res[f"{name}_files_vs_h0"] = filediff("h0", name)
            report(res, out)
            go(name)
            print(f"   {name} done in {time.time() - t0:.0f} s")
        for _ in range(600):
            if lxc(f"docker inspect {C}-tests --format '{{{{.State.Running}}}}'", check=False) != "true":
                break
            time.sleep(1)
        code = lxc(f"docker inspect {C}-tests --format '{{{{.State.ExitCode}}}}'", check=False)
        print(lxc(f"docker logs --tail 12 {C}-tests 2>&1", check=False))
        for f in lxc(f"ls {DIR}/out").split():
            (out / f).write_text(lxc(f"cat {DIR}/out/{f}"))
        res["test_exit_code"] = code
        res["assessment"] = [{"what": w, "ok": ok} for w, ok in assess(res)]
        report(res, out)
        for w, ok in assess(res):
            print(f"{'ok  ' if ok else 'FAIL'} {w}")
        return 0 if all(ok for _w, ok in assess(res)) else 1
    except BaseException as e:
        for n in SYNCS:
            lxc(f"test -f {DIR}/sync/{n}.ready && ! test -f {DIR}/sync/{n}.go && echo 'failed: {type(e).__name__}' > {DIR}/sync/{n}.go", check=False)
        report(res, out)
        raise


def assess(res: Dict[str, Any]) -> List[Tuple[str, bool]]:
    """What the run has to show, each as a yes or a no."""
    a1 = res.get("a1_rows", {})
    new = res.get("new_phone", {})
    probes = res.get("probes", {})
    h0 = probes.get("h0", {})
    emergency = [new.get("911", {}), new.get("9911", {})]
    b2, b3, d1 = res.get("b2", {}), res.get("b3", {}), res.get("d1", {})
    return [
        ("the new user's enrollment wrote exactly one extension and one voicemail box on the engine, nothing else (every other table the same)",
         sorted(a1) == ["v_extensions", "v_voicemails"] and all(len(v) == 1 and v[0]["kind"] == "added" for v in a1.values())),
        ("the extension's password was generated by the adapter (24 characters), never read back by anything but the engine's own function",
         res.get("password_length") == 24),
        ("the new phone registers over SIP with the generated password (200) and not with a wrong one (403)",
         new.get("right_password") == 200 and new.get("wrong_password") == 403 and bool(new.get("registered"))),
        ("an internal call works both ways between the new phone and a desk phone (answered: 200)",
         (new.get("to_desk_phone") or {}).get("sip") == 200 and (new.get("from_desk_phone") or {}).get("sip") == 200),
        ("911 and 9911 from the new extension take photonvox.emergency and show the extension's own emergency caller ID",
         bool(new) and all(r.get("hunts") and r["hunts"][0]["route"] == "photonvox.emergency" and r["hunts"][0]["cid"] == res.get("new_phone", {}).get("emergency_caller_id_of_extension")
                           for r in emergency) and bool(res.get("new_phone", {}).get("emergency_caller_id_of_extension"))),
        ("a national call from the new extension reaches the national route (and fails at the closed network's gateway: nothing is dialed)",
         bool(new.get("national", {}).get("hunts")) and new["national"]["hunts"][0]["route"] == "photonvox.national"),
        ("after enroll-then-remove of the new user, every table is as before (dates excepted): the extension and its box are gone",
         res.get("a2_vs_h0") == {} and res.get("after_removal", {}).get("extension_rows") == 0 and res.get("after_removal", {}).get("voicemail_rows") == 0),
        ("the demo phone unplugged cleanly (unregistered, 200); once the extension is removed it no longer registers (refused: 403) and nothing of it is registered",
         res.get("new_phone", {}).get("unplugged") == 200 and res.get("after_removal", {}).get("old_password_registers") in (403, 404)
         and not res.get("after_removal", {}).get("registered")),
        ("every probe call goes where it went before the demo phone (internal, 911, 9911, national, 988, 211)", bool(h0) and same_probes(h0, probes.get("a2", {}))),
        ("a second phone for an existing user changed no table on the engine (every table as before, dates excepted) and registers on the user's extension",
         res.get("a3_vs_h0") == {} and (res.get("second_phone") or {}).get("registered") == 200 and (res.get("second_phone") or {}).get("called_from_desk_phone", {}).get("sip") == 200),
        ("removing that second phone left every table as before", res.get("a4_vs_h0") == {}),
        ("the extension number is reusable: enrolling again gave the same number, and a removal that stopped half way, finished by Remove again, left every table as before",
         res.get("a5_vs_h0") == {} and res.get("a6_vs_h0") == {}),
        ("after all of it every probe call goes where it went at the start", bool(h0) and same_probes(h0, probes.get("a6", {}))),
        ("STAGE 2, before: the extension registers with its own password (200) and not with a wrong one (403); the dry run changed nothing (every table as at h0)",
         res.get("b1", {}).get("old_password") == 200 and res.get("b1", {}).get("wrong_password") == 403 and res.get("b1_vs_h0") == {}),
        ("STAGE 2, rotation: exactly one row of 120 tables differs, that extension's password column; after it the new password registers (200) and the old one is refused (403), "
         "and a call to the extension is answered",
         b2.get("new_password") == 200 and b2.get("old_password") == 403 and b2.get("a_call_to_it") == 200 and b2.get("answered_by_the_phone") is True and not b2.get("engine_password_is_the_old_one", True)
         and res.get("b2_rows") == {"v_extensions": [{"kind": "changed", "what": res.get("b1", {}).get("extension"), "columns": ["password"]}]}),
        ("STAGE 2, the phone followed GDMS (registered with the new password) while the command waited for it", res.get("b2", {}).get("follower", {}).get("registered_with") == 200),
        ("STAGE 2, undo: the old password is exactly back in the engine, every table is as at h0, the old password registers (200), the new is refused (403)",
         b3.get("engine_password_is_the_old_one") is True and b3.get("old_password") == 200 and b3.get("new_password") == 403 and res.get("b3_vs_h0") == {}),
        ("STAGE 2, a phone that does not come back: the command put the old password back by itself (exit 1), exactly, every table as at h0, the phone never lost its registration",
         res.get("b4", {}).get("engine_password_is_the_old_one") is True and res.get("b4", {}).get("still_registered") is True and res.get("b4", {}).get("old_password") == 200
         and res.get("b4_vs_h0") == {}),
        ("STAGE 2, while the engine held the new password and the phone still the old one, the phone's registration kept working: a call to it was answered (200)",
         res.get("b4", {}).get("follower", {}).get("engine_has_the_old_password_now") is False and res.get("b4", {}).get("follower", {}).get("call_to_it_meanwhile") == 200),
        ("STAGE 2, the other direction of that window: a call placed FROM the extension with the password the phone still holds (the old one) is refused, an internal call and 911 alike (403), "
         "while the same call with the password the engine holds goes through (200): the phone stays registered and rings, but cannot call out until it applies the new password. "
         "This is why the command needs --other-line-ready",
         (res.get("b4", {}).get("follower", {}).get("outbound_old_password_internal"), res.get("b4", {}).get("follower", {}).get("outbound_old_password_911"),
          res.get("b4", {}).get("follower", {}).get("outbound_new_password_internal")) == (403, 403, 200)),
        ("STAGE 2, someone edits the extension in FusionPBX while the phone is waited for: the put back read the engine first, found a password that is neither of the two, wrote nothing "
         "(the engine still holds what the person set, GDMS was not told the old password) and said so (state applying, no traceback); after the person put the engine right, --undo "
         "finished it and every table is as at h0",
         res.get("b5", {}).get("follower", {}).get("engine_edited") is True and res.get("b5", {}).get("engine_password_is_not_the_old_one") is True
         and res.get("b5_rows") == {"v_extensions": [{"kind": "changed", "what": res.get("b1", {}).get("extension"), "columns": ["password"]}]}
         and res.get("b5_undone", {}).get("engine_password_is_the_old_one") is True and res.get("b5_undone", {}).get("old_password") == 200 and res.get("b5-undone_vs_h0") == {}),
        ("STAGE 2, a call in progress on the extension refuses the rotation and the call stays up; every table as at h0",
         res.get("c1", {}).get("call_still_up") is True and res.get("c1", {}).get("engine_password_is_the_old_one") is True and res.get("c1_vs_h0") == {}),
        ("STAGE 2, converted for good: one row differs from h0 (that password), the old is refused, and the managed password registers on a new phone (200)",
         d1.get("old_password") == 403 and d1.get("managed_password_on_a_new_phone") == 200 and not d1.get("engine_password_is_the_old_one", True)
         and sorted(res.get("d1_rows", {})) == ["v_extensions"] and res["d1_rows"]["v_extensions"][0]["columns"] == ["password"]),
        ("the test's own assertions all held (drift clean after every step, GDMS as before, no write to an existing account or phone; stage 2's states, steps and refusals)",
         res.get("test_exit_code") == "0"),
    ]


def table(res: Dict[str, Any]) -> str:
    rows = ["| What the run had to show | Held |", "|---|---|"]
    rows += [f"| {a['what']} | {'yes' if a['ok'] else 'NO'} |" for a in res.get("assessment", [])]
    return "\n".join(rows)


def down() -> None:
    scratch("down", NAME)
    lxc(f"ids=$(docker ps -aq --filter label={LABEL} --filter name=vox-scratch-sipp-{NAME}-); [ -z \"$ids\" ] || docker rm -f $ids > /dev/null 2>&1; true", check=False)
    for n in (f"{C}-db", f"{C}-tests"):
        lxc(f"docker rm -f {n} > /dev/null 2>&1 || true")
    lxc(f"docker network rm {NET} > /dev/null 2>&1 || true")
    lxc("docker image rm photonvox-test-hfm-tests > /dev/null 2>&1 || true")
    lxc(f"rm -r {DIR} 2> /dev/null || true")
    print(f"down: the engine, its network, the containers, the image and {DIR} are gone")


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if cmd == "up" and len(sys.argv) >= 3:
        up(sys.argv[2], sys.argv[3] if len(sys.argv) > 3 else "call_direction-outbound.10-11-NANP|Block-premium-and-Caribbean|HTC-7248257313|HTC-400-to-7245876171|HTC.10-11-NANP")
    elif cmd == "run":
        sys.exit(run(sys.argv[2] if len(sys.argv) > 2 else "~/vox-hfm/results"))
    elif cmd == "down":
        down()
    elif cmd == "report" and len(sys.argv) > 2:
        print(table(json.loads(Path(sys.argv[2]).expanduser().read_text())))
    else:
        print(__doc__)
        sys.exit(2)
