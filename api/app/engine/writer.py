"""The FusionPBX adapter's writer: applies a build (app/engine/fusionpbx.py) to an engine's database, in the caller's transaction.

- **Writes** each row on its id (an update when this domain has it, else an insert), changing only PhotonVox's columns, so what FusionPBX or a phone user set elsewhere on the same row (call
  forwarding by feature code, do-not-disturb) survives a republish. **A row already as built is not written at all** (not even its
  update date), so publishing an unchanged phone system, or adopting a hand-built one (decision 32), changes nothing on the engine.
  FusionPBX's own bookkeeping columns (dates, users) are never written.
- **Removes** what the previous publish wrote and this one does not (the previous manifest), children first.
- **Scoped:** every statement names the phone system's `domain_uuid`; a row of another domain is never read, changed or removed. And
  since FusionPBX picks dial plans by context and by number, not by domain: a dial plan is written only in the domain's own context, the
  public one or its own conference-transfer context (never `global` or `${domain_name}`, which run in every domain's calls); a detail, a
  menu option, a group member or a number only under a parent of the same domain (`_scoped`). The database holds the write role to the
  same rules (engine/live/gate-rw-scope.sql).
- **Secrets:** a SIP password or voicemail PIN is generated only when its row is new; an existing one is kept. New ones are returned once so
  PhotonVox can keep its encrypted copy; they are never logged.
- Returns the cache entries vox-agent must delete (this build's, and those of removed objects).

Gateways and the providers list are the instance's, not a phone system's: app/engine/upstreams.py.
"""
from __future__ import annotations

import json
import secrets as _secrets
import string
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence

from sqlalchemy import text
from sqlalchemy.engine import Connection
from sqlalchemy.exc import IntegrityError

from app.engine.compare import norm
from app.engine.fusionpbx import AUDIT, KEYS, TABLES, Build, Secret

JSON_COLUMNS = {("v_destinations", "destination_actions")}


def new_secret(kind: str) -> str:
    """SIP passwords: 24 random letters and digits (ARCHITECTURE §15). Voicemail PINs: 4 random digits (Connor, 2026-11-13)."""
    if kind == "pin":
        return "".join(_secrets.choice(string.digits) for _ in range(4))
    return "".join(_secrets.choice(string.ascii_letters + string.digits) for _ in range(24))


@dataclass
class Result:
    manifest: List[Dict[str, str]]
    inserted: int = 0
    updated: int = 0
    unchanged: int = 0
    removed: int = 0
    new_secrets: Dict[str, str] = field(default_factory=dict)      # "extension:1001" / "voicemail:1001" -> value (only rows created now)
    cache: List[str] = field(default_factory=list)


def write(conn: Connection, b: Build, domain_uuid: str, previous: Sequence[Mapping[str, Any]] = (),
          generate: Callable[[str], str] = new_secret) -> Result:
    for table in TABLES:
        for r in b.rows[table]:
            if r["domain_uuid"] != domain_uuid:          # the builder guarantees it; checked again before anything is written
                raise ValueError(f"{table} row {r[KEYS[table]]} is not in domain {domain_uuid}")
    _scoped(conn, b, domain_uuid)
    tens = [r["destination_number"][-10:] for r in b.rows["v_destinations"]]
    if tens:     # a number another phone system on this engine already answers is never taken over (review C2), in any stored form
        taken = conn.execute(text("select destination_number from v_destinations where domain_uuid <> :d and "
                                  "right(regexp_replace(coalesce(destination_prefix, '') || destination_number, '[^0-9]', '', 'g'), 10) = any(:t)"),
                             {"d": domain_uuid, "t": tens}).scalars().all()
        if taken:
            raise ValueError(f"number {taken[0]} is already answered by another phone system on this engine")
    res = Result(manifest=b.manifest())
    current = {(m["table"], m["uuid"]) for m in res.manifest}
    gone = [m for m in previous if (m["table"], m["uuid"]) not in current]
    res.cache = sorted(set(b.cache) | set(_cache_of(conn, gone, domain_uuid)))

    for m in sorted(gone, key=lambda m: -TABLES.index(m["table"])):
        res.removed += conn.execute(text(f"delete from {m['table']} where {KEYS[m['table']]} = :u and domain_uuid = :d"),
                                    {"u": m["uuid"], "d": domain_uuid}).rowcount

    for table in TABLES:
        have = _existing(conn, table, b.rows[table], domain_uuid)
        for r in b.rows[table]:
            h = have.get(r[KEYS[table]])
            back = b.conditional.get((table, r[KEYS[table]]))
            if back:
                # A call-handling column put back to what it was is written only where the engine still holds what PhotonVox wrote there: a value
                # someone set by hand in between is theirs, and is left alone.
                r = {c: v for c, v in r.items() if c not in back or (h is not None and norm(h.get(c)) == norm(back[c]))}
            if h is not None and _same(h, r):
                res.unchanged += 1
                continue
            inserted, values = _write_row(conn, table, r, domain_uuid, h is not None, generate)
            res.cache = sorted(set(res.cache) | set(b.row_cache.get((table, r[KEYS[table]]), [])))   # a row put back alone: its cache too
            if inserted:
                res.inserted += 1
                res.new_secrets.update(values)
            else:
                res.updated += 1

    for app_uuid, enabled in sorted(b.features.items()):
        conn.execute(text("update v_dialplans set dialplan_enabled = :e, update_date = now() where domain_uuid = :d and app_uuid = :a "
                          "and dialplan_enabled is distinct from :e"), {"e": enabled, "d": domain_uuid, "a": app_uuid})
    return res


PARENTS = {"v_dialplan_details": ("dialplan_uuid", "v_dialplans"), "v_ivr_menu_options": ("ivr_menu_uuid", "v_ivr_menus"),
           "v_ring_group_destinations": ("ring_group_uuid", "v_ring_groups"), "v_destinations": ("dialplan_uuid", "v_dialplans")}


def _scoped(conn: Connection, b: Build, domain_uuid: str) -> None:
    """Every dial plan in a context of this domain only, and every child under a parent of this domain (in the build, or already on the
    engine in this domain): ValueError before anything is written otherwise. An empty build (a phone system taken off) writes nothing."""
    if not any(b.rows[t] for t in TABLES):
        return
    name = conn.execute(text("select domain_name from v_domains where domain_uuid = :d"), {"d": domain_uuid}).scalar()
    if name is None:
        raise ValueError(f"domain {domain_uuid} is not on the engine")
    allowed = {name, "public", f"conf-xfer@{name}"}
    for r in b.rows["v_dialplans"]:
        if r.get("dialplan_context") not in allowed:
            raise ValueError(f"v_dialplans row {r['dialplan_uuid']} is in context {r.get('dialplan_context')!r}, which is not this domain's")
    for table, (col, parent) in PARENTS.items():
        want = {str(r[col]) for r in b.rows[table] if r.get(col)}
        missing = want - {str(r[KEYS[parent]]) for r in b.rows[parent]}
        if missing:
            have = {str(x) for x in conn.execute(text(f"select {KEYS[parent]} from {parent} where {KEYS[parent]} = any(cast(:ids as uuid[])) "
                                                     "and domain_uuid = :d"), {"ids": sorted(missing), "d": domain_uuid}).scalars()}
            if missing - have:
                raise ValueError(f"a {table} row names {parent} {sorted(missing - have)[0]}, which is not this domain's")


def _existing(conn: Connection, table: str, rows: Sequence[Mapping[str, Any]], domain_uuid: str) -> Dict[str, Mapping[str, Any]]:
    """The rows of this domain already on the engine, by id, with every column PhotonVox writes (never a secret)."""
    if not rows:
        return {}
    key = KEYS[table]
    cols = sorted({c for r in rows for c, v in r.items() if c not in AUDIT and not isinstance(v, Secret)} | {key})
    return {str(h[key]): h for h in conn.execute(text(f"select {', '.join(cols)} from {table} where {key} = any(cast(:ids as uuid[])) "
                                                    "and domain_uuid = :d"), {"ids": [r[key] for r in rows], "d": domain_uuid}).mappings()}


def _same(have: Mapping[str, Any], r: Mapping[str, Any]) -> bool:
    return all(norm(have.get(c)) == norm(v) for c, v in r.items() if c not in AUDIT and not isinstance(v, Secret))


def _write_row(conn: Connection, table: str, r: Mapping[str, Any], domain_uuid: str, exists: bool, generate: Callable[[str], str]):
    """An existing row of this domain is updated (never its secrets); a new one is inserted, with new secrets. Plain statements: the write
    role reads no column it does not need (no RETURNING), and an id that exists in another domain makes the insert fail, never touch it."""
    key = KEYS[table]
    r = {c: v for c, v in r.items() if c not in AUDIT}          # FusionPBX's bookkeeping: insert_date / update_date are set below
    secret_cols = {c for c, v in r.items() if isinstance(v, Secret)}
    params: Dict[str, Any] = {"domain_uuid": domain_uuid}
    for c, v in r.items():
        params[c] = generate(str(v)) if c in secret_cols else (json.dumps(v) if (table, c) in JSON_COLUMNS else v)
    val = lambda c: f"cast(:{c} as json)" if (table, c) in JSON_COLUMNS else f":{c}"       # noqa: E731
    if exists:
        sets = [f"{c} = {val(c)}" for c in r if c not in secret_cols and c != key] + ["update_date = now()"]
        done = conn.execute(text(f"update {table} set {', '.join(sets)} where {key} = :{key} and domain_uuid = :domain_uuid"), params).rowcount
        if done != 1:
            raise ValueError(f"{table} row {r[key]} changed under the publish")
        return False, {}
    try:
        with conn.begin_nested():
            conn.execute(text(f"insert into {table} ({', '.join(r)}, insert_date) values ({', '.join(val(c) for c in r)}, now())"), params)
    except IntegrityError as e:     # the id is another domain's: never touched
        raise ValueError(f"{table} row {r[key]} belongs to another domain") from e
    return True, ({_label(table, r): params[c] for c in secret_cols} if secret_cols else {})


def _label(table: str, r: Mapping[str, Any]) -> str:
    if table == "v_extensions":
        return f"extension:{r['extension']}"
    return f"voicemail:{r['voicemail_id']}"         # the only other table with a secret


def _cache_of(conn: Connection, gone: Sequence[Mapping[str, str]], domain_uuid: str) -> List[str]:
    """Cache entries of objects about to be removed: their directory entry or their public number entries."""
    keys: List[str] = []
    ids = {t: [m["uuid"] for m in gone if m["table"] == t] for t in ("v_extensions", "v_destinations")}
    if ids["v_extensions"]:
        rows = conn.execute(text("select extension, user_context from v_extensions where extension_uuid = any(cast(:u as uuid[])) "
                                 "and domain_uuid = :d"), {"u": ids["v_extensions"], "d": domain_uuid}).all()
        keys += [f"directory.{x.extension}@{x.user_context}" for x in rows]
    if ids["v_destinations"]:
        rows = conn.execute(text("select destination_prefix, destination_number from v_destinations where "
                                 "destination_uuid = any(cast(:u as uuid[])) and domain_uuid = :d"),
                            {"u": ids["v_destinations"], "d": domain_uuid}).all()
        for x in rows:
            prefix: Optional[str] = x.destination_prefix or ""
            keys += [f"dialplan.public.+{prefix}{x.destination_number}", f"dialplan.public.{prefix}{x.destination_number}",
                     f"dialplan.public.{x.destination_number}"]
    return keys
