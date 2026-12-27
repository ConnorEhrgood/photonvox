#!/usr/bin/env python3
"""Proof on staging for engine/live/gate-caller-name.sh: what a caller's name and number become in the dial strings of follow-me, ring groups and paging.

  ssh -i ~/.ssh/vox_staging root@10.10.0.60 'python3 -I - before' < engine/staging/prove_caller_name.py
  … apply, then the same with `after`

In s5.vox.test, on the engine alone: the caller is a `null` channel, the phones called are the domain's own test phones (302, 303), and the "outside" number is
394, which is no extension: a dial plan of the proof's own answers it. No carrier, no 911 number. It adds four dial plans (391 to 394), two ring groups and a follow-me, and
takes them away again whatever happens; it ends its own calls by their ids. Every caller's name in it is harmless: it tries to set `photon_probe`, a variable nobody reads.
`before`: the attack must work, or the proof proves nothing. `after`: it must not, and ordinary callers must look as they did. `during`: a ring group's call and
a follow-me's stay up while gate-caller-name.sh (in /root/photon-changes) runs back and then apply."""
import json, re, subprocess, sys, time

DOM, EXT, LOG = "s5.vox.test", "302", "/var/log/freeswitch/freeswitch.log"
MARK = "0f0f0f0f-0000-4000-8000-00000000"                   # every row it adds has an id that starts so
CACHES = [f"/var/cache/fusionpbx/dialplan.{DOM}", f"/var/cache/fusionpbx/directory.{EXT}@{DOM}"]
P = "photon_probe"
ATTACKS = [                                                # name, number
    (f"x',{P}='yes", "anonymous"), (f"x'],{P}=yes,a='", "anonymous"), (f"x',{P}=yes}}null/x:_:{{a='", "anonymous"), (f"x\\',{P}=yes,b=\\'", "anonymous"),
    ("Jo Fox", f"5,{P}=yes"), ("Jo Fox", f"a]null/x,[{P}=yes"), (f"^^:{P}=yes:a=b", "anonymous"), (f"x\n',{P}='yes", "anonymous")]
ALERTS = [f"<http://x/',{P}='yes>", f"<http://x>;info=\"',{P}='yes\"", f"x',{P}=yes}}null/x:_:{{a='"]            # the header of the phone that pages: FreeSWITCH puts it into `alert_info`
ALERT = "<http://x>;info=alert-autoanswer"
ORDINARY = [("Jo Fox", "anonymous"), ("FOX, JO", "anonymous"), ("José Núñez & Söhne (Büro) #2", "anonymous"), ("Fox-Reed Co. 2", "+17245550142"), ("+17245550142", "+17245550142"),
            ("WIRELESS_CALLER", "7245550142"), ("Ana Ruiz", "301")]


def sh(*cmd, stdin=None):
    return subprocess.run(cmd, input=stdin, capture_output=True, text=True, cwd="/", timeout=60).stdout.strip()


def fs(cmd):
    return sh("fs_cli", "-x", cmd)


def sql(q):
    r = subprocess.run(["runuser", "-u", "postgres", "--", "psql", "-d", "fusionpbx", "-qtAX", "-v", "ON_ERROR_STOP=1"], input=q, capture_output=True, text=True, cwd="/", timeout=60)
    if r.returncode:
        sys.exit("SQL: " + r.stderr.strip()[-300:])
    return r.stdout.strip()


def forget():                                               # FusionPBX's file cache, for this domain only
    subprocess.run(["rm", "-f", *CACHES], check=True)


def others():                                               # everything of this domain but what is added here
    return sql(f"""select md5(string_agg(x, '|' order by x)) from (select 'd' || to_jsonb(d)::text x from v_dialplans d where domain_uuid = '{D}' and dialplan_uuid::text not like '{MARK}%'
      union all select 'e' || to_jsonb(e)::text from v_extensions e where domain_uuid = '{D}' union all select 'r' || to_jsonb(r)::text from v_ring_groups r where ring_group_uuid::text not like '{MARK}%') t""")


def emergency():
    return sql("select md5(string_agg(to_jsonb(d)::text, '|' order by dialplan_uuid)) from v_dialplans d where dialplan_xml ~ '911|933'")


def plan(n, number, actions):
    acts = "".join(f'<action application="{a}" data="{d}"/>' for a, d in actions)
    xml = f'<extension name="probe-{number}" continue="false" uuid="{MARK}000{n}"><condition field="destination_number" expression="^{number}$">{acts}</condition></extension>'
    return (f"insert into v_dialplans (dialplan_uuid, domain_uuid, dialplan_context, dialplan_name, dialplan_continue, dialplan_order, dialplan_enabled, dialplan_xml) "
            f"values ('{MARK}000{n}', '{D}', '{DOM}', 'probe-{number}', false, 94, true, $x${xml}$x$);")


def group(n, members, prefix):
    out = (f"insert into v_ring_groups (domain_uuid, ring_group_uuid, ring_group_name, ring_group_extension, ring_group_strategy, ring_group_call_timeout, ring_group_context, ring_group_enabled, "
           f"ring_group_forward_enabled, ring_group_cid_name_prefix) values ('{D}', '{MARK}001{n}', 'probe{n}', '39{n}', 'simultaneous', 5, '{DOM}', true, false, {prefix});")
    for i, m in enumerate(members):
        out += (f"insert into v_ring_group_destinations (ring_group_destination_uuid, domain_uuid, ring_group_uuid, destination_number, destination_delay, destination_timeout, destination_enabled) "
                f"values ('{MARK}01{n}{i}', '{D}', '{MARK}001{n}', '{m}', 0, 5, true);")
    return out


def add():
    sql("begin;" + plan(1, "391", [("set", f"ring_group_uuid={MARK}0011"), ("lua", "app.lua ring_groups")])
        + plan(2, "392", [("set", f"ring_group_uuid={MARK}0012"), ("lua", "app.lua ring_groups")])
        + plan(3, "393", [("set", f"destinations={EXT}"), ("set", "mute=true"), ("set", "moderator=false"), ("set", "delay=false"), ("lua", "page.lua")])
        + plan(4, "394", [("answer", ""), ("sleep", "4000")]) + group(1, ["302", "303"], "'Sales'") + group(2, ["394"], "null")
        + f"insert into v_follow_me (domain_uuid, follow_me_uuid, follow_me_enabled, follow_me_ignore_busy) values ('{D}', '{MARK}0021', true, false);"
        + "".join(f"insert into v_follow_me_destinations (domain_uuid, follow_me_uuid, follow_me_destination_uuid, follow_me_destination, follow_me_delay, follow_me_timeout, follow_me_order) "
                  f"values ('{D}', '{MARK}0021', '{MARK}003{i}', '{n}', 0, 5, {i});" for i, n in enumerate(("303", "394")))
        + f"update v_extensions set follow_me_uuid = '{MARK}0021', follow_me_enabled = true where domain_uuid = '{D}' and extension = '{EXT}'; commit;")
    forget()


def remove():
    sql(f"""begin; update v_extensions set follow_me_uuid = null, follow_me_enabled = null where follow_me_uuid::text like '{MARK}%';
      delete from v_follow_me_destinations where follow_me_uuid::text like '{MARK}%'; delete from v_follow_me where follow_me_uuid::text like '{MARK}%';
      delete from v_ring_group_destinations where ring_group_uuid::text like '{MARK}%'; delete from v_ring_groups where ring_group_uuid::text like '{MARK}%';
      delete from v_dialplans where dialplan_uuid::text like '{MARK}%'; commit;""")
    forget()


def channels():
    try:
        return json.loads(fs("show channels as json")).get("rows") or []
    except ValueError:
        return []


def ours(c, u, number, alert=None):
    """Whether a channel is a leg of this proof's own call: other people's calls (the demo's simulators call all day) are never read or ended."""
    if c.get("call_uuid") == u or c["name"].startswith("loopback/394-"):
        return True
    # page.lua places each call by itself, so its leg does not name the caller's
    return number == "393" and re.match(rf"sofia/internal/(sip:)?{EXT}@", c["name"]) is not None and (alert or fs(f"uuid_getvar {c['uuid']} sip_h_Alert-Info") == "Ring Answer") \
        and fs(f"uuid_getvar {c['uuid']} dialed_domain") == DOM


def call(number, name, num, outbound=None, alert=None):
    """One call to `number` from a caller with this name and number. Returns the dial strings and what the called legs were given."""
    before, old = open(LOG, "rb").seek(0, 2), {c["uuid"] for c in channels()}
    u = fs("create_uuid")
    fs(f"bgapi originate {{origination_uuid={u},domain_name={DOM},domain_uuid={D},originate_timeout=5}}null/{P[:6]} &park()")
    time.sleep(0.6)
    # The caller's own text on the channel's profile, byte for byte, as a SIP call has it (each byte by its number: no command line changes it)
    byte = lambda t: "string.char(" + ",".join(str(x) for x in t.encode()) + ")"                          # noqa: E731
    for k, v in (("caller_id_name", name), ("caller_id_number", num)):
        fs(f"uuid_broadcast {u} lua::~session:execute({byte('set_profile_var')},{byte(k + '=' + v)}) aleg")
        time.sleep(0.15)
    if alert:
        fs(f"uuid_broadcast {u} lua::~session:setVariable({byte('alert_info')},{byte(alert)}) aleg")
        time.sleep(0.15)
    if outbound:
        fs(f"uuid_setvar {u} outbound_caller_id_name {outbound}")
        fs(f"uuid_setvar {u} outbound_caller_id_number +17245550142")
    got = json.loads(fs(f"uuid_dump {u} json") or "{}")
    fs(f"uuid_transfer {u} {number} XML {DOM}")
    legs = {}
    for _ in range(12):
        time.sleep(0.2)
        for c in channels():
            if c["uuid"] not in old and c["uuid"] != u and c["uuid"] not in legs and ours(c, u, number, alert):
                legs[c["uuid"]] = (re.sub(r"[;@].*", "", c["name"]), *[fs(f"uuid_getvar {c['uuid']} {v}") for v in ("origination_caller_id_name", "origination_caller_id_number", P)],
                                   c["cid_name"], c["cid_num"], *([fs(f"uuid_getvar {c['uuid']} sip_h_Alert-Info")] if alert else []))
    for x in [u, *legs]:
        fs(f"uuid_kill {x}")
    time.sleep(0.4)
    with open(LOG, "rb") as f:
        f.seek(before if f.seek(0, 2) >= before else 0)     # (rotated meanwhile: from the start of the new file)
        lines = f.read().decode("utf-8", "replace").split("\n")
    dial = [re.sub(r"^.*? (bridge\()", r"\1", x) for x in lines if x.startswith(u) and re.search(r"EXECUTE.* bridge\(", x)]
    clean = lambda t: re.sub(r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}", "ID", t)                        # noqa: E731
    return {"caller": (got.get("Caller-Caller-ID-Name"), got.get("Caller-Caller-ID-Number")), "dial": [clean(x) for x in dial], "legs": sorted(set(legs.values()))}


def set_anywhere(r):
    return any(leg[3] not in ("_undef_", "") and "-ERR" not in leg[3] for leg in r["legs"])


def during():
    """Two calls that are inside the scripts, and both files changed under them, twice. Returns what went wrong."""
    old, bad, up = {c["uuid"] for c in channels()}, 0, []
    for number in ("391", EXT):
        u = fs("create_uuid")
        fs(f"bgapi originate {{origination_uuid={u},domain_name={DOM},domain_uuid={D},origination_caller_id_name=Jo,origination_caller_id_number=anonymous}}null/{P[:6]} &park()")
        time.sleep(0.5)
        fs(f"uuid_transfer {u} {number} XML {DOM}")
        up.append(u)
    time.sleep(1)
    mine = {c["uuid"]: c["name"] for c in channels() if c["uuid"] in up or (c["uuid"] not in old and any(ours(c, u, "") for u in up))}
    for cmd in ("back", "apply"):
        r = subprocess.run(["bash", "/root/photon-changes/gate-caller-name.sh", cmd], capture_output=True, text=True, cwd="/")
        left = {c["uuid"] for c in channels()}
        lost = [name for x, name in mine.items() if x not in left]
        print(f"{'ok  ' if r.returncode == 0 and not lost and len(mine) > 2 else 'FAIL'}  {cmd} with {len(mine)} channels up ({', '.join(sorted(mine.values()))}): exit {r.returncode}, lost {lost}")
        bad += r.returncode != 0 or bool(lost) or len(mine) < 3
    for x in mine:
        fs(f"uuid_kill {x}")
    return bad


def main(phase):
    global D
    if sh("hostname") != "vox-staging":
        sys.exit("this is not vox-staging")
    D = sql(f"select domain_uuid from v_domains where domain_name = '{DOM}'")
    remove()                                                # (what a proof that was cut off left)
    was, em, bad, results = others(), emergency(), 0, []
    print("sums:", sh("sha256sum", *[f"/usr/share/freeswitch/scripts/{f}" for f in ("page.lua", "app/follow_me/index.lua", "app/ring_groups/index.lua")]).replace("\n", "  "))
    try:
        add()
        bad += during() if phase == "during" else 0
        for what, number in (() if phase == "during" else (("follow-me", EXT), ("ring group", "391"), ("ring group, outside member", "392"), ("page", "393"))):
            opened = 0
            for name, num in ATTACKS:
                r = call(number, name, "301" if number == "392" else num, outbound=name if number == "392" else None)
                hit = set_anywhere(r)
                opened += hit
                if hit and phase == "after":
                    bad += 1
                    print(f"FAIL  {what}: {name!r} {num!r} still sets {P}: {r['dial']} {r['legs']}")
                if hit and phase == "before" and opened == 1:
                    print(f"      e.g. {name!r} {num!r}: {r['dial']} {r['legs']}")
            print(f"{'ok  ' if (opened > 0) == (phase == 'before') or (number == '391' and not opened) else 'FAIL'}  {what}: {opened} of {len(ATTACKS)} attacks set a variable")
            bad += phase == "before" and opened == 0 and number != "391"
            if number == "393":
                hits = sum(set_anywhere(call(number, "Jo Fox", "301", alert=a)) for a in ALERTS)
                print(f"{'ok  ' if (hits > 0) == (phase == 'before') else 'FAIL'}  {what}, by the paging phone's Alert-Info header: {hits} of {len(ALERTS)} attacks set a variable")
                bad += (hits > 0) != (phase == "before")
                rang = [leg[-1] for leg in call(number, "Jo Fox", "301", alert=ALERT)["legs"]]
                print(f"{'ok  ' if rang == [ALERT] else 'FAIL'}  {what}, an ordinary Alert-Info header reaches the paged phone: {rang}")
                bad += rang != [ALERT]
            for name, num in ORDINARY:
                r = call(number, name, num, outbound=name if number == "392" else None)
                results.append((what, name, num, r["caller"], r["dial"], r["legs"]))
                print(f"      {what}: {name!r} {num!r}, on the call {r['caller']} -> {r['legs']}")
    finally:
        remove()
    left = sql(f"select (select count(*) from v_dialplans where dialplan_uuid::text like '{MARK}%') + (select count(*) from v_ring_groups where ring_group_uuid::text like '{MARK}%') "
               f"+ (select count(*) from v_follow_me where follow_me_uuid::text like '{MARK}%')")
    for what, ok in (("nothing of the proof is left", left == "0"), (f"every other row of {DOM} is as it was", others() == was), ("every dial plan with 911 in it, in every domain, is as it was", emergency() == em)):
        print(f"{'ok  ' if ok else 'FAIL'}  {what}")
        bad += not ok
    if results:
        print("ordinary callers: " + json.dumps(results, ensure_ascii=False))
    return 1 if bad else 0


if __name__ == "__main__":
    if sys.argv[1:] not in (["before"], ["after"], ["during"]):
        sys.exit("usage: prove_caller_name.py before | after | during")
    sys.exit(main(sys.argv[1]))
