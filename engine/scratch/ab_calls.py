#!/usr/bin/env python3
"""A domain added the domain-scoped way against one seeded by FusionPBX's `upgrade.php --defaults`: the same phone system published to each
on one scratch engine, then the same calls (docs/ENGINE.md, "The new-domain contract": the proof). Runs on the runner; drives LXC 800.

    PYTHONPATH=api ~/.venvs/photonvox/bin/python engine/scratch/ab_calls.py

What it sets up (everything on LXC 800, removed with `engine/scratch/scratch.sh clean` but for the images):
  - the network vox-scratch-calls (172.31.62.0/24) and a scratch engine "ab" at .10, vox-agent allowing adding domains;
  - "seeded.vox.test": its v_domains row, then `upgrade.php --defaults` as www-data (the old way);
  - the live engine's roles (gate-1c, gate-rw) with gate-rw-scope.sql, "seeded" listed as a managed domain (engine/scratch/grants-proof.sh);
  - the SIPp upstream (.20, answers on 5071; .21 calls in) as a gateway and in the providers list, written as FusionPBX's own login;
  - "scoped.vox.test" added by app/engine/domains.py as photonvox_rw (the new way);
  - the staging test phone system (engine/staging/system.py) published to each by the adapter as photonvox_rw, numbers 212555030x for
    seeded and 212555040x for scoped.
Then, for each domain: the post-publish check (synthetic calls) and the 911 route read; SIPp phones 301 and 302 register (.31, .32) and
answer; 301 calls 302; 301 calls out (the number and caller ID the upstream gets); premium refused; the main number answers in its three
forms; its menu's key 1 rings both phones; an unregistered user's number reaches voicemail and a message is left and stored; and, placed by
FreeSWITCH itself (loopback): park (*5900) into the domain's lot, voicemail *97 and *99301, recordings *732, eavesdrop *33302 refused
(the publish switched it off; since 2026-12-12 add-domain does not add it at all), and the engine's global listen-in codes *97302
(intercept-ext-polycom) and *3012 (nb-conference), reached exactly while those are switched on. Each result is compared between the two domains:
they must be the same, and as expected.
Never 911, 933 or 988, not even here. SIP passwords stay in memory; nothing secret is printed.
"""
from __future__ import annotations

import json
import re
import shlex
import subprocess
import sys
import time
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "api"))
sys.path.insert(0, str(ROOT / "engine/staging"))
from sqlalchemy import create_engine  # noqa: E402

from app.compiler.compile import Context, compile_plan  # noqa: E402
from app.document.model import PhoneSystem  # noqa: E402
from app.engine import domains, fusionpbx, publish  # noqa: E402
from app.engine.agent import HttpAgent  # noqa: E402
import system  # noqa: E402  (engine/staging/system.py)

S = str(ROOT / "engine/scratch/scratch.sh")
NET, SUBNET, ENG = "vox-scratch-calls", "172.31.62.0/24", "172.31.62.10"
UP, IN_CALLER, PH = "172.31.62.20", "172.31.62.21", {"301": "172.31.62.31", "302": "172.31.62.32"}
OUT_CALLER = "172.31.62.40"
GW = "0b5e8c1a-0000-4000-8000-00000000ab01"
PG, AG = 25434, 28782
DOMAINS = {"seeded": ("seeded.vox.test", "12125550300"), "scoped": ("scoped.vox.test", "12125550400")}
LOGS = "/root/vox-scratch/sipp-logs"


def sh(*cmd: str, stdin: bytes = b"", check: bool = True) -> str:
    return subprocess.run(list(cmd), input=stdin, check=check, capture_output=True).stdout.decode().strip()


def scratch(*args: str, **kw) -> str:
    return sh(S, *args, **kw)


def lxc(cmd: str, check: bool = True) -> str:
    return sh("ssh", "lxc800", cmd, check=check)


def fs(cmd: str) -> str:
    return scratch("x", "ab", "fs_cli", "-x", cmd)


def sql(q: str) -> str:
    return scratch("sql", "ab", q)


# ---- SIPp on the calls network, at fixed addresses ----

def sipp(name: str, ip: str, args: str, detach: bool = False) -> int:
    lxc(f"mkdir -p {LOGS} && rm -f {LOGS}/{name}.log {LOGS}/{name}.err")
    r = subprocess.run(["ssh", "lxc800", f"docker run {'-d' if detach else ''} --rm --name vox-scratch-sipp-{name} --label com.photonvox.owner=vox-scratch "
                        f"--network {NET} --ip {ip} -v {LOGS}:/logs photonvox-sipp:3.6.1 -nostdin -trace_msg -message_file /logs/{name}.log "
                        f"-trace_err -error_file /logs/{name}.err -cid_str %u-{name}-$(date +%s%N)@%s {args}"], capture_output=True)
    time.sleep(1)
    return r.returncode


def stop(name: str) -> None:
    lxc(f"docker stop vox-scratch-sipp-{name} > /dev/null 2>&1 || true")


def invites(name: str) -> int:
    return len(re.findall(r"^INVITE ", lxc(f"cat {LOGS}/{name}.log 2>/dev/null", check=False), re.M))


def log(name: str) -> str:
    return lxc(f"cat {LOGS}/{name}.log 2>/dev/null", check=False)


# ---- setup ----

def setup() -> dict:
    scratch("down", "ab")
    scratch("net", NET, SUBNET)
    env = {"SCRATCH_NETWORK": NET, "SCRATCH_IP": ENG}
    subprocess.run([S, "up", "ab", str(PG), str(AG), "SCRATCH_AGENT_OPERATIONS=status+cache/delete+check+live+sound+backup+domain/add+domain/remove"],
                   check=True, env={**__import__("os").environ, **env}, capture_output=True)
    time.sleep(10)
    scratch("agent", "ab")                                       # this repository's vox-agent (0.4.0)
    seeded_uuid = str(uuid.uuid4())
    sql(f"insert into v_domains (domain_uuid, domain_name, domain_enabled, insert_date) values ('{seeded_uuid}', 'seeded.vox.test', true, now())")
    scratch("defaults", "ab")                                    # the old way: FusionPBX's global command
    sh(str(ROOT / "engine/scratch/grants-proof.sh"), "ab", "seeded.vox.test")
    # The SIPp upstream as an IP-authenticated gateway, and both its addresses in the providers list (as FusionPBX's pages would write them).
    owner = sql("select domain_uuid from v_domains where domain_name = '192.0.2.10'")
    sql(f"insert into v_gateways (gateway_uuid, domain_uuid, gateway, username, password, proxy, register, expire_seconds, retry_seconds, "
        f"distinct_to, caller_id_in_from, supress_cng, contact_in_ping, channels, context, profile, enabled, description, insert_date) values "
        f"('{GW}', '{owner}', 'sipp-upstream', 'scratch', 'ip-authenticated', '{UP}:5071', false, 800, 30, false, false, false, false, 0, "
        f"'public', 'external', true, 'the SIPp upstream on the scratch calls network: never a carrier', now())")
    acl = sql("select access_control_uuid from v_access_controls where access_control_name = 'providers'")
    for ip in (UP, IN_CALLER):
        sql(f"insert into v_access_control_nodes (access_control_node_uuid, access_control_uuid, node_type, node_cidr, node_description, insert_date) "
            f"values (gen_random_uuid(), '{acl}', 'allow', '{ip}/32', 'scratch SIPp', now())")
    scratch("x", "ab", "find", "/var/cache/fusionpbx", "-type", "f", "-delete")
    fs("reloadacl")
    fs("sofia profile external rescan")
    pw = scratch("x", "ab", "cat", "/root/photon-changes/photonvox_rw.pass")
    secret = next(x.split("=", 1)[1] for x in scratch("x", "ab", "cat", "/etc/vox-agent.env").splitlines() if x.startswith("VOX_AGENT_SECRET="))
    sh(S, "tunnel", "35434", "38782", str(PG), str(AG))
    eng = create_engine(f"postgresql+psycopg://photonvox_rw:{pw}@127.0.0.1:35434/fusionpbx", connect_args={"client_encoding": "utf8"})
    agent = HttpAgent("http://127.0.0.1:38782", secret)
    scoped_uuid = str(uuid.uuid4())
    added = domains.add(eng, agent, scoped_uuid, "scoped.vox.test")              # the new way
    print(f"scoped.vox.test: {added.outcome} ({len(added.steps)} steps, backup {added.backup['bytes']} bytes); seeded.vox.test: --defaults")
    return {"eng": eng, "agent": agent, "uuid": {"seeded": seeded_uuid, "scoped": scoped_uuid}}


def publish_to(env: dict, which: str) -> dict:
    name, main = DOMAINS[which]
    doc = json.loads(json.dumps(system.document("full")).replace("+121255503", "+1" + main[1:9]))
    meta = {"timezones": {system.S1: "America/Los_Angeles", system.S2: "America/New_York"},
            "validated_locations": {system.S1: {"loc-la"}, system.S2: {"loc-ny"}}}
    ctx = Context(domain=name, timezones=meta["timezones"], upstreams={"national": ["sipp-upstream"]}, emergency_gateway="sipp-upstream",
                  validated_locations=meta["validated_locations"])
    plan = compile_plan(PhoneSystem.model_validate(doc), ctx)
    target = fusionpbx.Target(str(uuid.uuid5(uuid.UUID(env["uuid"][which]), "phone-system")), env["uuid"][which], {"sipp-upstream": GW})
    res = publish.publish(env["eng"], env["agent"], plan, target)
    return {"plan": plan, "target": target, "secrets": res.new_secrets, "inserted": res.inserted}


# ---- the calls ----

def calls(env: dict, which: str, pub: dict) -> dict:
    name, main = DOMAINS[which]
    ten = main[1:]
    pw = lambda ext: pub["secrets"][f"extension:{ext}"]           # noqa: E731
    out = {}
    checks = []
    for c in fusionpbx.checks(pub["plan"], pub["target"]):
        got = env["agent"].check(c["kind"], c.get("dial", c["number"]), name, pub["target"].domain_uuid, uuid.uuid4().hex)
        checks.append(got in c["expect"])
    out["post-publish check (synthetic calls)"] = f"{sum(checks)} of {len(checks)}"
    em = fusionpbx.emergency_read(pub["plan"], pub["target"])
    out["911 and 933 read from the plan, never dialed"] = f"{sum(e['ok'] for e in em)} of {len(em)}"
    for ext, ip in PH.items():
        stop(f"ph{ext}")
        out[f"{ext} registers"] = sipp(f"reg{ext}", ip, f"-sf /scenarios/phone-register.xml -s {ext} -au {ext} -ap {shlex.quote(pw(ext))} "
                                                        f"-set domain {name} -i {ip} -p 5060 -m 1 -timeout 10s {ENG}:5060")

    def fresh():
        for ext, ip in PH.items():
            stop(f"ph{ext}")
            sipp(f"ph{ext}", ip, f"-sf /scenarios/phone-answer.xml -i {ip} -p 5060 -mi {ip}", detach=True)
        stop("up")
        sipp("up", UP, f"-sf /scenarios/upstream-uas.xml -i {UP} -p 5071 -mi {UP}", detach=True)

    def dial(tag, digits, ext="301", hold=1000):
        return sipp(f"o-{tag}", OUT_CALLER, f"-sf /scenarios/call.xml -s {digits} -set from {ext} -set domain {name} -au {ext} -ap {shlex.quote(pw(ext))} "
                                            f"-i {OUT_CALLER} -p 5094 -m 1 -d {hold} -timeout 15s {ENG}:5060")

    def inbound(tag, number, scenario="call.xml", extra="-d 1000"):
        return sipp(f"i-{tag}", IN_CALLER, f"-sf /scenarios/{scenario} -s {number} -set from 3105550199 -set domain {ENG} -i {IN_CALLER} -p 5096 "
                                           f"-m 1 -timeout 25s {extra} {ENG}:5080")

    fresh()
    out["301 calls 302: answered"] = dial("302", "302")
    out["  302 rang, 301 did not"] = f"{invites('ph302')}/{invites('ph301')}"
    fresh()
    out["301 calls a national number: answered by the upstream"] = dial("nat", "2125550123")
    up = log("up")
    out["  the upstream got +1 and ten digits, with 301's direct number"] = (f"{len(re.findall(r'^INVITE sip:[+]12125550123@', up, re.M))}"
                                                                           f"/{len(re.findall(r'sip:[+]' + main[:-2] + r'01@', up))}")
    fresh()
    out["301 dials a premium number: refused"] = "refused" if dial("prem", "19005550100") != 0 else "allowed"
    out["  nothing reached the upstream"] = invites("up")
    for form in ("+" + main, main, ten):
        fresh()
        out[f"the main number as {form[:-4]}…: the menu answers"] = inbound(f"m{len(form)}", form)
    fresh()
    out["the menu, key 1: the desk group"] = inbound("key1", "+" + main, "call-dtmf.xml", "-set digit 1 -d 4000")
    out["  both desk phones rang"] = invites("ph301") + invites("ph302")
    before = int(sql(f"select count(*) from v_voicemail_messages m join v_voicemails v using (voicemail_uuid) where v.domain_uuid = "
                     f"'{env['uuid'][which]}' and v.voicemail_id = '304'") or 0)
    fresh()
    out["304 (not registered) by its number: voicemail answers, a message is left"] = inbound("vm", main[:-1] + "4", "call-speak.xml",
                                                                                            f"-mi {IN_CALLER} -d 18000")
    time.sleep(3)
    after = int(sql(f"select count(*) from v_voicemail_messages m join v_voicemails v using (voicemail_uuid) where v.domain_uuid = "
                    f"'{env['uuid'][which]}' and v.voicemail_id = '304'") or 0)
    out["  the message is stored in 304's box"] = after - before
    for ext in PH:
        stop(f"ph{ext}")
    stop("up")
    # Feature codes, placed by FreeSWITCH itself into the domain (loopback), as one of its phones would dial them.
    variables = f"origination_caller_id_number=301,domain_name={name},domain_uuid={env['uuid'][which]},originate_timeout=10"

    def feature(digits):
        r = fs(f"originate {{{variables}}}loopback/{digits}/{name} &park()")
        time.sleep(2)
        return r

    def logged(pattern):
        return len(re.findall(pattern, scratch("x", "ab", "cat", "/var/log/freeswitch/freeswitch.log")))

    parked = rf"\[valet park\] 301@{re.escape(name)} destination_number [*]5901"         # FusionPBX's valet_park.lua, in the domain's lot
    before = logged(parked)
    r = feature("*5900")
    out["park (*5900): into the domain's own lot, first slot"] = f"{r[:3]} {logged(parked) - before}"
    fs("hupall NORMAL_CLEARING")
    for digits, what in (("*97", "voicemail, own box (*97)"), ("*99301", "voicemail, 301's box (*99301)"), ("*732", "recordings (*732)")):
        out[f"{what}: answered"] = feature(digits)[:3]
        fs("hupall NORMAL_CLEARING")
    feature("*33302")
    out["eavesdrop (*33302), switched off by the publish or not there at all: never reached"] = (logged(rf"loopback/[*]33302-b parsing \[{re.escape(name)}->eavesdrop\]")
                                                                            + logged(r"loopback/[*]33302-b eavesdrop[(]"))
    fs("hupall NORMAL_CLEARING")
    # The engine's global listen-in dial plans (every domain's calls pass through them): intercept-ext-polycom (*97<ext>, intercept.lua)
    # and nb-conference (*30<n>). On live-a until Connor's command switches them off (docs/DEPLOY.md); reported as found here.
    for digits, plan in (("*97302", "intercept-ext-polycom"), ("*3012", "nb-conference")):
        on = sql(f"select count(*) from v_dialplans where dialplan_name = '{plan}' and dialplan_context = 'global' and dialplan_enabled = true")
        before = logged(rf"loopback/[*]{digits[1:]}-b parsing \[{re.escape(name)}->{plan}\]")
        feature(digits)
        got = logged(rf"loopback/[*]{digits[1:]}-b parsing \[{re.escape(name)}->{plan}\]") - before
        out[f"{digits}: the engine's global {plan}, reached only while switched on"] = "as switched" if got == min(int(on or 0), 1) \
            else f"reached {got}, switched on {on}"
        fs("hupall NORMAL_CLEARING")
    folders = scratch("x", "ab", "find", f"/var/lib/freeswitch/recordings/{name}", "-maxdepth", "1", "-type", "d", "-printf", "%m ")
    out["the domain's recordings folders (as --defaults makes them)"] = folders
    time.sleep(1)
    return out


def main() -> int:
    env = setup()
    results = {}
    for which in ("seeded", "scoped"):
        pub = publish_to(env, which)
        print(f"{DOMAINS[which][0]}: published, {pub['inserted']} rows")
        results[which] = calls(env, which, pub)
    want = {"301 calls 302: answered": 0, "  302 rang, 301 did not": "1/0", "301 calls a national number: answered by the upstream": 0,
            "  the upstream got +1 and ten digits, with 301's direct number": "1/1", "301 dials a premium number: refused": "refused",
            "  nothing reached the upstream": 0, "the menu, key 1: the desk group": 0, "  both desk phones rang": 2,
            "304 (not registered) by its number: voicemail answers, a message is left": 0, "  the message is stored in 304's box": 1,
            "park (*5900): into the domain's own lot, first slot": "+OK 1",
            "*97302: the engine's global intercept-ext-polycom, reached only while switched on": "as switched",
            "*3012: the engine's global nb-conference, reached only while switched on": "as switched", "eavesdrop (*33302), switched off by the publish or not there at all: never reached": 0,
            "the domain's recordings folders (as --defaults makes them)": "750 750"}
    bad = 0
    print(f"\n{'':74} {'seeded (--defaults)':>22} {'scoped (PhotonVox)':>20}")
    for k in results["seeded"]:
        a, b = results["seeded"][k], results["scoped"][k]
        if k.startswith(("post-publish", "911")):
            n = str(a).split(" of ")[-1]
            expected = f"{n} of {n}"
        else:
            expected = want.get(k, 0 if "registers" in k or "answers" in k else "+OK")
        ok = a == b and a == expected
        bad += not ok
        print(f"{'ok  ' if ok else 'FAIL'}  {k:68} {str(a):>22} {str(b):>20}")
    print(f"\n{len(results['seeded']) - bad} of {len(results['seeded'])} the same in both domains and as expected")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
