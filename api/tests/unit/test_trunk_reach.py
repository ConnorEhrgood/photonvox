"""A trunk whose carrier does not answer (December audit 2026-12-22, VOX-B-2): vox-agent 0.7.0 says so in `reach`, while FreeSWITCH calls a trunk
that signs in by address NOREG and UP for ever. The monitor and the dashboard must read it; an older agent, which sends no `reach`, changes nothing."""
from __future__ import annotations

import pytest

from app import dashboard
from app.monitor.rules import EMERGENCY_WORDS, NO_ANSWER, StatusRead, gateway_step, gateway_word
from tests.unit.test_monitor_timelines import Run, all_of, at, office, status

TRUNK = "gw-e"


def trunk(**more):
    return {"gateway": TRUNK, "profile": "htc", "state": "NOREG", "status": "UP", **more}


@pytest.mark.parametrize("gw, want", [
    (trunk(), "NOREG"), (trunk(reach="up", checked_by="probe"), "NOREG"), (trunk(reach="not_checked", checked_by=None), "NOREG"),
    (trunk(reach="down", checked_by="probe"), NO_ANSWER), (trunk(reach="down", state="FAIL_WAIT"), "FAIL_WAIT"), ({"gateway": TRUNK}, "")])
def test_what_the_rules_read(gw, want):
    assert gateway_word(gw) == want


def test_a_dead_carrier_is_down_after_two_reads_and_up_when_it_answers_again():
    dead, well = trunk(reach="down", checked_by="probe"), trunk(reach="up", checked_by="probe")
    g, ev = gateway_step(gateway_step(None, well, at(0))[0], dead, at(15))
    assert not g.down and not ev
    g, ev = gateway_step(g, dead, at(30))
    assert g.down and g.since == at(15) and [(e.from_state, e.to_state, e.detail) for e in ev] == [("up", "down", NO_ANSWER)]
    assert not gateway_step(g, well, at(45))[0].down
    assert gateway_step(g, trunk(reach="not_checked", checked_by="probe"), at(45)) == (g, [])      # FreeSWITCH restarted: nobody has answered yet
    assert not gateway_step(g, trunk(reach="not_checked", checked_by=None), at(45))[0].down         # the probe was taken away: nobody asks any more
    # The other reading (`status`, when no phone system could be read) says the same, and does not call it up again.
    read = StatusRead.from_answer(at(0), {"gateways": [dead], "profiles": []})
    assert read.gateways == ((TRUNK, "htc", NO_ANSWER),)


def test_the_organizations_on_it_are_told_that_911_will_not_go_through():
    """The audit's scenario: HTC's switch is gone, FreeSWITCH goes on saying NOREG and UP."""
    for word, told in (("down", True), ("up", False), ("not_checked", False), (None, False)):
        gw = trunk(reach=word, checked_by="probe" if word != "not_checked" else None) if word else trunk()
        run = Run([office("101", "102", carrier_gateways=frozenset({TRUNK}))], upstreams={TRUNK: "htc"}, emergency=TRUNK)
        run.play(0, 45, lambda t: {"ps1": all_of("101", "102")}, gateways=[trunk()])
        run.play(60, 75, lambda t: {"ps1": all_of("101", "102")}, gateways=[gw])
        assert [(p.subject, p.words, p.cleared_at) for p in run.problems("emergency_route_down")] == ([("emergency:i1:t1", EMERGENCY_WORDS, None)] if told else []), word
        assert [p.words for p in run.problems("upstream_down")] == (["The carrier gateway htc is down (NO ANSWER)."] if told else [])
        for t in range(90, 150, 15):                                     # no phone system can be read: `status` alone keeps it so
            run.tick(t, {**status(), "gateways": [gw]} if t % 30 == 0 else None, {"ps1": "ReadTimeout"})
        assert all(p.cleared_at is None for p in run.problems("emergency_route_down"))


def test_the_dashboard_does_not_say_calls_work():
    say = lambda gw: dashboard._trunk({"gateways": [gw]}, [], {TRUNK}, at(0))["state"]   # noqa: E731
    assert (say(trunk(reach="down")), say(trunk(reach="up")), say(trunk())) == ("trouble", "ok", "ok")
