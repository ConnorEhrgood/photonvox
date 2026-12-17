"""engine/scratch/callbehavior.py's own logic, with no host reached: how it reads a SIPp trace and FreeSWITCH's log, how it puts a call in words, how it
compares a run with the recorded baseline (the times within a tolerance), what it refuses before any call, that its names and addresses are its own beside the
sibling proofs, that every case is a call to an extension of the copy, and that the baseline it keeps holds every case. The harness itself runs on LXC 800
(docs/ENGINE.md, "The call-behavior harness")."""
from __future__ import annotations

import importlib.util
import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("crbharness", REPO / "engine/scratch/callbehavior.py")
p = importlib.util.module_from_spec(spec)
sys.modules["crbharness"] = p
spec.loader.exec_module(p)


def trace(*messages):
    """A SIPp message trace (-trace_msg) of (clock, "sent"|"received", first line, cseq line) messages."""
    out = []
    for clock, direction, first, cseq in messages:
        secs = float(clock)
        stamp = f"04:{48 + int(secs // 60):02d}:{secs % 60:09.6f}"
        out.append(f"----------------------------------------------- 2026-12-17 {stamp}\nUDP message {direction} [441] bytes :\n\n{first}\nVia: x\n{cseq}\nContent-Length: 0\n\n")
    return "\n".join(out)


CALLER = trace(("34.183903", "sent", "INVITE sip:104@d SIP/2.0", "CSeq: 1 INVITE"), ("34.184771", "received", "SIP/2.0 407 Proxy Authentication Required", "CSeq: 1 INVITE"),
               ("34.186378", "sent", "INVITE sip:104@d SIP/2.0", "CSeq: 2 INVITE"), ("34.216294", "received", "SIP/2.0 100 Trying", "CSeq: 2 INVITE"),
               ("34.309407", "received", "SIP/2.0 180 Ringing", "CSeq: 2 INVITE"), ("64.038615", "received", "SIP/2.0 200 OK", "CSeq: 2 INVITE"),
               ("64.038700", "sent", "ACK sip:104@e SIP/2.0", "CSeq: 2 ACK"), ("67.042285", "sent", "BYE sip:104@e SIP/2.0", "CSeq: 3 BYE"),
               ("67.057405", "received", "SIP/2.0 200 OK", "CSeq: 3 BYE"))
PHONE = trace(("34.286730", "received", "INVITE sip:104@p SIP/2.0", "CSeq: 2 INVITE"), ("34.286995", "sent", "SIP/2.0 100 Trying", "CSeq: 2 INVITE"),
              ("34.288289", "sent", "SIP/2.0 180 Ringing", "CSeq: 2 INVITE"), ("64.021488", "received", "CANCEL sip:104@p SIP/2.0", "CSeq: 2 CANCEL"),
              ("64.021562", "sent", "SIP/2.0 200 OK", "CSeq: 2 CANCEL"), ("64.022737", "sent", "SIP/2.0 487 Request Terminated", "CSeq: 2 INVITE"))


def test_the_caller_is_read_from_its_trace_the_responses_to_the_invite_only_with_their_times():
    r = p.caller_reading(CALLER)
    assert r["codes"] == [[180, 126], [200, 29855]] and r["final"] == 200 and r["answered"] and r["final_ms"] == 29855        # the 200 to the BYE is not an answer
    assert abs(r["bye_ms"] - 32859) <= 1
    assert p.caller_reading("nothing") == {"codes": [], "final": None, "final_ms": None, "answered": False, "bye_ms": None}
    refused = trace(("1.000000", "sent", "INVITE sip:107@d SIP/2.0", "CSeq: 2 INVITE"), ("4.200000", "received", "SIP/2.0 503 Service Unavailable", "CSeq: 2 INVITE"))
    assert p.caller_reading(refused)["final"] == 503 and not p.caller_reading(refused)["answered"] and p.caller_reading(refused)["final_ms"] == 3200


def test_a_phone_is_read_from_its_trace_how_long_it_rang_and_whether_it_picked_up_or_refused():
    t0 = p.caller_reading(CALLER)["t0"]
    r = p.phone_reading(PHONE, t0)
    assert (r["invite_ms"], r["cancel_ms"], r["answered"], r["refused_with"], r["bye_ms"]) == (103, 29838, False, None, None)      # a 200 beside a CANCEL is not an answer
    picked = trace(("34.286730", "received", "INVITE sip:104@p SIP/2.0", "CSeq: 2 INVITE"), ("34.300000", "sent", "SIP/2.0 200 OK", "CSeq: 2 INVITE"),
                   ("36.300000", "received", "BYE sip:104@p SIP/2.0", "CSeq: 3 BYE"))
    assert p.phone_reading(picked, t0)["answered"] and p.phone_reading(picked, t0)["bye_ms"] == 2116
    busy = trace(("34.286730", "received", "INVITE sip:104@p SIP/2.0", "CSeq: 2 INVITE"), ("34.300000", "sent", "SIP/2.0 486 Busy Here", "CSeq: 2 INVITE"))
    assert p.phone_reading(busy, t0)["refused_with"] == 486 and not p.phone_reading(busy, t0)["answered"]
    assert p.phone_reading("", t0) == {"invite_ms": None, "cancel_ms": None, "bye_ms": None, "answered": False, "refused_with": None}


FS = f"""aaaa 2026-12-17 04:48:34.208494 62.13% [INFO] mod_dialplan_xml.c:648 Processing 101 <101>->104 in context {p.DOMAIN}
aaaa 2026-12-17 04:48:34.208494 62.13% [DEBUG] mod_dialplan_xml.c:3 Dialplan: sofia/internal/101@{p.DOMAIN} parsing [{p.DOMAIN}->local_extension] continue=false
aaaa 2026-12-17 04:48:34.208494 62.13% [DEBUG] mod_dialplan_xml.c:4 Dialplan: sofia/internal/101@{p.DOMAIN} Action bridge(user/${{destination_number}}@${{domain_name}})
aaaa EXECUTE [depth=0] sofia/internal/101@{p.DOMAIN} set(voicemail_id=104)
aaaa EXECUTE [depth=0] sofia/internal/101@{p.DOMAIN} bridge(user/104@{p.DOMAIN})
aaaa 2026-12-17 04:48:34.268491 62.13% [DEBUG] switch_ivr_originate.c:3171 sofia/internal/104@172.31.83.34:5060 Setting leg timeout to 30
bbbb 2026-12-17 04:49:04.008494 65.67% [NOTICE] switch_ivr_originate.c:3820 Hangup sofia/internal/104@172.31.83.34:5060 [CS_CONSUME_MEDIA] [NO_ANSWER]
aaaa 2026-12-17 04:49:04.008494 65.67% [DEBUG] switch_ivr_originate.c:4056 Originate Resulted in Error Cause: 19 [NO_ANSWER]
aaaa EXECUTE [depth=0] sofia/internal/101@{p.DOMAIN} lua(app.lua failure_handler)
aaaa EXECUTE [depth=0] sofia/internal/101@{p.DOMAIN} lua(app.lua voicemail)
aaaa EXECUTE [depth=0] sofia/internal/101@{p.DOMAIN} transfer(102 XML {p.DOMAIN})
aaaa 2026-12-17 04:49:07.048492 65.70% [NOTICE] sofia.c:1065 Hangup sofia/internal/101@{p.DOMAIN} [CS_EXECUTE] [NORMAL_CLEARING]"""


def test_a_call_is_read_from_freeswitchs_own_log_the_route_the_timeout_the_failure_the_handlers_and_how_each_leg_ended():
    r = p.fs_reading(FS)
    assert r["hunts"] == [{"digits": "104", "route": "local_extension", "did": "bridge user/104@<domain>"}]
    assert r["leg_timeouts"] == [30] and r["bridges"] == ["user/104@<domain>"] and r["bridge_failures"] == ["NO_ANSWER"]
    assert r["handlers"] == ["failure_handler", "voicemail"] and r["voicemail_ids"] == ["104"] and r["transfers"] == ["102 XML <domain>"]
    assert r["hangups"] == [{"leg": "callee", "cause": "NO_ANSWER"}, {"leg": "caller", "cause": "NORMAL_CLEARING"}]
    assert p.fs_reading("nothing here") == {"hunts": [], "leg_timeouts": [], "bridges": [], "bridge_failures": [], "handlers": [], "voicemail_ids": [], "transfers": [], "hangups": []}
    assert p.scrub("a3b2c1d0-1111-4222-8333-444455556666 " + p.DOMAIN) == "<uuid> <domain>"


def reading(final=200, final_ms=29855, handlers=("failure_handler", "voicemail"), answered_by=None, rang=(103, 29838), callee="104", name="x"):
    phones = {callee: {"invite_ms": rang[0], "cancel_ms": rang[1], "answered": False, "bye_ms": None, "refused_with": None}}
    for e in answered_by or ():
        phones[e] = {"invite_ms": 100, "cancel_ms": None, "answered": True, "bye_ms": 2000, "refused_with": None}
    return {"name": name, "what": "w", "callee": callee, "phone": "ring", "knobs": {}, "also_answering": [],
            "caller": {"codes": [[180, 100], [final, final_ms]], "final": final, "final_ms": final_ms, "answered": final == 200, "bye_ms": None},
            "phones": phones, "fs": {"hunts": [], "leg_timeouts": [30], "bridges": ["user/104@<domain>"], "bridge_failures": ["NO_ANSWER", "NO_ANSWER"], "handlers": list(handlers),
                                     "voicemail_ids": ["104"], "transfers": [], "hangups": [{"leg": "callee", "cause": "NO_ANSWER"}, {"leg": "caller", "cause": "NORMAL_CLEARING"}]}}


def test_a_call_is_put_in_words_who_answered_or_how_it_was_refused():
    assert p.outcome(reading()) == "voicemail box 104 answered"
    assert p.outcome(reading(answered_by=["102"])) == "the phone of 102 answered"
    assert p.outcome(reading(final=480, handlers=("failure_handler",), final_ms=29000)) == "the call was refused with 480"
    assert p.outcome(reading(handlers=())) == "answered by something else"


def test_the_baseline_form_keeps_seconds_not_times_of_day_and_the_extensions_own_case_tolerance():
    f = p.baseline_form(reading(name="not-registered-box-on"))
    assert f["caller"] == {"final": 200, "final_s": 29.9, "heard_ringing": True} and f["callee_phone"]["rang_s"] == 29.7 and f["tolerance_ms"] == 5000
    assert f["engine"]["bridge_failures"] == ["NO_ANSWER"] and f["outcome"] == "voicemail box 104 answered"
    assert p.baseline_form(reading())["tolerance_ms"] == p.DEFAULT_TOLERANCE_MS
    nothing = reading()
    nothing["phones"] = {}
    f = p.baseline_form(nothing)
    assert f["callee_phone"] == {"was_called": False, "rang_s": None, "refused_with": None, "answered": False}


def test_a_run_is_the_baseline_when_words_and_lists_match_and_times_are_within_the_tolerance():
    base = p.baseline_form(reading())
    assert p.differences(base, base) == []
    assert p.differences(p.baseline_form(reading(final_ms=31000, rang=(103, 30900))), base) == []                        # a second over: within two
    late = p.differences(p.baseline_form(reading(final_ms=33000, rang=(103, 32900))), base)
    assert len(late) == 2 and "tolerance" in late[0]
    assert any("outcome" in d for d in p.differences(p.baseline_form(reading(final=480, handlers=("failure_handler",))), base))
    assert any("engine" in d for d in p.differences(p.baseline_form(reading(handlers=("voicemail",))), base))
    other = p.baseline_form(reading())
    other["caller"]["heard_ringing"] = False
    other["callee_phone"].update(was_called=False, rang_s=None)
    assert len(p.differences(other, base)) == 3 and p.differences(other, base)[0].startswith("caller heard_ringing")


def test_assess_holds_for_a_good_run_and_each_thing_it_has_to_show_fails_it_when_it_does_not_hold():
    good = {"history": {"takeover": "ready"}, "test_exit_code": "0", "guard": True, "copy_unchanged": True,
            "cases": {c["name"]: {"callee": c["callee"], "engine": {"bridges": [f"user/{c['callee']}@<domain>"], "handlers": []},
                                  "outcome": "the phone of 104 answered", "caller": {"final_s": 0.2}} for c in p.CASES}}
    assert len(p.assess(good)) == 6 and all(ok for _w, ok in p.assess(good))
    for change in (lambda r: r.update(test_exit_code="1"), lambda r: r.update(guard=False), lambda r: r.update(copy_unchanged=False),
                   lambda r: r["cases"].pop("busy-box-on"), lambda r: r["cases"]["answered"]["engine"].update(handlers=["voicemail"]),
                   lambda r: r["cases"]["answered"]["engine"].update(bridges=["sofia/gateway/x/911"]),
                   lambda r: r["cases"]["answered"]["caller"].update(final_s=30.0)):
        r = json.loads(json.dumps(good))
        change(r)
        assert not all(ok for _w, ok in p.assess(r))


class Guarded:
    """What the guard asks the host: each answer can be made wrong."""
    def __init__(self, **wrong):
        self.wrong = wrong

    def lxc(self, cmd, **kw):
        return self.wrong.get("internal", "true") if "network inspect" in cmd else self.wrong.get("networks", "1")

    def scratch(self, *a, **kw):
        return self.wrong.get("route", "no") if a[:3] == ("x", p.NAME, "awk") else self.wrong.get("gateways", "0")

    def sql(self, q):
        return self.wrong.get("enabled", "0")

    def fs(self, cmd):
        return self.wrong.get("profiles", "internal\tprofile\tx\nexternal\tprofile\tx\ninternal-ipv6\tprofile\tx\nexternal-ipv6\tprofile\tx")


def guard_with(monkeypatch, **wrong):
    g = Guarded(**wrong)
    for n in ("lxc", "scratch", "sql", "fs"):
        monkeypatch.setattr(p, n, getattr(g, n))
    p.guard()


def test_nothing_is_called_unless_nothing_can_leave(monkeypatch):
    guard_with(monkeypatch)
    for wrong, why in (({"internal": "false"}, "not internal"), ({"networks": "2"}, "more than one network"), ({"route": "yes"}, "default route"),
                       ({"gateways": "1"}, "gateway loaded"), ({"enabled": "1"}, "not switched off"),
                       ({"profiles": "internal\tprofile\tx\nhtc\tprofile\tx"}, "profiles running")):
        with pytest.raises(SystemExit, match=why):
            guard_with(monkeypatch, **wrong)


def test_this_harness_has_its_own_network_and_addresses_beside_the_others_never_on_them():
    others = []
    for name in ("hfm", "n411", "prefix911", "ab_calls"):
        s = importlib.util.spec_from_file_location(f"other_{name}", REPO / f"engine/scratch/{name}.py")
        m = importlib.util.module_from_spec(s)
        s.loader.exec_module(m)
        others.append(m)
    assert p.NAME == "crb" and p.NET == "vox-scratch-crb" and p.SUBNET == "172.31.83.0/24" and p.DIR == "/root/vox-scratch/crb"
    for m in others:
        assert getattr(m, "SUBNET", None) != p.SUBNET and getattr(m, "NET", None) != p.NET and getattr(m, "DIR", None) != p.DIR
    ips = {p.ENG, p.DB, p.CALLER, *p.PHONE_IP.values()}
    assert len(ips) == 3 + len(p.PHONE_IP) and all(i.startswith("172.31.83.") for i in ips)
    assert "vox-scratch-cx" not in p.NET and not re.search(r"172\.31\.99\.", " ".join(ips))


def test_every_case_calls_an_extension_of_the_copy_that_has_a_phone_and_none_dials_an_emergency_or_n11_number():
    names = [c["name"] for c in p.CASES]
    assert len(names) == len(set(names))
    for c in p.CASES:
        assert re.fullmatch(r"[1-8][0-9]{2}", c["callee"]) and c["callee"] in p.PHONE_IP and c["phone"] in ("answer", "ring", "busy", "decline", "none")
        assert all(e in p.PHONE_IP for e in c.get("also", {}))
        assert c["callee"] not in ("911", "933", "988") and not re.fullmatch(r"[2-9]11", c["callee"])
        assert set(c.get("knobs", {})) <= set(p.EXT_COLUMNS) | {"voicemail_enabled"}
    assert p.CALLER_EXT not in p.PHONE_IP


def test_a_case_may_set_only_the_columns_it_names_and_only_plain_values(monkeypatch):
    sent = []
    monkeypatch.setattr(p, "sql", lambda q: sent.append(q) or "")
    monkeypatch.setattr(p, "scratch", lambda *a, **k: "")
    p.edit("104", {"call_timeout": 10, "forward_no_answer_enabled": True, "forward_no_answer_destination": "102", "voicemail_enabled": False})
    assert "call_timeout = 10, forward_no_answer_enabled = true, forward_no_answer_destination = '102'" in sent[0] and "voicemail_enabled = false" in sent[1]
    assert all("domain_uuid" in q for q in sent)                                          # always inside the domain
    for bad in ({"password": "x"}, {"extension": "999"}):
        with pytest.raises(AssertionError):
            p.edit("104", bad)
    with pytest.raises(ValueError):
        p.literal("x'; drop table v_extensions; --")
    assert p.literal(None) == "null" and p.literal(True) == "true" and p.literal("*99") == "'*99'"


def test_the_scenarios_it_mounts_exist_and_say_what_the_harness_needs():
    for f in p.SCENARIOS:
        assert (REPO / "engine/scratch" / f).exists(), f
    d = REPO / "engine/scratch"
    assert "SIP/2.0 486 Busy Here" in (d / "crb-busy.xml").read_text() and "SIP/2.0 603 Decline" in (d / "crb-decline.xml").read_text()
    ring = (d / "crb-ring.xml").read_text()
    assert "SIP/2.0 180 Ringing" in ring and "SIP/2.0 200 OK" in ring and ring.count("recv request=\"CANCEL\"") == 1 and "487 Request Terminated" in ring and "INVITE sip:" not in ring
    call = (d / "crb-call.xml").read_text()
    assert call.count("[authentication]") == 1 and "send retrans" in call and "BYE [next_url]" in call
    for f in p.SCENARIOS:
        assert re.search(r"<scenario name=", (d / f).read_text())


def test_the_api_test_that_replays_the_history_waits_where_the_harness_says_go():
    t = (REPO / "api/tests/api/test_scratch_callbehavior.py").read_text()
    assert 'sync("ready")' in t and "VOX_CRB_PROOF" in t and "VOX_CRB_ENGINE_URL" in t
    src = (REPO / "engine/scratch/callbehavior.py").read_text()
    for v in ("VOX_CRB_ENGINE_URL", "VOX_CRB_AGENT_URL", "VOX_CRB_AGENT_SECRET", "VOX_CRB_GATEWAY", "VOX_CRB_DOMAIN", "VOX_CRB_RETIRE", "VOX_CRB_PROOF", "VOX_CRB_SYNC", "VOX_CRB_OUT"):
        assert v in src and v in t


def test_the_recorded_baseline_holds_every_case_in_its_own_form_and_nothing_secret():
    f = REPO / "engine/scratch/callbehavior-baseline.json"
    assert f.exists(), "run `engine/scratch/callbehavior.py run --record` and review the file"
    base = json.loads(f.read_text())
    assert list(base["cases"]) == sorted(c["name"] for c in p.CASES) or set(base["cases"]) == {c["name"] for c in p.CASES}
    for name, b in base["cases"].items():
        assert set(b) == {"what", "callee", "phone", "knobs", "outcome", "caller", "callee_phone", "engine", "tolerance_ms"}, name
        assert p.differences(b, b) == []
    text = f.read_text()
    assert not re.search(r"password|secret|[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", text, re.I)


def test_the_python_and_the_scenario_xml_parse():
    import xml.etree.ElementTree as ET
    for f in p.SCENARIOS:
        ET.fromstring(re.sub(r"<!DOCTYPE[^>]*>", "", (REPO / "engine/scratch" / f).read_text()).split("?>", 1)[1])
    subprocess.run([sys.executable, "-c", f"import ast; ast.parse(open({str(REPO / 'engine/scratch/callbehavior.py')!r}).read())"], check=True)
