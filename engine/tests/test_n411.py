"""engine/scratch/n411.py's own logic, with no host reached: what it takes for an N11 form to count as routed, how it judges a run, what it refuses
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
spec = importlib.util.spec_from_file_location("n411proof", REPO / "engine/scratch/n411.py")
p = importlib.util.module_from_spec(spec)
sys.modules["n411proof"] = p
spec.loader.exec_module(p)

GW = "b19df350-0a8d-48aa-b8b6-2fbc988f80a6"


def run(n, route, did, sip=484, cause="INVALID_GATEWAY", what="x"):
    return {"what": what, "sip": sip, "cause": cause, "hunts": [{"digits": n, "route": route, "action": did, "did": did}] if route else []}


def none(n, what):
    return run(n, None, None, 480, "NORMAL_CLEARING", what)


def world(on=("211", "511", "611", "811"), nine_info: bool = True, nine_emergency: bool = None):
    """The forms around the change, as FreeSWITCH's log gave them: every form of the proof that matters here. `on`: the N11 numbers that are
    switched on (routed by their route); the others go nowhere."""
    forms = {"911": run("911", "photonvox.emergency", f"bridge sofia/gateway/{GW}/911", what="911"),
             "933": run("933", "photonvox.emergency", f"bridge sofia/gateway/{GW}/933", what="933 address read-back"),
             "2125550123": run("2125550123", "photonvox.national", f"bridge sofia/gateway/{GW}/2125550123", what="ten digits"),
             "100": run("100", "local_extension", "bridge user/100", what="extension 100"),
             "9100": none("9100", "9 + extension 100"), "9900": none("9900", "9 + the main menu"), "95550123": none("95550123", "9 + seven digits"),
             "99911": none("99911", "9 9 + 911 (not a form)"), "91911": none("91911", "9 1 + 911 (not a form)")}
    for n in p.N11:
        route = p.ROUTE[n]
        forms[n] = run(n, route, f"bridge sofia/gateway/{GW}/{n}", what=n) if n in on else none(n, n)
        forms["9" + n] = (run("9" + n, route, f"bridge sofia/gateway/{GW}/{n}", what="9 + " + n) if n in on and nine_info else none("9" + n, "9 + " + n))
    routed = bool(on) if nine_emergency is None else nine_emergency          # the 9 before 911 and 933 is the other half of the change
    for n in ("911", "933"):
        forms["9" + n] = (run("9" + n, "photonvox.emergency", f"bridge sofia/gateway/{GW}/{n}", what="9 + " + n) if routed else none("9" + n, "9 + " + n))
    return forms


INFO, ALL = ("211", "511", "611", "811"), ("211", "411", "511", "611", "811")


def test_the_ten_forms_are_the_five_numbers_with_and_without_a_9_on_two_switches():
    assert p.N11 == ALL and p.INFO == INFO and p.DIRECTORY == ("411",) and len(p.N11_FORMS) == 10 and {"9211", "9811", "411"} <= p.N11_FORMS
    assert p.NINE_UNROUTED == {"9100", "9900", "95550123", "99911", "91911", "9411"} and not p.N11_FORMS & p.NINE_UNROUTED - {"9411"}
    assert p.EMERGENCY_FORMS == ("911", "933", "9911", "9933")
    assert p.forms_of(INFO) == {d for n in INFO for d in (n, "9" + n)} and len(p.forms_of(INFO)) == 8 and p.forms_of(("411",)) == {"411", "9411"}


def test_an_n11_form_counts_as_routed_only_by_its_own_route_sending_the_three_digits():
    ok = run("9411", "photonvox.directory", f"bridge sofia/gateway/{GW}/411")
    assert p.n11_route(ok, "9411") and p.n11_route(ok, "411")
    assert not p.n11_route(run("9411", "photonvox.information", f"bridge sofia/gateway/{GW}/411"), "9411")           # 411 is the directory route's, not the information route's
    assert not p.n11_route(run("9211", "photonvox.directory", f"bridge sofia/gateway/{GW}/211"), "9211")             # and 211 the other way round
    assert p.n11_route(run("9211", "photonvox.information", f"bridge sofia/gateway/{GW}/211"), "9211")
    assert not p.n11_route(run("9411", "photonvox.directory", f"bridge sofia/gateway/{GW}/9411"), "9411")           # sent with the 9
    assert not p.n11_route(run("411", "photonvox.service", f"bridge sofia/gateway/{GW}/411"), "411")                  # the wrong dial plan
    assert not p.n11_route(run("411", "photonvox.directory", "hangup CALL_REJECTED"), "411")                          # no bridge
    assert not p.n11_route(run("411", None, None, 480, "NORMAL_CLEARING"), "411")                                      # nowhere


def test_the_report_of_the_ten_forms_says_all_three_halves():
    before, after = world(()), world(INFO)
    r = p.n11_report(before, after, INFO)
    assert r["all_before_unrouted"] and r["all_after_routed"] and r["off_still_unrouted"] and len(r["after"]) == 10
    assert "photonvox.information (sends 211)" in r["after"]["9211"] and r["after"]["411"] == "no route, 480"
    assert not p.n11_report(before, world(INFO, nine_info=False), INFO)["all_after_routed"]
    assert not p.n11_report(before, world(ALL), INFO)["off_still_unrouted"]                       # 411 routed when it should be off
    assert p.n11_report(before, world(ALL), ALL)["all_after_routed"] and "photonvox.directory (sends 411)" in p.n11_report(before, world(ALL), ALL)["after"]["9411"]
    assert not p.n11_report(after, after, INFO)["all_before_unrouted"]


def test_the_verdict_lets_only_the_switched_on_n11_forms_and_the_nine_forms_change_and_names_any_other():
    before, after = world(()), world(INFO)
    v = p.verdict(before, after, INFO)
    assert set(v["differ"]) == p.forms_of(INFO) | {"9911", "9933"} and v["unexpected_changes"] == [] and v["nine_forms_off_route"] == []
    assert set(v["nine_forms_changed"]) == {"9" + n for n in INFO} | {"9911", "9933"} and set(v["nine_forms_still_unrouted"]) == p.NINE_UNROUTED
    assert v["n11"]["all_after_routed"] and v["n11"]["off_still_unrouted"]
    leaked = world(ALL)                                                                         # 411 routed while it is off: an unexpected change
    assert set(p.verdict(before, leaked, INFO)["unexpected_changes"]) == {"411", "9411"}
    assert p.verdict(before, leaked, ALL)["unexpected_changes"] == []
    moved = {**after, "2125550123": run("2125550123", "photonvox.toll_free", "bridge x", what="ten digits")}
    assert p.verdict(before, moved, INFO)["unexpected_changes"] == ["2125550123"]
    stolen = {**after, "911": run("911", "photonvox.information", f"bridge sofia/gateway/{GW}/911", what="911")}
    assert p.verdict(before, stolen, INFO)["unexpected_changes"] == ["911"]
    wrong = {**after, "9211": run("9211", "photonvox.information", f"bridge sofia/gateway/{GW}/911", what="9 + 211")}      # sends other digits than 211
    assert p.verdict(before, wrong, INFO)["nine_forms_off_route"] == ["9211"] and not p.verdict(before, wrong, INFO)["n11"]["all_after_routed"]


def test_rows_are_counted_when_a_dry_run_is_compared_with_a_publish():
    dry = {"would_write": [{"table": "v_dialplan_details", "kind": "new row", "what": "photonvox.information: action set", "columns": []}] * 3
           + [{"table": "v_dialplans", "kind": "new row", "what": "photonvox.information", "columns": []}]}
    wrote = {"v_dialplans": [{"kind": "added", "what": "photonvox.information", "columns": []}],
             "v_dialplan_details": [{"kind": "added", "what": "photonvox.information: action set", "columns": []}] * 3}
    assert p.dry_run_matches(dry, wrote) == {"named": 4, "written": 4, "match": True, "named_not_written": [], "written_not_named": []}
    wrote["v_dialplan_details"].pop()
    got = p.dry_run_matches(dry, wrote)
    assert not got["match"] and got["named"] == 4 and got["written"] == 3         # a missing row is seen: a set would have hidden it
    assert p.only_route_rows(wrote) and not p.only_route_rows({})
    assert not p.only_route_rows(wrote, "photonvox.directory")                      # the information route's rows are not the directory's
    assert not p.only_route_rows({**wrote, "v_extensions": [{"kind": "changed", "what": "100", "columns": ["toll_allow"]}]})
    assert not p.only_route_rows({"v_dialplans": [{"kind": "changed", "what": "photonvox.information", "columns": ["dialplan_xml"]}]})
    assert not p.only_route_rows({"v_dialplan_details": [{"kind": "added", "what": "photonvox.information: x", "columns": []}]})
    assert p.only_route_rows({"v_dialplans": [{"kind": "added", "what": "photonvox.directory", "columns": []}]}, "photonvox.directory")


def good_run():
    before, after = world(()), world(INFO)
    stage1 = world((), nine_emergency=True)
    stage4 = world(ALL)
    ba = p.verdict(before, after, INFO)
    return {"before": before, "after": after, "stage1": stage1, "stage2": after, "stage4": stage4, "before_after": ba,
            "stage1_before_after": {"unexpected_changes": [], "differ": {"9911": {}}},
            "stage_n11_vs_stage1": {**p.compare_runs(stage1, after), "n11": p.n11_report(stage1, after, INFO)},
            "stage_411_vs_info": {**p.compare_runs(after, stage4), "n11": p.n11_report(after, stage4, ALL)},
            "dry_run_wrote": {}, "dry_run_vs_publish": {"match": True}, "second_publish_wrote": {}, "undo_left_different": {},
            "undo_vs_before": {"differ": {}}, "info_dry_run_wrote": {},
            "info_dry_run_vs_publish": {"match": True},
            "info_publish_wrote": {"v_dialplans": [{"kind": "added", "what": "photonvox.information", "columns": []}]},
            "dir_dry_run_wrote": {}, "dir_dry_run_vs_publish": {"match": True},
            "dir_publish_wrote": {"v_dialplans": [{"kind": "added", "what": "photonvox.directory", "columns": []}]},
            "dir_undo_left_different": {}, "dir_undo_vs_info": {"differ": {}},
            "both_vs_staged_rows": {}, "both_vs_staged_forms": {"differ": {}},
            "staged_vs_combined_rows": {}, "staged_vs_combined_forms": {"differ": {}}, "info_undo_left_different": {},
            "info_undo_vs_stage1": {"differ": {}}, "test_exit_code": "0"}


def test_a_run_is_judged_by_what_it_has_to_show():
    good = good_run()
    judged = p.assess(good)
    assert all(ok for _w, ok in judged) and len(judged) == 25, [w for w, ok in judged if not ok]
    for key, bad in (("dry_run_wrote", {"v_dialplans": [1]}), ("dry_run_vs_publish", {"match": False}), ("second_publish_wrote", {"v_dialplans": [1]}),
                     ("undo_left_different", {"v_extensions": [1]}), ("undo_vs_before", {"differ": {"411": 1}}), ("info_dry_run_wrote", {"v_dialplans": [1]}),
                     ("info_dry_run_vs_publish", {"match": False}), ("info_publish_wrote", {"v_extensions": [{"kind": "changed", "what": "100", "columns": []}]}),
                     ("info_publish_wrote", {"v_dialplans": [{"kind": "added", "what": "photonvox.directory", "columns": []}]}),
                     ("dir_dry_run_wrote", {"v_dialplans": [1]}), ("dir_dry_run_vs_publish", {"match": False}),
                     ("dir_publish_wrote", {"v_dialplans": [{"kind": "changed", "what": "photonvox.information", "columns": ["dialplan_xml"]}]}),
                     ("dir_publish_wrote", {"v_dialplans": [{"kind": "added", "what": "photonvox.information", "columns": []}]}),
                     ("dir_undo_left_different", {"v_dialplans": [1]}), ("dir_undo_vs_info", {"differ": {"411": 1}}),
                     ("both_vs_staged_rows", {"v_dialplans": [1]}), ("both_vs_staged_forms", {"differ": {"411": 1}}),
                     ("staged_vs_combined_rows", {"v_dialplans": [1]}), ("staged_vs_combined_forms", {"differ": {"411": 1}}),
                     ("info_undo_left_different", {"v_dialplans": [1]}), ("info_undo_vs_stage1", {"differ": {"411": 1}}), ("test_exit_code", "1"),
                     ("stage1_before_after", {"unexpected_changes": [], "differ": {"411": {}}}),
                     ("stage1_before_after", {"unexpected_changes": ["100"], "differ": {}}),
                     ("stage_n11_vs_stage1", {"differ": {"411": {}}, "n11": {"all_before_unrouted": True, "all_after_routed": True, "off_still_unrouted": True}}),
                     ("stage_411_vs_info", {"differ": {"411": {}, "9411": {}, "9211": {}}, "n11": {}}),
                     ("stage_411_vs_info", {"differ": {"411": {}}, "n11": {}})):
        assert not all(ok for _w, ok in p.assess({**good, key: bad})), key
    ba = good["before_after"]
    for bad in ({**ba, "unexpected_changes": ["911"]}, {**ba, "nine_forms_still_unrouted": ["9100", "9900"]},
                {**ba, "nine_forms_still_unrouted": sorted(p.NINE_UNROUTED) + ["9988"]}, {**ba, "nine_forms_still_unrouted": sorted(p.NINE_UNROUTED - {"9411"})},
                {**ba, "nine_forms_off_route": ["9211"]}, {**ba, "nine_forms_changed": []},
                {**ba, "n11": {**ba["n11"], "all_after_routed": False}}, {**ba, "n11": {**ba["n11"], "all_before_unrouted": False}},
                {**ba, "n11": {**ba["n11"], "off_still_unrouted": False}}):
        assert not all(ok for _w, ok in p.assess({**good, "before_after": bad})), bad
    moved = {**good["after"], "911": run("911", "photonvox.information", f"bridge sofia/gateway/{GW}/911", what="911")}
    assert not all(ok for _w, ok in p.assess({**good, "after": moved}))                       # 911 must stay on the emergency route
    assert not all(ok for _w, ok in p.assess({**good, "stage2": {**good["stage2"], "933": run("933", "photonvox.emergency", "bridge x/911")}}))
    assert not all(ok for _w, ok in p.assess({**good, "stage4": {**good["stage4"], "9411": run("9411", "photonvox.information", f"bridge sofia/gateway/{GW}/411")}}))
    assert not any(ok for _w, ok in p.assess({}))                                              # nothing shown, nothing passed


def test_what_the_runbook_quotes_is_read_from_the_files_the_run_kept(tmp_path):
    check = lambda kind, n: {"kind": kind, "number": n, "ok": True}          # noqa: E731
    pubbed = {"state": "ready", "checks": [check("inbound", str(i)) for i in range(5)] + [check(k, n) for k in ("emergency, read", "emergency, live read")
                                                                                          for n in ("911", "933", "9911", "9933")]}
    drift = {k: [] for k in ("changed", "missing", "extra", "hand_built_changed", "standard_changed")}
    dry = {"new_rows": 6, "changed_rows": 10, "would_write": [{"table": "v_dialplans", "kind": "new row"}] + [{"table": "v_dialplan_details", "kind": "new row"}] * 5,
           "new_dialplans": ["photonvox.information"], "new": ["v_dialplan_details", "v_dialplans"],
           "forms": {"forms": 59, "changed": {str(i): {} for i in range(21)}, "unchanged": {str(i): {} for i in range(38)}}, "emergency": [{"ok": True}] * 8}
    files = {n: dry for n in ("change-dry-run", "change-dry-run-411", "info-dry-run", "info-dry-run-411", "dir-dry-run")}
    files |= {n: pubbed for n in ("change-publish", "stage1-publish", "info-publish", "dir-publish", "both-publish")}
    files |= {n + "-drift": drift for n in ("change", "undo", "stage1", "info", "dir", "dir-undo", "info-undo", "both")}
    for name, body in files.items():
        (tmp_path / f"{name}.json").write_text(json.dumps(body))
    got = p.facts(tmp_path)
    assert got["change_dry_run"] == {"new_rows": 6, "changed_rows": 10, "would_write": 6, "new_dialplans": ["photonvox.information"],
                                     "new_tables": ["v_dialplan_details", "v_dialplans"], "forms": 59, "forms_changed": 21, "forms_unchanged": 38,
                                     "emergency_results": 8, "emergency_all_ok": True,
                                     "would_write_by_table": {"v_dialplan_details": 5, "v_dialplans": 1}}
    assert got["info_dry_run"] == got["change_dry_run"] == got["change_dry_run_411"] == got["info_dry_run_411"] == got["dir_dry_run"]
    assert got["info_publish"] == got["dir_publish"] == got["both_publish"]
    assert got["info_publish"] == {"state": "ready", "checks": 13, "by_kind": {"inbound": 5, "emergency, read": 4, "emergency, live read": 4}, "all_ok": True}
    assert set(got) >= {f"drift_{n}" for n in ("change", "undo", "stage1", "info", "dir", "dir_undo", "info_undo", "both")}
    assert all(v == [] for k in got if k.startswith("drift_") for v in got[k].values())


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
    assert p.NAME == "n411" and p.NET == "vox-scratch-n411" and p.SUBNET == "172.31.74.0/24" and p.DIR == "/root/vox-scratch/n411"
    sibling = importlib.util.spec_from_file_location("p911", REPO / "engine/scratch/prefix911.py")
    s = importlib.util.module_from_spec(sibling)
    sibling.loader.exec_module(s)
    assert (p.NAME, p.NET, p.SUBNET, p.ENG, p.DB, p.DIR) != (s.NAME, s.NET, s.SUBNET, s.ENG, s.DB, s.DIR)                # beside it, never on it
    assert not {p.ENG, p.DB, p.CALLER, *p.PHONES.values()} & {s.ENG, s.DB, s.CALLER, *s.PHONES.values()}
    src = (REPO / "engine/scratch/n411.py").read_text()
    assert '"/root/dump", "/root/n411"' in src and "/root/n411/pw" in src and "/root/p911" not in src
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
        assert "211/511/611/811: {'now': False, 'after': True}" in out.stdout and "| 411: None |" in out.stdout      # 411 not given: not shown
    f = tmp_path / "e5.json"                                   # E5: 411 alone
    f.write_text(json.dumps({**{k: v for k, v in dry.items() if k != "information"}, "directory_assistance": {"now": False, "after": True}}))
    out = subprocess.run([sys.executable, str(script), str(f)], capture_output=True, text=True)
    assert out.returncode == 0, out.stderr
    assert "211/511/611/811: None" in out.stdout and "411: {'now': False, 'after': True}" in out.stdout
