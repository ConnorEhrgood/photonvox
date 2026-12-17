#!/usr/bin/env python3
"""What a call does today when nobody picks up (docs/CALL-HANDLING-PLAN.md, phase 0; docs/ENGINE.md, "The call-behavior harness"): SIPp desk phones
registered on a scratch FusionPBX that holds a copy of the customer's domain, a call placed to one of them, and what happened read from FreeSWITCH's own log
and from the SIP traces: how long the phone rang, what the caller got when nobody answered, when the line was busy, when the phone was not registered,
with the callee's voicemail box on and off, with a ring time or a call forward set on the extension, with Do Not Disturb. Runs on the runner and drives LXC 800;
nothing here can reach production, a carrier or the other scratch engines. Derived from engine/scratch/hfm.py and n411.py (the same engine, phones, call
placing and history replay).

    engine/scratch/callbehavior.py up <pg_dump of the domain's engine> ["<retire name>|<retire name>…"]
                                  the closed network vox-scratch-crb (internal: no way out of it at all), the engine vox-scratch-crb on it, the dump
                                  restored whole, every gateway switched off and its credentials replaced, every extension's SIP password replaced,
                                  FreeSWITCH told its own address, PhotonVox's two roles, vox-agent; the database for PhotonVox's own records and the
                                  test image. The retire names default to the five dial plans November retired, as in the 911 proof.
    engine/scratch/callbehavior.py run [<results folder>] [--record]
                                  the history replayed with today's code (the test api/tests/api/test_scratch_callbehavior.py, in a container on the
                                  closed network, runs the real takeover and the protections version), then every case: what each call did, read from
                                  FreeSWITCH's log and the SIP traces. Written to <results folder>/results.json (default ~/vox-callrules/results) and
                                  compared with engine/scratch/callbehavior-baseline.json (today's behavior, recorded by this script's first run). With
                                  --record, the baseline is written from this run instead of compared (review the diff, then commit it).
    engine/scratch/callbehavior.py case <name> [...]
                                  only those cases, with their raw readings printed (for building a new case; needs `up`, not `run`)
    engine/scratch/callbehavior.py down
                                  everything this made, removed (the engine, its network, the containers, the files, the image)

Never a carrier: the network is internal, no gateway is loaded or switched on, and every batch of calls is guarded by those checks first. Only extensions of
the copy are dialed, and no case dials 911, 933, 988 or an N11 number. SIP passwords stay in the engine (root-only) and in the memory of the calls' shell; they
are never printed. A case that edits the copy (a ring time, a forward, Do Not Disturb, a voicemail box switched off) puts it back, and the run checks that it did.
The customer's dump is copied to LXC 800's /root/vox-scratch/crb (root, mode 700) and removed by `down`."""
from __future__ import annotations

import datetime as dt
import json
import os
import re
import secrets
import shlex
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

ROOT = Path(__file__).resolve().parents[2]
S = str(ROOT / "engine/scratch/scratch.sh")
# A second harness (engine/scratch/callrules.py) runs this one's engine under a name and a network of its own, so two never meet: VOX_CRB_NAME and VOX_CRB_OCTET
# (the network 172.31.<octet>.0/24). Without them: the call-behavior baseline's own, as it was recorded.
NAME, OCT = os.environ.get("VOX_CRB_NAME", "crb"), os.environ.get("VOX_CRB_OCTET", "83")
assert re.fullmatch(r"[a-z0-9]{1,8}", NAME) and re.fullmatch(r"[0-9]{1,3}", OCT), "VOX_CRB_NAME is [a-z0-9]{1,8}, VOX_CRB_OCTET a number"
NET, SUBNET = f"vox-scratch-{NAME}", f"172.31.{OCT}.0/24"
ENG, DB = f"172.31.{OCT}.10", f"172.31.{OCT}.20"
CALLER = f"172.31.{OCT}.40"                                        # the calls are placed from here, as extension 101's desk phone
PHONE_IP = {"102": f"172.31.{OCT}.32", "103": f"172.31.{OCT}.33", "104": f"172.31.{OCT}.34", "105": f"172.31.{OCT}.35", "106": f"172.31.{OCT}.36",
            "107": f"172.31.{OCT}.37", "108": f"172.31.{OCT}.38", "701": f"172.31.{OCT}.39"}          # a desk phone for each extension the cases call
IMAGE = f"photonvox-test-{NAME}-tests"
DIR = f"/root/vox-scratch/{NAME}"
LOGS = f"{DIR}/logs"
LABEL = "com.photonvox.owner=vox-scratch"
C = f"vox-scratch-{NAME}"
SIPP = "photonvox-sipp:3.6.1"
DOMAIN = "huepc.pbx-pa.photoninfra.xyz"
CALLER_EXT = "101"
PWDIR = f"/root/{NAME}"
RETIRE = "call_direction-outbound.10-11-NANP|Block-premium-and-Caribbean|HTC-7248257313|HTC-400-to-7245876171|HTC.10-11-NANP"
SETTERS = ("set", "export", "unset", "log", "sleep", "hash", "db", "event", "info", "limit", "set_user", "eval")
BASELINE = ROOT / "engine/scratch/callbehavior-baseline.json"
SCENARIOS = ("crb-call.xml", "crb-ring.xml", "crb-busy.xml", "crb-decline.xml", "crb-answer.xml", "hfm-register.xml", "hfm-unregister.xml")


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
    """A shell expression, evaluated on LXC 800, that holds the extension's SIP password (read from the engine's own file, never through this script)."""
    return f"$(docker exec {C} awk '$1 == {ext} {{ print $2 }}' {PWDIR}/pw)"


# ---- setting up -----------------------------------------------------------------------------------------------------------------------------

def up(dump: str, retire: str = RETIRE) -> None:
    scratch("down", NAME)
    scratch("net", NET, SUBNET, "internal")
    env = {**os.environ, "SCRATCH_NETWORK": NET, "SCRATCH_IP": ENG, "SCRATCH_PORTS": "0"}
    subprocess.run([S, "up", NAME, "0", "0", "SCRATCH_AGENT_OPERATIONS=status+cache/delete+check+live"], check=True, env=env, capture_output=True)
    lxc(f"mkdir -p -m 700 {DIR} {LOGS} {DIR}/sync {DIR}/out {DIR}/scenarios")
    with open(dump, "rb") as f:
        subprocess.run(["ssh", "lxc800", f"umask 077; cat > {DIR}/dump"], stdin=f, check=True)
    sync_scenarios()
    lxc(f"docker cp {DIR}/dump {C}:/root/dump && docker exec {C} chmod 644 /root/dump && docker exec {C} chmod 711 /root")
    print(scratch("x", NAME, "bash", "/dev/stdin", "/root/dump", PWDIR, stdin=(ROOT / "engine/scratch/prefix911-restore.sh").read_text()))
    lxc(f"docker exec {C} rm /root/dump")
    gateway = sql("select gateway_uuid from v_gateways where gateway ilike 'HTC%' or gateway ilike 'Hickory%' order by gateway limit 1")
    assert gateway, "no HTC gateway in the dump"
    # PhotonVox's two roles on the engine, as live-a has them (gate-1c, gate-rw), their passwords made in the engine.
    scratch("x", NAME, "mkdir", "-p", "-m", "700", "/root/photon-changes")
    for f in ("gate-1c.sql", "gate-rw.sql"):
        scratch("x", NAME, "tee", f"/root/photon-changes/{f}", stdin=(ROOT / "engine/live" / f).read_text())
    scratch("x", NAME, "bash", "/dev/stdin", stdin="""set -euo pipefail
cd /root/photon-changes
umask 077
pg() { runuser -u postgres -- psql -d fusionpbx -qtAX -v ON_ERROR_STOP=1 "$@"; }
# A dump's grants made the roles without a login (the restore); the gate scripts make them as they are made on the live engine.
for r in rw ro; do
  if [ "$(pg -c "select count(*) from pg_roles where rolname = 'photonvox_$r'")" = 1 ]; then pg -c "drop owned by photonvox_$r" -c "drop role photonvox_$r"; fi
done
for r in ro rw; do
  head -c 24 /dev/urandom | od -An -tx1 | tr -d ' \\n' > photonvox_$r.pass
  f=gate-1c.sql; [ $r = rw ] && f=gate-rw.sql
  { printf "\\\\set pw '%s'\\n" "$(cat photonvox_$r.pass)"; cat $f; } | runuser -u postgres -- psql -d fusionpbx -qX -v ON_ERROR_STOP=1
done
""")
    print(scratch("agent", NAME))
    # PhotonVox's own database and the test image.
    lxc(f"docker rm -f {C}-db > /dev/null 2>&1; docker run -d --name {C}-db --label {LABEL} --network {NET} --ip {DB} --memory 512m --tmpfs /var/lib/postgresql/data "
        f"-e POSTGRES_USER=pg -e POSTGRES_PASSWORD=test-password -e POSTGRES_DB=pg_test timescale/timescaledb:2.30.1-pg16 postgres -c fsync=off "
        f"-c synchronous_commit=off -c full_page_writes=off > /dev/null")
    build_image()
    pw = scratch("x", NAME, "cat", "/root/photon-changes/photonvox_rw.pass")
    secret = next(x.split("=", 1)[1] for x in scratch("x", NAME, "cat", "/etc/vox-agent.env").splitlines() if x.startswith("VOX_AGENT_SECRET="))
    env_file = (f"VOX_CRB_ENGINE_URL=postgresql+psycopg://photonvox_rw:{pw}@{ENG}:5432/fusionpbx\nVOX_CRB_AGENT_URL=http://{ENG}:8780\n"
                f"VOX_CRB_AGENT_SECRET={secret}\nVOX_CRB_GATEWAY={gateway}\nVOX_CRB_DOMAIN={DOMAIN}\nVOX_CRB_RETIRE={retire}\n")
    lxc(f"umask 077; cat > {DIR}/test.env", stdin=env_file)
    print("up: the engine, its closed network, the copy of the domain and PhotonVox's test database are ready")


def sync_scenarios() -> None:
    """The SIPp scenarios of this checkout, onto LXC 800 (the phones and the caller mount them; the shared SIPp image's own copies may be older)."""
    lxc(f"mkdir -p {DIR}/scenarios && rm -f {DIR}/scenarios/*")
    for f in SCENARIOS:
        lxc(f"cat > {DIR}/scenarios/{f}", stdin=(ROOT / "engine/scratch" / f).read_text())


def build_image() -> None:
    """The test image from this checkout (the layers of the other test images are shared: only the copy of api/ is new)."""
    tmp = f"/tmp/crb-src-{secrets.token_hex(4)}.tgz"
    sh("tar", "--exclude=.venv", "--exclude=__pycache__", "--exclude=.pytest_cache", "--exclude=.coverage", "--exclude=.env", "-czf", tmp,
       "-C", str(ROOT), "api", "contract")
    sh("scp", "-q", tmp, f"lxc800:{DIR}/src.tgz")
    os.unlink(tmp)
    lxc(f"cd {DIR} && rm -rf src; mkdir src && tar -xzf src.tgz -C src && rm src.tgz && cd src && docker build -q -f api/Dockerfile.test -t {IMAGE} api > /dev/null")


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
            f"-v {DIR}/scenarios:/crb:ro {SIPP} -nostdin -trace_msg -message_file /logs/{name}.log -trace_err -error_file /logs/{name}.err "
            f"-cid_str %u-{name}-$(date +%s%N)@%s {args}")


def register(ext: str, ip: str, tag: str, unregister: bool = False) -> int:
    """One REGISTER (or, with `unregister`, the Expires: 0 a phone sends when unplugged cleanly) of `ext` from `ip`, as a Grandstream: the last SIP answer
    (200 registered)."""
    name = f"{'unreg' if unregister else 'reg'}-{tag}"
    scenario = "hfm-unregister.xml" if unregister else "hfm-register.xml"
    out = lxc(f"rm -f {LOGS}/{name}.log; P=\"{pw_of(ext)}\"; "
              + sipp_run(name, ip, f'-sf /crb/{scenario} -s {ext} -au {ext} -ap "$P" -set domain {DOMAIN} -i {ip} -p 5060 -m 1 -timeout 10s {ENG}:5060')
              + f" > /dev/null 2>&1; grep -oE '^SIP/2.0 [0-9]+' {LOGS}/{name}.log | awk '{{print $2}}' | tail -1", check=False)
    return int(out) if out.isdigit() else 0


def start_phone(ext: str, mode: str, tag: str, ring_limit_s: int = 200) -> str:
    """The desk phone of `ext`, registered, and answering by `mode`: "answer" (picks up at once), "ring" (rings and is never picked up), "busy" (486), "decline"
    (603). Its trace is kept as ph-<tag>.log. Returns the container's name."""
    ip = PHONE_IP[ext]
    code = register(ext, ip, f"{tag}")
    assert code == 200, f"{ext} did not register ({code})"
    name = f"ph-{tag}"
    args = {"answer": "-sf /crb/crb-answer.xml -set answer_delay 0", "ring": "-sf /crb/crb-ring.xml", "busy": "-sf /crb/crb-busy.xml",
            "decline": "-sf /crb/crb-decline.xml"}[mode]
    lxc(f"docker rm -f vox-scratch-sipp-{NAME}-{name} > /dev/null 2>&1; rm -f {LOGS}/{name}.log; "
        + sipp_run(name, ip, f"{args} -i {ip} -p 5060 -mi {ip} -m 1 -timeout {ring_limit_s}s", detach=True) + " > /dev/null")
    time.sleep(1)
    return name


def stop_phone(ext: str, tag: str) -> None:
    lxc(f"docker rm -f vox-scratch-sipp-{NAME}-ph-{tag} > /dev/null 2>&1 || true", check=False)
    register(ext, PHONE_IP[ext], f"{tag}", unregister=True)



# ---- the copy's own columns: edited by a case, put back after it -------------------------------------------------------------------------------

EXT_COLUMNS = ("call_timeout", "forward_no_answer_enabled", "forward_no_answer_destination", "forward_busy_enabled", "forward_busy_destination",
               "forward_user_not_registered_enabled", "forward_user_not_registered_destination", "forward_all_enabled", "forward_all_destination",
               "do_not_disturb")
DOMAIN_UUID_SQL = f"(select domain_uuid from v_domains where domain_name = '{DOMAIN}')"


def literal(v: Any) -> str:
    if v is None:
        return "null"
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return str(v)
    if re.fullmatch(r"[A-Za-z0-9*#_.@-]{1,40}", str(v)):
        return f"'{v}'"
    raise ValueError(f"not a value the cases set: {v!r}")


def columns_of(ext: str) -> Dict[str, Any]:
    """The extension's call-handling columns and its voicemail box's switch, as the copy holds them now."""
    cols = ", ".join(f"coalesce(e.{c}::text, '<null>')" for c in EXT_COLUMNS)
    row = sql(f"select concat_ws('|', {cols}, coalesce(v.voicemail_enabled::text, '<null>')) from v_extensions e left join v_voicemails v "
              f"on v.voicemail_id = e.extension and v.domain_uuid = e.domain_uuid where e.domain_uuid = {DOMAIN_UUID_SQL} and e.extension = '{ext}'").split("|")
    out: Dict[str, Any] = {}
    for name, v in zip(EXT_COLUMNS + ("voicemail_enabled",), row):
        out[name] = None if v == "<null>" else (v == "t" if v in ("t", "f") else int(v) if v.isdigit() else v)
    return out


def edit(ext: str, columns: Dict[str, Any]) -> None:
    """Set call-handling columns of an extension of the copy (and its voicemail box's switch), and clear its directory cache entry so the next call reads them."""
    own = {k: v for k, v in columns.items() if k != "voicemail_enabled"}
    bad = set(own) - set(EXT_COLUMNS)
    assert not bad, f"not a column the cases edit: {bad}"
    if own:
        sql(f"update v_extensions set {', '.join(f'{k} = {literal(v)}' for k, v in own.items())} where domain_uuid = {DOMAIN_UUID_SQL} and extension = '{ext}'")
    if "voicemail_enabled" in columns:
        sql(f"update v_voicemails set voicemail_enabled = {literal(columns['voicemail_enabled'])} where domain_uuid = {DOMAIN_UUID_SQL} and voicemail_id = '{ext}'")
    scratch("x", NAME, "bash", "-c", f"rm -f /var/cache/fusionpbx/directory.{ext}@*")


# ---- reading a call --------------------------------------------------------------------------------------------------------------------------

STAMP = re.compile(r"^-{20,} (\d{4}-\d\d-\d\d) (\d\d:\d\d:\d\d\.\d+)\s*$")


def stamp(day: str, clock: str) -> float:
    return dt.datetime.fromisoformat(f"{day}T{clock}").replace(tzinfo=dt.timezone.utc).timestamp()


def sip_messages(trace: str) -> List[Dict[str, Any]]:
    """The messages of a SIPp trace (-trace_msg), in order: when (epoch seconds), sent or received, and the request's method or the response's code."""
    out: List[Dict[str, Any]] = []
    lines = trace.splitlines()
    for i, line in enumerate(lines):
        m = STAMP.match(line)
        if not m:
            continue
        direction = "received" if "received" in (lines[i + 1] if i + 1 < len(lines) else "") else "sent"
        first = next((x for x in lines[i + 2:i + 6] if x.strip()), "")
        r = re.match(r"^SIP/2\.0 (\d{3})", first)
        q = re.match(r"^([A-Z]+) sip:", first)
        body = "\n".join(lines[i + 2:i + 40]).split("\n\n")[0]
        cseq = re.search(r"^CSeq: \d+ ([A-Z]+)", body, re.M)
        if r or q:
            out.append({"t": stamp(*m.groups()), "dir": direction, "code": int(r.group(1)) if r else None, "method": q.group(1) if q else None,
                        "cseq": cseq.group(1) if cseq else None})
    return out


def caller_reading(trace: str) -> Dict[str, Any]:
    """What the caller saw: each response with the milliseconds since its first INVITE, and how it ended."""
    msgs = sip_messages(trace)
    first = next((m["t"] for m in msgs if m["method"] == "INVITE"), None)
    if first is None:
        return {"codes": [], "final": None, "final_ms": None, "answered": False, "bye_ms": None}
    codes = [[m["code"], round((m["t"] - first) * 1000)] for m in msgs if m["dir"] == "received" and m["code"] and m["cseq"] == "INVITE" and m["code"] not in (100, 407)]
    final = next((c for c in codes if c[0] >= 200), None)
    bye = next((round((m["t"] - first) * 1000) for m in msgs if m["method"] == "BYE" and m["dir"] == "sent"), None)
    return {"codes": codes, "final": final[0] if final else None, "final_ms": final[1] if final else None, "answered": bool(final and final[0] == 200),
            "bye_ms": bye, "t0": first}


def phone_reading(trace: str, t0: float) -> Dict[str, Any]:
    """What the callee's desk phone saw, in milliseconds since the caller's INVITE: when the engine's INVITE arrived, when it was cancelled (the ring time is
    over), whether the phone picked up (it sent 200 to the INVITE: a 200 beside a CANCEL answers the CANCEL), and the code it refused with, if it did."""
    msgs = sip_messages(trace)
    at = lambda **want: next((round((m["t"] - t0) * 1000) for m in msgs if all(m.get(k) == v for k, v in want.items())), None)      # noqa: E731
    cancel = at(method="CANCEL", dir="received")
    return {"invite_ms": at(method="INVITE", dir="received"), "cancel_ms": cancel, "bye_ms": at(method="BYE", dir="received"),
            "answered": cancel is None and at(code=200, dir="sent") is not None,
            "refused_with": next((m["code"] for m in msgs if m["dir"] == "sent" and m["code"] and m["code"] >= 400 and m["cseq"] == "INVITE" and m["code"] != 487), None)}


def scrub(x: str) -> str:
    x = re.sub(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", "<uuid>", x)
    return x.replace(DOMAIN, "<domain>")


def fs_reading(log: str) -> Dict[str, Any]:
    """FreeSWITCH's own account of a call (its log, at debug): the dial plans it met (`hunts`), the leg timeouts it set, what it bridged to, why each bridge
    failed, the Lua handlers it ran (the failure handler, voicemail...), the voicemail box it chose, the transfers, and how each leg ended."""
    out: Dict[str, Any] = {"hunts": parse(log)["hunts"], "leg_timeouts": [], "bridges": [], "bridge_failures": [], "handlers": [], "voicemail_ids": [],
                           "transfers": [], "hangups": []}
    for raw in log.splitlines():
        line = re.sub(r"^[0-9a-f-]{36} ", "", raw)
        m = re.search(r"Setting leg timeout to (\d+)", line)
        if m:
            out["leg_timeouts"].append(int(m.group(1)))
        m = re.search(r"EXECUTE \[depth=\d+\] \S+ (bridge|transfer)\((.*)\)\s*$", line)
        if m:
            out["bridges" if m.group(1) == "bridge" else "transfers"].append(scrub(m.group(2)))
        m = re.search(r"Originate Resulted in Error Cause: \d+ \[([A-Z_]+)\]", line)
        if m:
            out["bridge_failures"].append(m.group(1))
        m = re.search(r"EXECUTE \[depth=\d+\] \S+ lua\(app\.lua (\w+)\)\s*$", line)
        if m:
            out["handlers"].append(m.group(1))
        m = re.search(r"EXECUTE \[depth=\d+\] \S+ set\(voicemail_id=(\S*)\)\s*$", line)
        if m:
            out["voicemail_ids"].append(m.group(1))
        m = re.search(r"\[NOTICE\] \S+ Hangup (\S+) \[[A-Z_]+\] \[([A-Z_]+)\]", line)
        if m:
            who = m.group(1)
            leg = "caller" if re.match(rf"sofia/internal/{CALLER_EXT}@", who) else "callee" if who.startswith("sofia/") else "other"
            out["hangups"].append({"leg": leg, "cause": m.group(2)})
    for k in ("leg_timeouts", "voicemail_ids"):
        out[k] = sorted(set(out[k]), key=out[k].index)
    out["hunts"] = [{"digits": h["digits"], "route": scrub(h["route"] or ""), "did": scrub(h["did"] or "")} for h in out["hunts"]]
    return out


def parse(log: str) -> Dict[str, Any]:
    """The dial plans a call met: each hunt (one pass through the dial plans; a transfer within the domain makes another) with the dial plan that took it
    (the one whose first action does something besides set a variable) and what it did first; and why the call ended (as hfm.py reads it)."""
    hunts: List[Dict[str, Any]] = []
    cur: Optional[Dict[str, Any]] = None
    ext = None
    cause = None
    for raw in log.splitlines():
        line = re.sub(r"^[0-9a-f-]{36} ", "", raw)
        m = re.search(r"Processing (\S+) <[^>]*>->(\S+) in context (\S+)", line)
        if m and "mod_dialplan_xml" in line:
            cur = {"digits": m.group(2), "route": None, "action": None, "did": None}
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
        m = re.search(r"EXECUTE \[depth=\d+\] \S+ (\w+)\((.*)\)\s*$", line)
        if m and cur is not None and cur["did"] is None and m.group(1) not in SETTERS:
            cur["did"] = re.sub(r"[0-9a-f]{8}-[0-9a-f-]{27}", "<gateway>", f"{m.group(1)} {m.group(2)}")
        m = re.search(r"Hangup \S+ \[[A-Z_]+\] \[([A-Z_]+)\]", line)
        if m and cause is None:
            cause = m.group(1)
    return {"hunts": hunts, "cause": cause}



# ---- the cases ------------------------------------------------------------------------------------------------------------------------------

# Each case calls one extension of the copy from extension 101's desk phone. `phone`: how the callee's desk phone behaves ("answer", "ring": rings and is
# never picked up, "busy": 486, "decline": 603, or "none": not registered). `knobs`: columns the case sets on the copy for its duration (put back after).
# Hickory's own facts (the copy): every extension rings 30 seconds except the Elevator (701, 120); voicemail is on except for 107, 108 and 701.
CASES: List[Dict[str, Any]] = [
    {"name": "answered", "what": "the phone is picked up at once", "callee": "104", "phone": "answer", "hold_ms": 2000},
    {"name": "no-answer-box-on", "what": "the phone rings and nobody picks up; the extension's voicemail box is on", "callee": "104", "phone": "ring"},
    {"name": "no-answer-box-off", "what": "the phone rings and nobody picks up; the extension's voicemail box is off", "callee": "107", "phone": "ring"},
    {"name": "busy-box-on", "what": "the phone refuses the call as busy (486); the box is on", "callee": "104", "phone": "busy"},
    {"name": "busy-box-off", "what": "the phone refuses the call as busy (486); the box is off", "callee": "107", "phone": "busy"},
    {"name": "declined-box-on", "what": "the person presses Reject on the phone (603); the box is on", "callee": "104", "phone": "decline"},
    {"name": "not-registered-box-on", "what": "the phone is not registered (unplugged); the box is on", "callee": "104", "phone": "none"},
    {"name": "not-registered-box-off", "what": "the phone is not registered (unplugged); the box is off", "callee": "107", "phone": "none"},
    {"name": "elevator-no-answer", "what": "the Elevator (701: ring time 120, box off) rings and nobody picks up", "callee": "701", "phone": "ring"},
    {"name": "ring-time-10-box-on", "what": "ring time set to 10 on the extension; nobody picks up; the box is on", "callee": "105", "phone": "ring", "knobs": {"call_timeout": 10}},
    {"name": "ring-time-10-box-off", "what": "ring time 10; nobody picks up; the same extension's box switched off", "callee": "105", "phone": "ring",
     "knobs": {"call_timeout": 10, "voicemail_enabled": False}},
    {"name": "forward-no-answer", "what": "ring time 10 and forward-on-no-answer to 102 (which answers) set on the extension; nobody picks up", "callee": "103",
     "phone": "ring", "also": {"102": "answer"},
     "knobs": {"call_timeout": 10, "forward_no_answer_enabled": True, "forward_no_answer_destination": "102"}},
    {"name": "forward-busy", "what": "forward-on-busy to 102 (which answers) set on the extension; the phone is busy", "callee": "106", "phone": "busy",
     "also": {"102": "answer"}, "knobs": {"forward_busy_enabled": True, "forward_busy_destination": "102"}},
    {"name": "forward-not-registered", "what": "forward-when-not-registered to 102 (which answers) set on the extension; the phone is not registered", "callee": "108",
     "phone": "none", "also": {"102": "answer"}, "knobs": {"forward_user_not_registered_enabled": True, "forward_user_not_registered_destination": "102"}},
    {"name": "do-not-disturb", "what": "Do Not Disturb set on the extension; its phone is registered and would answer", "callee": "106", "phone": "answer",
     "knobs": {"do_not_disturb": True}},
]


def place_call(label: str, digits: str, hold_ms: int, limit_s: int) -> Tuple[str, str]:
    """One call to `digits` from extension 101's desk phone (SIPp, authenticated as the extension): the caller's trace, and FreeSWITCH's log for the time
    of the call. A call that placed nothing (the trace holds no INVITE) is a lost reading, never a result."""
    mark = f"CRB-{time.time_ns()}"
    fs(f"log NOTICE {mark}-start")
    lxc(f"rm -f {LOGS}/call-{label}.log {LOGS}/call-{label}.err; P=\"{pw_of(CALLER_EXT)}\"; "
        + sipp_run(f"call-{label}", CALLER, f'-sf /crb/crb-call.xml -s {shlex.quote(digits)} -set from {CALLER_EXT} -set domain {DOMAIN} -au {CALLER_EXT} -ap "$P" '
                   f'-i {CALLER} -p 5094 -mi {CALLER} -m 1 -d {hold_ms} -timeout {limit_s}s {ENG}:5060') + " > /dev/null 2>&1", check=False)
    fs(f"log NOTICE {mark}-end")
    trace = lxc(f"cat {LOGS}/call-{label}.log", check=False)
    log = scratch("x", NAME, "sed", "-n", f"/{mark}-start/,/{mark}-end/p", "/var/log/freeswitch/freeswitch.log")
    assert "INVITE sip:" in trace, f"{label}: the caller placed no call: {trace[-300:]}"
    return trace, log


def run_case(case: Dict[str, Any]) -> Dict[str, Any]:
    """One case: the copy's columns set, the callee's desk phone (and any other) registered and behaving, the call, the readings, everything put back."""
    name, ext = case["name"], case["callee"]
    limit = 200 if case["callee"] == "701" else 100
    before = columns_of(ext)
    phones = {ext: case["phone"], **case.get("also", {})}
    started: List[str] = []
    try:
        if case.get("knobs"):
            edit(ext, case["knobs"])
        for e, mode in phones.items():
            if mode != "none":
                start_phone(e, mode, f"{name}-{e}", ring_limit_s=limit + 20)
                started.append(e)
        fs("fsctl loglevel debug")
        trace, log = place_call(name, ext, case.get("hold_ms", 3000), limit)
        time.sleep(1)
    finally:
        for e in started:
            stop_phone(e, f"{name}-{e}")
        if case.get("knobs"):
            edit(ext, {k: before[k] for k in case["knobs"]})
        fs("hupall NORMAL_CLEARING")
    assert columns_of(ext) == before, f"{name}: the copy was not put back as it was"
    caller = caller_reading(trace)
    t0 = caller.pop("t0")
    phone_traces = {e: lxc(f"cat {LOGS}/ph-{name}-{e}.log", check=False) for e in started}
    return {"what": case["what"], "callee": ext, "phone": case["phone"], "knobs": case.get("knobs", {}), "also_answering": sorted(case.get("also", {})),
            "caller": caller, "phones": {e: phone_reading(t, t0) for e, t in phone_traces.items()}, "fs": fs_reading(log), "_raw_fs_lines": len(log.splitlines())}



# ---- what a case shows, in words and numbers; the baseline ------------------------------------------------------------------------------------

TOLERANCE_MS = {"not-registered-box-on": 5000, "not-registered-box-off": 3000}       # the engine takes a few seconds to find that nobody is registered
DEFAULT_TOLERANCE_MS = 2000                                                       # FreeSWITCH's ring timer is a second's resolution; the rest is the network


def outcome(r: Dict[str, Any]) -> str:
    """What the caller got, in words: who answered, or how the call was refused."""
    answered_by = [e for e, p in sorted(r["phones"].items()) if p["answered"]]
    final = r["caller"]["final"]
    if final == 200 and answered_by:
        return f"the phone of {answered_by[-1]} answered"
    if final == 200 and "voicemail" in r["fs"]["handlers"]:
        return f"voicemail box {r['fs']['voicemail_ids'][-1]} answered"
    if final == 200:
        return "answered by something else"
    return f"the call was refused with {final}"


def baseline_form(r: Dict[str, Any]) -> Dict[str, Any]:
    """A case's reading as the baseline keeps it: no times of day, no ids; the times in seconds to a tenth, compared with a tolerance."""
    fs = r["fs"]
    first = r["phones"].get(r["callee"], {})
    out = {"what": r["what"], "callee": r["callee"], "phone": r["phone"], "knobs": r["knobs"], "outcome": outcome(r),
           "caller": {"final": r["caller"]["final"], "final_s": round((r["caller"]["final_ms"] or 0) / 1000, 1), "heard_ringing": any(c[0] == 180 for c in r["caller"]["codes"])},
           "callee_phone": {"was_called": first.get("invite_ms") is not None, "rang_s": round(((first.get("cancel_ms") or 0) - (first.get("invite_ms") or 0)) / 1000, 1)
                            if first.get("cancel_ms") else None, "refused_with": first.get("refused_with"), "answered": bool(first.get("answered"))},
           "engine": {"leg_timeouts": fs["leg_timeouts"], "bridges": fs["bridges"], "bridge_failures": sorted(set(fs["bridge_failures"])), "handlers": fs["handlers"],
                      "transfers": fs["transfers"], "hangups": sorted(f"{h['leg']}: {h['cause']}" for h in fs["hangups"]), "voicemail_ids": fs["voicemail_ids"]},
           "tolerance_ms": TOLERANCE_MS.get(r.get("name", ""), DEFAULT_TOLERANCE_MS)}
    return out


def differences(now: Dict[str, Any], base: Dict[str, Any]) -> List[str]:
    """Where a run's baseline form differs from the recorded one: words and lists exactly, the times within the case's tolerance."""
    out: List[str] = []
    tol = base["tolerance_ms"] / 1000
    for k in ("what", "callee", "phone", "knobs", "outcome", "engine"):
        if now[k] != base[k]:
            out.append(f"{k}: {now[k]!r} is not the baseline's {base[k]!r}")
    for k in ("final", "heard_ringing"):
        if now["caller"][k] != base["caller"][k]:
            out.append(f"caller {k}: {now['caller'][k]!r} is not the baseline's {base['caller'][k]!r}")
    if abs(now["caller"]["final_s"] - base["caller"]["final_s"]) > tol:
        out.append(f"the caller's last answer came after {now['caller']['final_s']} s, the baseline's was {base['caller']['final_s']} s (tolerance {tol} s)")
    for k in ("was_called", "refused_with", "answered"):
        if now["callee_phone"][k] != base["callee_phone"][k]:
            out.append(f"callee phone {k}: {now['callee_phone'][k]!r} is not the baseline's {base['callee_phone'][k]!r}")
    a, b = now["callee_phone"]["rang_s"], base["callee_phone"]["rang_s"]
    if (a is None) != (b is None) or (a is not None and abs(a - b) > tol):
        out.append(f"the callee's phone rang {a} s, the baseline's {b} s (tolerance {tol} s)")
    return out


def assess(res: Dict[str, Any]) -> List[Tuple[str, bool]]:
    """What the run had to show, whatever the baseline says: it is the same engine and the same calls as before, and nothing could leave."""
    cases = res["cases"]
    answered = cases.get("answered", {})
    return [
        ("the history was replayed with today's code (the takeover, the protections version, a clean drift check) and the test finished", res.get("history", {}).get("takeover") == "ready" and res.get("test_exit_code") == "0"),
        ("every case ran, in the order of the table", list(cases) == [c["name"] for c in CASES]),
        ("every call was to an extension of the copy, and every bridge in every call went to a user (a desk phone), never a gateway",
         all(re.fullmatch(r"\d{3}", c["callee"]) and all(b.startswith("user/") for b in c["engine"]["bridges"]) for c in cases.values())),
        ("the control: a picked-up call is answered at once, and nobody is sent to voicemail", answered.get("outcome") == "the phone of 104 answered"
         and answered.get("engine", {}).get("handlers") == [] and answered.get("caller", {}).get("final_s", 99) < 1),
        ("a case that edited the copy put it back as it was, and the copy's extensions and boxes are byte for byte as before the run", res.get("copy_unchanged") is True),
        ("the guard held before the first call: no way out of the network, no gateway loaded or on", res.get("guard") is True),
    ]


def run(out_dir: str, record: bool = False) -> int:
    out = Path(out_dir).expanduser()
    out.mkdir(mode=0o700, parents=True, exist_ok=True)
    guard()
    print("guard: internal network, no default route, no gateway loaded or switched on, only the two SIP profiles")
    sync_scenarios()
    build_image()
    lxc(f"rm -f {DIR}/sync/* {DIR}/out/*; docker rm -f {C}-tests > /dev/null 2>&1; "
        f"docker run -d --name {C}-tests --label {LABEL} --network {NET} --memory 768m --env-file {DIR}/test.env "
        f"-e VOX_CRB_PROOF=1 -e VOX_CRB_SYNC=/sync -e VOX_CRB_OUT=/out "
        f"-e DATABASE_URL=postgresql+psycopg://vox_app:apptestpassword0123456789@{DB}:5432/pg_test "
        f"-e SYSTEM_DATABASE_URL=postgresql+psycopg://vox_system:systemtestpassword0123456789@{DB}:5432/pg_test "
        f"-e MIGRATE_DATABASE_URL=postgresql+psycopg://pg:test-password@{DB}:5432/pg_test "
        f"-e APP_DB_PASSWORD=apptestpassword0123456789 -e SYSTEM_DB_PASSWORD=systemtestpassword0123456789 -e OIDC_ISSUER=https://idp.test "
        f"-e OIDC_AUDIENCE=photonvox -e DIRECTORY_URL=https://directory.test -e DIRECTORY_CLIENT_ID=vox-test "
        f"-e DIRECTORY_CLIENT_SECRET=directory-client-secret-for-tests-0123456789 -e DIRECTORY_NOTICE_SECRET=notice-secret-for-tests-0123456789-abcdef "
        f"-e SECRETS_KEY=dGVzdC1zZWNyZXRzLWtleS1mb3ItcGhvdG9udm94LTA= -v {DIR}/sync:/sync -v {DIR}/out:/out -v {DIR}/src/contract:/contract:ro "
        f"-v {DIR}/src/api:/app {IMAGE} pytest tests/api/test_scratch_callbehavior.py -s -q -p no:cacheprovider > /dev/null")
    res: Dict[str, Any] = {"cases": {}, "raw": {}, "guard": True}

    def go(said: str = "ok") -> None:
        lxc(f"echo {shlex.quote(said)} > {DIR}/sync/ready.go")

    try:
        for _ in range(1800):
            if lxc(f"test -f {DIR}/sync/ready.ready && echo y", check=False) == "y":
                break
            if lxc(f"docker inspect {C}-tests --format '{{{{.State.Running}}}}'", check=False) != "true":
                print(lxc(f"docker logs --tail 60 {C}-tests 2>&1", check=False))
                raise SystemExit("the history test stopped before the engine was ready")
            time.sleep(1)
        else:
            raise SystemExit("timed out waiting for the history to be replayed")
        res["history"] = json.loads(lxc(f"cat {DIR}/out/history.json"))
        print(f"history replayed: {res['history']}")
        guard()
        fingerprint = lambda: sql("select md5(string_agg(e::text, '|' order by extension_uuid)) || md5(coalesce((select string_agg(v::text, '|' order by voicemail_uuid) "     # noqa: E731
                                  "from v_voicemails v), '')) from v_extensions e")
        before = fingerprint()
        for case in CASES:
            t0 = time.time()
            got = run_case(case)
            got.pop("_raw_fs_lines")
            got["name"] = case["name"]
            res["raw"][case["name"]] = got
            res["cases"][case["name"]] = baseline_form(got)
            print(f"== {case['name']}: {res['cases'][case['name']]['outcome']} ({time.time() - t0:.0f} s)")
        res["copy_unchanged"] = fingerprint() == before
        go()
        for _ in range(300):
            if lxc(f"docker inspect {C}-tests --format '{{{{.State.Running}}}}'", check=False) != "true":
                break
            time.sleep(1)
        res["test_exit_code"] = lxc(f"docker inspect {C}-tests --format '{{{{.State.ExitCode}}}}'", check=False)
    except BaseException as e:
        lxc(f"test -f {DIR}/sync/ready.ready && ! test -f {DIR}/sync/ready.go && echo 'failed: {type(e).__name__}' > {DIR}/sync/ready.go", check=False)
        raise
    forms = res["cases"]
    (out / "results.json").write_text(json.dumps(res, indent=1, sort_keys=True) + "\n")
    ok = [(w, v) for w, v in assess(res)]
    for w, v in ok:
        print(f"{'ok  ' if v else 'FAIL'} {w}")
    if record:
        BASELINE.write_text(json.dumps({"engine": "FusionPBX 5.5.12 / FreeSWITCH 1.11.1 (scratch), the copy of the 2026-11-13 dump of the customer's domain, history replayed",
                                        "cases": {k: {kk: vv for kk, vv in v.items()} for k, v in forms.items()}}, indent=1, sort_keys=True) + "\n")
        print(f"baseline written: {BASELINE}")
        return 0 if all(v for _w, v in ok) else 1
    base = json.loads(BASELINE.read_text())["cases"]
    bad = {k: differences(forms[k], base[k]) for k in forms if k in base and differences(forms[k], base[k])}
    bad.update({k: ["not in the baseline"] for k in forms if k not in base})
    bad.update({k: ["in the baseline, not in this run"] for k in base if k not in forms})
    print(f"{'ok  ' if not bad else 'FAIL'} the run is today's recorded behavior: {len(forms) - len(bad)} of {len(base)} cases the same as the baseline")
    for k, why in bad.items():
        print(f"   {k}: " + "; ".join(why))
    return 0 if all(v for _w, v in ok) and not bad else 1


def down() -> None:
    scratch("down", NAME)
    names = [f"{C}-db", f"{C}-tests"]
    lxc(f"for n in $(docker ps -aq --filter name=vox-scratch-sipp-{NAME}-); do docker rm -f $n > /dev/null 2>&1 || true; done")
    for n in names:
        lxc(f"docker rm -f {n} > /dev/null 2>&1 || true")
    lxc(f"docker network rm {NET} > /dev/null 2>&1 || true")
    lxc(f"docker image rm {IMAGE} > /dev/null 2>&1 || true")
    lxc(f"rm -rf {DIR} 2> /dev/null || true")
    print(f"down: the engine, its network, the containers, the image and {DIR} are gone")


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if cmd == "up" and len(sys.argv) >= 3:
        up(sys.argv[2], sys.argv[3] if len(sys.argv) > 3 else RETIRE)
    elif cmd == "run":
        args = [a for a in sys.argv[2:] if a != "--record"]
        sys.exit(run(args[0] if args else "~/vox-callrules/results", record="--record" in sys.argv))
    elif cmd == "case":
        guard()
        sync_scenarios()
        wanted = sys.argv[2:] or [c["name"] for c in CASES]
        for c in CASES:
            if c["name"] in wanted:
                print(json.dumps({c["name"]: run_case(c)}, indent=1, sort_keys=True), flush=True)
    elif cmd == "down":
        down()
    else:
        print(__doc__)
        sys.exit(2)
