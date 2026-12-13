"""engine/scratch/n11.py's own logic, with no host reached: what it takes for an N11 form to count as routed, how it judges a run, what it refuses
before any call, and that its helpers agree with the sibling script they come from. The proof itself runs on LXC 800 (docs/ENGINE.md, "HUEPC: the
N11 numbers")."""
from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("n11proof", REPO / "engine/scratch/n11.py")
p = importlib.util.module_from_spec(spec)
sys.modules["n11proof"] = p
spec.loader.exec_module(p)

GW = "b19df350-0a8d-48aa-b8b6-2fbc988f80a6"


def run(n, route, did, sip=484, cause="INVALID_GATEWAY", what="x"):
    return {"what": what, "sip": sip, "cause": cause, "hunts": [{"digits": n, "route": route, "action": did, "did": did}] if route else []}


def none(n, what):
    return run(n, None, None, 480, "NORMAL_CLEARING", what)


def world(with_n11: bool, nine_info: bool = True, nine_emergency: bool = None):
    """The forms around the change, as FreeSWITCH's log gave them: every form of the proof that matters here."""
    forms = {"911": run("911", "photonvox.emergency", f"bridge sofia/gateway/{GW}/911", what="911"),
             "933": run("933", "photonvox.emergency", f"bridge sofia/gateway/{GW}/933", what="933 address read-back"),
             "2125550123": run("2125550123", "photonvox.national", f"bridge sofia/gateway/{GW}/2125550123", what="ten digits"),
             "100": run("100", "local_extension", "bridge user/100", what="extension 100"),
             "9100": none("9100", "9 + extension 100"), "9900": none("9900", "9 + the main menu"), "95550123": none("95550123", "9 + seven digits"),
             "99911": none("99911", "9 9 + 911 (not a form)"), "91911": none("91911", "9 1 + 911 (not a form)")}
    for n in p.N11:
        forms[n] = run(n, "photonvox.information", f"bridge sofia/gateway/{GW}/{n}", what=n) if with_n11 else none(n, n)
        forms["9" + n] = (run("9" + n, "photonvox.information", f"bridge sofia/gateway/{GW}/{n}", what="9 + " + n) if with_n11 and nine_info
                          else none("9" + n, "9 + " + n))
    routed = with_n11 if nine_emergency is None else nine_emergency          # the 9 before 911 and 933 is the other half of the change
    for n in ("911", "933"):
        forms["9" + n] = (run("9" + n, "photonvox.emergency", f"bridge sofia/gateway/{GW}/{n}", what="9 + " + n) if routed else none("9" + n, "9 + " + n))
    return forms


def test_the_ten_forms_are_the_five_numbers_with_and_without_a_9():
    assert p.N11 == ("211", "411", "511", "611", "811") and len(p.N11_FORMS) == 10 and {"9211", "9811", "411"} <= p.N11_FORMS
    assert p.NINE_UNROUTED == {"9100", "9900", "95550123", "99911", "91911"} and not p.N11_FORMS & p.NINE_UNROUTED
    assert p.EMERGENCY_FORMS == ("911", "933", "9911", "9933")


def test_an_n11_form_counts_as_routed_only_by_the_information_route_sending_the_three_digits():
    ok = run("9411", "photonvox.information", f"bridge sofia/gateway/{GW}/411")
    assert p.n11_route(ok, "9411") and p.n11_route(ok, "411")
    assert not p.n11_route(run("9411", "photonvox.information", f"bridge sofia/gateway/{GW}/9411"), "9411")           # sent with the 9
    assert not p.n11_route(run("411", "photonvox.service", f"bridge sofia/gateway/{GW}/411"), "411")                  # the wrong dial plan
    assert not p.n11_route(run("411", "photonvox.information", "hangup CALL_REJECTED"), "411")                          # no bridge
    assert not p.n11_route(run("411", None, None, 480, "NORMAL_CLEARING"), "411")                                      # nowhere


def test_the_report_of_the_ten_forms_says_both_halves():
    before, after = world(False), world(True)
    r = p.n11_report(before, after)
    assert r["all_before_unrouted"] and r["all_after_information"] and len(r["after"]) == 10
    assert "photonvox.information (sends 411)" in r["after"]["9411"]
    half = p.n11_report(before, world(True, nine_info=False))
    assert half["all_before_unrouted"] and not half["all_after_information"]
    assert not p.n11_report(after, after)["all_before_unrouted"]


def test_the_verdict_lets_only_the_n11_forms_and_the_nine_forms_change_and_names_any_other():
    before, after = world(False), world(True)
    v = p.verdict(before, after)
    assert set(v["differ"]) == p.N11_FORMS | {"9911", "9933"} and v["unexpected_changes"] == [] and v["nine_forms_off_route"] == []
    assert set(v["nine_forms_changed"]) == {"9" + n for n in p.N11} | {"9911", "9933"} and set(v["nine_forms_still_unrouted"]) == {"9100", "9900", "95550123", "99911", "91911"}
    assert v["n11"]["all_after_information"]
    moved = {**after, "2125550123": run("2125550123", "photonvox.toll_free", "bridge x", what="ten digits")}
    assert p.verdict(before, moved)["unexpected_changes"] == ["2125550123"]
    stolen = {**after, "911": run("911", "photonvox.information", f"bridge sofia/gateway/{GW}/911", what="911")}
    assert p.verdict(before, stolen)["unexpected_changes"] == ["911"]
    wrong = {**after, "9411": run("9411", "photonvox.information", f"bridge sofia/gateway/{GW}/911", what="9 + 411")}      # sends other digits than 411
    assert p.verdict(before, wrong)["nine_forms_off_route"] == ["9411"] and not p.verdict(before, wrong)["n11"]["all_after_information"]


def test_rows_are_counted_when_a_dry_run_is_compared_with_a_publish():
    dry = {"would_write": [{"table": "v_dialplan_details", "kind": "new row", "what": "photonvox.information: action set", "columns": []}] * 3
           + [{"table": "v_dialplans", "kind": "new row", "what": "photonvox.information", "columns": []}]}
    wrote = {"v_dialplans": [{"kind": "added", "what": "photonvox.information", "columns": []}],
             "v_dialplan_details": [{"kind": "added", "what": "photonvox.information: action set", "columns": []}] * 3}
    assert p.dry_run_matches(dry, wrote) == {"named": 4, "written": 4, "match": True, "named_not_written": [], "written_not_named": []}
    wrote["v_dialplan_details"].pop()
    got = p.dry_run_matches(dry, wrote)
    assert not got["match"] and got["named"] == 4 and got["written"] == 3         # a missing row is seen: a set would have hidden it
    assert p.only_information_rows(wrote) and not p.only_information_rows({})
    assert not p.only_information_rows({**wrote, "v_extensions": [{"kind": "changed", "what": "100", "columns": ["toll_allow"]}]})
    assert not p.only_information_rows({"v_dialplans": [{"kind": "changed", "what": "photonvox.information", "columns": ["dialplan_xml"]}]})
    assert not p.only_information_rows({"v_dialplan_details": [{"kind": "added", "what": "photonvox.information: x", "columns": []}]})


def good_run():
    before, after = world(False), world(True)
    stage1 = world(False, nine_emergency=True)
    ba = p.verdict(before, after)
    return {"before": before, "after": after, "stage1": stage1, "stage2": after, "before_after": ba,
            "stage1_before_after": {"unexpected_changes": [], "differ": {"9911": {}}},
            "stage_n11_vs_stage1": {**p.compare_runs(stage1, after), "n11": p.n11_report(stage1, after)},
            "dry_run_wrote": {}, "dry_run_vs_publish": {"match": True}, "second_publish_wrote": {}, "undo_left_different": {},
            "undo_vs_before": {"differ": {}}, "info_dry_run_wrote": {},
            "info_dry_run_vs_publish": {"match": True},
            "info_publish_wrote": {"v_dialplans": [{"kind": "added", "what": "photonvox.information", "columns": []}]},
            "staged_vs_combined_rows": {}, "staged_vs_combined_forms": {"differ": {}}, "info_undo_left_different": {},
            "info_undo_vs_stage1": {"differ": {}}, "test_exit_code": "0"}


def test_a_run_is_judged_by_what_it_has_to_show():
    good = good_run()
    judged = p.assess(good)
    assert all(ok for _w, ok in judged) and len(judged) == 19, [w for w, ok in judged if not ok]
    for key, bad in (("dry_run_wrote", {"v_dialplans": [1]}), ("dry_run_vs_publish", {"match": False}), ("second_publish_wrote", {"v_dialplans": [1]}),
                     ("undo_left_different", {"v_extensions": [1]}), ("undo_vs_before", {"differ": {"411": 1}}), ("info_dry_run_wrote", {"v_dialplans": [1]}),
                     ("info_dry_run_vs_publish", {"match": False}), ("info_publish_wrote", {"v_extensions": [{"kind": "changed", "what": "100", "columns": []}]}),
                     ("staged_vs_combined_rows", {"v_dialplans": [1]}), ("staged_vs_combined_forms", {"differ": {"411": 1}}),
                     ("info_undo_left_different", {"v_dialplans": [1]}), ("info_undo_vs_stage1", {"differ": {"411": 1}}), ("test_exit_code", "1"),
                     ("stage1_before_after", {"unexpected_changes": [], "differ": {"411": {}}}),
                     ("stage1_before_after", {"unexpected_changes": ["100"], "differ": {}}),
                     ("stage_n11_vs_stage1", {"differ": {"411": {}}, "n11": {"all_before_unrouted": True, "all_after_information": True}})):
        assert not all(ok for _w, ok in p.assess({**good, key: bad})), key
    ba = good["before_after"]
    for bad in ({**ba, "unexpected_changes": ["911"]}, {**ba, "nine_forms_still_unrouted": ["9100", "9900"]},
                {**ba, "nine_forms_still_unrouted": sorted(p.NINE_UNROUTED) + ["9988"]}, {**ba, "nine_forms_off_route": ["9411"]}, {**ba, "nine_forms_changed": []},
                {**ba, "n11": {**ba["n11"], "all_after_information": False}}, {**ba, "n11": {**ba["n11"], "all_before_unrouted": False}}):
        assert not all(ok for _w, ok in p.assess({**good, "before_after": bad})), bad
    moved = {**good["after"], "911": run("911", "photonvox.information", f"bridge sofia/gateway/{GW}/911", what="911")}
    assert not all(ok for _w, ok in p.assess({**good, "after": moved}))                       # 911 must stay on the emergency route
    assert not all(ok for _w, ok in p.assess({**good, "stage2": {**good["stage2"], "933": run("933", "photonvox.emergency", "bridge x/911")}}))
    assert not any(ok for _w, ok in p.assess({}))                                              # nothing shown, nothing passed


def test_what_the_runbook_quotes_is_read_from_the_files_the_run_kept(tmp_path):
    check = lambda kind, n: {"kind": kind, "number": n, "ok": True}          # noqa: E731
    pubbed = {"state": "ready", "checks": [check("inbound", str(i)) for i in range(5)] + [check(k, n) for k in ("emergency, read", "emergency, live read")
                                                                                          for n in ("911", "933", "9911", "9933")]}
    drift = {k: [] for k in ("changed", "missing", "extra", "hand_built_changed", "standard_changed")}
    dry = {"new_rows": 6, "changed_rows": 10, "would_write": [{"table": "v_dialplans", "kind": "new row"}] + [{"table": "v_dialplan_details", "kind": "new row"}] * 5,
           "new_dialplans": ["photonvox.information"], "new": ["v_dialplan_details", "v_dialplans"],
           "forms": {"forms": 59, "changed": {str(i): {} for i in range(23)}, "unchanged": {str(i): {} for i in range(36)}}, "emergency": [{"ok": True}] * 8}
    files = {"change-dry-run": dry, "info-dry-run": dry, "change-publish": pubbed, "stage1-publish": pubbed, "info-publish": pubbed,
             "change-drift": drift, "undo-drift": drift, "stage1-drift": drift, "info-drift": drift, "info-undo-drift": drift}
    for name, body in files.items():
        (tmp_path / f"{name}.json").write_text(json.dumps(body))
    got = p.facts(tmp_path)
    assert got["change_dry_run"] == {"new_rows": 6, "changed_rows": 10, "would_write": 6, "new_dialplans": ["photonvox.information"],
                                     "new_tables": ["v_dialplan_details", "v_dialplans"], "forms": 59, "forms_changed": 23, "forms_unchanged": 36,
                                     "emergency_results": 8, "emergency_all_ok": True,
                                     "would_write_by_table": {"v_dialplan_details": 5, "v_dialplans": 1}}
    assert got["info_dry_run"] == got["change_dry_run"]
    assert got["info_publish"] == {"state": "ready", "checks": 13, "by_kind": {"inbound": 5, "emergency, read": 4, "emergency, live read": 4}, "all_ok": True}
    assert set(got) >= {"drift_change", "drift_undo", "drift_stage1", "drift_info", "drift_info_undo"} and all(v == [] for k in got if k.startswith("drift_") for v in got[k].values())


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


def test_this_proof_has_its_own_network_names_and_the_restore_is_given_where_to_keep_the_passwords():
    assert p.NAME == "n11" and p.NET == "vox-scratch-n11" and p.SUBNET == "172.31.72.0/24" and p.DIR == "/root/vox-scratch/n11"
    sibling = importlib.util.spec_from_file_location("p911", REPO / "engine/scratch/prefix911.py")
    s = importlib.util.module_from_spec(sibling)
    sibling.loader.exec_module(s)
    assert (p.NAME, p.NET, p.SUBNET, p.ENG, p.DB, p.DIR) != (s.NAME, s.NET, s.SUBNET, s.ENG, s.DB, s.DIR)                # beside it, never on it
    assert not {p.ENG, p.DB, p.CALLER, *p.PHONES.values()} & {s.ENG, s.DB, s.CALLER, *s.PHONES.values()}
    src = (REPO / "engine/scratch/n11.py").read_text()
    assert '"/root/dump", "/root/n11"' in src and "/root/n11/pw" in src and "/root/p911" not in src
    sh = (REPO / "engine/scratch/prefix911-restore.sh").read_text()
    assert 'PWDIR=${2:-/root/p911}' in sh and "update v_gateways set enabled = 'false'" in sh
    subprocess.run(["bash", "-n", str(REPO / "engine/scratch/prefix911-restore.sh")], check=True)


def test_the_command_that_switches_emergency_911_back_on_is_the_one_in_the_runbook():
    deploy = (REPO / "docs/DEPLOY.md").read_text()
    assert p.UNDO_SQL.replace("'", "'\\''") in deploy
    assert p.DOMAIN in p.UNDO_SQL and p.UNDO_SQL.endswith("returning dialplan_name")


def test_the_form_list_has_every_n11_number_with_and_without_the_9():
    sys.path.insert(0, str(REPO / "api"))
    from app.engine import compare
    forms = dict(compare.FORMS)
    assert all(forms[n] == n and forms["9" + n] == "9 + " + n for n in p.N11) and len(forms) == 59
    placed = [d for d, _ in compare.FORMS if d != "*870"]
    assert len(placed) + 3 == 61 and {d for d, _ in compare.FORMS} >= p.N11_FORMS | set(p.EMERGENCY_FORMS)


def _e2_summary_script() -> str:
    deploy = (REPO / "docs/DEPLOY.md").read_text()
    start = deploy.index("python3 - ~/vox-takeover/data/e2-dry-run.json <<'PY'\n") + len("python3 - ~/vox-takeover/data/e2-dry-run.json <<'PY'\n")
    return deploy[start:deploy.index("\nPY\n", start)]


def test_the_runbooks_summary_script_reads_a_dry_run_with_and_without_the_outside_prefix(tmp_path):
    """E4 reads its dry run with E2's script, and E4's dry run does not give --outside-prefix, so its output has no outside_prefix key."""
    dry = {"information": {"now": False, "after": True}, "retired": [], "blocking_the_publish": [], "new_rows": 18, "changed_rows": 0,
           "would_write": [{"table": "v_dialplans", "kind": "new", "what": "photonvox.information", "columns": []}],
           "forms": {"forms": 59, "changed": {"411": {"what": "411", "now": "no route", "after": "photonvox.information"}}, "unchanged": ["911"]},
           "emergency": [{"kind": "emergency-" + "911-plan", "number": "911", "ok": True}]}
    script = tmp_path / "summary.py"
    script.write_text(_e2_summary_script())
    for name, data, shown in (("e4", dry, "outside prefix: None"), ("e2", {**dry, "outside_prefix": {"now": None, "after": "9"}}, "outside prefix: {")):
        f = tmp_path / (name + ".json")
        f.write_text(json.dumps(data))
        out = subprocess.run([sys.executable, str(script), str(f)], capture_output=True, text=True)
        assert out.returncode == 0, out.stderr
        assert shown in out.stdout and "rows: 18 new, 0 changed" in out.stdout and "forms: 59 | 1 changed, 1 unchanged" in out.stdout
