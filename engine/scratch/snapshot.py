#!/usr/bin/env python3
"""What changed on a FusionPBX engine, row by row and file by file. Runs INSIDE a scratch engine (engine/scratch/), as root, with Python's
standard library only (scratch.sh x <name> python3 - save <snap> < engine/scratch/snapshot.py).

    snapshot.py save <name>              every table of the fusionpbx database by primary key, and every file under FusionPBX's and FreeSWITCH's
                                         folders (sha256, owner, mode), to /root/snap/<name>.json
    snapshot.py diff <a> <b> [<domain>]  JSON on standard output: per table, the rows added, removed and changed (changed: the columns that
                                         differ), each row tagged with its domain (its domain_uuid, or "global" for none); the files added,
                                         removed and changed. With <domain> (a domain_uuid), rows are split into "that domain" and "others".

Scratch engines hold test data only. Columns that hold secrets are shown as "(secret, N chars)" in any output.
"""
from __future__ import annotations

import grp
import hashlib
import json
import os
import pwd
import stat
import subprocess
import sys

DIR = "/root/snap"
SECRET = ("password", "api_key", "salt", "token", "secret", "_pin")
FOLDERS = ("/etc/freeswitch", "/usr/share/freeswitch/scripts", "/var/lib/freeswitch", "/var/cache/fusionpbx", "/etc/fusionpbx",
           "/usr/share/fusionpbx", "/var/www/fusionpbx", "/etc/systemd/system", "/usr/lib/systemd/system", "/etc/nginx", "/etc/cron.d")
SKIP_FILES = ("/var/lib/freeswitch/db/",)      # FreeSWITCH's own running state (sqlite), not configuration


def psql(sql: str) -> str:
    out = subprocess.run(["runuser", "-u", "postgres", "--", "psql", "-d", "fusionpbx", "-qtAX", "-c", sql], check=True, capture_output=True,
                         text=True, cwd="/")
    return out.stdout.strip()


def tables():
    rows = psql("select t.table_name, coalesce((select string_agg(k.column_name, ',' order by k.ordinal_position) "
                "from information_schema.table_constraints c join information_schema.key_column_usage k on k.constraint_name = c.constraint_name "
                "and k.table_name = c.table_name and k.table_schema = c.table_schema where c.table_name = t.table_name and c.table_schema = 'public' "
                "and c.constraint_type = 'PRIMARY KEY'), ''), exists (select 1 from information_schema.columns c2 where c2.table_name = t.table_name "
                "and c2.table_schema = 'public' and c2.column_name = 'domain_uuid') from information_schema.tables t "
                "where t.table_schema = 'public' and t.table_type = 'BASE TABLE' order by 1")
    return [(r.split("|")[0], r.split("|")[1], r.split("|")[2] == "t") for r in rows.splitlines()]


def files():
    out = {}
    for top in FOLDERS:
        for root, dirs, names in os.walk(top):
            if root.startswith(SKIP_FILES) or root + "/" in SKIP_FILES:
                continue
            for n in dirs + names:
                p = os.path.join(root, n)
                try:
                    st = os.lstat(p)
                except FileNotFoundError:
                    continue
                kind = "dir" if stat.S_ISDIR(st.st_mode) else "link" if stat.S_ISLNK(st.st_mode) else "file"
                h = ""
                if kind == "file":
                    with open(p, "rb") as f:
                        h = hashlib.sha256(f.read()).hexdigest()
                elif kind == "link":
                    h = os.readlink(p)
                try:
                    owner = f"{pwd.getpwuid(st.st_uid).pw_name}:{grp.getgrgid(st.st_gid).gr_name}"
                except KeyError:
                    owner = f"{st.st_uid}:{st.st_gid}"
                out[p] = {"kind": kind, "hash": h, "owner": owner, "mode": oct(st.st_mode & 0o7777)}
    return out


def save(name: str) -> None:
    snap = {"tables": {}, "files": files()}
    for table, pk, has_domain in tables():
        data = json.loads(psql(f"select coalesce(json_agg(t), '[]') from {table} t") or "[]")
        keys = pk.split(",") if pk else None
        snap["tables"][table] = {"has_domain": has_domain,
                                 "rows": {("|".join(str(r[k]) for k in keys) if keys else json.dumps(r, sort_keys=True)): r for r in data}}
    os.makedirs(DIR, mode=0o700, exist_ok=True)
    with open(f"{DIR}/{name}.json", "w") as f:
        json.dump(snap, f)
    print(f"saved {name}: {sum(len(v['rows']) for v in snap['tables'].values())} rows in {len(snap['tables'])} tables, {len(snap['files'])} files")


def shown(row: dict) -> dict:
    return {c: (f"(secret, {len(str(v))} chars)" if v is not None and any(s in c for s in SECRET) else v) for c, v in row.items()}


def diff(a: str, b: str, domain: str = "") -> dict:
    A, B = (json.load(open(f"{DIR}/{n}.json")) for n in (a, b))
    out = {"tables": {}, "files": {"added": [], "removed": [], "changed": []}}
    for table in sorted(set(A["tables"]) | set(B["tables"])):
        old = A["tables"].get(table, {}).get("rows", {})
        new = B["tables"].get(table, {}).get("rows", {})
        res = {"added": [], "removed": [], "changed": []}
        for k in new:
            if k not in old:
                res["added"].append({"key": k, "domain": new[k].get("domain_uuid") or "global", "row": shown(new[k])})
            elif new[k] != old[k]:
                cols = {c: [shown(old[k]).get(c), shown(new[k])[c]] for c in new[k] if new[k][c] != old[k].get(c)}
                res["changed"].append({"key": k, "domain": new[k].get("domain_uuid") or "global", "columns": cols})
        for k in old:
            if k not in new:
                res["removed"].append({"key": k, "domain": old[k].get("domain_uuid") or "global", "row": shown(old[k])})
        if any(res.values()):
            out["tables"][table] = res
    fa, fb = A["files"], B["files"]
    out["files"]["added"] = [{"path": p, **fb[p]} for p in sorted(set(fb) - set(fa))]
    out["files"]["removed"] = [{"path": p, **fa[p]} for p in sorted(set(fa) - set(fb))]
    out["files"]["changed"] = [{"path": p, "was": fa[p], "now": fb[p]} for p in sorted(set(fa) & set(fb)) if fa[p] != fb[p]]
    out["summary"] = {t: {kind: _split(v[kind], domain) for kind in ("added", "removed", "changed") if v[kind]} for t, v in out["tables"].items()}
    out["summary_files"] = {k: len(v) for k, v in out["files"].items()}
    return out


def _split(items: list, domain: str) -> dict:
    counts: dict = {}
    for i in items:
        who = ("this domain" if i["domain"] == domain else "global" if i["domain"] == "global" else "other domains") if domain else i["domain"]
        counts[who] = counts.get(who, 0) + 1
    return counts


if __name__ == "__main__":
    if sys.argv[1] == "save":
        save(sys.argv[2])
    else:
        json.dump(diff(sys.argv[2], sys.argv[3], sys.argv[4] if len(sys.argv) > 4 else ""), sys.stdout, indent=1, default=str)
