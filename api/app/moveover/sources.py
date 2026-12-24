"""The formats a list of a phone system can come in (docs/MOVE-OVER.md, "The spreadsheet"). A source turns files into `Tables`, the one shape
check.py knows; everything about the format (its file names, its headings, how it writes an extension) stays in the source.

**Another provider's export is one more class here**, once somebody has seen a real one: read its files into the same tables, name the line each row came
from, and add it to SOURCES. Nothing else changes. Don't write one from a description: the public guides name three files a customer can download from a
Metaswitch system and the columns of only one of them (docs/MOVE-OVER.md, part 2).

The template's tables are CSV files, one for each, with the headings below. The API has no library that reads Excel workbooks, so none is accepted."""
from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Protocol, Sequence, Tuple

from app.document import importer
from app.moveover.files import FORMULA, SCIENTIFIC, File, Finding, Row, Sheet, read_sheet


@dataclass(frozen=True)
class Column:
    key: str
    title: str                      # the heading in the template
    help: str
    needed: bool = False            # the heading must be there (a table is known by these)
    also: Tuple[str, ...] = ()      # other headings people write


@dataclass(frozen=True)
class Table:
    key: str
    title: str
    about: str
    columns: Tuple[Column, ...]
    example: Tuple[Tuple[str, ...], ...]


SITE = ("location", "office", "building")
WHERE = "extension 101, group Sales, menu Main, or voicemail 101"

# In the order somebody fills them in. The people's columns and headings are the people table's own (app/document/importer.py COLUMNS, HEADINGS), so its rules are
# the only ones; voicemail is the one it doesn't have.
TABLES: Tuple[Table, ...] = (
    Table("sites", "Sites", "Every building with phones, and the address 911 sends help to. The name is the site's name in PhotonID.", (
        Column("site", "site", "The site's name, as in PhotonID", True, SITE),
        Column("street", "street", "The 911 address: number and street", True, ("address", "street address")),
        Column("unit", "unit", "Suite, floor or room", also=("suite", "floor")),
        Column("city", "city", "", also=("town",)), Column("state", "state", "Two letters"), Column("zip", "zip", "", also=("zip code", "postal code")),
        Column("number_911", "911 number", "The number a 911 call shows, and the one a dispatcher calls back. A number Photon holds already", True, ("emergency number",)),
        Column("shows", "outside calls show", "Another number outside calls show. Empty: the 911 number", also=("caller id",)),
        Column("hours", "hours", "The name of its opening hours", also=("open hours",)),
        Column("prefix", "outside line digit", "8 or 9, if people dial it before an outside number", also=("dial prefix",))),
        (("Main office", "100 Main St", "Suite 2", "Pittsburgh", "PA", "15222", "724-555-0190", "", "Office", "9"),)),
    Table("people", "People", "Everyone with an extension.", (
        Column("name", "name", "", True, importer.HEADINGS["name"]),
        Column("extension", "extension", "Two to five digits. Empty: the next free one", True, importer.HEADINGS["extension"]),
        Column("email", "email", "Where voicemail is sent", also=importer.HEADINGS["email"]),
        Column("direct_number", "direct number", "Their own number, if they have one", also=importer.HEADINGS["direct_number"]),
        Column("site", "site", "Empty when there is only one site", also=importer.HEADINGS["site"]),
        Column("voicemail", "voicemail", "no: this phone has no voicemail")),
        (("Ada Front", "101", "ada@example.com", "724-555-0101", "Main office", ""), ("Ben Office", "102", "ben@example.com", "", "Main office", ""),
         ("Break room", "110", "", "", "Main office", "no"))),
    Table("numbers", "Numbers", "Every number, also the ones that are still with the other provider, and what each one rings.", (
        Column("number", "number", "", True, ("telephone number", "phone number")),
        Column("rings", "rings", WHERE, True, ("goes to", "destination")),
        Column("closed", "after hours", "What it rings when closed. Empty: the same all day", also=("closed", "when closed")),
        Column("hours", "hours", "The name of the opening hours. Empty: the site's"),
        Column("site", "site", "Empty when there is only one site", also=SITE)),
        (("724-555-0100", "menu Main", "voicemail General", "", "Main office"), ("724-555-0190", "group Front desk", "", "", "Main office"))),
    Table("groups", "Groups", "Phones that ring together, and paging.", (
        Column("group", "group", "Its name", True, ("group name", "hunt group")),
        Column("members", "members", "Extensions, with a space between", True, ("extensions", "lines")),
        Column("kind", "kind", "ring (or empty), queue, pickup or page", also=("type",)),
        Column("order", "order", "all at once (or empty), or one after another", also=("algorithm", "ring order")),
        Column("seconds", "ring seconds", "10 to 120. Empty: 25", also=("ring time",)),
        Column("then", "then", f"When nobody answers: {WHERE}", also=("no answer", "if nobody answers")),
        Column("extension", "extension", "The extension people dial for it, if it has one", also=("ext",)),
        Column("site", "site", "For paging", also=SITE)),
        (("Front desk", "101 102", "ring", "all at once", "25", "voicemail General", "", ""),)),
    Table("menus", "Menus", "One line for each key. The greeting is a line too, in the words callers hear.", (
        Column("menu", "menu", "Its name", True, ("menu name", "attendant")),
        Column("key", "key", "greeting, 0 to 9, or no key", True, ("option", "press")),
        Column("goes_to", "goes to", f"The words of the greeting, or {WHERE}", True, ("action", "destination"))),
        (("Main", "greeting", "Thank you for calling. For the front desk, press 1. For Ada, press 2."), ("Main", "1", "group Front desk"),
         ("Main", "2", "extension 101"), ("Main", "no key", "group Front desk"))),
    Table("hours", "Hours", "Opening hours, one line for each stretch of days.", (
        Column("hours", "hours", "Its name", True, ("schedule", "hours name")),
        Column("days", "days", "mon-fri, or mon wed fri", True, ("day",)),
        Column("open", "open", "8:00 AM", True, ("from", "opens")), Column("close", "close", "5:00 PM", True, ("to", "until", "closes")),
        Column("holidays", "closed on holidays", "yes: closed on US federal holidays", also=("holidays",))),
        (("Office", "mon-fri", "8:00 AM", "5:00 PM", "yes"),)),
    Table("mailboxes", "Mailboxes", "Shared voicemail boxes.", (
        Column("mailbox", "mailbox", "Its name", True, ("mailbox name", "box")),
        Column("email", "email", "Who is told of a message", True, ("e mail", "email address"))),
        (("General", "office@example.com"),)),
    Table("phones", "Phones", "The phones on the desks. Nothing is sent to a phone: this is the list for the person who adds them.", (
        Column("mac", "mac", "On the label under the phone", True, ("mac address",)),
        Column("extension", "extension", "Whose phone it is", True, ("ext",)),
        Column("model", "model", "", True, ("phone model", "type")),
        Column("serial", "serial", "Grandstream phones need it", also=("serial number", "s n")),
        Column("site", "site", "Where it stands. Empty when there is only one site", also=SITE),
        Column("keep", "keep", "yes: the phone they have now stays", also=("keep it",))),
        (("EC:74:D7:00:00:01", "101", "GRP2602G", "34C00000FC", "Main office", ""),)),
)
BY_KEY = {t.key: t for t in TABLES}


@dataclass
class Tables:
    """A phone system as it was listed: each table's rows by its columns' keys, in the order of the file, and what was already wrong with the files."""
    rows: Dict[str, List[Row]] = field(default_factory=lambda: {t.key: [] for t in TABLES})
    files: List[Dict[str, Any]] = field(default_factory=list)           # {name, table, rows}, as they are shown
    findings: List[Finding] = field(default_factory=list)


class Source(Protocol):
    key: str
    title: str

    def read(self, files: Sequence[File]) -> Tables: ...


def _columns(table: Table, headings: Sequence[str]) -> List[Optional[str]]:
    """The table's column under each heading, or None for one it doesn't have."""
    names = {importer.heading(h): c.key for c in table.columns for h in (*c.also, c.title)}
    return [names.get(importer.heading(h)) for h in headings]


class Template:
    """PhotonVox's own spreadsheet: one CSV file for each table, recognized by its headings, whatever the file is called."""
    key = "template"
    title = "PhotonVox's spreadsheet"

    def read(self, files: Sequence[File]) -> Tables:
        out = Tables()
        for f in files:
            sheet = read_sheet(f)
            out.findings += sheet.findings
            if sheet.headings:
                self._sheet(sheet, out)
        return out

    def _sheet(self, sheet: Sheet, out: Tables) -> None:
        def say(level: str, message: str, line: int = sheet.heading_line, column: str = "") -> None:
            out.findings.append(Finding(sheet.file, line, column, level, message))
        fits = [t for t in TABLES if {c.key for c in t.columns if c.needed} <= set(_columns(t, sheet.headings))]
        if len(fits) != 1:
            say("error", "The first line doesn't have the headings of one of the template's files. Download the template and copy its first line.")
            return
        table = fits[0]
        columns = _columns(table, sheet.headings)
        titles = {c.key: c.title for c in table.columns}
        twice = [k for k, n in Counter(c for c in columns if c).items() if n > 1]
        if twice:
            say("error", f"Two columns are both “{titles[twice[0]]}”. Leave one of them out.", column=twice[0])
            return
        for heading, column in zip(sheet.headings, columns):
            if column is None and heading:
                say("note", f"The column “{heading[:60]}” isn't one of the template's. It wasn't read.")
        out.files.append({"name": sheet.file, "table": table.key, "rows": len(sheet.lines)})
        for line, cells in sheet.lines:
            row = {}
            for column, value in zip(columns, cells):
                if column is None:
                    continue
                if FORMULA.match(value):
                    say("error", "This looks like a formula. Type the value itself, starting with a letter or a digit.", line, column)
                    value = ""
                elif column in ("number", "direct_number", "number_911", "shows", "mac", "extension") and SCIENTIFIC.match(value):
                    say("error", f"Excel changed this into {value}. Make the column Text in Excel, type it again and save.", line, column)
                    value = ""
                row[column] = value
            out.rows[table.key].append(Row(sheet.file, line, row))


SOURCES: Dict[str, Source] = {s.key: s for s in (Template(),)}


def template() -> List[Dict[str, Any]]:
    """The template as the web app offers it for download: each table's headings, what goes under them, and an example to write over."""
    return [{"key": t.key, "title": t.title, "about": t.about,
             "columns": [{"title": c.title, "help": c.help, "needed": c.needed} for c in t.columns],
             "example": [list(r) for r in t.example]} for t in TABLES]
