"""The simulator answers FreeSWITCH's OPTIONS pings (docs/STEP5-PLAN.md WP3), so the demo's phones read reachable once staging's profile pings
them, and a call is still answered as before. SIPp is not on the runner, so the answering scenario is walked here the way SIPp 3.6.1 walks it
(each new Call-ID starts a dialog at the top; an incoming message matches the next expected `recv`, skipping optional ones; `next` jumps to a
label; sends and pauses run until the next `recv`); staging's S2 (STEP5-PLAN §6) then proves it against the engine."""
import os
import sys
import xml.dom.minidom
import xml.etree.ElementTree as ET

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import scenarios  # noqa: E402


def steps():
    root = ET.fromstring(scenarios.answer().split("\n", 2)[2])        # past the XML declaration and the DOCTYPE
    return [el for el in root if el.tag in ("recv", "send", "pause", "nop", "label")]


def walk(method, told=False):
    """A dialog that FreeSWITCH opens with `method` (its own Call-ID): what this scenario sends back before it waits for the next message or
    ends, and whether it ends. `told`: an INVITE carrying X-Sim-Answer (the recv's `test` then holds)."""
    s = steps()
    labels = {el.get("id"): i for i, el in enumerate(s) if el.tag == "label"}
    i = 0
    while s[i].tag != "recv" or s[i].get("request") != method:          # the first recv it matches, past optional ones
        assert s[i].tag == "recv" and s[i].get("optional") == "true", f"{method} would be unexpected at step {i}"
        i += 1
    el, sent, paused = s[i], [], 0
    i = labels[el.get("next")] if el.get("next") and (el.get("test") is None or told) else i + 1
    while i < len(s):
        el = s[i]
        if el.tag == "recv":
            return sent, paused, f"waits for {el.get('request') or el.get('response')}"
        if el.tag == "send":
            sent.append([x.strip() for x in el.text.strip().splitlines()])
        if el.tag == "pause":
            paused += int(el.get("milliseconds") or 0)
        if el.tag == "nop" and el.get("next") and el.get("test") is None:
            i = labels[el.get("next")]
            continue
        i += 1
    return sent, paused, "ends"


def test_a_ping_is_answered_200_ok_once_and_its_dialog_ends():
    sent, paused, then = walk("OPTIONS")
    assert len(sent) == 1 and then == "ends" and paused == scenarios.PING_HOLD_MS
    reply = sent[0]
    assert reply[0] == "SIP/2.0 200 OK"
    for header in ("[last_Via:]", "[last_From:]", "[last_Call-ID:]", "[last_CSeq:]", "Content-Length: 0"):
        assert header in reply, header                                    # the ping's own transaction, no body
    assert any(h.startswith("[last_To:];tag=") for h in reply) and "Content-Type: application/sdp" not in reply
    allow = next(h for h in reply if h.startswith("Allow:"))
    assert "OPTIONS" in allow and "INVITE" in allow


def test_a_ping_is_answered_on_both_ports_with_no_option_needed():
    """One SIPp answers for every phone (5200) and another for the carrier (5071), both with this scenario and no -aa: the ping is the
    scenario's own, so nothing about how the scheduler starts SIPp changes."""
    import scheduler
    cmd = scheduler.answer_command(scheduler.Config("10.10.0.60", "demo.vox.test", "10.10.0.80"), 5200)
    assert cmd[cmd.index("-sf") + 1].endswith("/sim-answer.xml") and "-aa" not in cmd


@pytest.mark.parametrize("told,first", [(False, "SIP/2.0 200 OK"), (True, "SIP/2.0 180 Ringing")])
def test_a_call_is_still_answered_as_before(told, first):
    """An INVITE never passes the ping's answer: untold (a page, a test call) it is answered at once with SDP; told, it rings first."""
    sent, _paused, then = walk("INVITE", told)
    assert sent and sent[0][0] == first and then.startswith("waits for")
    assert not any("tag=[pid]ping" in line for msg in sent for line in msg)
    if not told:
        assert "Content-Type: application/sdp" in sent[0] and then == "waits for ACK"


def test_nothing_else_opens_a_dialog():
    """A request other than INVITE or OPTIONS is unexpected, as before (a phone that is not there for it)."""
    with pytest.raises(AssertionError, match="would be unexpected"):
        walk("NOTIFY")


def test_the_answering_scenario_is_well_formed_and_every_label_it_jumps_to_exists():
    text = scenarios.answer()
    xml.dom.minidom.parseString(text.replace('<!DOCTYPE scenario SYSTEM "sipp.dtd">', "").encode("iso-8859-1"))
    s = steps()
    labels = [el.get("id") for el in s if el.tag == "label"]
    assert len(labels) == len(set(labels))
    for el in s:
        for target in (el.get("next"), el.get("ontimeout")):
            assert target is None or target in labels, target
    assert s[0].tag == "recv" and s[0].get("request") == "OPTIONS" and s[0].get("optional") == "true"
    assert s[1].tag == "recv" and s[1].get("request") == "INVITE"
