"""FusionPBX's standard per-domain features added to a domain that lacks them, guarded, and their undo (docs/DEPLOY.md, "HUEPC: the
standard features"). CRITICAL module (100% branch coverage).

A domain made by FusionPBX's install or by PhotonVox's add-domain has FusionPBX's standard dial plans (park, voicemail and paging codes,
wake-up, caller ID and hold music defaults: app/engine/defaults.py). One built by hand may lack them: HUEPC had `recordings` only. `add`
writes the ones it lacks from the reviewed contract, for that domain only, as add-domain does for a new one, and **never the EXCLUDED ones**
(eavesdrop, intercept and the others that let one person hear, join or take another's calls: defaults.EXCLUDED). In order:

1. **What the engine allows:** its vox-agent allows `backup` and `cache/delete`, and reports a FusionPBX version with a reviewed contract.
2. **What the domain lacks:** the domain must be there under this id and name. A standard dial plan is lacking when the domain has no dial
   plan of its FusionPBX app uuid (FusionPBX's own rule). Nothing lacking: "already added" (PhotonVox's are there) or "nothing to add".
3. **Conflicts**, read from the domain as it is (`conflicts`): a dial plan to add that would answer a number the domain already answers (an
   extension or its alias, a menu, a ring group, a dial plan's own number), or that would change which dial plan takes a call out to 911,
   933 or any other of app/engine/compare.py's PROBES (read from the dial plans, never dialed). Any conflict: refused, nothing written.
4. **A backup** of the engine's database (vox-agent `backup`). If it fails: refused.
5. **One repeatable-read transaction:** fingerprints of every other domain's rows (and of the rows of no domain), and of this domain's own
   rows; what the domain lacks, read again (it must be what step 2 read); the new rows; the fingerprints again (every other domain's, and this domain's but the new rows: unchanged); the new rows read back
   against the contract. Any difference or error: rolled back, nothing written.
6. **After the commit:** the domain's dial plan cache cleared (vox-agent), the fingerprints once more. If either fails or anything changed
   meanwhile: **undone** (the new rows deleted by id and domain).

`remove` is the undo: every standard dial plan under PhotonVox's ids in the domain (an EXCLUDED one too, should one be there) and their
details, deleted in one transaction that proves nothing else changed, after a backup; then the cache. Run again, either does nothing.
"""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple

from sqlalchemy import text
from sqlalchemy.engine import Connection, Engine

from app.engine import compare, defaults
from app.engine.domains import (FINGERPRINTED, WRITTEN, Fingerprints, Refused, Report, Stuck, Undone, _allowed, _insert, _Rollback, _rows,
                                differences, fingerprint, readable, state)
from app.engine.fusionpbx import KEYS, OUTBOUND_APP

NEEDS = ("backup", "cache/delete")                  # vox-agent operations
WHAT = "changing a domain's standard features"
Own = Dict[str, str]                                # table -> "<rows>:<md5>" of the domain's own rows, but the ones named


# ---- reading the domain ----

def own(conn: Connection, domain_uuid: str, leave_out: Sequence[str]) -> Own:
    """The domain's own rows per table (a dial plan detail without a domain belongs to its dial plan's), but those whose id is in
    `leave_out`: the row count and an md5 over every row, as domains.fingerprint takes them. Tables this login cannot read are left out
    (domains.fingerprint names them)."""
    out: Own = {}
    for table in FINGERPRINTED:
        cols = readable(conn, table)
        if not cols:
            continue
        row = "cast(row(" + ", ".join(f't."{c}"' for c in cols) + ") as text)"
        owner, join = "t.domain_uuid", ""
        if table == "v_dialplan_details":
            owner, join = "coalesce(t.domain_uuid, p.domain_uuid)", " left join v_dialplans p on p.dialplan_uuid = t.dialplan_uuid"
        r = conn.execute(text(f"select count(*) as n, md5(string_agg(md5({row}), ',' order by md5({row}))) as h from {table} t{join} "
                              f"where {owner} = cast(:d as uuid) and not (cast(t.{KEYS.get(table, 'domain_uuid')} as text) = any(cast(:ids as text[])))"),
                         {"d": domain_uuid, "ids": list(leave_out)}).one()
        out[table] = f"{r.n}:{r.h}"
    return out


def domain_rows(conn: Connection, domain_uuid: str) -> Dict[str, List[Dict[str, Any]]]:
    """What a conflict is looked for in: the domain's dial plans, extensions, menus and ring groups (the columns that say what each answers)."""
    q = {"v_dialplans": "select dialplan_uuid, domain_uuid, app_uuid, dialplan_name, dialplan_context, dialplan_number, dialplan_order, "
                        "dialplan_enabled, dialplan_xml from v_dialplans where domain_uuid = :d",
         "v_extensions": "select extension_uuid, domain_uuid, extension, number_alias, toll_allow from v_extensions where domain_uuid = :d",
         "v_ivr_menus": "select ivr_menu_uuid, ivr_menu_extension from v_ivr_menus where domain_uuid = :d",
         "v_ring_groups": "select ring_group_uuid, ring_group_extension from v_ring_groups where domain_uuid = :d"}
    return {t: [{k: compare.norm(v) for k, v in r.items()} for r in conn.execute(text(sql), {"d": domain_uuid}).mappings()] for t, sql in q.items()}


def lacking(contract: Mapping[str, Any], dialplans: Sequence[Mapping[str, Any]]) -> Dict[str, Any]:
    """The contract's dial plans (without the EXCLUDED) of a FusionPBX app the domain has no dial plan of: what `add` writes."""
    have = {str(d["app_uuid"]) for d in dialplans if d.get("app_uuid")}
    w = defaults.wanted(contract)
    todo = [d for d in w["dialplans"] if d["row"]["app_uuid"] not in have]
    return {**w, "dialplans": todo, "counts": {"dialplans": len(todo), "details": sum(len(d["details"]) for d in todo)}}


def ours(contract: Mapping[str, Any], domain_uuid: str, dialplans: Sequence[Mapping[str, Any]]) -> List[Mapping[str, Any]]:
    """The domain's dial plans that are standard ones under PhotonVox's ids (any of the contract's, the EXCLUDED ones too)."""
    ids = {defaults.dialplan_uuid(domain_uuid, d["row"]["app_uuid"]) for d in contract["dialplans"]}
    return [d for d in dialplans if str(d["dialplan_uuid"]) in ids]


# ---- conflicts ----

def answers(xml: str, number: str) -> bool:
    """Whether a dial plan would take a call to `number`, from its destination conditions alone: every one that must hold does (or, with
    only break="on-true" ones, one of them does). Any other condition is taken to hold, so this errs toward a conflict. A dial plan that
    continues, or has no destination condition, takes no call."""
    ext = ET.fromstring(xml)
    if ext.get("continue") in ("true", "1"):
        return False
    conds = [c for c in ext.findall("condition") if c.get("field") == "destination_number"]
    must = [c for c in conds if c.get("break", "on-false") == "on-false"]
    if must:
        return all(re.search(c.get("expression") or "", number) for c in must)
    return any(re.search(c.get("expression") or "", number) for c in conds)


def numbers(existing: Mapping[str, Sequence[Mapping[str, Any]]], domain_name: str) -> Dict[str, str]:
    """Every number the domain answers today, and what answers it."""
    out: Dict[str, str] = {}
    for x in existing["v_extensions"]:
        out[str(x["extension"])] = f"extension {x['extension']}"
        if x.get("number_alias"):
            out[str(x["number_alias"])] = f"extension {x['extension']} (its alias)"
    for m in existing["v_ivr_menus"]:
        if m.get("ivr_menu_extension"):
            out[str(m["ivr_menu_extension"])] = "a menu"
    for g in existing["v_ring_groups"]:
        if g.get("ring_group_extension"):
            out[str(g["ring_group_extension"])] = "a ring group"
    for d in existing["v_dialplans"]:
        if d.get("dialplan_number") and d.get("dialplan_context") == domain_name:
            out[str(d["dialplan_number"])] = f"dial plan {d['dialplan_name']}"
    return out


def _as_rows(dialplans: Sequence[Mapping[str, Any]], extensions: Sequence[Mapping[str, Any]]) -> Dict[str, Mapping[str, Any]]:
    return {**{f"v_dialplans:{d['dialplan_uuid']}": d for d in dialplans}, **{f"v_extensions:{x['extension_uuid']}": x for x in extensions}}


def conflicts(new: defaults.Rows, existing: Mapping[str, Sequence[Mapping[str, Any]]], domain_name: str,
              probes: Sequence[str] = compare.PROBES) -> List[str]:
    """What adding these rows would change for what the domain already does, in sentences (empty: nothing). Only the new dial plans that are
    enabled can take a call; one that is off is added off, as FusionPBX adds it."""
    out: List[str] = []
    taken = numbers(existing, domain_name)
    on = [d for d in new.dialplans if d["dialplan_enabled"] and d["dialplan_context"] == domain_name]
    for d in on:
        for n, what in sorted(taken.items()):
            if answers(d["dialplan_xml"], n):
                out.append(f"{d['dialplan_name']} would answer {n}, which is {what}'s")
    # Calls out (911 and 933 among them), from each extension: the dial plan that takes each, before and after (read, never dialed).
    before = _as_rows(existing["v_dialplans"], existing["v_extensions"])
    after = {**before, **{f"v_dialplans:{d['dialplan_uuid']}": d for d in new.dialplans}}
    for x in existing["v_extensions"]:
        was = compare.outbound(before, new.domain_uuid, domain_name, str(x["extension"]), tuple(probes))
        now = compare.outbound(after, new.domain_uuid, domain_name, str(x["extension"]), tuple(probes))
        out += [f"a call to {n} from {x['extension']} would go to {now[n]} instead of {was[n]}" for n in probes if was[n] != now[n]]
    return out


def before_routes(new: defaults.Rows, existing: Mapping[str, Sequence[Mapping[str, Any]]], domain_name: str) -> List[str]:
    """The new enabled dial plans ordered before one of the domain's enabled call-out routes (HUEPC: Emergency-911 at 5, PhotonVox's
    emergency route at 100), with the routes they run before. `conflicts` proves none of them takes a call there: each continues, or
    answers only its own codes. Named so a person sees what runs first."""
    routes = [(int(d["dialplan_order"]), str(d["dialplan_name"])) for d in existing["v_dialplans"] if d.get("dialplan_enabled")
              and d.get("dialplan_context") == domain_name and str(d.get("app_uuid") or "") == OUTBOUND_APP]
    out = []
    for d in sorted(new.dialplans, key=lambda d: (int(d["dialplan_order"]), d["dialplan_name"])):
        later = sorted(name for order, name in routes if int(d["dialplan_order"]) < order)
        if d["dialplan_enabled"] and later:
            out.append(f"{d['dialplan_name']} (order {d['dialplan_order']}) runs before {', '.join(later)}")
    return out


# ---- the operation ----

def plan(conn: Connection, contract: Mapping[str, Any], domain_uuid: str, domain_name: str) -> Dict[str, Any]:
    """What `add` would do, read only: the dial plans it would add (none of the EXCLUDED), the ones left out and why, the conflicts, and
    the new dial plans that run before the call-out routes."""
    existing = domain_rows(conn, domain_uuid)
    todo = lacking(contract, existing["v_dialplans"])
    rows = defaults.build(todo, domain_uuid, domain_name, pin=lambda: "00000000")
    return {"contract": rows, "todo": todo, "existing": existing,
            "add": [{"name": d["dialplan_name"], "number": d["dialplan_number"], "order": d["dialplan_order"], "enabled": d["dialplan_enabled"]}
                    for d in sorted(rows.dialplans, key=lambda d: (int(d["dialplan_order"]), d["dialplan_name"]))],
            "excluded": [{"name": n, "why": kind, "what": what} for _a, (n, kind, what) in sorted(defaults.EXCLUDED.items(), key=lambda x: x[1][0])],
            "already": sorted(d["dialplan_name"] for d in existing["v_dialplans"]
                              if str(d.get("app_uuid") or "") in {x["row"]["app_uuid"] for x in contract["dialplans"]}),
            "ours": len(ours(contract, domain_uuid, existing["v_dialplans"])),
            "conflicts": conflicts(rows, existing, domain_name), "before_routes": before_routes(rows, existing, domain_name)}


def preview(eng: Engine, agent: Any, domain_uuid: str, domain_name: str,
            contract_for: Callable[[Optional[str]], Dict[str, Any]] = defaults.contract_for) -> Dict[str, Any]:
    """`plan`, for an operator, before `add` (reads only; the agent's status for the engine's FusionPBX version)."""
    report = Report(domain_uuid, domain_name)
    _status, contract = _allowed(agent, report, contract_for, NEEDS, WHAT)
    with eng.connect() as conn:
        _present(conn, report, domain_uuid, domain_name)
        p = plan(conn, contract, domain_uuid, domain_name)
    return {"domain": domain_name, "fusionpbx": contract["fusionpbx"], "add": p["add"], "details": p["todo"]["counts"]["details"],
            "excluded": p["excluded"], "already_there": p["already"], "photonvox_added_before": p["ours"], "conflicts": p["conflicts"],
            "before_the_routes": p["before_routes"]}


def _present(conn: Connection, report: Report, domain_uuid: str, domain_name: str) -> None:
    try:
        now = state(conn, domain_uuid, domain_name)
    except ValueError as e:
        raise Refused(report, str(e)) from None
    if now == "missing":
        raise Refused(report, "the domain is not on this engine")


def _guarded(conn: Connection, domain_uuid: str, leave_out: Sequence[str]) -> Tuple[Fingerprints, Own]:
    others, unread = fingerprint(conn, domain_uuid)
    if set(unread) & set(WRITTEN):
        raise _Rollback(f"this login cannot read {', '.join(sorted(set(unread) & set(WRITTEN)))}, so the guard cannot see them")
    return others, own(conn, domain_uuid, leave_out)


def _ids(rows: defaults.Rows) -> List[str]:
    return [d["dialplan_uuid"] for d in rows.dialplans] + [d["dialplan_detail_uuid"] for d in rows.details]


def _delete(conn: Connection, domain_uuid: str, dialplans: Sequence[str]) -> int:
    """These dial plans of the domain and their details (by id and domain)."""
    conn.execute(text("delete from v_dialplan_details where domain_uuid = :d and dialplan_uuid = any(cast(:ids as uuid[]))"),
                 {"d": domain_uuid, "ids": list(dialplans)})
    return conn.execute(text("delete from v_dialplans where domain_uuid = :d and dialplan_uuid = any(cast(:ids as uuid[]))"),
                        {"d": domain_uuid, "ids": list(dialplans)}).rowcount


def _changed(eng: Engine, domain_uuid: str, leave_out: Sequence[str], others: Fingerprints, mine: Own) -> List[Dict[str, Any]]:
    with eng.connect() as conn:
        o, m = fingerprint(conn, domain_uuid)[0], own(conn, domain_uuid, leave_out)
    return differences(others, o) + [{"table": t, "domain": domain_uuid, "before": mine.get(t), "after": m.get(t)}
                                     for t in sorted(set(mine) | set(m)) if mine.get(t) != m.get(t)]


def add(eng: Engine, agent: Any, domain_uuid: str, domain_name: str,
        contract_for: Callable[[Optional[str]], Dict[str, Any]] = defaults.contract_for) -> Report:
    """Add the standard features the domain lacks, guarded, as the module says. Returns the report (outcome "added", "already added" or
    "nothing to add"); raises Refused, Undone or Stuck, each carrying the report."""
    report = Report(domain_uuid, domain_name)
    status, contract = _allowed(agent, report, contract_for, NEEDS, WHAT)
    report.step("allowed", fusionpbx=contract["fusionpbx"], agent=status.get("agent"))
    with eng.connect() as conn:
        _present(conn, report, domain_uuid, domain_name)
        p = plan(conn, contract, domain_uuid, domain_name)
    if not p["todo"]["dialplans"]:
        report.outcome = "already added" if p["ours"] else "nothing to add"
        report.step(report.outcome)
        return report
    if p["conflicts"]:
        report.step("conflicts", found=p["conflicts"])
        raise Refused(report, f"{len(p['conflicts'])} conflict(s) with what the domain does now, nothing written: " + "; ".join(p["conflicts"][:3]))
    rows = defaults.build(p["todo"], domain_uuid, domain_name)
    try:
        report.backup = agent.backup(f"pre-features-{domain_name}"[:80])
    except Exception as e:  # noqa: BLE001
        raise Refused(report, f"the backup failed ({type(e).__name__}): nothing was written") from None
    report.step("backup", file=report.backup.get("file"), bytes=report.backup.get("bytes"))
    new = _ids(rows)
    try:
        with eng.connect().execution_options(isolation_level="REPEATABLE READ") as conn, conn.begin():
            others, mine = _guarded(conn, domain_uuid, new)
            now = lacking(contract, domain_rows(conn, domain_uuid)["v_dialplans"])
            if [d["row"]["app_uuid"] for d in now["dialplans"]] != [d["row"]["app_uuid"] for d in p["todo"]["dialplans"]]:
                raise _Rollback("the domain's dial plans changed since they were read (during the backup): run it again")
            _insert(conn, "v_dialplans", rows.dialplans)
            _insert(conn, "v_dialplan_details", rows.details)
            changed = differences(others, fingerprint(conn, domain_uuid)[0])
            if own(conn, domain_uuid, new) != mine:
                changed.append({"table": "(this domain's own rows)", "domain": domain_uuid, "before": None, "after": None})
            if changed:
                report.changed = changed
                raise _Rollback(f"writing them would have changed {len(changed)} other row group(s)")
            dps, dets = _rows(conn, domain_uuid)
            mine_now = [d for d in dps if str(d["dialplan_uuid"]) in set(new)]
            wrong = defaults.compare(defaults.normalize(mine_now, [d for d in dets if str(d["dialplan_uuid"]) in set(new)], domain_uuid,
                                                        domain_name), p["todo"])
            if wrong:
                raise _Rollback("read back, the rows are not the contract's: " + "; ".join(wrong[:5]))
    except _Rollback as e:
        raise Refused(report, f"rolled back, nothing written: {e}") from None
    except Exception as e:  # noqa: BLE001 - the engine refused (a grant, a constraint): rolled back
        raise Refused(report, f"rolled back, nothing written: the engine refused the write ({type(e).__name__})") from None
    report.step("written", dialplans=len(rows.dialplans), details=len(rows.details), names=sorted(d["dialplan_name"] for d in rows.dialplans))
    try:
        agent.clear_cache([f"dialplan.{domain_name}"])
        report.step("cache cleared")
        report.changed = _changed(eng, domain_uuid, new, others, mine)
    except Exception as e:  # noqa: BLE001
        report.step("after the write", error=type(e).__name__)
        _undo(eng, agent, report, domain_uuid, domain_name, [d["dialplan_uuid"] for d in rows.dialplans])
        raise Undone(report, f"undone: the step after the write failed ({type(e).__name__})") from None
    if report.changed:
        _undo(eng, agent, report, domain_uuid, domain_name, [d["dialplan_uuid"] for d in rows.dialplans])
        raise Undone(report, f"undone: {len(report.changed)} row group(s) changed while the features were added (not by this write, which "
                             "was checked: by the engine or a person meanwhile); look, then run it again")
    report.outcome = "added"
    return report


def _undo(eng: Engine, agent: Any, report: Report, domain_uuid: str, domain_name: str, dialplans: Sequence[str]) -> None:
    try:
        with eng.begin() as conn:
            _delete(conn, domain_uuid, dialplans)
        agent.clear_cache([f"dialplan.{domain_name}"])
    except Exception as e:  # noqa: BLE001 - a person must look: the report names the backup
        report.step("undo failed", error=f"{type(e).__name__}: {e}"[:300])
        raise Stuck(report, "the features were written and could not be undone: remove-standard-features, or restore from the backup "
                            "(docs/DEPLOY.md)") from None
    report.step("undone")


def remove(eng: Engine, agent: Any, domain_uuid: str, domain_name: str,
           contract_for: Callable[[Optional[str]], Dict[str, Any]] = defaults.contract_for) -> Report:
    """The undo of `add`: the standard dial plans under PhotonVox's ids taken off the domain again, guarded. Outcome "removed" or "not
    there"; Refused, or Stuck when the cache could not be cleared after the commit (the rows are gone; clear it by hand)."""
    report = Report(domain_uuid, domain_name)
    _status, contract = _allowed(agent, report, contract_for, NEEDS, WHAT)
    full = defaults.build(contract, domain_uuid, domain_name, pin=lambda: "")
    with eng.connect() as conn:
        _present(conn, report, domain_uuid, domain_name)
        mine_ids = [str(d["dialplan_uuid"]) for d in ours(contract, domain_uuid, domain_rows(conn, domain_uuid)["v_dialplans"])]
    if not mine_ids:
        report.outcome = "not there"
        return report
    try:
        report.backup = agent.backup(f"pre-features-off-{domain_name}"[:80])
    except Exception as e:  # noqa: BLE001
        raise Refused(report, f"the backup failed ({type(e).__name__}): nothing was removed") from None
    report.step("backup", file=report.backup.get("file"), bytes=report.backup.get("bytes"))
    gone = _ids(full)
    try:
        with eng.connect().execution_options(isolation_level="REPEATABLE READ") as conn, conn.begin():
            others, mine = _guarded(conn, domain_uuid, gone)
            n = _delete(conn, domain_uuid, mine_ids)
            if differences(others, fingerprint(conn, domain_uuid)[0]) or own(conn, domain_uuid, gone) != mine:
                raise _Rollback("removing them would have changed other rows (a detail added by hand to one of them, or another domain's)")
    except _Rollback as e:
        raise Refused(report, f"rolled back, nothing removed: {e}") from None
    except Exception as e:  # noqa: BLE001
        raise Refused(report, f"rolled back, nothing removed: the engine refused ({type(e).__name__})") from None
    report.step("removed", dialplans=n)
    try:
        agent.clear_cache([f"dialplan.{domain_name}"])
    except Exception as e:  # noqa: BLE001
        report.step("cache", error=type(e).__name__)
        raise Stuck(report, f"removed, but the engine's dial plan cache was not cleared ({type(e).__name__}): clear dialplan.{domain_name} "
                            "by hand (vox-agent cache/delete), or FreeSWITCH keeps the removed features until it expires") from None
    report.step("cache cleared")
    report.outcome = "removed"
    return report
