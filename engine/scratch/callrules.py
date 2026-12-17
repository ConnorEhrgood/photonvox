#!/usr/bin/env python3
"""The proofs of docs/CALL-HANDLING-PLAN.md section 7 on a scratch FusionPBX: call rules published for real (the compiler, the builder, the writer, vox-agent's cache
clear) to a copy of the customer's domain after the history is replayed with today's code (the takeover and the protections version, as in
engine/scratch/callbehavior.py, whose engine, phones and readings this uses), then calls placed to read what each rule does. Runs on the runner and drives LXC 800;
the engine is on a closed network (no way out at all, no gateway loaded or on), under a name and network of its own (crr, 172.31.84.0/24), so it never meets the
call-behavior harness's. Nothing is ever dialed to a carrier, to 911, 933, 988 or an N11 number: only extensions of the copy.

    engine/scratch/callrules.py up <pg_dump of the domain's engine>   the engine, its network, the copy of the domain, PhotonVox's roles, the test image
    engine/scratch/callrules.py run [<results folder>]                the history replayed, every proof, results.json (default ~/vox-callrules/proofs)
    engine/scratch/callrules.py down                                  everything this made, removed

Each proof prints `ok` or `FAIL` with what was observed. A proof that cannot be shown here says so (`NOT RUN`) and why; nothing is skipped silently."""
from __future__ import annotations

import copy
import json
import os
import re
import sys
import threading
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

os.environ.setdefault("VOX_CRB_NAME", "crr")
os.environ.setdefault("VOX_CRB_OCTET", "84")
sys.path.insert(0, str(Path(__file__).resolve().parent))
import callbehavior as cb  # noqa: E402  (the engine, the phones, the calls and their readings)

fx_hangup = "photonvox-hangup"
DEMO_CRITICAL = {1, 2, 3, 8, 9, 10}           # what the demo shows: a ring time, a rule to another person and a shared box, voicemail off, 911 untouched, Hickory's zero rows, undo
LOG: List[Dict[str, Any]] = []
STATE: Dict[str, Any] = {"n": 0}


def lxc(cmd: str, **kw: Any) -> str:
    return cb.lxc(cmd, **kw)


def say(proof: int, what: str, ok: Optional[bool], observed: Any) -> None:
    status = "NOT RUN" if ok is None else "ok  " if ok else "FAIL"
    LOG.append({"proof": proof, "demo_critical": proof in DEMO_CRITICAL, "check": what, "ok": ok, "observed": observed})
    print(f"{status} [{proof:2}] {what}" + (f"   <- {observed}" if ok is not True else ""), flush=True)


# ---- commands to the test container (the real API and operator commands against the replayed history) --------------------------------------------

def command(op: str, **kw: Any) -> Dict[str, Any]:
    STATE["n"] += 1
    n = STATE["n"]
    lxc(f"cat > {cb.DIR}/sync/cmd-{n}.tmp && mv {cb.DIR}/sync/cmd-{n}.tmp {cb.DIR}/sync/cmd-{n}.json", stdin=json.dumps({"op": op, **kw}))
    for _ in range(1200):
        got = lxc(f"cat {cb.DIR}/sync/cmd-{n}.done 2>/dev/null", check=False)
        if got:
            out = json.loads(got)
            assert "error" not in out, f"{op}: {out['error']}"
            return out
        if lxc(f"docker inspect {cb.C}-tests --format '{{{{.State.Running}}}}'", check=False) != "true":
            print(lxc(f"docker logs --tail 60 {cb.C}-tests 2>&1", check=False))
            raise SystemExit(f"the test container stopped during {op}")
        time.sleep(1)
    raise SystemExit(f"timed out waiting for {op}")


def publish(doc: Dict[str, Any], note: str) -> Dict[str, Any]:
    out = command("save", document=doc, publish=True, note=note)
    assert out["status"] == 200, f"{note}: the draft was not saved: {out}"
    assert not out["problems"], f"{note}: the draft has problems: {out['problems']}"
    p = out["published"]
    assert p["state"] == "ready", f"{note}: not published: {p}"
    return p


# ---- the engine's rows ----------------------------------------------------------------------------------------------------------------------------

D = cb.DOMAIN_UUID_SQL
TABLES = ("v_extensions", "v_voicemails", "v_dialplans", "v_dialplan_details", "v_ivr_menus", "v_ivr_menu_options", "v_ring_groups", "v_ring_group_destinations",
          "v_destinations")


def fingerprint(tables=TABLES, dates: bool = True) -> Dict[str, str]:
    """An md5 of each table's rows in the domain: with `dates`, every column; without, never the update date (a row written moves it)."""
    out = {}
    for t in tables:
        key = {"v_extensions": "extension_uuid", "v_voicemails": "voicemail_uuid", "v_dialplans": "dialplan_uuid", "v_ivr_menus": "ivr_menu_uuid",
               "v_ring_groups": "ring_group_uuid", "v_destinations": "destination_uuid", "v_dialplan_details": "dialplan_detail_uuid",
               "v_ivr_menu_options": "ivr_menu_option_uuid", "v_ring_group_destinations": "ring_group_destination_uuid"}[t]
        scope = f"domain_uuid = {D}" if t not in ("v_dialplan_details",) else f"dialplan_uuid in (select dialplan_uuid from v_dialplans where domain_uuid = {D})"
        row = "t" if dates else "(to_jsonb(t) - 'update_date')"
        out[t] = cb.sql(f"select coalesce(md5(string_agg({row}::text, '|' order by {key})), 'empty') from {t} t where {scope}")
    return out


def ext_row(ext: str) -> Dict[str, Any]:
    """The extension's row as JSON without its update date and its password (which is never read here)."""
    got = cb.sql(f"select (to_jsonb(e) - 'update_date' - 'password')::text from v_extensions e where domain_uuid = {D} and extension = '{ext}'")
    return json.loads(got)


def columns(ext: str, *names: str) -> Dict[str, Any]:
    row = ext_row(ext)
    return {n: row.get(n) for n in names}


def clear_cache(*exts: str) -> None:
    for e in exts:
        cb.scratch("x", cb.NAME, "bash", "-c", f"rm -f /var/cache/fusionpbx/directory.{e}@*")


def sql_edit(ext: str, assignments: str) -> None:
    cb.sql(f"update v_extensions set {assignments} where domain_uuid = {D} and extension = '{ext}'")
    clear_cache(ext)


# ---- placing a call ---------------------------------------------------------------------------------------------------------------------------------

def call(name: str, callee: str, phone: str = "ring", also: Optional[Dict[str, str]] = None, knobs: Optional[Dict[str, Any]] = None,
         hold_ms: int = 3000, hang_up_after: Optional[int] = None, stale: bool = False) -> Dict[str, Any]:
    """One call from extension 101's desk phone, read as the call-behavior harness reads it: what the caller got and when, what the callee's phone saw,
    FreeSWITCH's own account. With `hang_up_after`: a call that goes on by itself (a loop) is ended from the engine's side after that many seconds, and
    what was still up then is recorded in the reading (`still_up`). A phone that is "none" is made really unregistered first (the engine's registration for it is
    flushed: the earlier cases' phones are unplugged, not unregistered, and FusionPBX treats the two differently); with `stale`, it is registered and then left,
    as a phone is when it is unplugged: its registration is still good for a while, and nothing answers there."""
    t0 = time.time()
    if phone == "none":
        if stale:
            assert cb.register(callee, cb.PHONE_IP[callee], f"stale-{name}") == 200
        else:
            cb.fs(f"sofia profile internal flush_inbound_reg {callee}@{cb.DOMAIN}")
    still: Dict[str, Any] = {}

    def end() -> None:
        still["channels"] = int(cb.fs("show channels count").split()[0])
        cb.fs("hupall NORMAL_CLEARING")
    timer = threading.Timer(hang_up_after, end) if hang_up_after else None
    if timer:
        timer.start()
    try:
        got = cb.run_case({"name": name, "what": name, "callee": callee, "phone": phone, "also": also or {}, "knobs": knobs or {}, "hold_ms": hold_ms})
    finally:
        if timer:
            timer.cancel()
        if phone == "none":                  # nothing of this case stays registered for the next one (two contacts at one address make a second phone ring twice)
            cb.fs(f"sofia profile internal flush_inbound_reg {callee}@{cb.DOMAIN}")
    got.pop("_raw_fs_lines", None)
    got["name"] = name
    form = cb.baseline_form(got)
    form["still_up"] = still or None
    form["hunts"] = [h["digits"] for h in got["fs"]["hunts"]]           # the numbers the dial plans were asked to find, in order (the failure handler's transfers are not "transfer" actions)
    form["phones"] = {e: {k: p[k] for k in ("answered", "invite_ms", "cancel_ms", "refused_with")} for e, p in got["phones"].items()}
    print(f"   call {name}: {form['outcome']} (the caller's last answer at {form['caller']['final_s']} s; {time.time() - t0:.0f} s all told)", flush=True)
    return form


def answered_by(r: Dict[str, Any], ext: str) -> bool:
    return bool(r["phones"].get(ext, {}).get("answered")) and r["caller"]["final"] == 200


def box_answered(r: Dict[str, Any], box: str) -> bool:
    return r["caller"]["final"] == 200 and "voicemail" in r["engine"]["handlers"] and r["engine"]["voicemail_ids"][-1:] == [box]


CALLS = ("forward_no_answer_enabled", "forward_no_answer_destination", "forward_busy_enabled", "forward_busy_destination", "forward_user_not_registered_enabled",
         "forward_user_not_registered_destination", "call_timeout")


def near(x: Optional[float], want: float, tol: float = 2.5) -> bool:
    return x is not None and abs(x - want) <= tol


# ---- the proofs -------------------------------------------------------------------------------------------------------------------------------------

def proofs() -> None:
    summary = command("summary")
    base: Dict[str, Any] = summary["draft"]
    key = {u["extension"]: k for k, u in base["users"].items()}
    menu = next(iter(base["menus"]))
    general = {"name": "General mailbox", "email": None, "number": 9901}

    def doc(rules: Optional[Dict[str, Any]] = None, org: Optional[Dict[str, Any]] = None, **more: Any) -> Dict[str, Any]:
        d = copy.deepcopy(base)
        d["call_rules"] = org
        for ext, r in (rules or {}).items():
            d["users"][key[ext]]["call_rules"] = r
        d.update(more)
        return d
    U = lambda ext: {"user": key[ext]}          # noqa: E731

    # ---- 13: "their voicemail" chosen over a default replaces a forward set by hand, and clearing it leaves the extension as it was ----
    def proof13() -> None:
        columns13 = ("call_timeout", "forward_no_answer_enabled", "forward_no_answer_destination", "forward_busy_enabled", "forward_busy_destination")
        lit = lambda v: "null" if v is None else repr(v)          # noqa: E731
        was13 = {c: ext_row("106").get(c) for c in columns13}
        sql_edit("106", "forward_no_answer_enabled = true, forward_no_answer_destination = '103', forward_busy_enabled = true, forward_busy_destination = '*99103'")
        org13 = {"ring_seconds": 10, "no_answer": {"voicemail": "general"}}
        try:
            publish(doc(org=org13, boxes={"general": general}), "proof 13: the organization's default over a forward set by hand")
            c = call("default-over-hand-forward", "106")
            say(13, "the organization's default (the General mailbox) replaces the forward to 103 set by hand on 106: the General mailbox answers", box_answered(c, "9901"), c["outcome"])
            publish(doc({"106": {"no_answer": {"voicemail": key["106"]}}}, org=org13, boxes={"general": general}), "proof 13: their own voicemail over the default")
            got13 = columns("106", "forward_no_answer_destination", "forward_busy_destination")
            c = call("own-voicemail-over-default", "106")
            say(13, "'their voicemail' chosen over the default is written (forward to *99106): 106's own box answers, not the General mailbox and not 103",
                box_answered(c, "106") and got13["forward_no_answer_destination"] == "*99106", {"outcome": c["outcome"], "columns": got13})
            publish(doc(), "proof 13: cleared")
            after13 = columns("106", "forward_no_answer_destination", "forward_busy_destination")
            say(13, "cleared: the forward is no longer the default's or the opt-out's (what held what was written goes back)", after13["forward_no_answer_destination"] not in ("*99106", "*999901"), after13)
        finally:
            sql_edit("106", ", ".join(f"{c} = {lit(was13[c])}" for c in columns13))
        say(13, "the extension is as it was before the proof", {c: ext_row("106").get(c) for c in columns13} == was13, {c: ext_row("106").get(c) for c in columns13})

    if os.environ.get("VOX_CRR_ONLY") == "13":          # a re-run of this one proof (the review's finding), after the full run has been made
        proof13()
        return
    start_rows = {e: ext_row(e) for e in key}
    start_prints = fingerprint()
    # ---- 9: Hickory's first publish writes zero rows ----
    p0 = publish(doc(), "proof 9: nothing changed")
    after = fingerprint()
    say(9, "a publish of the replayed domain's own document with no rule writes not one row (every table's rows, update dates included, are what they were)",
        after == start_prints, {t: (start_prints[t] == after[t]) for t in start_prints})
    drift = command("drift")
    say(9, "and the drift check after it is clean (changed, missing, extra, hand-built changed, standard changed: the engine's listen-in plans are only listed)",
        all(drift.get(k) == [] for k in ("changed", "missing", "extra", "hand_built_changed", "standard_changed")), {k: v for k, v in drift.items() if v and k != "engine_listen_in"})
    say(9, "the document the takeover kept has no call rule anywhere and compiles to rows the engine already has: the published version holds 'calls' in no extension",
        all("call_rules" not in u or u["call_rules"] is None for u in base["users"].values()) and base.get("call_rules") is None, p0.get("version"))

    # ---- 1: ring time ----
    publish(doc({"105": {"ring_seconds": 10}, "104": {"ring_seconds": 20}, "103": {"ring_seconds": 45}}), "proof 1: ring times 10, 20 and 45")
    say(1, "the ring times are in the extensions' rows after the publish (10, 20, 45), the other extensions' stay (30), the Elevator's stays (120)",
        [columns(e, "call_timeout")["call_timeout"] for e in ("105", "104", "103", "102", "701")] in ([10, 20, 45, 30, 120], ["10", "20", "45", "30", "120"]),
        [columns(e, "call_timeout")["call_timeout"] for e in ("105", "104", "103", "102", "701")])
    for ext, secs in (("105", 10), ("104", 20), ("103", 45)):
        r = call(f"ring-{secs}", ext)
        say(1, f"ring time {secs}: the phone rings about {secs} s, the leg timeout is {secs}, on the first call after the publish (no cache cleared by hand)",
            near(r["callee_phone"]["rang_s"], secs - 0.5) and r["engine"]["leg_timeouts"] == [secs], r["callee_phone"]["rang_s"] and (r["callee_phone"]["rang_s"], r["engine"]["leg_timeouts"]))
    say(1, "the app's dial string keeps leg_timeout=${call_timeout} (static: the string the builder writes for an app-only user)",
        "leg_timeout=${call_timeout}" in cb.ROOT.joinpath("api/app/engine/fusionpbx.py").read_text().split("APP_DIAL_STRING = (")[1].split(")")[0], "checked in the source")

    # ---- 2, 3, 4, 5: where an unanswered call goes ----
    d2 = doc({"103": {"ring_seconds": 10, "no_answer": U("104")}, "104": {"ring_seconds": 10, "no_answer": U("102")},
              "105": {"ring_seconds": 10, "no_answer": {"voicemail": "general"}}, "106": {"ring_seconds": 10, "no_answer": {"group": "g1"}},
              "107": {"ring_seconds": 10, "no_answer": U("102")}, "108": {"ring_seconds": 10, "no_answer": {"menu": menu}},
              "102": {"busy": {"voicemail": "general"}}},
             boxes={"general": general}, groups={"g1": {"members": [key["102"], key["103"]], "strategy": "simultaneous", "ring_seconds": 15, "then": None}})
    publish(d2, "proofs 2 to 6: rules to a person, a shared box, a ring group and a menu")
    c = call("to-person", "104", "ring", {"102": "answer"})
    say(2, "no answer -> another extension: rings 104 for 10 s, then 102 answers", answered_by(c, "102") and near(c["caller"]["final_s"], 10) and "user/104@<domain>" in c["engine"]["bridges"], c["outcome"])
    c = call("to-shared-box", "105")
    say(2, "no answer -> a shared box: the General mailbox (9901) answers, not 105's own", box_answered(c, "9901"), c["outcome"])
    c = call("to-group", "106", "ring", {"102": "answer", "103": "ring"})
    say(2, "no answer -> a ring group: after 10 s the group g1 rings its members and 102 answers", answered_by(c, "102") and near(c["caller"]["final_s"], 10, 3.5), c["outcome"])
    c = call("to-menu", "108")
    menu_ext = cb.sql(f"select ivr_menu_extension from v_ivr_menus where domain_uuid = {D} limit 1")      # the hand-built menu's own extension (900), not menu-<key>
    say(2, "no answer -> a menu: the forward is the taken-over menu's own extension (not menu-<key>, which that domain does not have), and after 10 s the menu answers",
        cb.sql(f"select forward_no_answer_destination from v_extensions where domain_uuid = {D} and extension = '108'") == menu_ext
        and c["caller"]["final"] == 200 and menu_ext in c["hunts"] and near(c["caller"]["final_s"], 10, 3.5), {"menu_extension": menu_ext, "hunts": c["hunts"], "outcome": c["outcome"]})
    c = call("chained", "103", "ring", {"104": "ring", "102": "answer"})
    say(2, "chained: 103 rings 10 s, then 104 10 s, then 102 answers: the caller waits the sum (about 20 s)", answered_by(c, "102") and near(c["caller"]["final_s"], 20, 4), c["outcome"])
    c = call("box-off-with-rule", "107", "ring", {"102": "answer"})
    say(3, "voicemail off WITH a rule: 107 (box off) rings 10 s, then 102 answers, where today's baseline is a 480 (no-answer-box-off)", answered_by(c, "102") and near(c["caller"]["final_s"], 10), c["outcome"])
    c = call("busy-box-off-with-rule", "107", "busy", {"102": "answer"})
    say(3, "voicemail off, line busy, WITH a rule: forwards at once to 102 (baseline: 486)", answered_by(c, "102") and (c["caller"]["final_s"] or 99) < 2, c["outcome"])
    base_off = json.loads(cb.BASELINE.read_text())["cases"]["no-answer-box-off"]
    say(3, "voicemail off WITHOUT a rule is as the baseline recorded (480 after the ring time): shown by that baseline's own case, which the call-behavior harness re-runs",
        base_off["caller"]["final"] == 480, base_off["outcome"])
    c = call("busy-forward", "104", "busy", {"102": "answer"})
    say(4, "busy (486) with a rule: forwards at once to 102", answered_by(c, "102") and (c["caller"]["final_s"] or 99) < 2 and c["callee_phone"]["refused_with"] == 486, c["outcome"])
    c = call("dnd", "105", "answer", knobs={"do_not_disturb": True})
    say(4, "Do Not Disturb set by hand on 105 (rule: the General mailbox): the phone never rings, the General mailbox answers at once",
        box_answered(c, "9901") and not c["callee_phone"]["was_called"], c["outcome"])
    c = call("double-hop", "104", "busy", {"102": "busy"})
    say(4, "double hop: 104 busy -> 102 (busy too, and its own busy rule goes to the General mailbox) -> OBSERVED (the guard is FusionPBX's; no claim is made either way)", True,
        {"outcome": c["outcome"], "bridges": c["engine"]["bridges"], "final": c["caller"]["final"]})
    say(4, "limit_max with !USER_BUSY on the same path", None, "not run: it needs two calls to one extension at once, and this caller places one at a time")
    # offline: a phone that is really unregistered (FusionPBX's forward-when-not-registered), and one that is unplugged (its registration still good)
    c = call("offline-rule", "104", "none", {"102": "answer"})
    say(5, "phone unregistered, rule on no answer: the call goes to 102 at once (forward-when-not-registered carries the same rule)", answered_by(c, "102") and (c["caller"]["final_s"] or 99) < 2, c["outcome"])
    c = call("offline-box-rule", "105", "none")
    say(5, "phone unregistered, rule to the General mailbox: the box answers at once", box_answered(c, "9901") and (c["caller"]["final_s"] or 99) < 2, c["outcome"])
    d5 = copy.deepcopy(d2)
    d5["users"][key["105"]]["call_rules"]["offline"] = {"hangup": True}
    publish(d5, "proof 5: an offline rule that ends the call")
    c = call("offline-hangup", "105", "none")
    say(5, "phone unregistered, rule 'the call ends': the call ends at once (no voicemail, no forward)", c["caller"]["final"] != 200 and "voicemail" not in c["engine"]["handlers"] and (c["caller"]["final_s"] or 99) < 2, c["outcome"])
    # A phone that is unplugged is still registered for a while. Which rule does a call to it follow? Two DIFFERENT rules, so the call shows it:
    # no answer -> the General mailbox, off -> 102 (who answers). The caller's final answer, the box id and who answered tell them apart.
    d5b = copy.deepcopy(d2)
    d5b["users"][key["105"]]["call_rules"]["offline"] = U("102")
    publish(d5b, "proof 5: distinct no-answer and offline rules, then a phone left registered")
    c = call("unplugged", "105", "none", {"102": "answer"}, stale=True)
    follows = "no_answer (the General mailbox)" if box_answered(c, "9901") else "offline (102)" if answered_by(c, "102") else "neither"
    say(5, "phone unplugged (still registered, nothing answers), rules DISTINCT (no answer: the General mailbox, off: 102): OBSERVED which rule the call follows, "
        "and when", True, {"follows": follows, "outcome": c["outcome"], "caller_final": c["caller"]["final"], "caller_final_s": c["caller"]["final_s"],
                           "handlers": c["engine"]["handlers"], "bridge_failures": c["engine"]["bridge_failures"], "phones": c["phones"]})
    say(5, "a user without an offline rule keeps the site's setting: no row of 108's extension differs from the replayed domain's except what its own rule named",
        {k: v for k, v in ext_row("108").items() if k not in CALLS}
        == {k: v for k, v in start_rows["108"].items() if k not in CALLS}, "rows compared")
    publish(d2, "back to the rules of proofs 2 to 6")
    d4 = copy.deepcopy(d2)
    d4["users"][key["105"]]["call_rules"] = {"ring_seconds": 10, "no_answer": {"hangup": True}}
    publish(d4, "proof 2: the call ends")
    c = call("to-hangup", "105", "ring")
    say(2, "no answer -> the call ends: 105 (whose own box is on) rings 10 s, then the call ends: no voicemail answers, the hang-up dial plan is what ends it",
        "voicemail" not in c["engine"]["handlers"] and c["caller"]["final"] != 200 and near(c["caller"]["final_s"], 10, 3.5) and fx_hangup in c["hunts"],
        {"outcome": c["outcome"], "final": c["caller"]["final"], "final_s": c["caller"]["final_s"], "hunts": c["hunts"]})
    publish(d2, "back to the rules of proofs 2 to 6 again")
    # 6: a person's forward all beats the rule
    c = call("star-72", "104", "ring", {"103": "answer", "102": "answer"}, knobs={"forward_all_enabled": True, "forward_all_destination": "103"})
    say(6, "a person's own forward all (the columns *72 writes) beats the admin's no-answer: 103 answers at once, 102 is never called, 104's phone never rings",
        answered_by(c, "103") and not c["phones"].get("102", {}).get("invite_ms") and not c["callee_phone"]["was_called"] and (c["caller"]["final_s"] or 99) < 2, c["outcome"])
    say(6, "(the columns, not the feature code: the code *72 is dialed from a phone, and these phones only answer)", None, "noted")
    # 7: a loop, on the scratch only
    before = {e: columns(e, "forward_no_answer_enabled", "forward_no_answer_destination", "call_timeout") for e in ("103", "104")}
    sql_edit("104", "forward_no_answer_enabled = true, forward_no_answer_destination = '103', call_timeout = 5")
    sql_edit("103", "forward_no_answer_enabled = true, forward_no_answer_destination = '104', call_timeout = 5")
    try:
        c = call("loop", "103", "ring", {"104": "ring"}, hang_up_after=60)
    finally:
        publish(d2, "back to the rules of proofs 2 to 6 after the loop")
    bridges = c["engine"]["bridges"]
    say(7, "a loop (103 and 104 forwarding to each other, set by hand: the compiler refuses it, test_call_rules.py) on the scratch only: what FreeSWITCH does",
        True, {"still_up_after_60_s": c["still_up"], "bridges_attempted": len(bridges), "caller_final": c["caller"]["final"], "final_s": c["caller"]["final_s"]})
    # 8: 911 and 933
    emerg = lambda: cb.sql(f"select coalesce(md5(string_agg(t::text, '|' order by dialplan_uuid)), 'none') from v_dialplans t where domain_uuid = {D} and "
                           "(dialplan_name ilike '%emergency%' or dialplan_xml ~ '(^|[^0-9])(911|933)([^0-9]|$)')")      # noqa: E731
    e0 = emerg()
    everything = doc({e: {"ring_seconds": 12, "no_answer": {"voicemail": "general"}, "busy": U("102"), "offline": {"hangup": True}} for e in ("103", "104", "105", "106")},
                     org={"ring_seconds": 20, "no_answer": {"voicemail": "general"}}, boxes={"general": general})
    publish(everything, "proof 8: every rule set")
    forwards = cb.sql(f"select count(*) from v_extensions where domain_uuid = {D} and (forward_no_answer_destination ~ '911|933' or forward_busy_destination ~ '911|933' "
                      "or forward_user_not_registered_destination ~ '911|933' or forward_all_destination ~ '911|933')")
    say(8, "with every rule set (organization default, busy, offline, no answer, on four people) the 911 and 933 dial plans are byte for byte the ones before, and no forward "
           "column names 911 or 933 (nothing was dialed to 911 or 933: the operator's rule)", e0 == emerg() and forwards == "0", {"dial_plans_equal": e0 == emerg(), "forwards_naming_911": forwards})
    # the Elevator: a safety line (named for what it is) never inherits the organization's or a site's rules
    say(10, "the Elevator (701, 120 s, a safety line) does NOT take the organization's 20 s default: its row is still 120 after the publish that gave everyone else 20",
        str(columns("701", "call_timeout")["call_timeout"]) == "120" and str(columns("102", "call_timeout")["call_timeout"]) == "20",
        {"701": columns("701", "call_timeout"), "102": columns("102", "call_timeout")})
    own = copy.deepcopy(everything)
    own["users"][key["701"]]["call_rules"] = {"ring_seconds": 60}
    publish(own, "proof 10: rules on the Elevator itself")
    say(10, "rules set on the Elevator itself always count (60 s here), and the organization's default still does not move it", str(columns("701", "call_timeout")["call_timeout"]) == "60", columns("701", "call_timeout"))
    # 10 and 11: set, publish, clear, publish; drift
    publish(doc(), "back to the replayed domain's own document")
    back = {e: ext_row(e) for e in key}
    say(10, "after every rule is cleared, every extension row is what it was before any rule (all columns but the update date), the Elevator's 120 included",
        all({k: v for k, v in back[e].items()} == {k: v for k, v in start_rows[e].items()} for e in key), [e for e in key if back[e] != start_rows[e]])
    after_clear = fingerprint()
    publish(doc(), "and again: nothing to write")
    say(10, "the publish after the clearing writes not one row (every table's rows, update dates included)", fingerprint() == after_clear, "unchanged" if fingerprint() == after_clear else "rows moved")
    publish(doc({"104": {"ring_seconds": 10, "no_answer": U("102")}}), "proof 10: a rule on 104")
    sql_edit("104", "forward_busy_destination = '*99100'")           # a person changes the forward by hand in FusionPBX's screens
    publish(doc(), "proof 10: the rule cleared, a hand edit between")
    got = columns("104", "call_timeout", "forward_no_answer_enabled", "forward_no_answer_destination", "forward_busy_destination")
    say(10, "a column changed by hand after the rule wrote it is left alone when the rule is cleared; the ones still holding what was written go back", got["forward_busy_destination"] == "*99100"
        and got["forward_no_answer_destination"] == start_rows["104"].get("forward_no_answer_destination") and str(got["call_timeout"]) == str(start_rows["104"]["call_timeout"]), got)
    mid = fingerprint()
    publish(doc(), "proof 10: and the next publish")
    say(10, "and the next publish writes nothing", fingerprint() == mid, "unchanged" if fingerprint() == mid else "rows moved")
    sql_edit("104", f"forward_busy_destination = {('null' if start_rows['104'].get('forward_busy_destination') is None else repr(start_rows['104']['forward_busy_destination']))}")
    publish(doc({"104": {"ring_seconds": 10}}), "proof 11: a rule on 104")
    sql_edit("104", "call_timeout = 99, forward_all_enabled = true, forward_all_destination = '103'")
    drift = command("drift")
    flagged = json.dumps(drift)
    say(11, "a hand edit of a column the rule names (call_timeout) is found by the drift check", "call_timeout" in flagged, [k for k, v in drift.items() if v][:4])
    publish(doc({"104": {"ring_seconds": 10}}), "proof 11: the publish puts it back")
    got = columns("104", "call_timeout", "forward_all_enabled", "forward_all_destination")
    say(11, "the publish puts the named column back (10) and leaves the one nobody named (a person's own forward all) alone", str(got["call_timeout"]) == "10" and got["forward_all_destination"] == "103", got)
    sql_edit("104", "forward_all_enabled = null, forward_all_destination = null")
    publish(doc(), "back to the replayed domain's own document")
    proof13()
    publish(doc(), "back to the replayed domain's own document")
    # 12: boxes
    publish(doc(boxes={"general": general, "sales": {"name": "Sales", "email": None, "number": 9902}}), "proof 12: two shared boxes")
    ids = lambda: cb.sql(f"select string_agg(voicemail_id || ':' || voicemail_uuid, ',' order by voicemail_id) from v_voicemails where domain_uuid = {D} and voicemail_id ~ '^99'")      # noqa: E731
    two = ids()
    publish(doc(boxes={"general": general, "sales": {"name": "Sales", "email": None, "number": 9902}, "temp": {"name": "Temp", "email": None, "number": 9903}}), "proof 12: a third")
    publish(doc(boxes={"general": general, "sales": {"name": "Sales", "email": None, "number": 9902}}), "proof 12: and it goes again")
    say(12, "adding a shared box and removing it again changes no other box's number or row id", ids() == two and two.count("99") >= 2, two.replace(",", " "))
    publish(doc(boxes={"general": general}), "proof 12: the second box goes")
    say(12, "removing a box leaves the other as it was (same number, same row)", ids() == two.split(",")[0], ids())
    publish(doc(), "the replayed domain's own document, again")
    final = {e: ext_row(e) for e in key}
    say(9, "at the end the extensions' rows are exactly what they were before the first proof (all columns but the update date)", final == start_rows, [e for e in key if final[e] != start_rows[e]])


def run(out_dir: str) -> int:
    out = Path(out_dir).expanduser()
    out.mkdir(mode=0o700, parents=True, exist_ok=True)
    cb.guard()
    print("guard: internal network, no default route, no gateway loaded or switched on, only the two SIP profiles")
    cb.sync_scenarios()
    cb.build_image()
    lxc(f"rm -f {cb.DIR}/sync/* {cb.DIR}/out/*; docker rm -f {cb.C}-tests > /dev/null 2>&1; "
        f"docker run -d --name {cb.C}-tests --label {cb.LABEL} --network {cb.NET} --memory 768m --env-file {cb.DIR}/test.env "
        f"-e VOX_CRB_PROOF=1 -e VOX_CRB_SYNC=/sync -e VOX_CRB_OUT=/out "
        f"-e DATABASE_URL=postgresql+psycopg://vox_app:apptestpassword0123456789@{cb.DB}:5432/pg_test "
        f"-e SYSTEM_DATABASE_URL=postgresql+psycopg://vox_system:systemtestpassword0123456789@{cb.DB}:5432/pg_test "
        f"-e MIGRATE_DATABASE_URL=postgresql+psycopg://pg:test-password@{cb.DB}:5432/pg_test "
        f"-e APP_DB_PASSWORD=apptestpassword0123456789 -e SYSTEM_DB_PASSWORD=systemtestpassword0123456789 -e OIDC_ISSUER=https://idp.test "
        f"-e OIDC_AUDIENCE=photonvox -e DIRECTORY_URL=https://directory.test -e DIRECTORY_CLIENT_ID=vox-test "
        f"-e DIRECTORY_CLIENT_SECRET=directory-client-secret-for-tests-0123456789 -e DIRECTORY_NOTICE_SECRET=notice-secret-for-tests-0123456789-abcdef "
        f"-e SECRETS_KEY=dGVzdC1zZWNyZXRzLWtleS1mb3ItcGhvdG9udm94LTA= -v {cb.DIR}/sync:/sync -v {cb.DIR}/out:/out -v {cb.DIR}/src/contract:/contract:ro "
        f"-v {cb.DIR}/src/api:/app {cb.IMAGE} pytest tests/api/test_scratch_callrules.py -s -q -p no:cacheprovider > /dev/null")
    code = 1
    try:
        for _ in range(1800):
            if lxc(f"test -f {cb.DIR}/sync/ready.ready && echo y", check=False) == "y":
                break
            if lxc(f"docker inspect {cb.C}-tests --format '{{{{.State.Running}}}}'", check=False) != "true":
                print(lxc(f"docker logs --tail 80 {cb.C}-tests 2>&1", check=False))
                raise SystemExit("the history test stopped before the engine was ready")
            time.sleep(1)
        else:
            raise SystemExit("timed out waiting for the history to be replayed")
        print(f"history replayed: {lxc(f'cat {cb.DIR}/out/history.json')}")
        cb.guard()
        proofs()
        code = 0
    finally:
        lxc(f"touch {cb.DIR}/sync/stop", check=False)
        for _ in range(60):
            if lxc(f"docker inspect {cb.C}-tests --format '{{{{.State.Running}}}}'", check=False) != "true":
                break
            time.sleep(1)
        STATE["test_exit_code"] = lxc(f"docker inspect {cb.C}-tests --format '{{{{.State.ExitCode}}}}'", check=False)
        (out / "results.json").write_text(json.dumps({"log": LOG, "test_exit_code": STATE.get("test_exit_code")}, indent=1) + "\n")
    bad = [x for x in LOG if x["ok"] is False]
    skipped = [x for x in LOG if x["ok"] is None]
    crit = [x for x in LOG if x["demo_critical"] and x["ok"] is False]
    print(f"\n{len(LOG) - len(bad) - len(skipped)} ok, {len(bad)} failed, {len(skipped)} not run; demo-critical failures: {len(crit)}; the test container exited {STATE.get('test_exit_code')}")
    return 0 if code == 0 and not bad and STATE.get("test_exit_code") == "0" else 1


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if cmd == "up" and len(sys.argv) >= 3:
        cb.up(sys.argv[2], sys.argv[3] if len(sys.argv) > 3 else cb.RETIRE)
    elif cmd == "run":
        sys.exit(run(sys.argv[2] if len(sys.argv) > 2 else "~/vox-callrules/proofs"))
    elif cmd == "down":
        cb.down()
    else:
        print(__doc__)
        sys.exit(2)
