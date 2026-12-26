"""engine/staging/second_way.py (docs/911-SECOND-WAY-OUT.md, "The staging plan"): the copy it calls has no 911 number left in it, whatever it is given; what it
says of a call; and the carriers SIPp plays, against a caller here on 127.0.0.1. Nothing reaches a host."""
from __future__ import annotations

import importlib.util
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from test_a1_sipp import free_port

REPO = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("second_way", REPO / "engine/staging/second_way.py")
sw = importlib.util.module_from_spec(spec)
sys.modules["second_way"] = sw
spec.loader.exec_module(sw)
ROWS = json.loads((REPO / "api/tests/golden/second-way-office.rows.json").read_text())["rows"]["v_dialplans"]
ROUTE = next(r["dialplan_xml"] for r in ROWS if r["dialplan_name"] == "photonvox.emergency-17245550100")
UID = "5b1d0000-0000-4000-8000-0000000000aa"


def test_the_copy_is_the_route_with_stand_ins_and_no_911_number():
    copy = sw.stand_in(ROUTE, UID)
    assert "(75501|75502)" in copy and sw.REAL not in copy and "911 " not in copy.replace(sw.NAME, "") and UID in copy
    same = ROUTE.replace(sw.REAL, sw.STAND_IN).split("\n", 1)[1].replace("PhotonVox-911 ", "PhotonVox-standin ").replace("route=emergency-17245550100", f"route={sw.NAME}")
    assert copy.split("\n", 1)[1] == same                                              # everything else is the publish's own
    theirs = sw.stand_in(ROUTE, UID, {"0b5e8c1a-0000-4000-8000-0000000000a1": sw.OURS[0], "30b9acea-fc2f-5621-bef1-a22cd9b70c0a": sw.OURS[1]})      # staging's: the proof's own gateways
    assert [w.gateway for w in sw.ways(theirs)] == list(sw.OURS) and theirs.replace(sw.OURS[0], "0b5e8c1a-0000-4000-8000-0000000000a1").replace(
        sw.OURS[1], "30b9acea-fc2f-5621-bef1-a22cd9b70c0a") == copy
    assert sw.ways(ROUTE) == sw.ways(copy) == (("0b5e8c1a-0000-4000-8000-0000000000a1", "+17245550100"), ("30b9acea-fc2f-5621-bef1-a22cd9b70c0a", "+17245550190"))


@pytest.mark.parametrize("bad", ["", "<extension/>", ROUTE.replace(sw.REAL, "(911)"), ROUTE.replace("$1", "911"), ROUTE + ROUTE,
                                 ROUTE.replace("</extension>", '<condition field="destination_number" expression="^9911$"/></extension>'),
                                 ROUTE.replace('continue="false"', 'continue="true"')])
def test_a_route_that_would_keep_one_is_refused(bad):
    with pytest.raises(SystemExit):
        sw.stand_in(bad, UID)


def test_a_route_with_one_way_and_a_live_domain_are_refused():
    one = next(r["dialplan_xml"] for r in ROWS if r["dialplan_name"] == "photonvox.emergency")
    with pytest.raises(SystemExit, match="no second way"):
        sw.ways(one)
    for domain, ext in (("huepc.example.org", "101"), ("a1.vox.test; drop", "101"), ("a1.vox.test", "911'"), ("a1.vox.test", "911")):
        with pytest.raises(SystemExit, match="test domain"):
            sw.staging(domain, ext, sw.CASES, 5085, 5086)
    with pytest.raises(SystemExit, match="no such case"):
        sw.main(["staging", "a1.vox.test", "101", "nonsense"])


A, B = sw.Way("a", "+17245550100"), sw.Way("b", "+17245550190")


def got(number="75501", shown="+17245550100", at="2026-12-23 10:00:00.0", **kw):
    return {"at": at, "dialed": number, "From": f'"x" <sip:{shown}@127.0.0.1>;tag=1', "P-Asserted-Identity": "", "Remote-Party-ID": "", "Privacy": "", **kw}


def test_it_says_what_was_wrong_with_a_call():
    by = {c.name: c for c in sw.CASES}
    second = got(shown="+17245550190", at="2026-12-23 10:00:06.5")
    assert sw.judge(by["silent"], [got()], [second], True, A, B) == []
    assert sw.judge(by["silent"], [got()], [got(shown="+17245550190", at="2026-12-23 10:00:32.0")], True, A, B) == ["the second was tried after 32.0 s"]
    assert sw.judge(by["sound-then-hung-up"], [got()], [second], True, A, B) == ["the second carrier got 1 calls", "answered", "the second was tried after 6.5 s"]
    assert sw.judge(by["busy"], [got()], [], False, A, B) == ["the second carrier got 0 calls", "not answered"]
    assert sw.judge(by["answers"], [got("911")], [], True, A, B) == ["the first carrier was sent 911"]
    wrong = sw.judge(by["503"], [got(Privacy="id")], [got(at="2026-12-23 10:00:00.2")], True, A, B)
    assert any("not shown +17245550190" in w for w in wrong) and any("shown 17245550100" in w for w in wrong) and "the first carrier was told to hide the number" in wrong
    assert sw.judge(by["answers"], [], [], False, A, B) == ["the first carrier got 0 calls", "not answered"]


def test_a_run_counts_and_never_dials_anything_itself(capsys, monkeypatch):
    monkeypatch.setattr(sw.time, "sleep", lambda _s: None)
    seen = []
    assert sw.run(sw.CASES[:1], A, B, lambda *a: seen.append(a), lambda: True, lambda who: "", lambda: None) == 1
    assert seen == [("first", sw.ANSWERS), ("second", sw.ANSWERS)] and "FAIL  answers: the first carrier got 0 calls" in capsys.readouterr().out


@pytest.mark.skipif(shutil.which("sipp") is None, reason="no sipp here (Debian's sip-tester 3.6.1)")
@pytest.mark.parametrize("name,said", [("503", ["100", "503"]), ("declined", ["100", "603"]), ("503-own-reason", ["100", "503"]), ("progress-then-503", ["100", "183", "503"]), ("sound-then-503", ["100", "183", "503"]),
                                       ("rings-9s-and-answers", ["100", "180", "200", "200"])])
def test_a_carrier_says_what_its_case_says_and_its_log_is_read(tmp_path, name, said):
    case = next(c for c in sw.CASES if c.name == name)
    port, mine, log = free_port(), free_port(), tmp_path / "c.log"
    (tmp_path / "c.xml").write_text(sw.scenario(case.first))
    uas = subprocess.Popen(["sipp", "-sf", str(tmp_path / "c.xml"), "-i", "127.0.0.1", "-p", str(port), "-m", "1", "-nostdin", "-timeout", "20s", "-trace_msg", "-message_file", str(log)],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        subprocess.run(["sleep", "0.7"])
        uac = subprocess.run(["sipp", f"127.0.0.1:{port}", "-sf", str(REPO / "sipp/scenarios/call.xml"), "-s", "75501", "-set", "from", "+17245550100", "-set", "domain", "127.0.0.1",
                              "-i", "127.0.0.1", "-p", str(mine), "-m", "1", "-d", "200", "-nostdin", "-timeout", "15s"], capture_output=True, timeout=40)
        uas.wait(timeout=30)
    finally:
        uas.kill()
    text = log.read_text()
    assert (uac.returncode == 0) == ("200 OK" in case.first)
    assert [ln.split()[1] for ln in text.splitlines() if ln.startswith("SIP/2.0 ")] == said
    [call] = sw.invites(text)
    assert call["dialed"] == "75501" and "+17245550100" in call["From"] and sw.seconds(call["at"]) > 0
    assert case.second or sw.judge(case, [call], [], case.answered, A, B) == []
