"""engine/scratch/hfm.py's own logic, with no host reached: how it reads FreeSWITCH's log (the route a call took and the caller ID it set), what it
takes for two sets of probe calls to be the same, how it judges a run, what it refuses before any call, that its names and addresses are its own beside
the sibling proofs, and that the gate scripts it applies are the ones the runbook copies. The proof itself runs on LXC 800 (docs/ENGINE.md, "Hickory
fully managed")."""
from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("hfmproof", REPO / "engine/scratch/hfm.py")
p = importlib.util.module_from_spec(spec)
sys.modules["hfmproof"] = p
spec.loader.exec_module(p)

GW = "b19df350-0a8d-48aa-b8b6-2fbc988f80a6"
LOG = f"""f9b2 2026-12-13 03:50:01.1 [DEBUG] mod_dialplan_xml.c:2 Processing 109 <109>->911 in context huepc.example.test
f9b2 2026-12-13 03:50:01.1 [DEBUG] mod_dialplan_xml.c:3 Dialplan: sofia/internal/109@huepc.example.test parsing [huepc.example.test->photonvox.emergency] continue=false
f9b2 2026-12-13 03:50:01.1 [DEBUG] mod_dialplan_xml.c:4 Dialplan: sofia/internal/109@huepc.example.test Action set(effective_caller_id_number=${{emergency_caller_id_number}})
f9b2 2026-12-13 03:50:01.1 [DEBUG] mod_dialplan_xml.c:5 Dialplan: sofia/internal/109@huepc.example.test Action bridge(sofia/gateway/{GW}/${{photonvox_dial}})
f9b2 2026-12-13 03:50:01.2 [DEBUG] switch_core_session.c:6 EXECUTE [depth=0] sofia/internal/109@huepc.example.test set(effective_caller_id_number=+17243564424)
f9b2 2026-12-13 03:50:01.2 [DEBUG] switch_core_session.c:7 EXECUTE [depth=0] sofia/internal/109@huepc.example.test bridge(sofia/gateway/{GW}/911)
f9b2 2026-12-13 03:50:01.3 [NOTICE] switch_core_session.c:8 Hangup sofia/internal/109@huepc.example.test [CS_EXECUTE] [INVALID_GATEWAY]"""


def call(digits="911", route="photonvox.emergency", sip=484, cause="INVALID_GATEWAY", cid="+17243564424", did=None):
    return {"digits": digits, "sip": sip, "cause": cause, "hunts": [{"digits": digits, "route": route, "action": did, "did": did or f"bridge sofia/gateway/<gateway>/{digits}", "cid": cid}]}


def test_a_call_is_read_from_freeswitchs_own_log_the_route_the_number_sent_and_the_caller_id_it_set():
    got = p.parse(LOG)
    assert got["cause"] == "INVALID_GATEWAY" and len(got["hunts"]) == 1
    h = got["hunts"][0]
    assert h["digits"] == "911" and h["route"] == "photonvox.emergency" and h["cid"] == "+17243564424"
    assert h["did"] == "bridge sofia/gateway/<gateway>/911"            # as it ran: the number sent, not ${photonvox_dial}
    assert p.parse("nothing here") == {"hunts": [], "cause": None}
    assert "photonvox.emergency" in p.short({"hunts": got["hunts"], "sip": 484, "cause": "INVALID_GATEWAY"})


def test_two_sets_of_probe_calls_are_the_same_only_if_every_call_went_to_the_same_route_with_the_same_caller_id():
    a = {"911": call(), "100": call("100", "local_extension", 200, "NORMAL_CLEARING", None)}
    assert p.same_probes(a, {"100": a["100"], "911": call()})
    assert not p.same_probes(a, {**a, "911": call(route="photonvox.national")})
    assert not p.same_probes(a, {**a, "911": call(cid="+17245550100")})                    # another emergency caller ID: not the same
    assert not p.same_probes(a, {**a, "911": call(sip=480)})
    assert not p.same_probes(a, {"911": call()})                                           # a probe missing


def good():
    emergency = lambda: call()                                                            # noqa: E731
    answered = lambda d, r="local_extension": call(d, r, 200, "NORMAL_CLEARING", None)    # noqa: E731
    probes = {"100": answered("100"), "911": emergency()}
    return {"a1_rows": {"v_extensions": [{"kind": "added"}], "v_voicemails": [{"kind": "added"}]}, "password_length": 24,
            "new_phone": {"right_password": 200, "wrong_password": 403, "registered": True, "unplugged": 200, "to_desk_phone": answered("100"), "from_desk_phone": answered("109"),
                          "911": emergency(), "9911": call("9911"), "national": call("2125550123", "photonvox.national"), "emergency_caller_id_of_extension": "+17243564424"},
            "a2_vs_h0": {}, "after_removal": {"extension_rows": 0, "voicemail_rows": 0, "old_password_registers": 403, "registered": False},
            "probes": {k: json.loads(json.dumps(probes)) for k in ("h0", "a2", "a6")}, "a3_vs_h0": {}, "second_phone": {"registered": 200, "called_from_desk_phone": {"sip": 200}},
            "a4_vs_h0": {}, "a5_vs_h0": {}, "a6_vs_h0": {},
            "b1": {"extension": "102", "old_password": 200, "wrong_password": 403}, "b1_vs_h0": {},
            "b2": {"new_password": 200, "old_password": 403, "a_call_to_it": 200, "answered_by_the_phone": True, "engine_password_is_the_old_one": False, "follower": {"registered_with": 200}},
            "b2_rows": {"v_extensions": [{"kind": "changed", "what": "102", "columns": ["password"]}]},
            "b3": {"engine_password_is_the_old_one": True, "old_password": 200, "new_password": 403}, "b3_vs_h0": {},
            "b4": {"engine_password_is_the_old_one": True, "still_registered": True, "old_password": 200,
                   "follower": {"engine_has_the_old_password_now": False, "call_to_it_meanwhile": 200, "outbound_old_password_internal": 403, "outbound_old_password_911": 403,
                                "outbound_new_password_internal": 200}}, "b4_vs_h0": {},
            "b5": {"follower": {"engine_edited": True}, "engine_password_is_not_the_old_one": True, "still_registered": True},
            "b5_rows": {"v_extensions": [{"kind": "changed", "what": "102", "columns": ["password"]}]},
            "b5_undone": {"engine_password_is_the_old_one": True, "old_password": 200}, "b5-undone_vs_h0": {},
            "c1": {"call_still_up": True, "engine_password_is_the_old_one": True}, "c1_vs_h0": {},
            "d1": {"old_password": 403, "managed_password_on_a_new_phone": 200, "engine_password_is_the_old_one": False},
            "d1_rows": {"v_extensions": [{"kind": "changed", "what": "102", "columns": ["password"]}]}, "test_exit_code": "0"}


def test_a_good_run_holds_every_thing_it_had_to_show():
    got = p.assess(good())
    assert len(got) == 24 and all(ok for _w, ok in got), [w for w, ok in got if not ok]


@pytest.mark.parametrize("change,what", [
    (lambda r: r["a1_rows"].update({"v_dialplans": [{"kind": "changed"}]}), "wrote exactly one extension"),
    (lambda r: r["new_phone"].update({"wrong_password": 200}), "registers over SIP"),
    (lambda r: r["new_phone"]["911"]["hunts"][0].update({"cid": "7243564424"}), "911 and 9911"),
    (lambda r: r["new_phone"]["from_desk_phone"].update({"sip": 486}), "internal call"),
    (lambda r: r.update({"a2_vs_h0": {"v_extensions": [{"kind": "added"}]}}), "after enroll-then-remove"),
    (lambda r: r["after_removal"].update({"registered": True}), "unplugged cleanly"),
    (lambda r: r["probes"]["a2"]["911"]["hunts"][0].update({"route": "photonvox.national"}), "every probe call goes where it went before the demo phone"),
    (lambda r: r.update({"a3_vs_h0": {"v_extensions": [{"kind": "changed"}]}}), "second phone"),
    (lambda r: r.update({"a6_vs_h0": {"v_voicemails": [{"kind": "added"}]}}), "reusable"),
    (lambda r: r["b1"].update({"wrong_password": 200}), "STAGE 2, before"),
    (lambda r: r["b2_rows"]["v_extensions"][0].update({"columns": ["password", "enabled"]}), "STAGE 2, rotation"),
    (lambda r: r["b2_rows"].update({"v_dialplans": [{"kind": "changed"}]}), "STAGE 2, rotation"),
    (lambda r: r["b2"].update({"old_password": 200}), "STAGE 2, rotation"),
    (lambda r: r["b2"].update({"answered_by_the_phone": False}), "STAGE 2, rotation"),
    (lambda r: r["b2"]["follower"].update({"registered_with": None}), "the phone followed GDMS"),
    (lambda r: r["b3"].update({"engine_password_is_the_old_one": False}), "STAGE 2, undo"),
    (lambda r: r.update({"b3_vs_h0": {"v_extensions": [{"kind": "changed"}]}}), "STAGE 2, undo"),
    (lambda r: r["b4"].update({"still_registered": False}), "does not come back"),
    (lambda r: r["b4"]["follower"].update({"call_to_it_meanwhile": 480}), "kept working"),
    (lambda r: r["b4"]["follower"].update({"outbound_old_password_911": 200}), "the other direction of that window"),
    (lambda r: r["b4"]["follower"].update({"outbound_new_password_internal": 403}), "the other direction of that window"),
    (lambda r: r["b5"].update({"engine_password_is_not_the_old_one": False}), "someone edits the extension in FusionPBX"),
    (lambda r: r["b5"]["follower"].update({"engine_edited": False}), "someone edits the extension in FusionPBX"),
    (lambda r: r["b5_undone"].update({"old_password": 403}), "someone edits the extension in FusionPBX"),
    (lambda r: r.update({"b5-undone_vs_h0": {"v_extensions": [{"kind": "changed"}]}}), "someone edits the extension in FusionPBX"),
    (lambda r: r["c1"].update({"call_still_up": False}), "a call in progress"),
    (lambda r: r["d1"].update({"managed_password_on_a_new_phone": 403}), "converted for good"),
    (lambda r: r.update({"test_exit_code": "1"}), "the test's own assertions")])
def test_each_thing_the_run_has_to_show_fails_the_run_when_it_does_not_hold(change, what):
    r = good()
    change(r)
    failed = [w for w, ok in p.assess(r) if not ok]
    assert failed and any(what in w for w in failed), failed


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


def test_this_proof_has_its_own_network_and_addresses_beside_the_others_never_on_them():
    others = []
    for name in ("n411", "prefix911", "ab_calls"):
        s = importlib.util.spec_from_file_location(f"other_{name}", REPO / f"engine/scratch/{name}.py")
        m = importlib.util.module_from_spec(s)
        s.loader.exec_module(m)
        others.append(m)
    assert p.NAME == "hfm" and p.NET == "vox-scratch-hfm" and p.SUBNET == "172.31.78.0/24" and p.DIR == "/root/vox-scratch/hfm"
    for m in others:
        assert getattr(m, "SUBNET", None) != p.SUBNET and getattr(m, "NET", None) != p.NET and getattr(m, "DIR", None) != p.DIR
    ips = {p.ENG, p.DB, p.CALLER, p.NEW_PHONE, p.SECOND_PHONE, p.SPARE, p.HOLDER, *p.PHONES.values()}
    assert len(ips) == 9 and all(i.startswith("172.31.78.") for i in ips)


def test_the_gate_scripts_it_applies_are_the_ones_the_runbook_copies_and_they_parse():
    deploy = (REPO / "docs/DEPLOY.md").read_text()
    for f in ("gate-ext-password.sh", "gate-ext-password.sql"):
        assert f in deploy and f in (REPO / "engine/scratch/hfm.py").read_text()
        assert (REPO / "engine/live" / f).exists()
    subprocess.run(["bash", "-n", str(REPO / "engine/live/gate-ext-password.sh")], check=True)
    sql = (REPO / "engine/live/gate-ext-password.sql").read_text()
    assert "security definer" in sql and "revoke all on function photonvox_extension_password(uuid, text) from public" in sql
    assert "grant execute on function photonvox_extension_password(uuid, text) to photonvox_rw" in sql and "photonvox_managed_domain" in sql


def test_the_proof_goes_through_every_sync_point_the_test_waits_at():
    waits = set(__import__("re").findall(r'sync\("([a-z0-9-]+)"\)', (REPO / "api/tests/api/test_scratch_hfm.py").read_text()))
    assert waits == set(p.SYNCS) and set(p.AS_BEFORE) <= set(p.SYNCS)


def test_the_scenario_files_register_a_grandstream_and_the_unregister_is_the_same_with_no_time_left():
    reg, unreg = (REPO / "engine/scratch/hfm-register.xml").read_text(), (REPO / "engine/scratch/hfm-unregister.xml").read_text()
    assert "Expires: 600" in reg and "Expires: 0" in unreg and reg.count("Grandstream GRP2602G") == 2 and unreg.count("Grandstream GRP2602G") == 2
    assert reg.count("[authentication]") == unreg.count("[authentication]") == 1
