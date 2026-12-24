#!/usr/bin/env python3
"""The second way out for 911 on a real FreeSWITCH (docs/911-SECOND-WAY-OUT.md, "The staging plan"): the very dial plan a publish wrote, but for the number it
takes, called by a SIPp phone, with SIPp playing both carriers.

911, 933 and their forms are never dialed, not even here: `stand_in` makes a copy of the route in which 75501 and 75502 stand where 911 and 933 stood, and refuses
one in which any of them is left. Every other character of the route is the publish's own, so what is proved is what runs.

  second_way.py stand-in <route.xml>          the copy, on standard output (nothing else happens)
  second_way.py staging <domain> <extension> [case ...] [--route <route.xml>]
        on CT 610: takes the route `photonvox.emergency-<number>` of that extension from the engine (or from the file: one that no publish wrote there), puts the
        copy beside it in the same domain (one row, order 98), makes the calls, and takes the copy away again whatever happened. The two carriers are SIPp on LXC
        800, behind two gateways of this proof's own (ports --first 5085 and --second 5086): the engine's own point to 5071, where the demo's carrier
        answers all day. They are in the copy in place of the route's, are made at the start and are gone at the end; no other gateway is touched. The phone
        calls from the demo's phone network: a call from LXC 800's own address counts as a carrier's (docs/SPIKES.md §1c).
Exit 0: every case did what CASES says."""
from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
import time
import uuid
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Callable, Dict, List, NamedTuple, Optional, Sequence, Tuple, Union

REPO = Path(__file__).resolve().parents[2]
REAL, STAND_IN, NAME, ORDER = "(911|933)", "(75501|75502)", "photonvox-standin-911", 98
UUID = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")
FORBIDDEN = re.compile(r"(?<!\d)[89]?(911|933|988|112|[2-8]11)(?!\d)")
LIMIT_S = 6
# The proof's own gateways on staging: the first as HTC's row there and on the live engine, the second as Telnyx's (engine/live/telnyx-gateway.sh)
OURS = ("0f0f0f0f-0000-4000-8000-0000000075a1", "0f0f0f0f-0000-4000-8000-0000000075b1")
PHONE_NET, PHONE_IP = "vox-demo-sim-phones", "172.31.61.5"              # (.2 is the demo's phones, .6 prove-apps.sh's)


def stand_in(xml: str, uid: str, gateways: Optional[Dict[str, str]] = None) -> str:
    """The route with stand-ins for its numbers, under a name and an id of its own; `gateways`: others in place of its own."""
    for old, new in (gateways or {}).items():
        xml = xml.replace(f"sofia/gateway/{old}/", f"sofia/gateway/{new}/")
    if xml.count(REAL) != 1:
        raise SystemExit("this is not one 911 route of PhotonVox's: its pattern is not there exactly once")
    out = re.sub(r'^<extension name="[^"]*" continue="false" uuid="[^"]*">', f'<extension name="{NAME}" continue="false" uuid="{uid}">', xml.replace(REAL, STAND_IN))
    out = re.sub(r"route=emergency-\d+", f"route={NAME}", out.replace("PhotonVox-911 ", "PhotonVox-standin "))
    ext = ET.fromstring(out)
    pattern = next(c.get("expression") or "" for c in ext.iter("condition") if c.get("field") == "destination_number")
    if ext.get("name") != NAME or FORBIDDEN.search(UUID.sub("", out.replace(NAME, ""))) or any(re.search(pattern, n) for n in ("911", "933", "9911", "8911", "9933", "8933")):
        raise SystemExit("a 911 number is left in the copy: nothing is called")
    return out


class Way(NamedTuple):
    gateway: str
    number: str


def ways(xml: str) -> Tuple[Way, Way]:
    """The two gateways and the number each is shown, from the route itself."""
    steps = [(a.get("application"), a.get("data") or "") for a in ET.fromstring(xml).iter("action")]
    out, shown = [], ""
    for app, data in steps:
        if app == "set" and data.startswith("effective_caller_id_number=+"):
            shown = data.partition("=")[2]
        elif app == "bridge":
            out.append(Way(data.split("/")[2], shown))
    if len(out) != 2:
        raise SystemExit("this route has no second way")
    return out[0], out[1]


Says = Tuple[Union[str, float], ...]                         # what a carrier says to a call, in order; a number: so many seconds of nothing
SOUND = "183 Session Progress, with sound"
GIVEN_UP = "waits for the engine to give up"


class Case(NamedTuple):
    name: str
    first: Says
    second: Optional[Says]                                  # None: the second must hear nothing of the call
    answered: bool
    after: Tuple[float, float] = (0.0, 2.0)                 # seconds between the two INVITEs


ANSWERS: Says = ("100 Trying", "200 OK")
OK_LATE = (LIMIT_S - 0.5, LIMIT_S + 2.5)
AFTER_2 = (1.5, 4.0)


def refuse(status: str) -> Says:
    return "100 Trying", status


CASES = (
    Case("answers", ANSWERS, None, True),
    Case("rings-9s-and-answers", ("100 Trying", "180 Ringing", 9.0, "200 OK"), None, True),      # the limit counts only while nothing is said
    Case("silent", (), ANSWERS, True, OK_LATE),
    Case("trying-only", ("100 Trying", GIVEN_UP), ANSWERS, True, OK_LATE),
    Case("503", refuse("503 Service Unavailable"), ANSWERS, True),
    Case("500", refuse("500 Server Internal Error"), ANSWERS, True),
    Case("404", refuse("404 Not Found"), ANSWERS, True),
    Case("480", refuse("480 Temporarily Unavailable"), ANSWERS, True),
    Case("488", refuse("488 Not Acceptable Here"), ANSWERS, True),
    Case("busy", refuse("486 Busy Here"), ANSWERS, True),
    Case("declined", refuse("603 Decline"), ANSWERS, True),
    Case("forbidden", refuse("403 Forbidden"), ANSWERS, True),
    Case("503-own-reason", refuse("503 Service Unavailable\n      Reason: Q.850;cause=47"), ANSWERS, True),      # FreeSWITCH goes by the reason, and has no name for this one
    Case("ask-over-there", refuse("302 Moved Temporarily\n      Contact: <sip:75501@[local_ip]:[local_port]>"), ANSWERS, True),
    Case("rang-then-503", ("100 Trying", "180 Ringing", 2.0, "503 Service Unavailable"), ANSWERS, True, AFTER_2),
    Case("rang-then-480", ("100 Trying", "180 Ringing", 2.0, "480 Temporarily Unavailable"), ANSWERS, True, AFTER_2),
    Case("progress-then-503", ("100 Trying", "183 Session Progress", 2.0, "503 Service Unavailable"), ANSWERS, True, AFTER_2),
    Case("sound-then-503", ("100 Trying", SOUND, 2.0, "503 Service Unavailable"), ANSWERS, True, AFTER_2),
    Case("sound-then-hung-up", ("100 Trying", SOUND, 2.0, "480 Temporarily Unavailable"), None, False),       # they may have talked: some 911 trunks never answer
    Case("rings-70s-and-answers", ("100 Trying", "180 Ringing", 70.0, "200 OK"), None, True),                 # FreeSWITCH's own limit is 60
    Case("both-fail", refuse("503 Service Unavailable"), refuse("503 Service Unavailable"), False),
)


# ---- a carrier, as a SIPp scenario ----

HEADERS = "      [last_Via:]\n      [last_From:]\n      [last_To:]{tag}\n      [last_Call-ID:]\n      {cseq}\n"
TAG = ";tag=[pid]Carrier[call_number]"
SDP = """      Contact: <sip:carrier@[local_ip]:[local_port];transport=[transport]>
      Content-Type: application/sdp
      Content-Length: [len]

      v=0
      o=carrier 53655765 2353687637 IN IP[local_ip_type] [local_ip]
      s=-
      c=IN IP[media_ip_type] [media_ip]
      t=0 0
      m=audio [media_port] RTP/AVP 0
      a=rtpmap:0 PCMU/8000
"""


def _send(status: str, sdp: bool = False, tag: str = TAG, cseq: str = "[last_CSeq:]", again: bool = False) -> str:
    start = '  <send retrans="500">' if again else "  <send>"
    return (f"{start}\n    <![CDATA[\n      SIP/2.0 {status}\n" + HEADERS.format(tag=tag, cseq=cseq)
            + (SDP if sdp else "      Content-Length: 0\n") + "    ]]>\n  </send>\n")


def scenario(says: Says) -> str:
    out = '<?xml version="1.0" encoding="ISO-8859-1" ?>\n<scenario name="carrier">\n  <recv request="INVITE" crlf="true"/>\n'
    for x in says:
        if isinstance(x, float):
            out += f'  <pause milliseconds="{int(x * 1000)}"/>\n'
        elif x == GIVEN_UP:
            out += '  <recv request="CANCEL"/>\n' + _send("200 OK") + _send("487 Request Terminated", cseq="CSeq: [cseq] INVITE", again=True) + '  <recv request="ACK"/>\n'
        elif x == SOUND:
            out += _send("183 Session Progress", sdp=True)
        elif x.startswith("100"):
            out += _send(x, tag="")
        elif x.startswith("1"):
            out += _send(x)
        else:
            out += _send(x, sdp=x.startswith("200"), again=True) + '  <recv request="ACK"/>\n' + ('  <recv request="BYE"/>\n' + _send("200 OK") if x.startswith("200") else "")
    return out + ("" if says else '  <pause milliseconds="40000"/>\n') + "</scenario>\n"


def invites(log: str) -> List[Dict[str, str]]:
    """Each INVITE a carrier got (once, however often it was sent again): when, the number dialed, and the headers that say who calls."""
    out: Dict[str, Dict[str, str]] = {}
    for m in re.finditer(r"-{10,} (\S+ [\d:.]+)[^\n]*\n[^\n]*message received[^\n]*\n\n(INVITE sip:([^@\s]+)@.*?)(?=\n-{10,}|\Z)", log, re.S):
        head = dict(re.findall(r"^([\w-]+): *(.*?)\r?$", m.group(2), re.M))
        out.setdefault(head.get("Call-ID", ""), {"id": head.get("Call-ID", ""), "at": m.group(1), "dialed": m.group(3), **{k: head.get(k, "") for k in ("From", "P-Asserted-Identity", "Remote-Party-ID", "Privacy")}})
    return list(out.values())


def seconds(stamp: str) -> float:
    h, m, s = stamp.split()[1].split(":")
    return int(h) * 3600 + int(m) * 60 + float(s)


def judge(case: Case, first: Sequence[Dict[str, str]], second: Sequence[Dict[str, str]], answered: bool, a: Way, b: Way) -> List[str]:
    """What is wrong with how the call went; empty when nothing is."""
    bad = []
    if len(first) != 1:
        bad.append(f"the first carrier got {len(first)} calls")
    if len(second) != (case.second is not None):
        bad.append(f"the second carrier got {len(second)} calls")
    if answered != case.answered:
        bad.append("answered" if answered else "not answered")
    for who, got, way in (("first", first, a), ("second", second, b)):
        for call in got:
            if call["dialed"] != "75501":
                bad.append(f"the {who} carrier was sent {call['dialed']}")
            if way.number.lstrip("+") not in call["From"] + call["P-Asserted-Identity"] + call["Remote-Party-ID"]:
                bad.append(f"the {who} carrier was not shown {way.number}: {call['From']}")
            other = (b if way is a else a).number.lstrip("+")
            if other in str(call):
                bad.append(f"the {who} carrier was shown {other}")
            if call["Privacy"] not in ("", "none") or "privacy=full" in call["Remote-Party-ID"]:
                bad.append(f"the {who} carrier was told to hide the number")
    if first and second:
        gap = (seconds(second[0]["at"]) - seconds(first[0]["at"])) % 86400
        if not case.after[0] <= gap <= case.after[1]:
            bad.append(f"the second was tried after {gap:.1f} s")
    return bad


def run(cases: Sequence[Case], a: Way, b: Way, start: Callable[[str, Says], None], call: Callable[[], bool], log: Callable[[str], str], stop: Callable[[], None]) -> int:
    failed, before = 0, set()                               # (a carrier that said nothing is sent the same call again for up to 32 s: into the next case)
    for case in cases:
        start("first", case.first)
        start("second", case.second or ANSWERS)
        time.sleep(1)
        answered = call()
        time.sleep(1.5)                                     # SIPp writes its log a moment later
        got = [[x for x in invites(log(who)) if x["id"] not in before] for who in ("first", "second")]
        before |= {x["id"] for calls in got for x in calls}
        stop()
        bad = judge(case, got[0], got[1], answered, a, b)
        failed += bool(bad)
        print(f"{'FAIL' if bad else 'ok  '}  {case.name}" + (f": {'; '.join(bad)}" if bad else ""), flush=True)
    print(f"{len(cases) - failed} of {len(cases)} as they should be")
    return 1 if failed else 0


# ---- staging ----

LOGS = "/root/vox-test/sipp/logs"                           # scripts/sipp.sh's


def sh(*cmd: str, stdin: Optional[str] = None, ok: bool = True) -> str:
    r = subprocess.run(cmd, input=stdin, capture_output=True, text=True, cwd=REPO, timeout=120)
    if ok and r.returncode:
        raise SystemExit(f"{' '.join(cmd[:3])} failed: {r.stderr.strip()[-300:]}")
    return r.stdout


def staging(domain: str, ext: str, cases: Sequence[Case], first_port: int, second_port: int, route: Optional[str] = None) -> int:
    if not re.fullmatch(r"[a-z0-9.-]+\.vox\.test", domain) or not re.fullmatch(r"[1-8][0-9]{1,4}", ext):
        raise SystemExit("a test domain (….vox.test) and an extension")
    host = ("ssh", "-i", str(Path.home() / ".ssh/vox_staging"), "root@10.10.0.60")

    def psql(sql: str) -> str:
        return sh(*host, "sudo -u postgres psql -d fusionpbx -qtAX -v ON_ERROR_STOP=1", stdin=sql).strip()
    if sh(*host, "hostname").strip() != "vox-staging":
        raise SystemExit("this is not vox-staging")
    here = f"(select domain_uuid from v_domains where domain_name = '{domain}')"
    shows = psql(f"select emergency_caller_id_number from v_extensions where extension = '{ext}' and domain_uuid = {here}")
    xml = route or psql(f"select dialplan_xml from v_dialplans where dialplan_name = 'photonvox.emergency-{shows.lstrip('+')}' and dialplan_enabled and domain_uuid = {here}")
    if not xml:
        raise SystemExit(f"extension {ext} has no second way out on the engine: publish it first, or give the route's file (--route)")
    a, b = ways(xml)
    if shows not in (a.number, b.number):
        raise SystemExit(f"this route is not extension {ext}'s: it shows {shows or 'no 911 number'}")
    password = psql(f"select password from v_extensions where extension = '{ext}' and domain_uuid = {here}")
    uid, clear = str(uuid.uuid4()), f"rm -f /var/cache/fusionpbx/dialplan.{domain}"
    copy = stand_in(xml, uid, {a.gateway: OURS[0], b.gateway: OURS[1]})
    a, b = Way(OURS[0], a.number), Way(OURS[1], b.number)
    sipp, ip = "scripts/sipp.sh", "10.10.0.80"
    taken = sh("ssh", "lxc800", "ss -ulnH", ok=False)
    if f":{first_port} " in taken or f":{second_port} " in taken:
        raise SystemExit(f"port {first_port} or {second_port} of LXC 800 is in use: another carrier would answer")

    def gateways(there: bool) -> None:
        """The proof's own two gateways made, or taken away; the other gateways stay as they are (a rescan only looks for new ones)."""
        ids = "', '".join(OURS)
        for g in OURS:
            sh(*host, f"fs_cli -x 'sofia profile external killgw {g}'", ok=False)
        psql(f"delete from v_gateways where gateway_uuid in ('{ids}')")
        if there:
            psql("insert into v_gateways (gateway_uuid, gateway, username, password, proxy, register, expire_seconds, retry_seconds, distinct_to, caller_id_in_from, sip_cid_type, supress_cng, "
                 "contact_in_ping, channels, context, profile, enabled, description) values " + ", ".join(
                     f"('{g}', '{NAME}-{i}', 'stand-in', '', '{ip}:{port}', false, 800, 30, false, {'true' if i else 'false'}, {chr(39) + 'pid' + chr(39) if i else 'null'}, false, false, 0, 'public', 'external', true, "
                     "'a proof, removed at its end')" for i, (g, port) in enumerate(zip(OURS, (first_port, second_port)))))
        sh(*host, "rm -f /var/cache/fusionpbx/vox-staging.configuration.sofia.conf; sleep 3; fs_cli -x 'sofia profile external rescan'")
        time.sleep(3)
        up = sum(g in sh(*host, "fs_cli -x 'sofia status gateway'") for g in OURS)
        if up != (2 if there else 0):
            raise SystemExit(f"{up} of the proof's gateways are on the engine")

    def start(who: str, says: Says) -> None:                 # (the scenario goes beside SIPp's logs: that folder is all its container shares)
        sh("ssh", "lxc800", f"mkdir -p {LOGS} && cat > {LOGS}/way-{who}.xml", stdin=scenario(says))
        sh(sipp, "start", f"way-{who}", "-sf", f"/logs/way-{who}.xml", "-i", ip, "-p", str(first_port if who == "first" else second_port), "-mi", ip)

    def call() -> bool:
        r = subprocess.run([sipp, "run", "way-phone", "-sf", "/scenarios/call.xml", "-s", "75501", "-set", "from", ext, "-set", "domain", domain, "-au", ext, "-ap", password,
                            "-i", PHONE_IP, "-mi", PHONE_IP, "-p", "5094", "-m", "1", "-d", "1000", "-timeout", "100s", "10.10.0.60:5060"], cwd=REPO, capture_output=True, timeout=150,
                           env={**os.environ, "SIPP_IP": PHONE_IP, "SIPP_NET": PHONE_NET})
        return r.returncode == 0
    try:
        gateways(True)
        psql(f"insert into v_dialplans (dialplan_uuid, domain_uuid, dialplan_context, dialplan_name, dialplan_continue, dialplan_xml, dialplan_order, dialplan_enabled, dialplan_description) "
             f"values ('{uid}', {here}, '{domain}', '{NAME}', false, $standin${copy}$standin$, {ORDER}, true, 'a proof, removed at its end')")
        sh(*host, clear)
        return run(cases, a, b, start, call, lambda who: sh(sipp, "log", f"way-{who}", ok=False), lambda: [sh(sipp, "stop", f"way-{w}", ok=False) for w in ("first", "second")] and None)
    finally:
        psql(f"delete from v_dialplans where dialplan_name = '{NAME}' and domain_uuid = {here}")
        sh(*host, clear)
        gateways(False)
        left = psql(f"select (select count(*) from v_dialplans where dialplan_name = '{NAME}') + (select count(*) from v_gateways where gateway like '{NAME}%')")
        print("the stand-in route and its gateways are gone" if left == "0" else "THE STAND-IN ROUTE OR A GATEWAY IS STILL THERE: delete it by hand", flush=True)


def main(argv: Sequence[str]) -> int:
    p = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("stand-in")
    s.add_argument("route")
    s = sub.add_parser("staging")
    s.add_argument("domain")
    s.add_argument("extension")
    s.add_argument("cases", nargs="*", metavar="case", help=", ".join(c.name for c in CASES))
    s.add_argument("--route", help="the route's XML in a file, when no publish wrote it on the engine")
    s.add_argument("--first", type=int, default=5085)
    s.add_argument("--second", type=int, default=5086)
    o = p.parse_args(argv)
    if o.cmd == "stand-in":
        print(stand_in(Path(o.route).read_text(), str(uuid.uuid4())))
        return 0
    names = {c.name: c for c in CASES}
    if set(o.cases) - set(names):
        raise SystemExit(f"no such case: {', '.join(sorted(set(o.cases) - set(names)))}")
    return staging(o.domain, o.extension, [names[n] for n in o.cases] or CASES, o.first, o.second, Path(o.route).read_text() if o.route else None)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
