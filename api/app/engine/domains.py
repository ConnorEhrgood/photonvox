"""Adding a FusionPBX domain to an engine, guarded (docs/DEPLOY.md, "Adding a domain"). CRITICAL module (100% branch coverage).

`add` is the one way PhotonVox puts a new domain on an engine: `manage add-domain` runs it, and so does the first publish of a phone system
whose domain is not there yet (app/engine/publish.py). In order:

1. **What the engine allows:** its vox-agent must allow `backup`, `domain/add` and `domain/remove` (agent 0.4.0; off unless the engine's
   VOX_AGENT_OPERATIONS names them: the per-instance switch) and report a FusionPBX version that has a reviewed contract
   (app/engine/defaults.py). Otherwise refused, nothing written.
2. **The domain is new.** A domain already there with this id and name, holding the contract's rows under PhotonVox's ids, is "already
   added" (a retry after success: nothing written, the agent told again). One there with this id and name but no row in any of the ten
   tables (left by an undo whose login could not delete domains, or by the old seeding when it failed) is filled like a new one. Any other
   domain with this id or this name: refused.
3. **A backup** of the engine's whole database (vox-agent `backup`: pg_dump, kept on the engine). If it fails, refused.
4. **One transaction** (repeatable read, so it sees one snapshot of everyone else's rows): fingerprints of every other domain's rows (and
   the rows of no domain) in the ten tables a domain is made of; the domain claimed in `photonvox_managed_domain` when the engine has it
   (engine/live/gate-rw-scope.sql, where Postgres then lets the write role touch that domain's rows only); its `v_domains` row and the
   contract's rows, **without the EXCLUDED dial plans** (eavesdrop, intercept and the others of app/engine/defaults.py; since 2026-12-12);
   the fingerprints again; the new rows read back and compared with the contract. Any difference, or any error: rolled back, so nothing
   was ever written.
5. **After the commit:** vox-agent `domain/add` (the agent manages the domain from now on; its dial plan cache cleared), then the other
   domains' fingerprints once more. If either fails or anything changed: **undo** (the domain's contract rows and its row deleted, by id
   and domain, vox-agent `domain/remove`) and the report says what changed where.

A fingerprint is per table and per owning domain (a dial plan detail without a domain belongs to its dial plan's): the row count and an
md5 over every row, each row as the text of the columns the login may read, never a secret column. Reports name tables, domains and
counts, never row contents.
"""
from __future__ import annotations

import decimal
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple

from sqlalchemy import text
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.exc import DBAPIError

from app.engine import defaults
from app.engine.fusionpbx import TABLES as WRITABLE

FINGERPRINTED = ("v_domains",) + tuple(WRITABLE)
WRITTEN = ("v_domains", "v_dialplans", "v_dialplan_details")
NEEDS = ("backup", "domain/add", "domain/remove")              # vox-agent operations (0.4.0, opt-in on every engine)
SECRET_COLUMNS = {"password", "voicemail_password", "ivr_menu_pin_number"}
Fingerprints = Dict[str, Dict[str, str]]                       # table -> owning domain ("global": none) -> "<rows>:<md5>"


class AddError(Exception):
    """The domain was not added; `report` says why and what happened."""

    outcome = "refused"

    def __init__(self, report: "Report", reason: str) -> None:
        super().__init__(reason)
        report.outcome, report.reason = self.outcome, reason
        self.report = report


class Refused(AddError):
    """Nothing was written to the engine (its database may have a new backup)."""


class Undone(AddError):
    """The domain was written, then undone: it is not on the engine (the report names what else changed meanwhile, if anything did)."""

    outcome = "undone"


class Stuck(AddError):
    """The domain was written and could not be undone: a person must look (the report holds the backup's name)."""

    outcome = "stuck"


@dataclass
class Report:
    domain_uuid: str
    domain_name: str
    outcome: str = ""                   # created | already added | removed | not there | refused | undone | stuck
    reason: str = ""
    steps: List[Dict[str, Any]] = field(default_factory=list)
    backup: Optional[Dict[str, Any]] = None
    changed: List[Dict[str, Any]] = field(default_factory=list)       # other domains' rows that differ: table, domain, before, after

    def step(self, name: str, **detail: Any) -> None:
        self.steps.append({"step": name, **detail})

    def as_dict(self) -> Dict[str, Any]:
        return {"domain": self.domain_name, "domain_uuid": self.domain_uuid, "outcome": self.outcome, "reason": self.reason,
                "steps": self.steps, "backup": self.backup, "changed_elsewhere": self.changed}


class _Rollback(Exception):
    pass


# ---- fingerprints ----

def readable(conn: Connection, table: str) -> List[str]:
    """The columns of `table` this login may read, without the secret ones, in the table's order."""
    return [r[0] for r in conn.execute(text(
        "select column_name from information_schema.columns where table_schema = current_schema() and table_name = :t and "
        "has_column_privilege(current_user, quote_ident(table_schema) || '.' || quote_ident(table_name), column_name, 'select') "
        "order by ordinal_position"), {"t": table}) if r[0] not in SECRET_COLUMNS]


def fingerprint(conn: Connection, leave_out: str) -> Tuple[Fingerprints, List[str]]:
    """Every domain's rows but `leave_out`'s (the one being added), and the rows of no domain, per table; and the tables this login could
    read nothing of."""
    out: Fingerprints = {}
    unread: List[str] = []
    for table in FINGERPRINTED:
        cols = readable(conn, table)
        if not cols:
            unread.append(table)
            continue
        row = "cast(row(" + ", ".join(f't."{c}"' for c in cols) + ") as text)"
        owner, join = "t.domain_uuid", ""
        if table == "v_dialplan_details":
            owner, join = "coalesce(t.domain_uuid, p.domain_uuid)", " left join v_dialplans p on p.dialplan_uuid = t.dialplan_uuid"
        out[table] = {str(r.owner): f"{r.n}:{r.h}" for r in conn.execute(text(
            f"select coalesce(cast({owner} as text), 'global') as owner, count(*) as n, "
            f"md5(string_agg(md5({row}), ',' order by md5({row}))) as h from {table} t{join} "
            f"where {owner} is distinct from cast(:d as uuid) group by 1"), {"d": leave_out})}
    return out, unread


def differences(before: Fingerprints, after: Fingerprints) -> List[Dict[str, Any]]:
    out = []
    for table in sorted(set(before) | set(after)):
        a, b = before.get(table, {}), after.get(table, {})
        for owner in sorted(set(a) | set(b)):
            if a.get(owner) != b.get(owner):
                out.append({"table": table, "domain": owner, "before": a.get(owner), "after": b.get(owner)})
    return out


# ---- the domain's state ----

def state(conn: Connection, domain_uuid: str, domain_name: str) -> str:
    """"missing", "empty" (its row only: no row of it in the nine tables PhotonVox writes) or "present"; a domain with this id under another
    name, or this name under another id, is an error (ValueError)."""
    name = conn.execute(text("select domain_name from v_domains where domain_uuid = :d"), {"d": domain_uuid}).scalar()
    other = conn.execute(text("select domain_uuid from v_domains where lower(domain_name) = lower(:n) and domain_uuid <> :d"),
                         {"n": domain_name, "d": domain_uuid}).scalar()
    if other is not None:
        raise ValueError(f"the name {domain_name} is another domain's on this engine")
    if name is None:
        return "missing"
    if name != domain_name:
        raise ValueError(f"domain {domain_uuid} is {name!r} on the engine, not {domain_name!r}")
    held = sum(conn.execute(text(f"select count(*) from {t} where domain_uuid = :d"), {"d": domain_uuid}).scalar() for t in WRITABLE)
    return "present" if held else "empty"


def _value(v: Any) -> Any:
    return int(v) if isinstance(v, decimal.Decimal) and v == v.to_integral_value() else v


def _rows(conn: Connection, domain_uuid: str) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """The domain's dial plans and their details, as read."""
    dps = [{k: _value(v) for k, v in r.items()} for r in conn.execute(text(
        f"select dialplan_uuid, {', '.join(defaults.DIALPLAN_COLUMNS)} from v_dialplans where domain_uuid = :d"), {"d": domain_uuid}).mappings()]
    dets = [{k: _value(v) for k, v in r.items()} for r in conn.execute(text(
        f"select dialplan_uuid, {', '.join(defaults.DETAIL_COLUMNS)} from v_dialplan_details where domain_uuid = :d"), {"d": domain_uuid}).mappings()]
    return dps, dets


def matches(conn: Connection, rows: defaults.Rows, contract: Mapping[str, Any]) -> List[str]:
    """What differs between the domain's dial plans on the engine and the contract, right after they are written (empty: exactly the
    contract, every dial plan and detail under PhotonVox's ids, nothing else in the domain)."""
    dps, dets = _rows(conn, rows.domain_uuid)
    out = defaults.compare(defaults.normalize(dps, dets, rows.domain_uuid, rows.domain_name), contract)
    if not out and ({str(d["dialplan_uuid"]) for d in dps} != {d["dialplan_uuid"] for d in rows.dialplans} or len(dets) != len(rows.details)):
        out.append("the dial plans are not under PhotonVox's ids")
    return out


def added_before(conn: Connection, rows: defaults.Rows) -> int:
    """How many of the contract's dial plans the domain holds under PhotonVox's ids (all of them: this command added it before; a publish
    since may have switched features on or off, which is the document's business)."""
    return conn.execute(text("select count(*) from v_dialplans where domain_uuid = :d and dialplan_uuid = any(cast(:ids as uuid[]))"),
                        {"d": rows.domain_uuid, "ids": [d["dialplan_uuid"] for d in rows.dialplans]}).scalar()


# ---- writing ----

def _insert(conn: Connection, table: str, rows: Sequence[Mapping[str, Any]]) -> None:
    if rows:
        cols = list(rows[0])
        conn.execute(text(f"insert into {table} ({', '.join(cols)}, insert_date) values ({', '.join(':' + c for c in cols)}, now())"), list(rows))


def _claim(conn: Connection, domain_uuid: str, domain_name: str) -> None:
    """On an engine whose write role is held to its own domains (engine/live/gate-rw-scope.sql), the new domain is listed as one PhotonVox
    made before any row of it is written; Postgres refuses the list entry for a domain that already exists."""
    if not conn.execute(text("select to_regclass('photonvox_managed_domain') is not null")).scalar():
        return
    kind = conn.execute(text("select kind from photonvox_managed_domain where domain_uuid = :d"), {"d": domain_uuid}).scalar()
    if kind is None:
        conn.execute(text("insert into photonvox_managed_domain (domain_uuid, note, kind) values (:d, :n, 'created')"),
                     {"d": domain_uuid, "n": f"added by PhotonVox: {domain_name}"[:200]})
    elif kind != "created":
        raise _Rollback(f"the domain is listed as {kind} on this engine, not as one PhotonVox adds")


def _write(eng: Engine, rows: defaults.Rows, contract: Mapping[str, Any], report: Report, exists: bool) -> Fingerprints:
    """Step 4: the domain and its rows in one repeatable-read transaction, guarded; returns the other domains' fingerprints it started from."""
    try:
        with eng.connect().execution_options(isolation_level="REPEATABLE READ") as conn, conn.begin():
            before, unread = fingerprint(conn, rows.domain_uuid)
            if set(unread) & set(WRITTEN):
                raise _Rollback(f"this login cannot read {', '.join(sorted(set(unread) & set(WRITTEN)))}, so the guard cannot see them")
            if not exists:
                _claim(conn, rows.domain_uuid, rows.domain_name)
                conn.execute(text("insert into v_domains (domain_uuid, domain_name, domain_enabled, domain_description, insert_date) "
                                  "values (:d, :n, true, 'PhotonVox', now())"), {"d": rows.domain_uuid, "n": rows.domain_name})
            _insert(conn, "v_dialplans", rows.dialplans)
            _insert(conn, "v_dialplan_details", rows.details)
            after, _ = fingerprint(conn, rows.domain_uuid)
            changed = differences(before, after)
            if changed:
                report.changed = changed
                raise _Rollback(f"writing it would have changed {len(changed)} other row group(s)")
            wrong = matches(conn, rows, contract)
            if wrong:
                raise _Rollback("read back, its rows are not the contract's: " + "; ".join(wrong[:5]))
    except _Rollback as e:
        raise Refused(report, f"rolled back, nothing written: {e}") from None
    except Exception as e:  # noqa: BLE001 - the engine refused (a grant, a constraint): rolled back
        raise Refused(report, f"rolled back, nothing written: the engine refused the write ({type(e).__name__})") from None
    report.step("written", dialplans=len(rows.dialplans), details=len(rows.details), unread=unread)
    return before


def undo(eng: Engine, agent: Any, rows: defaults.Rows, before: Fingerprints, report: Report, keep_domain: bool = False,
         label: str = "undone") -> None:
    """Take the domain off again: its contract rows (by their ids, in its domain) and its row, in one transaction; then its agent forgets
    it. Refuses (Stuck) if the domain has any other row by now, which a person must look at first. A domain row that was there before
    (`keep_domain`: an empty one this command filled) stays; so does the row where the login may not delete domains (staging's adapter
    role): either is filled again on the next try."""
    try:
        with eng.begin() as conn:
            others = sum(conn.execute(text(f"select count(*) from {t} where domain_uuid = :d"), {"d": rows.domain_uuid}).scalar()
                         for t in WRITABLE if t not in WRITTEN)
            extra = conn.execute(text("select count(*) from v_dialplans where domain_uuid = :d and not (dialplan_uuid = any(cast(:ids as uuid[])))"),
                                 {"d": rows.domain_uuid, "ids": [d["dialplan_uuid"] for d in rows.dialplans]}).scalar()
            if others or extra:
                raise RuntimeError(f"the domain holds {others + extra} row(s) PhotonVox did not add with it")
            conn.execute(text("delete from v_dialplan_details where domain_uuid = :d and dialplan_detail_uuid = any(cast(:ids as uuid[]))"),
                         {"d": rows.domain_uuid, "ids": [d["dialplan_detail_uuid"] for d in rows.details]})
            conn.execute(text("delete from v_dialplans where domain_uuid = :d and dialplan_uuid = any(cast(:ids as uuid[]))"),
                         {"d": rows.domain_uuid, "ids": [d["dialplan_uuid"] for d in rows.dialplans]})
            kept = keep_domain
            if not keep_domain:
                try:
                    with conn.begin_nested():
                        conn.execute(text("delete from v_domains where domain_uuid = :d and domain_name = :n"),
                                     {"d": rows.domain_uuid, "n": rows.domain_name})
                except DBAPIError:
                    kept = True
    except Exception as e:  # noqa: BLE001 - a person must look: the rows are still there
        report.step("undo failed", error=f"{type(e).__name__}: {e}"[:300])
        raise Stuck(report, "the domain was written and its rows could not be deleted again: look at what else the domain holds (the "
                            "report), then remove-domain; the backup is the last resort (docs/DEPLOY.md, \"Adding a domain\")") from None
    try:                    # the rows are gone (committed): what follows only tells the agent and measures
        agent.domain_remove(rows.domain_name)
    except Exception as e:  # noqa: BLE001
        report.step("agent not told", error=type(e).__name__, domain=rows.domain_name)
    with eng.connect() as conn:
        after, _ = fingerprint(conn, rows.domain_uuid)
    report.step(label, domain_row_kept=kept, still_changed=len(differences(before, after)))


def _allowed(agent: Any, report: Report, contract_for: Callable[[Optional[str]], Dict[str, Any]], needs: Sequence[str] = NEEDS,
             what: str = "adding domains") -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """The engine's agent status and the contract for its FusionPBX, or Refused: an agent that does not answer, does not allow `what` (its
    operations lack one of `needs`), or reports a version without a reviewed contract."""
    try:
        status = agent.status()
    except Exception as e:  # noqa: BLE001
        raise Refused(report, f"the engine's vox-agent did not answer ({type(e).__name__})") from None
    missing = [op for op in needs if op not in (status.get("operations") or [])]
    if missing:
        raise Refused(report, f"this engine's vox-agent does not allow {what} (its VOX_AGENT_OPERATIONS lacks {', '.join(missing)})")
    try:
        return status, contract_for(status.get("fusionpbx"))
    except defaults.ContractError as e:
        raise Refused(report, str(e)) from None


def remove(eng: Engine, agent: Any, domain_uuid: str, domain_name: str,
           contract_for: Callable[[Optional[str]], Dict[str, Any]] = defaults.contract_for) -> Report:
    """A domain `add` added, taken off its engine again (a demo's rollback: docs/DEPLOY.md), only while it holds nothing but the contract's
    rows: a phone system published there is taken off first. Outcome "removed" or "not there"; Refused, or Stuck when it fails half-way."""
    report = Report(domain_uuid, domain_name)
    _status, contract = _allowed(agent, report, contract_for)
    rows = defaults.build(defaults.wanted(contract), domain_uuid, domain_name)
    # Every standard dial plan under PhotonVox's ids is taken off, the EXCLUDED ones too: a domain added before they were left out has them.
    full = defaults.build(contract, domain_uuid, domain_name, pin=lambda: "")
    with eng.connect() as conn:
        try:
            now = state(conn, domain_uuid, domain_name)
        except ValueError as e:
            raise Refused(report, str(e)) from None
        if now == "missing":
            report.outcome = "not there"
            return report
        if added_before(conn, rows) != len(rows.dialplans):
            raise Refused(report, "this domain was not added by PhotonVox's add-domain: it is never removed this way")
        held = sum(conn.execute(text(f"select count(*) from {t} where domain_uuid = :d"), {"d": domain_uuid}).scalar()
                   for t in WRITABLE if t not in WRITTEN)
        held += conn.execute(text("select count(*) from v_dialplans where domain_uuid = :d and not (dialplan_uuid = any(cast(:ids as uuid[])))"),
                             {"d": domain_uuid, "ids": [d["dialplan_uuid"] for d in full.dialplans]}).scalar()
        if held:
            raise Refused(report, f"the domain still holds {held} row(s) of a phone system: take it off first (nothing removed)")
        before, _ = fingerprint(conn, domain_uuid)
    undo(eng, agent, full, before, report, label="removed")
    report.outcome = "removed"
    report.reason = _agent_note(report).lstrip("; ")
    return report


def _agent_note(report: Report) -> str:
    if any(st["step"] == "agent not told" for st in report.steps):
        return (f"; the rows are deleted, but vox-agent was not told: it still lists {report.domain_name} among the domains whose cache "
                "it may clear (harmless; its domain/remove takes it off)")
    return ""


def add(eng: Engine, agent: Any, domain_uuid: str, domain_name: str,
        contract_for: Callable[[Optional[str]], Dict[str, Any]] = defaults.contract_for) -> Report:
    """Add the domain, guarded, as the module says. Returns the report (outcome "created" or "already added"); raises Refused, Undone or
    Stuck, each carrying the report."""
    report = Report(domain_uuid, domain_name)
    status, contract = _allowed(agent, report, contract_for)
    contract = defaults.wanted(contract)                # never the EXCLUDED dial plans (listen-in and the like: app/engine/defaults.py)
    rows = defaults.build(contract, domain_uuid, domain_name)
    report.step("allowed", fusionpbx=contract["fusionpbx"], agent=status.get("agent"))
    with eng.connect() as conn:
        try:
            now = state(conn, domain_uuid, domain_name)
        except ValueError as e:
            raise Refused(report, str(e)) from None
        if now == "present":
            have = added_before(conn, rows)
            if have != len(rows.dialplans):
                raise Refused(report, f"the domain is already on the engine, not as this command adds it ({have} of the "
                                      f"{len(rows.dialplans)} standard dial plans under PhotonVox's ids): nothing done")
    if now == "present":
        try:
            agent.domain_add(domain_name)
        except Exception as e:  # noqa: BLE001
            raise Refused(report, f"the domain is on the engine; telling its vox-agent failed ({type(e).__name__}): run it again") from None
        report.outcome = "already added"
        report.step("already added")
        return report
    try:
        report.backup = agent.backup(f"pre-add-{domain_name}"[:80])
    except Exception as e:  # noqa: BLE001
        raise Refused(report, f"the backup failed ({type(e).__name__}): nothing was written") from None
    report.step("backup", file=report.backup.get("file"), bytes=report.backup.get("bytes"))
    before = _write(eng, rows, contract, report, exists=now == "empty")
    try:
        agent.domain_add(domain_name)
        report.step("agent told")
        with eng.connect() as conn:
            later, _ = fingerprint(conn, domain_uuid)
        report.changed = differences(before, later)
    except Exception as e:  # noqa: BLE001
        report.step("after the write", error=type(e).__name__)
        undo(eng, agent, rows, before, report, keep_domain=now == "empty")
        raise Undone(report, f"undone: the step after the write failed ({type(e).__name__})" + _agent_note(report)) from None
    if report.changed:
        undo(eng, agent, rows, before, report, keep_domain=now == "empty")
        raise Undone(report, f"undone: {len(report.changed)} other row group(s) changed while the domain was added (not by this write, "
                             "which was checked: by the engine or a person meanwhile); look, then run it again" + _agent_note(report))
    report.outcome = "created"
    return report
