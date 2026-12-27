"""Bulk import of users (ARCHITECTURE §3: "one paste"): the rows of the web app's people table (or pasted from a spreadsheet), checked one by one
before anything changes. Columns, in this order or named by a header row: name, extension, email, direct number, site. A blank extension is given
the next free one from 100; a blank site is the default the integrator chose. The table checks the same rules while a person types
(web/src/lib/people.ts); this is the judge, and the only one: the People file of a customer who comes from another provider goes through it too
(app/moveover/check.py), with the same headings, rules and words."""
from __future__ import annotations

import csv
import io
import re
from collections import Counter
from typing import AbstractSet, Any, Dict, List, Mapping, Optional, Tuple

from app.document.model import E164, GROUP_HOLDS, SYSTEM_HOLDS
from app.document.names import expands
from app.document.validate import RESERVED

COLUMNS = ("name", "extension", "email", "direct_number", "site")
# What people write above each column. The table (web/src/lib/people.ts HEADERS) knows every one of them too: contract/people/headings.json holds both to it.
HEADINGS: Dict[str, Tuple[str, ...]] = {
    "name": ("name", "full name", "display name", "person", "employee"),
    "extension": ("extension", "ext", "extn", "extension number"),
    "email": ("email", "email address", "mail", "work email"),
    "direct_number": ("direct number", "direct", "did", "number", "direct line", "direct dial"),
    "site": ("site", "location"),
}


def heading(cell: str) -> str:
    """A heading as headings are compared: "E-Mail Address" is emailaddress."""
    return re.sub(r"[^a-z0-9]", "", cell.lower())


ALIASES = {heading(h): column for column, words in HEADINGS.items() for h in words}
EMAIL = re.compile(r"^[^@\s<>\"'%,;]+@[^@\s<>\"'%,;]+\.[^@\s<>\"'%,;]+$")     # as the document's (app/document/model.py)
NAME_OK = re.compile(r"^[^<>%\x00-\x1f\x7f]{1,100}$")


def _number(raw: str) -> str:
    digits = re.sub(r"\D", "", raw)
    if len(digits) == 10:
        digits = "1" + digits
    return "+" + digits if digits else ""


def _slug(name: str, taken: set) -> str:
    base = "u-" + (re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:30] or "user")
    key, i = base, 2
    while key in taken:
        key, i = f"{base}-{i}", i + 1
    taken.add(key)
    return key


def name_problem(name: str) -> str:
    """Why this can't be the name of a person, a shared mailbox or a paging group; empty when it can."""
    if not name:
        return "no name"
    if not NAME_OK.fullmatch(name):
        return "the name has characters that cannot be used (<, >, %) or is over 100 characters"
    return "the name has “${” or “&#” in it, which the phone system would read as a command" if expands(name) else ""


def direct_taken(number: str, whose: str) -> str:
    return f"{number} is already {whose}’s direct number"


def holders(document: Mapping[str, Any]) -> Dict[str, str]:
    """Who or what has each extension: one is one person's, door station's or paging group's (app/document/validate.py)."""
    out = {x["extension"]: f"the {what} “{x.get('name') or key}”" for part, what in (("doors", "door station"), ("pages", "paging group"))
           for key, x in document.get(part, {}).items()}
    return {**out, **{u["extension"]: u.get("name") or key for key, u in document.get("users", {}).items()}}


def _next_free(taken: AbstractSet[str], prefix: Optional[str]) -> str:
    """The next free extension from 100, past the service codes, the codes that start 0 or 9 and the site's own outside-line digit."""
    return next(n for n in map(str, range(100, 90000)) if n not in taken and n not in RESERVED and n[0] != "9" and not (prefix and n.startswith(prefix)))


def preview(text: str, document: Mapping[str, Any], default_site: str, sites: Mapping[str, str], porting: AbstractSet[str] = frozenset()) -> List[Dict[str, Any]]:
    """Each row as it would be imported, with its problems in words (`problems`) and by the column each belongs to (`errors`, for the table to show
    it beside its field). `sites`: site id -> name, for rows that name their site. `porting`: the organization's numbers that are still with the old provider
    (docs/PORTING.md): one can be somebody's direct number, but their calls go on showing the site's."""
    sample = text.strip()
    if not sample:
        return []
    dialect = "excel-tab" if "\t" in sample.splitlines()[0] else "excel"
    rows = [r for r in csv.reader(io.StringIO(sample), dialect=dialect) if any(c.strip() for c in r)]
    header = [ALIASES.get(heading(c), "") for c in rows[0]]
    if "name" in header:
        cols, rows = header, rows[1:]
    else:
        cols = list(COLUMNS)
    by_name = {n.lower(): i for i, n in sites.items()}
    called = Counter(n.lower() for n in sites.values())
    users = document.get("users", {})
    taken_ext = holders(document)
    taken_direct = {u["direct_number"]: u.get("name") or k for k, u in users.items() if u.get("direct_number")}
    held = set(document.get("numbers", {}))
    taken_ids = set(users) | set(document.get("boxes", {}))          # a call to a voicemail names a person or a shared mailbox by its key alone
    out = []
    for line, raw in enumerate(rows, start=2 if cols is header else 1):
        r = {c: (raw[i].strip() if i < len(raw) else "") for i, c in enumerate(cols) if c in COLUMNS}
        wrong: List[Tuple[str, str]] = []            # (column, what is wrong with it)
        bad_name = name_problem(r.get("name", ""))
        if bad_name:
            wrong.append(("name", bad_name))
        site = default_site
        if r.get("site") and r["site"] in sites:
            site = r["site"]
        elif r.get("site") and called[r["site"].lower()] > 1:
            site = ""                                                # never a guess: a person's site is where 911 sends help
            wrong.append(("site", f"{called[r['site'].lower()]} sites are called {r['site']!r}: give them different names in PhotonID"))
        elif r.get("site"):
            site = by_name.get(r["site"].lower(), "")
            if not site:
                wrong.append(("site", f"no site called {r['site']!r}"))
        prefix = (document.get("sites", {}).get(site) or {}).get("outside_prefix")
        ext = r.get("extension", "")
        if ext:
            if not re.fullmatch(r"^[1-8][0-9]{1,4}$", ext) or ext in RESERVED:
                wrong.append(("extension", f"{ext!r} cannot be an extension (2–5 digits, not starting 0 or 9, not a service code)"))
            elif prefix and ext.startswith(prefix):
                wrong.append(("extension", f"at this site {prefix} starts an outside call, so no extension may start with it"))
            elif ext in taken_ext:
                wrong.append(("extension", f"extension {ext} is taken: {taken_ext[ext]} has it"))
        else:
            ext = _next_free(taken_ext.keys(), prefix)
        taken_ext.setdefault(ext, r.get("name") or "another row")
        email = r.get("email", "")
        if email and (len(email) > 320 or not EMAIL.fullmatch(email)):
            wrong.append(("email", f"{email!r} is not an email address"))
        direct: Optional[str] = _number(r["direct_number"]) if r.get("direct_number") else None
        if direct and not re.fullmatch(E164, direct):
            wrong.append(("direct_number", f"{r['direct_number']!r} is not a North American number"))
        elif direct and direct not in held:
            wrong.append(("direct_number", f"{direct} is not one of the organization's numbers"))
        elif direct and direct in taken_direct:
            wrong.append(("direct_number", direct_taken(direct, taken_direct[direct])))
        user: Dict[str, Any] = {"name": r.get("name", ""), "site": site, "extension": ext}
        if email:
            user["email"] = email
        if direct:
            user["direct_number"], user["show"] = direct, "site" if direct in porting else "direct"
            taken_direct.setdefault(direct, r.get("name") or "another row")
        out.append({"line": line, "id": _slug(r.get("name", ""), taken_ids), "user": user,
                    "problems": [m for _, m in wrong], "errors": [{"field": f, "message": m} for f, m in wrong]})
    return out


def no_room(document: Mapping[str, Any], rows: List[Dict[str, Any]], group: Optional[str] = None) -> str:
    """Why these rows can't go in together though each one is right, in a sentence; empty when they can. No row is to blame, so it is none's error."""
    new = sum(1 for r in rows if not r["problems"])
    if len(document.get("users", {})) + new > SYSTEM_HOLDS:
        return f"A phone system holds {SYSTEM_HOLDS} people: this one has {len(document.get('users', {}))} already. Nothing was added."
    if not group:
        return ""
    there = document.get("groups", {}).get(group)
    if there is None:
        return f"There is no ring group “{group}” any more. Nothing was added. Choose another one, or no ring group."
    if len(there["members"]) + new > GROUP_HOLDS:
        return f"The ring group “{group}” holds {GROUP_HOLDS} people: it has {len(there['members'])} already. Nothing was added. Choose no ring group, or add fewer people."
    return ""


def apply(document: Mapping[str, Any], rows: List[Dict[str, Any]], group: Optional[str] = None) -> Dict[str, Any]:
    """The document with the rows' users added (only rows without problems), and, if named, added to that ring group."""
    d = dict(document)
    d["users"] = dict(d.get("users", {}))
    added = [r for r in rows if not r["problems"]]
    for r in added:
        d["users"][r["id"]] = r["user"]
    if group and group in d.get("groups", {}):
        d["groups"] = dict(d["groups"])
        g = dict(d["groups"][group])
        g["members"] = list(g["members"]) + [r["id"] for r in added if r["id"] not in g["members"]]
        d["groups"][group] = g
    return d
