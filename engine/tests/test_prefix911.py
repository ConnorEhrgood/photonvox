"""engine/scratch/prefix911.py's own logic, with no host reached: how it reads FreeSWITCH's account of a call, how it compares two runs, what it
refuses before any call, and that the one command it runs for the undo is the one docs/DEPLOY.md hands Connor. The proof itself runs on LXC 800
(docs/ENGINE.md, "HUEPC: 911 with a 9")."""
from __future__ import annotations

import importlib.util
import re
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("prefix911", REPO / "engine/scratch/prefix911.py")
p = importlib.util.module_from_spec(spec)
sys.modules["prefix911"] = p
spec.loader.exec_module(p)

GW = "b19df350-0a8d-48aa-b8b6-2fbc988f80a6"
LINE = "0a0a0a0a-0000-4000-8000-000000000000 "


def log(*lines):
    return "\n".join(LINE + l for l in lines)


FIRST = [
    "2026-12-12 17:17:37 [INFO] mod_dialplan_xml.c:648 Processing 101 <101>->9911 in context huepc.pbx-pa.photoninfra.xyz",
    "Dialplan: sofia/internal/101@d parsing [d->user_exists] continue=1",
    "Dialplan: sofia/internal/101@d Action set(user_exists=${user_exists id ${destination_number} ${domain_name}}) INLINE",
    "Dialplan: sofia/internal/101@d parsing [d->photonvox.emergency] continue=false",
    "Dialplan: sofia/internal/101@d Action set(photonvox_dial=911)",
    "Dialplan: sofia/internal/101@d Action bridge(sofia/gateway/" + GW + "/${photonvox_dial})",
    "EXECUTE [depth=0] sofia/internal/101@d set(photonvox_dial=911)",
    "EXECUTE [depth=0] sofia/internal/101@d bridge(sofia/gateway/" + GW + "/911)",
    "2026-12-12 17:17:37 [NOTICE] switch_channel.c:5016 Hangup sofia/internal/101@d [CS_EXECUTE] [INVALID_GATEWAY]",
]


def test_a_call_is_read_from_the_dial_plan_that_took_it_and_what_it_ran():
    r = p.parse(log(*FIRST))
    assert r["cause"] == "INVALID_GATEWAY"
    assert r["hunts"] == [{"digits": "9911", "route": "photonvox.emergency", "action": "bridge sofia/gateway/<gateway>/${photonvox_dial}",
                           "did": "bridge sofia/gateway/<gateway>/911"}]
    assert p.short({**r, "sip": 484}) == "photonvox.emergency: bridge sofia/gateway/<gateway>/911 | SIP 484 INVALID_GATEWAY"


def test_a_call_no_dial_plan_took_and_a_call_that_hunts_again_are_both_said():
    nothing = p.parse(log(FIRST[0].replace("9911", "9933"), FIRST[1], FIRST[2], "Hangup x [CS_ROUTING] [NORMAL_CLEARING]"))
    assert nothing["hunts"] == [{"digits": "9933", "route": None, "action": None, "did": None}] and nothing["cause"] == "NORMAL_CLEARING"
    assert p.short({**nothing, "sip": 480}) == "no dial plan | SIP 480 NORMAL_CLEARING"
    again = p.parse(log(
        FIRST[0].replace("9911", "*870"), "Dialplan: s parsing [d->redial] continue=false",
        "Dialplan: s Action transfer(${hash(select/${domain_name}-last_dial/${caller_id_number})} XML d)",
        "EXECUTE [depth=0] s transfer(911 XML d)",
        FIRST[0].replace("9911", "911"), "Dialplan: s parsing [d->Emergency-911] continue=",
        "Dialplan: s Action bridge(sofia/gateway/" + GW + "/911)", "EXECUTE [depth=0] s bridge(sofia/gateway/" + GW + "/911)",
        "Hangup s [CS_EXECUTE] [INVALID_GATEWAY]", "Hangup s [CS_EXECUTE] [OTHER]"))
    assert [(h["digits"], h["route"], h["did"]) for h in again["hunts"]] == [
        ("*870", "redial", "transfer 911 XML d"), ("911", "Emergency-911", "bridge sofia/gateway/<gateway>/911")]
    assert again["cause"] == "INVALID_GATEWAY"            # the first hangup is the call's


def run(n, route, did, sip=484, cause="INVALID_GATEWAY", what="x"):
    return {"what": what, "sip": sip, "cause": cause, "hunts": [{"digits": n, "route": route, "action": did, "did": did}] if route else []}


def test_two_runs_are_compared_form_by_form_and_only_the_forms_the_change_is_for_may_differ():
    before = {"2125550123": run("2125550123", "photonvox.national", "bridge <gateway>/2125550123", what="ten digits"),
              "9911": run("9911", None, None, 480, "NORMAL_CLEARING", "9 + 911"),
              "*870 after 911": run("*870", "redial", "transfer 911", what="redial after 911")}
    after = {"2125550123": run("2125550123", "photonvox.national", "bridge <gateway>/2125550123", what="ten digits"),
             "9911": run("9911", "photonvox.emergency", "bridge <gateway>/911", what="9 + 911"),
             "*870 after 911": run("*870", "redial", "transfer 911", what="redial after 911")}
    after["*870 after 911"]["hunts"].append({"digits": "911", "route": "photonvox.emergency", "action": "bridge", "did": "bridge <gateway>/911"})
    v = p.verdict(before, after)
    assert v["forms"] == 3 and v["same"] == 1 and set(v["differ"]) == {"9911", "*870 after 911"}
    assert v["unexpected_changes"] == [] and v["no_prefix_forms_identical"] and v["nine_forms_still_unrouted"] == []
    assert v["nine_forms_changed"] == ["9911"] and v["nine_forms_off_route"] == ["9911"]       # (no "911" among these forms to compare it with)
    assert v["differ"]["9911"] == {"what": "9 + 911", "before": "no dial plan | SIP 480 NORMAL_CLEARING",
                                   "after": "photonvox.emergency: bridge <gateway>/911 | SIP 484 INVALID_GATEWAY"}
    after["2125550123"] = run("2125550123", "photonvox.block", "hangup CALL_REJECTED", 603, "CALL_REJECTED", "ten digits")
    bad = p.verdict(before, after)
    assert bad["unexpected_changes"] == ["2125550123"] and not bad["no_prefix_forms_identical"]
    assert p.verdict(before, before)["nine_forms_still_unrouted"] == ["9911"]
    assert p.compare_runs(before, before) == {"forms": 3, "same": 3, "differ": {}}


def nine_world():
    """The forms around a 9, as FreeSWITCH's log gave them: before the change and after it."""
    plain = {"911": run("911", "photonvox.emergency", "bridge <gateway>/911", what="911"),
             "2125550123": run("2125550123", "photonvox.national", "bridge <gateway>/2125550123", what="ten digits"),
             "9100": run("9100", None, None, 480, "NORMAL_CLEARING", "9 + extension 100"),
             "100": run("100", "local_extension", "bridge user/100", what="extension 100")}
    before = {**plain, "9911": run("9911", None, None, 480, "NORMAL_CLEARING", "9 + 911"),
              "92125550123": run("92125550123", None, None, 480, "NORMAL_CLEARING", "9 + ten digits")}
    after = {**plain, "9911": run("9911", "photonvox.emergency", "bridge <gateway>/911", what="9 + 911"),
             "92125550123": run("92125550123", "photonvox.national", "bridge <gateway>/2125550123", what="9 + ten digits"),
             "9100": run("9100", None, None, 480, "NORMAL_CLEARING", "9 + extension 100")}
    return before, after


def test_a_9_form_that_changed_must_go_where_the_number_without_the_9_goes_and_one_that_did_not_must_be_a_documented_one():
    """Review finding: any form labeled "9 ..." was an expected change, so a wrong route for 9100 or 9411 passed the verdict."""
    before, after = nine_world()
    v = p.verdict(before, after)
    assert v["unexpected_changes"] == [] and set(v["nine_forms_changed"]) == {"9911", "92125550123"} and v["nine_forms_off_route"] == []
    assert v["nine_forms_still_unrouted"] == ["9100"]
    wrong = {**after, "9100": run("9100", "local_extension", "bridge user/100", what="9 + extension 100")}              # 9100 rings 100: expected by its label
    v = p.verdict(before, wrong)
    assert v["unexpected_changes"] == [] and v["nine_forms_off_route"] == [] and v["nine_forms_still_unrouted"] == []       # 9100 is no longer unrouted
    off = {**after, "92125550123": run("92125550123", "photonvox.toll_free", "bridge <gateway>/2125550123", what="9 + ten digits")}
    assert p.verdict(before, off)["nine_forms_off_route"] == ["92125550123"]                                       # another route than 2125550123's
    digits = {**after, "9911": run("9911", "photonvox.emergency", "bridge <gateway>/933", what="9 + 911")}
    assert p.verdict(before, digits)["nine_forms_off_route"] == ["9911"]                                           # other digits sent than 911's
    assert p.NINE_UNROUTED == {"9100", "9900", "9411", "95550123", "99911", "91911"}


def test_a_form_dialed_with_a_9_is_told_from_one_that_only_starts_with_it():
    runs = {"9005550100": run("9005550100", "photonvox.block", "hangup", what="premium 900"),
            "9988": run("9988", None, None, what="9 + 988"), "*67911": run("*67911", "call_privacy", "x", what="hide caller ID, 911")}
    assert [p.expected(runs, n) is not None for n in ("9005550100", "9988", "*67911")] == [False, True, True]


class Guarded:
    """What the guard asks the host: each answer can be made wrong."""
    def __init__(self, **wrong):
        self.wrong = wrong

    def lxc(self, cmd, **kw):
        if "network inspect" in cmd:
            return self.wrong.get("internal", "true")
        return self.wrong.get("networks", "1")

    def scratch(self, *a, **kw):
        if a[:3] == ("x", p.NAME, "awk"):
            return self.wrong.get("route", "no")
        return self.wrong.get("gateways", "0")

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


def test_the_command_that_switches_emergency_911_back_on_is_the_one_in_the_runbook():
    deploy = (REPO / "docs/DEPLOY.md").read_text()
    sql = p.UNDO_SQL
    assert sql.replace("'", "'\\''") in deploy                       # as DEPLOY.md quotes it for `ssh py 'pct exec 600 …'`
    assert sql.startswith("update v_dialplans set dialplan_enabled = true, update_date = now() where dialplan_name = 'Emergency-911'")
    assert re.search(r"returning dialplan_name$", sql) and p.DOMAIN in sql


def test_the_restore_makes_a_copy_safe_before_anything_calls():
    sh = (REPO / "engine/scratch/prefix911-restore.sh").read_text()
    assert "update v_gateways set enabled = 'false'" in sh and "password = 'scratch'" in sh and "update v_extensions set password" in sh
    import subprocess
    subprocess.run(["bash", "-n", str(REPO / "engine/scratch/prefix911-restore.sh")], check=True)
    assert p.SUBNET == "172.31.71.0/24" and p.PHONES.keys() == {"100", "102"}


def test_the_rows_a_dry_run_named_are_compared_with_the_rows_the_publish_changed():
    dry = {"would_write": [{"table": "v_dialplans", "kind": "changed", "what": "photonvox.emergency", "columns": ["dialplan_xml"]},
                           {"table": "v_dialplans", "kind": "new row", "what": "photonvox.x", "columns": []}]}
    wrote = {"v_dialplans": [{"kind": "changed", "what": "photonvox.emergency", "columns": ["dialplan_xml"]},
                             {"kind": "added", "what": "photonvox.x", "columns": []}]}
    assert p.dry_run_matches(dry, wrote) == {"named": 2, "written": 2, "match": True, "named_not_written": [], "written_not_named": []}
    wrote["v_dialplans"].append({"kind": "changed", "what": "Emergency-911", "columns": ["dialplan_enabled"]})
    wrote["v_dialplans"][0]["columns"] = ["dialplan_xml", "dialplan_name"]
    got = p.dry_run_matches(dry, wrote)
    assert not got["match"] and len(got["written_not_named"]) == 2 and len(got["named_not_written"]) == 1


def good_run():
    return {"dry_run_wrote": {}, "dry_run_vs_publish": {"match": True},
            "before_after": {"unexpected_changes": [], "forms": 1, "nine_forms_still_unrouted": sorted(p.NINE_UNROUTED), "nine_forms_changed": ["9911"],
                             "nine_forms_off_route": []},
            "second_publish_wrote": {}, "undo_left_different": {}, "undo_vs_before": {"differ": {}}, "refused_publish_left_different": {},
            "refused_vs_undone": {"differ": {}},
            "failed_e3_left_different": {"v_dialplans": [{"kind": "changed", "what": "Emergency-911", "columns": ["dialplan_enabled"]}]},
            "failed_e3_vs_undone": {"differ": {"*870 after 911": {}, "*67911": {}}},
            "redo_left_different_from_first": {}, "redo_vs_after": {"differ": {}}, "test_exit_code": "0"}


def test_a_run_is_judged_by_what_it_has_to_show():
    good = good_run()
    assert all(ok for _w, ok in p.assess(good)) and len(p.assess(good)) == 15
    for key, bad in (("dry_run_wrote", {"v_dialplans": [1]}), ("dry_run_vs_publish", {"match": False}), ("before_after", {"unexpected_changes": ["911"]}),
                     ("undo_vs_before", {"differ": {"9911": 1}}), ("test_exit_code", "1"),
                     ("failed_e3_left_different", {}), ("failed_e3_left_different", {"v_dialplans": [{"kind": "changed", "what": "photonvox.national",
                                                                                                         "columns": ["dialplan_xml"]}]}),
                     ("failed_e3_vs_undone", {"differ": {"2125550123": {}, "*870 after 911": {}}}), ("failed_e3_vs_undone", {"differ": {}})):
        assert not all(ok for _w, ok in p.assess({**good, key: bad})), key
    ba = good["before_after"]
    for bad in ({**ba, "nine_forms_still_unrouted": ["9100", "9900"]}, {**ba, "nine_forms_still_unrouted": sorted(p.NINE_UNROUTED) + ["9988"]},
                {**ba, "nine_forms_off_route": ["9911"]}, {**ba, "nine_forms_changed": []}):
        assert not all(ok for _w, ok in p.assess({**good, "before_after": bad})), bad
    assert not any(ok for _w, ok in p.assess({}))              # nothing shown, nothing passed


def test_what_the_runbook_quotes_is_read_from_the_files_the_run_kept(tmp_path):
    import json
    check = lambda kind, n, ok=True: {"kind": kind, "number": n, "ok": ok}          # noqa: E731
    first = [check("inbound", str(i)) for i in range(5)] + [check(k, n) for k in ("emergency, read", "emergency, live read") for n in ("911", "933", "9911", "9933")]
    drift = {k: [] for k in ("changed", "missing", "extra", "hand_built_changed", "standard_changed")}
    dry = {"new_rows": 0, "changed_rows": 10, "would_write": [{}] * 10, "forms": {"forms": 55, "changed": {str(i): {} for i in range(13)}, "unchanged": {str(i): {} for i in range(42)}},
           "emergency": [{"ok": True}] * 8}
    files = {"change-dry-run": dry, "change-publish": {"state": "ready", "checks": first},
             "refused-publish": {"state": "failed", "error": "2 of 4 checks failed", "checks": [check("emergency, live read", n, n in ("933", "9933")) for n in ("911", "933", "9911", "9933")]},
             "failed-e3-publish": {"state": "failed", "error": "x; version 7 restored"}, "change-drift": drift, "undo-drift": drift}
    for name, body in files.items():
        (tmp_path / f"{name}.json").write_text(json.dumps(body))
    got = p.facts(tmp_path)
    assert got["change_dry_run"] == {"new_rows": 0, "changed_rows": 10, "would_write": 10, "forms": 55, "forms_changed": 13, "forms_unchanged": 42,
                                     "emergency_results": 8, "emergency_all_ok": True}
    assert got["change_publish"] == {"state": "ready", "checks": 13, "by_kind": {"inbound": 5, "emergency, read": 4, "emergency, live read": 4}, "all_ok": True}
    assert got["refused_publish"]["failed"] == ["emergency, live read 911", "emergency, live read 9911"] and got["refused_publish"]["checks"] == 4
    assert got["failed_e3_publish"]["error"].endswith("restored") and all(v == [] for v in got["drift_after_change"].values()) and len(got["drift_after_undo"]) == 5
