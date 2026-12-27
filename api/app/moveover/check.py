"""What a list of a phone system would put into the draft, and everything that is wrong with it (docs/MOVE-OVER.md, "The spreadsheet"). Pure: the route
gathers the facts (`Facts`), this decides, and nothing is saved here. CRITICAL module (100% branch coverage): it writes 911 numbers and addresses into a draft.

- **It only adds.** What the draft has already stays as somebody left it: the same thing is counted as there already, a different one is kept and said. So
  the same files can be read again, above all on the day the numbers move: by then the numbers are Photon's, and what waited for them goes in. (That is the
  one thing it changes: a direct number a person had none of, and what a site's calls show while that is still its 911 number.)
- **One mistake is said once**, where it was made: a line that names a person, a number or a site whose own line is wrong is not wrong too.
- **A number that isn't Photon's yet never gets in**: not as a number, a person's direct number or what calls show, and least of all as a site's 911
  number. It is listed as waiting. If another organization has it, nothing says so: the sentence is the same.
- **One that is on its way to Photon** (docs/PORTING.md) gets in as a number that rings and as a direct number, since calls arrive from the first minute after the move. What calls
  show, and 911 above all, stays with a number that is here.
- **911 is checked first**: a site goes in only with a 911 number Photon holds for this organization, that rings somebody when a dispatcher calls back (never
  a voicemail box; a menu, or voicemail after hours, is said) and is no other site's, and with an address that is the one PhotonVox has, if it has one. A new
  address waits for Photon staff, like any other.
- **People** go through the people table's own importer (app/document/importer.py): its headings, its rules and its words, none of them written twice.
- What PhotonVox can't do is said as a `gap`, with what the draft gets instead; nothing is left out in silence."""
from __future__ import annotations

import copy
import csv
import io
import re
import unicodedata
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from typing import AbstractSet, Any, Callable, Dict, List, Mapping, Optional, Sequence, Set, Tuple

from pydantic import ValidationError

from app.document import importer
from app.document.model import DAYS, E164, GROUP_HOLDS, PhoneSystem
from app.document.validate import RESERVED
from app.moveover.files import Finding, Row, cell
from app.moveover.sources import Tables
from app.phones import rules

PARTS = ("sites", "hours", "numbers", "menus", "groups", "users", "boxes", "pages", "doors")
PAGE_HOLDS = 100              # phones a paging group speaks through at once (app/document/model.py Page)
EXTENSION = re.compile(r"[1-8][0-9]{1,4}")
OUTSIDE = re.compile(r"\+?[0-9()\s./-]{10,22}")
TARGET = re.compile(r"(extension|ext\.?|user|group|menu|voicemail|mailbox)\s+(\S.*)", re.I)
TIME = re.compile(r"([0-9]{1,2})(?::([0-9]{2}))?(?::00)?\s*(?:([ap])\.?\s?m\.?)?", re.I)
YES, NO = frozenset({"yes", "y", "x", "true"}), frozenset({"", "no", "n", "false"})
AT_ONCE = frozenset({"", "all at once", "simultaneous", "all"})
IN_TURN = frozenset({"one after another", "sequence", "linear", "in order"})
SHARED_OUT = frozenset({"round robin", "circular", "uniform", "longest idle", "most idle"})        # the other systems' ways to share calls out
NOBODY_PRESSES = frozenset({"no key", "timeout", "none"})
ENDS = frozenset({"hang up", "end the call", "nothing", ""})
NO_SITE = "No site is set up for phones yet: send the Sites file too."
NOT_YET = {         # what other systems' menus do and PhotonVox's can't, as somebody writes it
    "dial by extension": "Callers can't dial an extension from a menu yet", "dial by name": "Callers can't spell a name from a menu yet",
    "repeat": "A key can't repeat the menu yet", "replay": "A key can't repeat the menu yet",
    "previous menu": "A key can't go back to the menu before yet", "announcement": "A key can't play a message and come back yet",
    "hang up": "A key can't end the call yet",
}


@dataclass(frozen=True)
class Address:
    """One of a site's 911 addresses in PhotonVox: its key, what it says, that as `same_address` compares it, and where it stands with Photon staff."""
    key: str
    said: str
    same: str
    status: str


@dataclass(frozen=True)
class Facts:
    """What the route knows of this organization, and of no other."""
    sites: Mapping[str, str]                                    # site id -> name
    assigned: AbstractSet[str]                                  # the numbers Photon has given this organization
    addresses: Mapping[str, Sequence[Address]]                  # site id -> its 911 addresses
    same_address: Callable[[Mapping[str, str]], str]            # app/carrier/e911.address_hash: the same address, however it is typed
    porting: AbstractSet[str] = frozenset()                     # those of `assigned` that are still with the old provider (docs/PORTING.md): they ring, nothing shows them


@dataclass
class Review:
    document: Dict[str, Any]
    findings: List[Finding]
    counts: Dict[str, Dict[str, int]]                                  # table -> new | there | kept | waiting | out | listed -> how many
    waiting: List[Dict[str, Any]] = field(default_factory=list)        # numbers still with the other provider: {file, line, number, rings, person}
    phones: List[Dict[str, Any]] = field(default_factory=list)         # for the person who adds them: {file, line, mac, serial, model, extension, name, site, keep}
    new_addresses: List[Dict[str, Any]] = field(default_factory=list)  # {site, key, address}: they go to Photon staff when the draft is saved
    added: Dict[str, List[str]] = field(default_factory=dict)          # table -> what is new, by name: on the day the numbers move, anything but numbers is a surprise

    @property
    def right(self) -> bool:
        return all(f.level != "error" for f in self.findings)

    @property
    def new(self) -> int:
        return sum(c.get("new", 0) for c in self.counts.values())


def key_of(name: str) -> str:
    """A name as the document's key for it: "Front desk" is front-desk. Accents go; a name without a letter or digit of ours has none ("")."""
    plain = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", "-", plain).strip("-")[:40].strip("-")


def too(first: Row, again: Row) -> str:
    """Where a thing stands already, for a line that says it again."""
    return f"on line {first.line}{'' if first.file == again.file else ' of ' + first.file} too"


def sentence(words: str) -> str:
    return words[:1].upper() + words[1:] + "."


def shown(number: str) -> str:
    return f"{number[2:5]}-{number[5:8]}-{number[8:]}"


def time_of(raw: str) -> Optional[str]:
    """"8:00 AM", "8 am", "17:00" or Excel's "17:00:00" as HH:MM; None when it is no time."""
    m = TIME.fullmatch(raw)
    if not m:
        return None
    hour, minute, half = int(m[1]), int(m[2] or 0), (m[3] or "").lower()
    if minute > 59 or hour * 60 + minute > 24 * 60 or (half and not 1 <= hour <= 12):
        return None
    if half:
        hour = hour % 12 + (12 if half == "p" else 0)
    return f"{hour:02d}:{minute:02d}"


def days_of(raw: str) -> Optional[List[str]]:
    """"mon-fri", "Monday, Wednesday" or "every day" as the document's days; None when a word is no day."""
    if raw.lower() in ("every day", "daily"):
        return list(DAYS)
    out: List[str] = []
    for part in re.sub(r"\s*(?:-|–|\bto\b)\s*", "-", raw.lower()).replace(",", " ").split():
        ends = [next((i for i, d in enumerate(DAYS) if x.startswith(d)), -1) for x in part.split("-")]
        if -1 in ends or len(ends) > 2:
            return None
        first, last = ends[0], ends[-1]
        out += DAYS[first:last + 1] if first <= last else DAYS[first:] + DAYS[:last + 1]
    return out or None


class _Check:
    def __init__(self, tables: Tables, draft: Mapping[str, Any], facts: Facts) -> None:
        self.rows, self.facts = tables.rows, facts
        self.doc: Dict[str, Any] = copy.deepcopy(dict(draft))
        for part in PARTS:
            self.doc[part] = dict(self.doc.get(part) or {})
        self.findings: List[Finding] = list(tables.findings)
        self.unread = {(f.file, f.line, f.column) for f in tables.findings if f.column}          # a cell the file's reader refused already (a formula): empty here
        self.counts: Dict[str, Counter] = defaultdict(Counter)
        self.waiting: List[Dict[str, Any]] = []
        self.phones: List[Dict[str, Any]] = []
        self.new_addresses: List[Dict[str, Any]] = []
        self.added: Dict[str, List[str]] = defaultdict(list)
        self.called: Dict[str, List[str]] = defaultdict(list)            # a site's name -> its ids: two sites of one organization may share a name
        for sid, name in facts.sites.items():
            self.called[cell(name).casefold()].append(sid)
        self.site_rows: Dict[str, Row] = {}                              # the sites the Sites file brings: id -> its line
        self.listed: Dict[str, Row] = {}                                 # the numbers of the Numbers file: number -> its line
        self.direct: Dict[str, Tuple[Row, str]] = {}                     # direct numbers of the People file: number -> (its line, whose)
        self.owner: Dict[str, str] = {u["direct_number"]: k for k, u in self.doc["users"].items() if u.get("direct_number")}      # and as the draft has them
        self.by_extension: Dict[str, str] = {u["extension"]: k for k, u in self.doc["users"].items()}
        self.meant: Set[str] = {row["extension"] for row in self.rows["people"]}         # somebody's, even when that person's line is wrong
        self.known: Dict[str, Set[str]] = {}                             # what a call can go to by name: group | menu | voicemail -> keys

    def run(self) -> Review:
        self.find_sites()
        self.find_numbers()
        hours, boxes = self.named("hours", "hours"), self.named("mailboxes", "mailbox")
        groups, menus = self.named("groups", "group"), self.named("menus", "menu")
        self.hours_known = set(hours) | set(self.doc["hours"])
        ringing = {k for k, rows in groups.items() if rows[0]["kind"].casefold() in ("", "ring", "queue")}
        self.known = {"group": ringing | set(self.doc["groups"]), "menu": set(menus) | set(self.doc["menus"]), "voicemail": set(boxes) | set(self.doc["boxes"])}
        self.hours(hours)
        self.mailboxes(boxes)
        self.people()
        self.groups(groups)
        self.menus(menus)
        self.numbers()
        self.sites()
        self.phone_list()
        if all(f.level != "error" for f in self.findings):
            self.the_documents_own_word()
        order = {"error": 0, "gap": 1, "note": 2}
        found = sorted(set(self.findings), key=lambda f: (order[f.level], f.file, f.line, f.column, f.message))
        return Review(self.doc, found, {t: dict(c) for t, c in self.counts.items()}, self.waiting, self.phones, self.new_addresses, dict(self.added))

    def the_documents_own_word(self) -> None:
        """What this module let through and the document (app/document/model.py) doesn't take, too many people for one, is an error here, never a failed save."""
        try:
            PhoneSystem.model_validate(self.doc)
        except ValidationError as e:
            for err in e.errors()[:20]:
                where = ".".join(str(x) for x in err["loc"])
                self.findings.append(Finding("", 0, "", "error", f"A phone system holds {err['ctx']['max_length']} {where} at most: this would make it {err['ctx']['actual_length']}."
                                             if err["type"] == "too_long" else f"The draft can't hold this ({where}): {err['msg']}."))

    # ---- saying it, and putting it in ----

    def say(self, row: Row, column: str, message: str, level: str = "error") -> None:
        if (row.file, row.line, column) in self.unread:
            return
        self.findings.append(Finding(row.file, row.line, column, level, message))

    def right_since(self, start: int) -> bool:
        """No error was said since there were `start` findings."""
        return all(f.level != "error" for f in self.findings[start:])

    def new(self, table: str, name: str) -> None:
        self.counts[table]["new"] += 1
        self.added[table].append(name)

    def put(self, table: str, part: str, key: str, value: Dict[str, Any], row: Row, name: str) -> None:
        """Into the draft, unless it has this one already: then it stays as it is, and a difference is said."""
        old = self.doc[part].get(key)
        if old is None:
            self.doc[part][key] = value
            self.new(table, name)
        else:
            self.there(table, row, all(old.get(k) == v for k, v in value.items()))

    def there(self, table: str, row: Row, same: bool) -> None:
        self.counts[table]["there" if same else "kept"] += 1
        if not same:
            self.say(row, "", "The draft has this already, set up differently. It stays as it is in the draft.", "note")

    def yes(self, row: Row, column: str) -> bool:
        word = row[column].casefold()
        if word not in YES | NO:
            self.say(row, column, f"Write yes or no: “{row[column]}” is neither.")
        return word in YES

    # ---- names ----

    def label(self, row: Row, column: str) -> None:
        """A name the phones show or the engine reads, by the people table's rule."""
        problem = importer.name_problem(row[column])
        if problem:
            self.say(row, column, sentence(problem))

    def named(self, table: str, column: str) -> Dict[str, List[Row]]:
        """The table's lines by the key of the name in `column`. A line without a name, and two names that would be one, are said."""
        out: Dict[str, List[Row]] = {}
        for row in self.rows[table]:
            key = key_of(row[column])
            if not key:
                self.say(row, column, "There is no name here with a letter or a digit in it.")
                continue
            rows = out.setdefault(key, [])
            rows.append(row)
            if rows[0][column].casefold() != row[column].casefold():
                self.say(row, column, f"“{row[column]}” and “{rows[0][column]}” are too much alike. Give one of them another name.")
        return out

    def once(self, rows: List[Row], column: str) -> Row:
        for again in rows[1:]:
            self.say(again, column, f"“{again[column]}” is {too(rows[0], again)}.")
        return rows[0]

    def find_sites(self) -> None:
        """Which sites the Sites file brings, before the other tables name them."""
        for row in self.rows["sites"]:
            if not row["site"]:
                self.say(row, "site", "Write the site's name, as in PhotonID.")
                continue
            sid = self.site_called(row)
            if sid in self.site_rows:
                self.say(row, "site", f"“{row['site']}” is {too(self.site_rows[sid], row)}.")
            elif sid:
                self.site_rows[sid] = row

    def site_called(self, row: Row) -> Optional[str]:
        """The id of the site a line names. An id is not a name here: people write names, and an id in a file is somebody else's idea."""
        ids = self.called.get(row["site"].casefold(), [])
        if len(ids) == 1:
            return ids[0]
        self.say(row, "site", f"This organization has no site called “{row['site']}”. Its sites come from PhotonID: use the name there, or add the site there first." if not ids
                 else f"This organization has {len(ids)} sites called “{row['site']}”. Give them different names in PhotonID first.")
        return None

    def site(self, row: Row) -> Optional[str]:
        """The site a line is about (the only one, when it names none), if it is set up for phones or this file sets it up."""
        ready = set(self.doc["sites"]) | set(self.site_rows)
        if not row["site"]:
            if len(ready) == 1:
                return next(iter(ready))
            if ready:
                self.say(row, "site", "Which site? Write its name.")
            elif not any(f.level == "error" and f.column == "site" for f in self.findings):          # (once, and not when the Sites file has said why)
                self.say(row, "site", NO_SITE)
            return None
        sid = self.site_called(row)
        if sid and sid not in ready:
            self.say(row, "site", f"“{row['site']}” isn't set up for phones yet: put it in the Sites file, with its 911 address.")
            return None
        return sid

    def number(self, row: Row, column: str) -> Optional[str]:
        """A North American number in + form; None (and said) for anything else."""
        n = importer._number(row[column])
        if re.fullmatch(E164, n) and OUTSIDE.fullmatch(row[column]):
            return n
        self.say(row, column, f"“{row[column]}” isn't a phone number of ten digits.")
        return None

    def target(self, row: Row, column: str) -> Optional[Dict[str, str]]:
        """Where a call goes, as the document says it; None (and said) for what isn't there or can't be done."""
        m = TARGET.fullmatch(row[column])
        kind, name = (m[1].lower(), m[2]) if m else ("extension", row[column])
        if OUTSIDE.fullmatch(name):
            self.say(row, column, "PhotonVox can't send calls to an outside number yet. Choose a person, a group or a voicemail box. A person can forward their own phone with *72.")
            return None
        kind = {"mailbox": "voicemail", "group": "group", "menu": "menu", "voicemail": "voicemail"}.get(kind, "user")
        if kind == "user" or (kind == "voicemail" and EXTENSION.fullmatch(name)):
            if name in self.by_extension:
                return {kind: self.by_extension[name]}
            if name in self.meant and name:
                return None
            self.say(row, column, f"Nobody has extension {name}." if EXTENSION.fullmatch(name)
                     else f"“{row[column]}” isn't a place for a call. Write extension 101, group Sales, menu Main, or voicemail 101.")
            return None
        if key_of(name) in self.known[kind]:
            return {kind: key_of(name)}
        what = {"group": "group that rings", "menu": "menu", "voicemail": "shared mailbox"}[kind]
        self.say(row, column, f"There is no {what} called “{name}”, in the files or the draft.")
        return None

    def hours_of(self, row: Row) -> Optional[str]:
        """The hours a line names; None when it names none, or none that is there (which is said)."""
        key = key_of(row["hours"])
        if row["hours"] and key not in self.hours_known:
            self.say(row, "hours", f"There are no hours called “{row['hours']}”: put them in the Hours file.")
        return key if key in self.hours_known else None

    # ---- hours, mailboxes ----

    def hours(self, named: Dict[str, List[Row]]) -> None:
        for key, rows in named.items():
            start = len(self.findings)
            week: Dict[str, List[str]] = {}
            holidays = False
            for row in rows:
                holidays = self.yes(row, "holidays") or holidays
                if re.search(r"[0-9]", row["days"]):
                    self.say(row, "days", f"A day of your own ({row['days']}) can't be set yet, only the US federal holidays. This line is left out.", "gap")
                    self.counts["hours"]["out"] += 1
                else:
                    self.stretch(row, week)
            if self.right_since(start):
                self.put("hours", "hours", key, {"week": {d: sorted(week[d]) for d in DAYS if d in week}, "holidays": "us-federal" if holidays else "none"}, rows[0],
                         rows[0]["hours"])

    def stretch(self, row: Row, week: Dict[str, List[str]]) -> None:
        days, opens, closes = days_of(row["days"]), time_of(row["open"]), time_of(row["close"])
        if days is None:
            self.say(row, "days", f"“{row['days']}” isn't days: write mon-fri, or mon wed fri.")
        for column, t in (("open", opens), ("close", closes)):
            if t is None:
                self.say(row, column, "Write a time like 8:00 AM.")
        if days is None or opens is None or closes is None:
            return
        closes = "24:00" if closes == "00:00" else closes
        if opens >= closes:
            self.say(row, "close", "It closes before it opens. Hours past midnight are two lines: until 12:00 AM, and from 12:00 AM the next day.")
            return
        for day in days:
            if any(opens < s[6:] and s[:5] < closes for s in week.get(day, [])):
                self.say(row, "days", f"These hours overlap others of “{row['hours']}” ({day}).")
                return
            week.setdefault(day, []).append(f"{opens}-{closes}")

    def mailboxes(self, named: Dict[str, List[Row]]) -> None:
        for key, rows in named.items():
            start = len(self.findings)
            row = self.once(rows, "mailbox")
            self.label(row, "mailbox")
            if key in self.doc["users"]:              # a call to a voicemail names a person or a mailbox by this one key
                self.say(row, "mailbox", f"“{row['mailbox']}” is too much like {self.doc['users'][key]['name']}’s own voicemail. Give the mailbox another name.")
            if row["email"] and (len(row["email"]) > 320 or not importer.EMAIL.fullmatch(row["email"])):
                self.say(row, "email", f"“{row['email']}” isn't an email address.")
            if not row["email"]:
                self.say(row, "email", "Nobody is told when a message arrives in this mailbox.", "note")
            if self.right_since(start):
                self.put("mailboxes", "boxes", key, {"name": row["mailbox"], "email": row["email"] or None}, row, row["mailbox"])

    # ---- people ----

    def people(self) -> None:
        """Through the people table's importer. An extension somebody typed is theirs before an empty one is given the next free one."""
        name_of = {k: cell(u["name"]).casefold() for k, u in self.doc["users"].items()}
        there = {(u["extension"], name_of[k]): k for k, u in self.doc["users"].items()}
        typed = {there.get((row["extension"], row["name"].casefold())) for row in self.rows["people"]}
        alike: Dict[str, List[str]] = defaultdict(list)             # whom a line without an extension may mean: given a free one when this file was read before
        for k, name in name_of.items():
            if k not in typed:
                alike[name].append(k)
        todo: List[Tuple[Row, str]] = []
        for row in self.rows["people"]:
            name = row["name"].casefold()
            if not name:
                self.say(row, "name", "There is no name on this line.")
                continue
            site = self.site(row)
            if site is None:
                continue
            key = there.get((row["extension"], name))
            if key is None and not row["extension"] and alike[name]:
                key = alike[name].pop(0)
            if key is None:
                todo.append((row, site))
                continue
            user = self.doc["users"][key]
            self.there("people", row, (user.get("email") or "", user["site"], user.get("voicemail", True)) == (row["email"], site, self.has_voicemail(row)))
            if row["direct_number"]:
                self.direct_number(row, key, self.number(row, "direct_number"))
        todo.sort(key=lambda x: not x[0]["extension"])               # (stable: each in the order of the file)
        before = {name: self.doc["users"][k]["extension"] for k, name in name_of.items()}
        results = self.as_the_people_table(todo)
        full = importer.no_room(self.doc, results)
        if full:
            self.say(todo[0][0], "", full)
            return
        for (row, _site), result in zip(todo, results):
            if row["name"].casefold() in before:
                self.say(row, "name", f"{row['name']} is in the draft already, with extension {before[row['name'].casefold()]}. This line adds a second one. If it is the "
                         "same person, write the extension the draft has.", "note")
            self.person(row, result)

    def as_the_people_table(self, todo: List[Tuple[Row, str]]) -> List[Dict[str, Any]]:
        """The lines as the people table's importer reads them, in its own columns, against the draft and what these files add to it: the numbers, the sites with
        their outside-line digit, the paging groups' extensions, and the direct numbers that were said to be somebody's already."""
        text = io.StringIO()
        out = csv.writer(text, lineterminator="\n")
        out.writerow(importer.COLUMNS)
        out.writerows([row["name"], row["extension"], row["email"], row["direct_number"], site] for row, site in todo)
        sites = {sid: {"outside_prefix": row["prefix"] if row["prefix"] in ("8", "9") else None} for sid, row in self.site_rows.items()}
        pages = {f"line {n}": {"name": row["group"], "extension": row["extension"]} for n, row in enumerate(self.rows["groups"])
                 if row["kind"].casefold() == "page" and row["extension"] not in self.meant}          # (one somebody wrote for a person is that person's)
        around = {**self.doc, "sites": {**sites, **self.doc["sites"]}, "pages": {**pages, **self.doc["pages"]},
                  "numbers": {n: {} for n in (*self.doc["numbers"], *self.listed, *(importer._number(row["direct_number"]) for row, _ in todo))},
                  "users": {**self.doc["users"], **{f"line {n}": {"name": whose, "extension": "", "direct_number": n} for n, (_row, whose) in self.direct.items()}}}
        return importer.preview(text.getvalue(), around, "", self.facts.sites) if todo else []

    def person(self, row: Row, result: Dict[str, Any]) -> None:
        user = result["user"]
        for e in result["errors"]:
            self.say(row, e["field"], sentence(e["message"]))
        if result["problems"]:
            return
        if not row["extension"]:
            self.say(row, "extension", f"{user['name']} gets extension {user['extension']}, the next free one.", "note")
        number = user.pop("direct_number", None)
        user.pop("show", None)
        user["voicemail"] = self.has_voicemail(row)
        self.doc["users"][result["id"]] = user
        self.by_extension[user["extension"]] = result["id"]
        self.new("people", f"{user['name']} ({user['extension']})")
        self.direct_number(row, result["id"], number)

    def has_voicemail(self, row: Row) -> bool:
        return row["voicemail"] == "" or self.yes(row, "voicemail")

    def direct_number(self, row: Row, key: str, n: Optional[str]) -> None:
        """A person's own number: theirs, and what their calls show, once it is Photon's. Until then it waits, and their calls show the site's."""
        if n is None:
            return
        whose = self.direct[n][1] if n in self.direct else self.doc["users"][self.owner[n]]["name"] if self.owner.get(n, key) != key else ""
        if whose:
            self.say(row, "direct_number", sentence(importer.direct_taken(n, whose)))
            return
        user = self.doc["users"][key]
        self.direct[n] = (row, user["name"])
        held = n in self.facts.assigned
        if held and user.get("direct_number") != n:
            if user.get("direct_number"):
                self.say(row, "direct_number", f"{user['name']} has another direct number in the draft. It stays as it is there.", "note")
            else:
                self.doc["users"][key] = {**user, "direct_number": n, "show": "site" if n in self.facts.porting else "direct"}
                if n in self.facts.porting:
                    self.say(row, "direct_number", f"{shown(n)} is still with the old provider: it rings {user['name']} once it has moved. Until somebody changes it after that, their "
                             "calls show the site's number.", "note")
        if n in self.listed:
            return                                                    # the Numbers file says what it rings
        if held:
            self.put("numbers", "numbers", n, {"site": user["site"], "open": {"user": key}}, row, shown(n))
        else:
            self.wait(row, n, f"extension {user['extension']}")

    def wait(self, row: Row, n: str, rings: str) -> None:
        self.counts["numbers"]["waiting"] += 1
        self.waiting.append({"file": row.file, "line": row.line, "number": n, "rings": rings, "person": self.direct[n][1] if n in self.direct else ""})

    # ---- groups and menus ----

    def groups(self, named: Dict[str, List[Row]]) -> None:
        taken = importer.holders(self.doc)                           # (the people are in: a paging group gives way to somebody who has its extension)
        for key, rows in named.items():
            start = len(self.findings)
            row = self.once(rows, "group")
            kind = row["kind"].casefold() or "ring"
            if kind == "pickup":
                self.say(row, "kind", "PhotonVox has no pickup groups: nobody can answer a phone that rings on another desk. The group is left out. A ring group "
                         "with the same people is the nearest.", "gap")
                self.counts["groups"]["out"] += 1
                continue
            if kind not in ("ring", "queue", "page"):
                self.say(row, "kind", f"“{row['kind']}” isn't a kind of group. Write ring, queue, pickup or page.")
                continue
            members = self.members(row)
            if kind == "page":
                self.page(key, row, members, start, taken)
                continue
            if kind == "queue":
                self.say(row, "kind", "PhotonVox has no waiting line yet. This becomes a group that rings: a caller hears ringing, never a place in the line, and nobody "
                         "signs in or out of it.", "gap")
            if row["extension"]:
                self.say(row, "extension", f"Nobody can dial a group by an extension ({row['extension']}) yet. A number and a menu can ring it.", "gap")
            order, seconds = row["order"].casefold(), row["seconds"] or "25"
            if order in SHARED_OUT:
                self.say(row, "order", f"Calls can't be shared out in turn (“{row['order']}”) yet. All its phones ring at once instead.", "gap")
            elif order not in AT_ONCE | IN_TURN:
                self.say(row, "order", f"“{row['order']}” isn't an order. Write all at once, or one after another.")
            if not re.fullmatch(r"[0-9]{1,3}", seconds) or not 10 <= int(seconds) <= 120:
                self.say(row, "seconds", "Write a number of seconds from 10 to 120.")
            then = self.target(row, "then") if row["then"] else None
            if self.right_since(start):
                self.put("groups", "groups", key, {"members": members, "strategy": "sequence" if order in IN_TURN else "simultaneous", "ring_seconds": int(seconds),
                                                   "then": then}, row, row["group"])

    def members(self, row: Row) -> List[str]:
        out: List[str] = []
        if OUTSIDE.fullmatch(row["members"]) and not all(EXTENSION.fullmatch(x) for x in row["members"].split()):
            self.say(row, "members", "PhotonVox can't ring an outside number in a group yet. Leave it out.")
            return out
        for x in re.split(r"[\s,;]+", row["members"].strip(" ,;")):
            user = self.by_extension.get(x)
            if user is None and x and x in self.meant:
                continue
            if user is None:
                self.say(row, "members", f"Nobody has extension {x}." if x else "The group has nobody in it.")
            elif user in out:
                self.say(row, "members", f"Extension {x} is in the group twice.")
            else:
                out.append(user)
        holds = PAGE_HOLDS if row["kind"].casefold() == "page" else GROUP_HOLDS
        if len(out) > holds:
            self.say(row, "members", f"A group like this holds {holds} people: this one has {len(out)}.")
        return out

    def page(self, key: str, row: Row, members: List[str], start: int, taken: Dict[str, str]) -> None:
        site, x = self.site(row), row["extension"]
        old = self.doc["pages"].get(key)
        if not EXTENSION.fullmatch(x) or x in RESERVED:
            self.say(row, "extension", "A paging group needs an extension to dial: two to five digits, not starting with 0 or 9.")
        elif x in taken and (old is None or old["extension"] != x):
            self.say(row, "extension", f"Extension {x} is taken: {taken[x]} has it.")
        self.label(row, "group")
        if self.right_since(start):
            taken[x] = f"the paging group “{row['group']}”"
            self.put("groups", "pages", key, {"name": row["group"], "site": site, "extension": x, "members": members}, row, row["group"])

    def menus(self, named: Dict[str, List[Row]]) -> None:
        for key, rows in named.items():
            start = len(self.findings)
            menu: Dict[str, Any] = {"greeting": "", "options": {}, "timeout": None}
            seen: Dict[str, Row] = {}
            for row in rows:
                what = "no key" if row["key"].casefold() in NOBODY_PRESSES else row["key"].casefold()
                if what in seen:
                    self.say(row, "key", f"“{row['key']}” of this menu is {too(seen[what], row)}.")
                    continue
                seen[what] = row
                self.menu_line(row, what, menu)
            if self.right_since(start) and not menu["greeting"]:
                self.say(rows[0], "key", "The menu has no greeting. Add a line with the key “greeting” and the words callers hear.")
            if "no key" not in seen:
                self.say(rows[0], "key", "When a caller presses nothing, the call ends. Add a line with the key “no key” to send it somewhere.", "note")
            if self.right_since(start):
                self.put("menus", "menus", key, menu, rows[0], rows[0]["menu"])

    def menu_line(self, row: Row, what: str, menu: Dict[str, Any]) -> None:
        goes = row["goes_to"].casefold()
        if what == "greeting":
            if goes.startswith("recording:"):
                self.say(row, "goes_to", "Write the words callers hear. A recording can't be named here.")
            menu["greeting"] = row["goes_to"]
        elif what in ("*", "#"):
            self.say(row, "key", f"A menu has the keys 0 to 9 only. The line for {what} is left out.", "gap")
            self.counts["menus"]["out"] += 1
        elif what == "no key" and goes in ENDS:
            pass                                                      # the call ends: what a menu does without this line
        elif what == "no key" or re.fullmatch(r"[0-9]", what):
            if goes in NOT_YET:
                self.say(row, "goes_to", f"{NOT_YET[goes]}. This line is left out.", "gap")
                self.counts["menus"]["out"] += 1
                return
            to = self.target(row, "goes_to")
            if to and what == "no key":
                menu["timeout"] = to
            elif to:
                menu["options"][what] = to
        else:
            self.say(row, "key", f"“{row['key']}” isn't a key. Write greeting, a digit from 0 to 9, or no key.")

    # ---- numbers, and then the sites, whose 911 number must be one of them ----

    def find_numbers(self) -> None:
        for row in self.rows["numbers"]:
            n = self.number(row, "number")
            if n in self.listed:
                self.say(row, "number", f"{shown(n)} is {too(self.listed[n], row)}.")
            elif n:
                self.listed[n] = row

    def numbers(self) -> None:
        for n, row in self.listed.items():
            start = len(self.findings)
            site, rings = self.site(row), self.target(row, "rings")
            closed = self.target(row, "closed") if row["closed"] else None
            hours = self.hours_of(row)
            if row["closed"] and not row["hours"] and site and not self.site_hours(site):
                self.say(row, "closed", "It has an after hours choice and no hours: name them here, or give the site hours.")
            if not self.right_since(start):
                continue
            if n in self.facts.assigned:
                self.put("numbers", "numbers", n, {"site": site, "open": rings, "closed": closed, "hours": hours}, row, shown(n))
            else:
                self.wait(row, n, row["rings"])

    def site_hours(self, sid: str) -> str:
        return (self.doc["sites"][sid].get("hours") or "") if sid in self.doc["sites"] else self.site_rows[sid]["hours"]

    def sites(self) -> None:
        for sid, row in self.site_rows.items():
            start = len(self.findings)
            old = self.doc["sites"].get(sid)
            address = self.address(sid, row, old)
            shows = self.outside_number(row, sid, "shows") if row["shows"] else None
            if old is not None:
                self.known_site(sid, row, old, shows)
                continue
            call_back = self.call_back(sid, row)
            hours = self.hours_of(row)
            if row["prefix"] not in ("", "8", "9"):
                self.say(row, "prefix", "Write 8, 9 or nothing.")
            if self.right_since(start):
                self.doc["sites"][sid] = {"emergency_location": address, "emergency_number": call_back, "caller_id": shows or call_back, "hours": hours,
                                          "outside_prefix": row["prefix"] or None}
                self.new("sites", row["site"])

    def known_site(self, sid: str, row: Row, old: Dict[str, Any], shows: Optional[str]) -> None:
        """A site the draft has: it stays, but for what its calls show when that waited for a number and still shows the 911 number. What the file says otherwise is
        said, the 911 number above all: somebody who wrote another one here must not think that it changed."""
        n = importer._number(row["number_911"])
        if row["number_911"] and n != old["emergency_number"]:
            self.say(row, "number_911", f"911 calls from {row['site']} go on showing {shown(old['emergency_number'])}, not {row['number_911']}: a file never changes a site's 911 "
                     "number. If it must change, talk to Photon first.", "note")
        if shows and old["caller_id"] == old["emergency_number"] != shows:
            self.doc["sites"][sid] = {**old, "caller_id": shows}
            self.new("sites", f"{row['site']} shows {shown(shows)}")
            self.say(row, "shows", f"Outside calls from {row['site']} now show {shown(shows)}. 911 calls still show {shown(old['emergency_number'])}.", "note")
            return
        self.there("sites", row, (key_of(row["hours"]) or None, row["prefix"] or None, shows or old["caller_id"]) == (old.get("hours"), old.get("outside_prefix"), old["caller_id"]))

    def outside_number(self, row: Row, sid: str, column: str) -> Optional[str]:
        """What a site's outside calls show, once it is Photon's and rings something."""
        n = self.number(row, column)
        if n in self.facts.porting:
            self.say(row, column, f"{shown(str(n))} is still with the old provider, so outside calls show the site's 911 number until it has moved. Send the files again on that day.", "note")
            return None
        if n is None or n in self.doc["numbers"]:
            return n
        if n in self.facts.assigned:
            self.say(row, column, f"Say in the Numbers file what {shown(n)} rings: people call back the number they see.")
        else:
            self.say(row, column, f"{shown(n)} isn't Photon's yet, so outside calls show the site's 911 number until it is. Send the files again on that day.", "note")
        return None

    def call_back(self, sid: str, row: Row) -> Optional[str]:
        """The number a site's 911 calls show and a dispatcher calls back: Photon's already, this site's alone, and ringing somebody."""
        if not row["number_911"]:
            self.say(row, "number_911", "Every site needs a number for 911 that Photon holds already. Ask Photon for a temporary one.")
            return None
        n = self.number(row, "number_911")
        if n is None:
            return None
        if n not in self.facts.assigned or n in self.facts.porting:
            why = "it is still with the old provider" if n in self.facts.porting else "Photon doesn't hold it for this organization"
            self.say(row, "number_911", f"911 calls can't show {shown(n)}: {why}. Ask Photon for a temporary number for this site. "
                     "A number still with the other provider would give the dispatcher the other provider's record.")
        elif n not in self.doc["numbers"] and n not in self.listed:          # (listed and not in: its own line is wrong, and says so)
            self.say(row, "number_911", f"Say in the Numbers file what {shown(n)} rings: a 911 dispatcher calls it back.")
        elif n in self.doc["numbers"] and self.doc["numbers"][n]["site"] != sid:
            self.say(row, "number_911", f"{shown(n)} belongs to another site in the Numbers file. A 911 call would send help there.")
        elif n in self.doc["numbers"]:
            self.answered(row, n, self.doc["numbers"][n])
        return n

    def answered(self, row: Row, n: str, number: Mapping[str, Any]) -> None:
        """Whether a dispatcher who calls back reaches somebody. (No place at all: the line that names a person who is wrong, and is told so there.)"""
        rings = number["open"] or {}
        if "voicemail" in rings:
            self.say(row, "number_911", f"{shown(n)} goes to voicemail: a 911 dispatcher who calls back must reach somebody. Let it ring a group or an extension.")
            return
        if "menu" in rings:
            self.say(row, "number_911", f"A 911 dispatcher who calls {shown(n)} back hears the menu first. Better a number of its own, that rings phones at once.", "note")
        if number.get("closed") and not {"user", "group"} & set(number["closed"]):
            self.say(row, "number_911", f"After hours a 911 dispatcher who calls {shown(n)} back reaches no phone. Better leave “after hours” empty for this number.", "note")

    def address(self, sid: str, row: Row, old: Optional[Dict[str, Any]]) -> Optional[str]:
        """The key of the site's 911 address: the one PhotonVox has, if the file says the same; a new one, if it has none."""
        have = self.facts.addresses.get(sid, ())
        a = {"street": row["street"], "unit": row["unit"], "city": row["city"], "state": row["state"].upper(), "zip": row["zip"]}
        if not any(a.values()):
            if old is not None or len(have) == 1:
                return old["emergency_location"] if old is not None else have[0].key
            self.say(row, "street", "Write the address 911 sends help to.")
            return None
        start = len(self.findings)
        for column, least, most in (("street", 3, 200), ("unit", 0, 60), ("city", 2, 100)):
            if not least <= len(a[column]) <= most or re.search(r"[<>]", a[column]):
                self.say(row, column, f"Write the {column} of the 911 address, without < or >.")
        if not re.fullmatch(r"[A-Z]{2}", a["state"]):
            self.say(row, "state", "Write the state as two letters.")
        if not re.fullmatch(r"[0-9]{5}(-[0-9]{4})?", a["zip"]):
            self.say(row, "zip", "Write the ZIP code as five digits. Excel cuts a zero at the front off: make the column Text.")
        if not self.right_since(start):
            return None
        same = [x for x in have if x.same == self.facts.same_address(a)]
        right = [x for x in same if x.status != "rejected" and (old is None or x.key == old["emergency_location"])]
        if right:
            return right[0].key
        if same and old is None:
            self.say(row, "street", "Photon could not confirm this 911 address and sent it back. Correct it on the Sites page first.")
        elif have or old is not None:
            theirs = next((x.said for x in have if old is None or x.key == old["emergency_location"]), "none")
            self.say(row, "street", f"PhotonVox has another 911 address for this site: {theirs}. The two must be the same. Find out which is right, and correct the file "
                     "or the Sites page.")
        else:
            self.new_addresses.append({"site": sid, "key": "main", "address": a})
        return "main"

    # ---- phones: a list for the person who adds them ----

    def phone_list(self) -> None:
        macs: Dict[str, Row] = {}
        for row in self.rows["phones"]:
            start = len(self.findings)
            mac, serial, x = rules.normalize_mac(row["mac"]), rules.normalize_serial(row["serial"]), row["extension"]
            user = self.doc["users"].get(self.by_extension.get(x, ""))
            keep = self.yes(row, "keep")
            if x and user is None and x in self.meant:
                continue
            if mac is None:
                self.say(row, "mac", "A MAC is twelve characters, 0 to 9 and A to F. Excel cuts zeros at the front off: make the column Text.")
            elif mac in macs:
                self.say(row, "mac", f"This phone is {too(macs[mac], row)}.")
            else:
                macs[mac] = row
            if row["serial"] and serial is None:
                self.say(row, "serial", f"“{row['serial']}” isn't a serial number (8 to 24 letters and digits, with a letter in it).")
            if x and user is None:
                self.say(row, "extension", f"Nobody has extension {x}.")
            site = self.site(row) if row["site"] or user is None else user["site"]
            if site and user and site != user["site"]:
                self.say(row, "site", f"{user['name']} belongs to {self.facts.sites.get(user['site'], 'another site')}: 911 from this phone would send help there. Change the "
                         "person's site, or give the phone to somebody at this one.")
            if not self.right_since(start) or mac is None:
                continue
            self.phone_notes(row, mac, user, keep, bool(serial))
            self.counts["phones"]["listed"] += 1
            self.phones.append({"file": row.file, "line": row.line, "mac": mac, "serial": serial or "", "model": row["model"], "extension": x,
                                "name": user["name"] if user else "", "site": self.facts.sites.get(str(site), ""), "keep": keep})

    def phone_notes(self, row: Row, mac: str, user: Optional[Dict[str, Any]], keep: bool, serial: bool) -> None:
        if rules.is_safety(user["name"] if user else "", [row["model"]]):
            self.say(row, "model", "An elevator, an alarm or a fax may hang on this one. Photon staff plan it by itself, before anything moves.", "note")
        if not rules.is_grandstream(mac):
            self.say(row, "mac", "PhotonVox sets up Grandstream phones only, so far. " + ("Plan a new phone here, or ask Photon whether this model can stay." if keep else
                     "This can't be the new phone."), "gap")
        elif keep:
            self.say(row, "keep", "The other provider still manages this phone. Ask them to release it on the day, not before: until then it needs them for its calls, "
                     "911 too.", "note")
        elif not serial:
            self.say(row, "serial", "No serial number: scan the phone's label when it is added.", "note")


def check(tables: Tables, draft: Mapping[str, Any], facts: Facts) -> Review:
    """`draft`: the draft as the document writes itself (`model_dump`), so every field is there to compare with."""
    return _Check(tables, draft, facts).run()
