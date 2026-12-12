#!/usr/bin/env python3
"""HUEPC's 911 with a 9, and Emergency-911 retired, proved on a scratch engine that holds a copy of the customer's domain (docs/ENGINE.md,
"HUEPC: 911 with a 9"). Runs on the runner and drives LXC 800; nothing here can reach production, a carrier or the other scratch engines.

    engine/scratch/prefix911.py up <pg_dump of the domain's engine> <gateway id> [retire names, | separated]
                                  the closed network vox-scratch-p911 (internal: no way out of it at all), the engine vox-scratch-p911 on it,
                                  the dump restored whole, every gateway switched off and its credentials replaced, every extension's SIP
                                  password replaced, FreeSWITCH told its own address, PhotonVox's two roles, vox-agent; the database
                                  for PhotonVox's own records and the test image
    engine/scratch/prefix911.py run [<results folder>]
                                  the proof: the test (api/tests/api/test_scratch_prefix911.py, in a container on the closed network) runs
                                  the real operator commands; at each sync point this script takes a snapshot of every table, places calls
                                  from SIPp phones (FreeSWITCH's own dial plan log says where each went) and says go
    engine/scratch/prefix911.py down   everything this made, removed (the engine, its network, the containers, the files, the image)

Never a carrier: the network is internal, no gateway is loaded or switched on, and every batch of calls is guarded by those checks first. 911,
933 and 988 are dialed only here, inside FreeSWITCH, where they select a dial plan and the bridge fails (INVALID_GATEWAY). SIP passwords stay in
the engine (root-only) and in the memory of the calls' shell; the customer's dump is copied to LXC 800's /root/vox-scratch/p911 (root, mode
700) and removed by `down`."""
from __future__ import annotations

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
NAME, NET, SUBNET = "p911", "vox-scratch-p911", "172.31.71.0/24"
ENG, DB = "172.31.71.10", "172.31.71.20"
PHONES = {"100": "172.31.71.31", "102": "172.31.71.33"}          # registered, answering
CALLER = "172.31.71.40"                                           # the calls out are placed from here
DIR = "/root/vox-scratch/p911"
LOGS = f"{DIR}/logs"
LABEL = "com.photonvox.owner=vox-scratch"
C = f"vox-scratch-{NAME}"
SIPP = "photonvox-sipp:3.6.1"
DOMAIN = "huepc.pbx-pa.photoninfra.xyz"
CALLER_EXT = "101"
IGNORED = ("insert_date", "update_date", "insert_user", "update_user")        # FusionPBX's bookkeeping: "update/insert dates excepted"
SETTERS = ("set", "export", "unset", "log", "sleep", "hash", "db", "event", "info", "limit", "set_user", "eval")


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


# ---- setting up -----------------------------------------------------------------------------------------------------------------------------

def up(dump: str, gateway: str, retire: str) -> None:
    scratch("down", NAME)
    scratch("net", NET, SUBNET, "internal")
    env = {**os.environ, "SCRATCH_NETWORK": NET, "SCRATCH_IP": ENG, "SCRATCH_PORTS": "0"}
    subprocess.run([S, "up", NAME, "0", "0", "SCRATCH_AGENT_OPERATIONS=status+cache/delete+check+live"], check=True, env=env, capture_output=True)
    lxc(f"mkdir -p -m 700 {DIR} {LOGS} {DIR}/sync {DIR}/out")
    with open(dump, "rb") as f:
        subprocess.run(["ssh", "lxc800", f"umask 077; cat > {DIR}/dump"], stdin=f, check=True)
    lxc(f"docker cp {DIR}/dump {C}:/root/dump && docker exec {C} chmod 644 /root/dump && docker exec {C} chmod 711 /root")
    print(scratch("x", NAME, "bash", "/dev/stdin", "/root/dump", stdin=(ROOT / "engine/scratch/prefix911-restore.sh").read_text()))
    lxc(f"docker exec {C} rm /root/dump")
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
    env_file = (f"VOX_P911_ENGINE_URL=postgresql+psycopg://photonvox_rw:{pw}@{ENG}:5432/fusionpbx\nVOX_P911_AGENT_URL=http://{ENG}:8780\n"
                f"VOX_P911_AGENT_SECRET={secret}\nVOX_P911_GATEWAY={gateway}\nVOX_P911_DOMAIN={DOMAIN}\nVOX_P911_RETIRE={retire}\n")
    lxc(f"umask 077; cat > {DIR}/test.env", stdin=env_file)
    print("up: the engine, its closed network, the copy of the domain and PhotonVox's test database are ready")


def build_image() -> None:
    """The test image from this checkout (the layers of the other test images are shared: only the copy of api/ is new)."""
    tmp = f"/tmp/p911-src-{secrets.token_hex(4)}.tgz"
    sh("tar", "--exclude=.venv", "--exclude=__pycache__", "--exclude=.pytest_cache", "--exclude=.coverage", "--exclude=.env", "-czf", tmp,
       "-C", str(ROOT), "api", "contract")
    sh("scp", "-q", tmp, f"lxc800:{DIR}/src.tgz")
    os.unlink(tmp)
    lxc(f"cd {DIR} && rm -r src; mkdir src && tar -xzf src.tgz -C src && rm src.tgz && cd src && docker build -q -f api/Dockerfile.test -t photonvox-test-p911-tests api > /dev/null")


# ---- the guard: nothing can leave -----------------------------------------------------------------------------------------------------------

def guard() -> None:
    """Refuses unless nothing can leave the engine (the same checks as the earlier emergency-attempt.sh, kept in the open here)."""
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
    return (f"docker run {'-d' if detach else ''} --rm --name vox-scratch-sipp-{NAME}-{name} --label {LABEL} --network {NET} --ip {ip} -v {LOGS}:/logs {SIPP} "
            f"-nostdin -trace_msg -message_file /logs/{name}.log -trace_err -error_file /logs/{name}.err -cid_str %u-{name}-$(date +%s%N)@%s {args}")


def phones() -> None:
    """The desk phones 100 and 102: registered, then answering (SIPp, on the closed network)."""
    for ext, ip in PHONES.items():
        lxc(f"docker rm -f vox-scratch-sipp-{NAME}-ph{ext} > /dev/null 2>&1; P=$(docker exec {C} awk '$1 == {ext} {{ print $2 }}' /root/p911/pw); "
            + sipp_run(f"reg{ext}", ip, f'-sf /scenarios/phone-register.xml -s {ext} -au {ext} -ap "$P" -set domain {DOMAIN} -i {ip} -p 5060 -m 1 -timeout 10s {ENG}:5060')
            + " > /dev/null 2>&1")
        lxc(sipp_run(f"ph{ext}", ip, f"-sf /scenarios/phone-answer.xml -i {ip} -p 5060 -mi {ip}", detach=True) + " > /dev/null")
    time.sleep(2)
    regs = fs("show registrations")
    for ext in PHONES:
        assert f"{ext}," in regs, f"{ext} did not register"


def call(ext: str, digits: str, hold: int = 400) -> Dict[str, Any]:
    """One call from `ext` (SIPp, authenticated as the extension): the SIP answer, and FreeSWITCH's own account of the dial plans it met."""
    mark = f"P911-{time.time_ns()}"
    script = (f"set -u; P=$(docker exec {C} awk '$1 == {ext} {{ print $2 }}' /root/p911/pw); rm -f {LOGS}/call.log {LOGS}/call.err; "
              f"docker exec {C} fs_cli -x 'log NOTICE {mark}-start' > /dev/null; "
              + sipp_run("call", CALLER, f'-sf /scenarios/call.xml -s {shlex.quote(digits)} -set from {ext} -set domain {DOMAIN} -au {ext} -ap "$P" -i {CALLER} -p 5094 '
                         f'-mi {CALLER} -m 1 -d {hold} -timeout 15s {ENG}:5060') + " > /dev/null 2>&1; "
              f"docker exec {C} fs_cli -x 'log NOTICE {mark}-end' > /dev/null; echo ---SIP---; grep -E '^SIP/2.0 [0-9]+' {LOGS}/call.log; echo ---FS---; "
              f"docker exec {C} sed -n '/{mark}-start/,/{mark}-end/p' /var/log/freeswitch/freeswitch.log")
    for attempt in range(3):         # a slice of the log that holds no hunt, or a SIPp that was not answered, is a lost reading, never a result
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
    """FreeSWITCH's account of a call: each hunt (a hunt is one pass through the dial plans: a transfer within the domain makes another) with
    the dial plan that took it (the one whose first action does something besides set a variable) and that action; and why the call ended."""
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
            cur["did"] = re.sub(r"[0-9a-f]{8}-[0-9a-f-]{27}", "<gateway>", f"{m.group(1)} {m.group(2)}")      # as it ran: the number sent, not ${photonvox_dial}
        m = re.search(r"Hangup \S+ \[[A-Z_]+\] \[([A-Z_]+)\]", line)
        if m and cause is None:
            cause = m.group(1)
    return {"hunts": hunts, "cause": cause}


def short(r: Dict[str, Any]) -> str:
    """A call's result in one line: what it did, by hunt."""
    parts = [f"{h['route']}: {h['did'] or h['action']}" if h["route"] else "no dial plan" for h in r["hunts"]] or ["no dial plan"]
    return " -> ".join(parts) + f" | SIP {r['sip']} {r['cause'] or ''}".rstrip()


FORMS = None


def forms() -> List[Tuple[str, str]]:
    global FORMS
    if FORMS is None:
        sys.path.insert(0, str(ROOT / "api"))
        from app.engine import compare
        FORMS = list(compare.FORMS)
    return FORMS


def run_forms(label: str) -> Dict[str, Dict[str, Any]]:
    """Every form, from extension 101, in the order of compare.FORMS; then the calls that re-enter the dial plans (redial, hide caller ID)."""
    guard()
    fs("fsctl loglevel debug")                                 # the dial plan's own lines (Regex, Action) are at debug
    out: Dict[str, Dict[str, Any]] = {}
    for digits, what in forms():
        if digits in ("*870",):
            continue                                           # needs a call before it (below)
        out[digits] = {**call(CALLER_EXT, digits), "what": what}
    for first in ("911", "9911", "2125550123"):                # redial: the last number dialed, dialed again by a transfer within the domain
        call(CALLER_EXT, first)
        out[f"*870 after {first}"] = {**call(CALLER_EXT, "*870"), "what": f"redial after {first}"}
    fs("hupall NORMAL_CLEARING")
    print(f"   {label}: {len(out)} forms placed")
    return out


# ---- snapshots ------------------------------------------------------------------------------------------------------------------------------

def snap(name: str) -> None:
    scratch("x", NAME, "python3", "-", "save", name, stdin=(ROOT / "engine/scratch/snapshot.py").read_text())


def snapdiff(a: str, b: str) -> Dict[str, Any]:
    """The rows that differ between two snapshots (dates and users excepted), by what they are: dial plans by name, their details by dial plan
    and kind, extensions by number. {table: [{kind: added|removed|changed, what, columns}]}."""
    raw = json.loads(scratch("x", NAME, "python3", "-", "diff", a, b, stdin=(ROOT / "engine/scratch/snapshot.py").read_text()))
    out: Dict[str, List[Dict[str, Any]]] = {}
    names = dict(l.split("|", 1) for l in sql("select dialplan_uuid || '|' || dialplan_name from v_dialplans").splitlines())
    detail = {l.split("|")[0]: l.split("|")[1:] for l in sql("select dialplan_detail_uuid || '|' || dialplan_uuid || '|' || dialplan_detail_tag || '|' || "
                                                         "dialplan_detail_type from v_dialplan_details").splitlines()}
    ext = dict(l.split("|", 1) for l in sql("select extension_uuid || '|' || extension from v_extensions").splitlines())

    def label(table: str, key: str, row: Optional[Dict[str, Any]] = None) -> str:
        if table == "v_dialplans":
            return (row or {}).get("dialplan_name") or names.get(key, key)
        if table == "v_dialplan_details":
            if row:
                return f"{names.get(row['dialplan_uuid'], '?')}: {row['dialplan_detail_tag']} {row['dialplan_detail_type']}"
            d = detail.get(key)
            return f"{names.get(d[0], '?')}: {d[1]} {d[2]}" if d else key
        if table == "v_extensions":
            return ext.get(key, key)
        return key
    for table, res in raw["tables"].items():
        for kind in ("added", "removed"):
            for r in res[kind]:
                out.setdefault(table, []).append({"kind": kind, "what": label(table, r["key"], r["row"]), "columns": []})
        for r in res["changed"]:
            cols = sorted(c for c in r["columns"] if c not in IGNORED)
            if cols:
                out.setdefault(table, []).append({"kind": "changed", "what": label(table, r["key"]), "columns": cols})
    return {t: sorted(v, key=lambda x: (x["what"], x["kind"])) for t, v in out.items()}


def dry_run_matches(dry_run: Dict[str, Any], wrote: Dict[str, Any]) -> Dict[str, Any]:
    """The rows a dry run named (`would_write`) against the rows the publish changed (two snapshots): the same table, name, kind and columns."""
    named = {(x["table"], x["what"], {"new row": "added"}.get(x["kind"], x["kind"]), tuple(sorted(x["columns"]))) for x in dry_run["would_write"]}
    did = {(t, x["what"], x["kind"], tuple(x["columns"])) for t, xs in wrote.items() for x in xs}
    return {"named": len(named), "written": len(did), "match": named == did, "named_not_written": sorted(map(str, named - did)),
            "written_not_named": sorted(map(str, did - named))}


def cell(r: Dict[str, Any]) -> str:
    """A call's result in a table cell: by hunt, the dial plan and what it did (the number sent, hung up with, transferred to), else no route."""
    parts = []
    for h in r["hunts"]:
        did = h["did"] or h["action"] or ""
        what = ("sends " + did.rsplit("/", 1)[-1] if did.startswith("bridge sofia/gateway/") else "bridges to the phone" if did.startswith("bridge user/")
                else "transfers to " + did.split()[1] if did.startswith("transfer ") and len(did.split()) > 1 else did)
        parts.append(f"{h['route']} ({what})" if h["route"] else "no route")
    return (" → ".join(parts) or "no route") + (f", {r['sip']}" if r["sip"] and r["sip"] != 200 else "")


def table(before: Dict[str, Dict[str, Any]], after: Dict[str, Dict[str, Any]]) -> str:
    """Markdown: every form, what it is, where it went before and after (the same or not)."""
    rows = ["| dialed | what | before | after |", "|---|---|---|---|"]
    for n in sorted(before, key=lambda n: ([d for d, _ in forms()].index(n) if n in [d for d, _ in forms()] else 999, n)):
        a, b = cell(before[n]), cell(after[n])
        rows.append(f"| `{n}` | {before[n]['what']} | {a} | {'same' if key(before[n]) == key(after[n]) else '**' + b + '**'} |")
    return "\n".join(rows)


def key(r: Dict[str, Any]) -> Tuple[Any, ...]:
    """What a call did, for comparing two runs: by hunt the dial plan and what it ran (the number sent, as it ran), and how the call ended."""
    return (tuple((h["route"], h["did"] or h["action"]) for h in r["hunts"]), r["sip"], r["cause"])


def compare_runs(a: Dict[str, Dict[str, Any]], b: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
    """Two runs of the same forms, form by form: those that differ (what each did) and how many are the same."""
    diff = {n: {"what": a[n]["what"], "before": short(a[n]), "after": short(b[n])} for n in a if key(a[n]) != key(b[n])}
    return {"forms": len(a), "same": len(a) - len(diff), "differ": diff}


# The forms the change is meant to change: a 9 before a number (the label says so), and a call that re-enters the dial plans with 911 or 9911
# (redial, hide caller ID: Emergency-911 took it, photonvox.emergency does). Every other form must route exactly as before.
REENTER = {"*67911", "*679911", "*870 after 911", "*870 after 9911"}
# A 9 before something that never routed stays unrouted (docs/ENGINE.md): an extension, the main menu, 411, seven digits, and the two that are
# no form (9 9 + 911, 9 1 + 911). Named here, so a run that routes one of them, or stops listing one, fails.
NINE_UNROUTED = {"9100", "9900", "9411", "95550123", "99911", "91911"}


def expected(a: Dict[str, Dict[str, Any]], n: str) -> Optional[str]:
    if n in REENTER:
        return "re-enters the dial plans with 911: the emergency route, not Emergency-911"
    if a[n]["what"].startswith("9 "):
        return "dialed with a leading 9"
    return None


def verdict(before: Dict[str, Dict[str, Any]], after: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
    """Before against after: every form that differs is one the change is meant to change (expected), and every other form is the same.
    `nine_forms_still_unrouted`: the forms with a leading 9 that did not change. `nine_forms_changed`: those that did, and
    `nine_forms_off_route`: of those, the ones that do not go where the same number without the 9 goes after the change (the same dial plan
    running the same action, the same answer): a wrong route for 9100 or 99911, say, is expected by its label but is listed here."""
    c = compare_runs(before, after)
    unexpected = [n for n in c["differ"] if expected(before, n) is None]
    nine = [n for n in before if expected(before, n) == "dialed with a leading 9"]
    left = [n for n in nine if n not in c["differ"]]
    changed = [n for n in nine if n in c["differ"]]
    off = [n for n in changed if n[1:] not in after or key(after[n]) != key(after[n[1:]])]
    return {**c, "unexpected_changes": unexpected, "nine_forms_still_unrouted": left, "nine_forms_changed": changed, "nine_forms_off_route": off,
            "no_prefix_forms_identical": not unexpected}


# ---- the proof ------------------------------------------------------------------------------------------------------------------------------

UNDO_SQL = ("update v_dialplans set dialplan_enabled = true, update_date = now() where dialplan_name = 'Emergency-911' and domain_uuid = "
            f"(select domain_uuid from v_domains where domain_name = '{DOMAIN}') and not dialplan_enabled returning dialplan_name")


def report(res: Dict[str, Any], out: Path) -> None:
    (out / "results.json").write_text(json.dumps(res, indent=1, sort_keys=True, default=str))


def assess(res: Dict[str, Any]) -> List[Tuple[str, bool]]:
    """What the run has to show, each as a yes or a no."""
    ba = res.get("before_after", {})
    failed_rows = res.get("failed_e3_left_different")
    return [
        ("the dry run wrote nothing (every table the same before and after it)", res.get("dry_run_wrote") == {}),
        ("the rows the dry run named are the rows the publish changed", bool(res.get("dry_run_vs_publish", {}).get("match"))),
        ("every form that changed is one the change is for (a 9 before a number, 911 by a transfer)", ba.get("unexpected_changes") == [] and bool(ba)),
        ("a 9 before an extension, the menu, 411, seven digits (and 99911, 91911) still routes nowhere: exactly those six",
         ba.get("nine_forms_still_unrouted") is not None and set(ba["nine_forms_still_unrouted"]) == NINE_UNROUTED),
        ("every form with a 9 that changed goes where the number without the 9 goes (the same dial plan, the same action)",
         bool(ba.get("nine_forms_changed")) and ba.get("nine_forms_off_route") == []),
        ("a second publish wrote nothing", res.get("second_publish_wrote") == {}),
        ("the undo left every table as before (dates excepted)", res.get("undo_left_different") == {}),
        ("the undo left every form as before", res.get("undo_vs_before", {}).get("differ") == {}),
        ("the refused publish left every table as before", res.get("refused_publish_left_different") == {}),
        ("the refused publish left every form as before", res.get("refused_vs_undone", {}).get("differ") == {}),
        ("a publish that failed after its write (the cache clear), with Emergency-911 retired, put the version before back with Emergency-911 "
         "off and nothing else different from before it",
         failed_rows == {"v_dialplans": [{"kind": "changed", "what": "Emergency-911", "columns": ["dialplan_enabled"]}]}),
        ("after that, only the calls that re-enter the dial plans with 911 differ (Emergency-911 is off), and 911 by a transfer takes the emergency route",
         bool(res.get("failed_e3_vs_undone")) and set(res["failed_e3_vs_undone"]["differ"]) <= REENTER
         and "*870 after 911" in res["failed_e3_vs_undone"]["differ"]),
        ("the change again gave the same tables as the first time", res.get("redo_left_different_from_first") == {}),
        ("the change again gave the same forms as the first time", res.get("redo_vs_after", {}).get("differ") == {}),
        ("the test's own assertions all held", res.get("test_exit_code") == "0"),
    ]


def facts(out: Path) -> Dict[str, Any]:
    """The numbers docs/DEPLOY.md and docs/ENGINE.md quote, read from the files this run kept beside its results (the test's own dumps), so what
    the docs say can be checked against a file that is still there."""
    def load(name: str) -> Any:
        return json.loads((out / f"{name}.json").read_text())
    first, refused, failed = load("change-publish"), load("refused-publish"), load("failed-e3-publish")
    dry = load("change-dry-run")
    forms_ = dry["forms"]
    count: Dict[str, int] = {}
    for c in first["checks"]:
        count[c["kind"]] = count.get(c["kind"], 0) + 1
    bad = [f"{c['kind']} {c['number']}" for c in refused["checks"] if not c["ok"]]
    keys = ("changed", "missing", "extra", "hand_built_changed", "standard_changed")
    return {"change_dry_run": {"new_rows": dry["new_rows"], "changed_rows": dry["changed_rows"], "would_write": len(dry["would_write"]),
                               "forms": forms_["forms"], "forms_changed": len(forms_["changed"]), "forms_unchanged": len(forms_["unchanged"]),
                               "emergency_results": len(dry["emergency"]), "emergency_all_ok": all(e["ok"] for e in dry["emergency"])},
            "change_publish": {"state": first["state"], "checks": len(first["checks"]), "by_kind": count, "all_ok": all(c["ok"] for c in first["checks"])},
            "refused_publish": {"state": refused["state"], "error": refused["error"], "checks": len(refused["checks"]), "failed": bad},
            "failed_e3_publish": {"state": failed["state"], "error": failed["error"]},
            "drift_after_change": {k: load("change-drift")[k] for k in keys}, "drift_after_undo": {k: load("undo-drift")[k] for k in keys}}


def run(out_dir: str) -> int:
    out = Path(out_dir).expanduser()
    out.mkdir(mode=0o700, parents=True, exist_ok=True)
    guard()
    print("guard: internal network, no default route, no gateway loaded or switched on, only the two SIP profiles")
    build_image()
    lxc(f"rm -f {DIR}/sync/* {DIR}/out/*; docker rm -f {C}-tests > /dev/null 2>&1; "
        f"docker run -d --name {C}-tests --label {LABEL} --network {NET} --memory 768m --env-file {DIR}/test.env "
        f"-e VOX_P911_PROOF=1 -e VOX_P911_SYNC=/sync -e VOX_P911_OUT=/out "
        f"-e DATABASE_URL=postgresql+psycopg://vox_app:apptestpassword0123456789@{DB}:5432/pg_test "
        f"-e SYSTEM_DATABASE_URL=postgresql+psycopg://vox_system:systemtestpassword0123456789@{DB}:5432/pg_test "
        f"-e MIGRATE_DATABASE_URL=postgresql+psycopg://pg:test-password@{DB}:5432/pg_test "
        f"-e APP_DB_PASSWORD=apptestpassword0123456789 -e SYSTEM_DB_PASSWORD=systemtestpassword0123456789 -e OIDC_ISSUER=https://idp.test "
        f"-e OIDC_AUDIENCE=photonvox -e DIRECTORY_URL=https://directory.test -e DIRECTORY_CLIENT_ID=vox-test "
        f"-e DIRECTORY_CLIENT_SECRET=directory-client-secret-for-tests-0123456789 -e DIRECTORY_NOTICE_SECRET=notice-secret-for-tests-0123456789-abcdef "
        f"-e SECRETS_KEY=dGVzdC1zZWNyZXRzLWtleS1mb3ItcGhvdG9udm94LTA= -v {DIR}/sync:/sync -v {DIR}/out:/out -v {DIR}/src/contract:/contract:ro "
        f"-v {DIR}/src/api:/app photonvox-test-p911-tests pytest tests/api/test_scratch_prefix911.py -s -q -p no:cacheprovider > /dev/null")
    res: Dict[str, Any] = {}
    phones_up = False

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

    snaps: List[str] = []
    try:
        for name in ("s0", "s1", "s2", "s3", "d1", "s4", "f1", "f2", "s6"):
            wait(name)
            t0 = time.time()
            print(f"== {name}")
            if not phones_up:
                phones()
                phones_up = True
            if name == "d1":
                # Connor's one command (docs/DEPLOY.md, E3's undo), as the engine's own database login runs it, and the cache entry cleared.
                got = sql(UNDO_SQL)
                lxc(f"docker exec {C} find /var/cache/fusionpbx -maxdepth 1 -name 'dialplan.{DOMAIN}' -delete")
                res["undo_command_returned"] = got
                print(f"   Emergency-911 switched back on by the one command: {got!r}")
            else:
                snap(name)
                snaps.append(name)
            if name == "s0":
                res["tables_in_a_snapshot"] = int(sql("select count(*) from information_schema.tables where table_schema = 'public' and table_type = 'BASE TABLE'"))
                res["before"] = run_forms("before")
            elif name in ("s2", "s4", "s6"):
                res["after" if name == "s2" else "undone" if name == "s4" else "again"] = run_forms(name)
                if name == "s2":
                    res["before_after"] = verdict(res["before"], res["after"])
                elif name == "s4":
                    res["undo_vs_before"] = compare_runs(res["before"], res["undone"])
                else:
                    res["redo_vs_after"] = compare_runs(res["after"], res["again"])
            if name == "s1":
                res["dry_run_wrote"] = snapdiff("s0", "s1")
            elif name == "s2":
                res["publish_wrote"] = snapdiff("s0", "s2")
                res["dry_run_vs_publish"] = dry_run_matches(json.loads(lxc(f"cat {DIR}/out/change-dry-run.json")), res["publish_wrote"])
            elif name == "s3":
                res["second_publish_wrote"] = snapdiff("s2", "s3")
            elif name == "s4":
                res["undo_left_different"] = snapdiff("s0", "s4")
            elif name == "f1":
                res["refused_publish_left_different"] = snapdiff("s4", "f1")
                res["refused_forms"] = run_forms("f1")
                res["refused_vs_undone"] = compare_runs(res["undone"], res["refused_forms"])
            elif name == "f2":
                res["failed_e3_left_different"] = snapdiff("s4", "f2")
                res["failed_e3_forms"] = run_forms("f2")
                res["failed_e3_vs_undone"] = compare_runs(res["undone"], res["failed_e3_forms"])
            elif name == "s6":
                res["redo_left_different_from_first"] = snapdiff("s2", "s6")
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
        res["facts"] = facts(out)
        res["assessment"] = [{"what": w, "ok": ok} for w, ok in assess(res)]
        report(res, out)
        for w, ok in assess(res):
            print(f"{'ok  ' if ok else 'FAIL'} {w}")
        return 0 if all(ok for _w, ok in assess(res)) else 1
    except BaseException as e:
        for n in ("s0", "s1", "s2", "s3", "d1", "s4", "f1", "f2", "s6"):
            lxc(f"test -f {DIR}/sync/{n}.ready && ! test -f {DIR}/sync/{n}.go && echo 'failed: {type(e).__name__}' > {DIR}/sync/{n}.go", check=False)
        report(res, out)
        raise


def down() -> None:
    scratch("down", NAME)
    for n in (f"{C}-db", f"{C}-tests", *[f"vox-scratch-sipp-{NAME}-{x}" for x in ("call", *[f"ph{e}" for e in PHONES], *[f"reg{e}" for e in PHONES])]):
        lxc(f"docker rm -f {n} > /dev/null 2>&1 || true")
    lxc(f"docker network rm {NET} > /dev/null 2>&1 || true")
    lxc("docker image rm photonvox-test-p911-tests > /dev/null 2>&1 || true")
    lxc(f"rm -r {DIR} 2> /dev/null || true")
    print("down: the engine, its network, the containers, the image and /root/vox-scratch/p911 are gone")


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if cmd == "up" and len(sys.argv) >= 4:
        up(sys.argv[2], sys.argv[3], sys.argv[4] if len(sys.argv) > 4 else "")
    elif cmd == "run":
        sys.exit(run(sys.argv[2] if len(sys.argv) > 2 else "~/vox-p911/results"))
    elif cmd == "down":
        down()
    elif cmd == "report" and len(sys.argv) > 2:
        res = json.loads(Path(sys.argv[2]).expanduser().read_text())
        print(table(res["before"], res["after"]))
    else:
        print(__doc__)
        sys.exit(2)
