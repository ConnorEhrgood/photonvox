"""An uploaded file, read as rows (docs/MOVE-OVER.md, "The spreadsheet"). Somebody else's data, so nothing in it is trusted: its size, its number of
lines, columns and characters are limited; a formula is refused (the lists come back to people who open them in Excel); characters nobody can see (a
right-to-left mark, a zero-width space, a NUL) are refused, because they make one name look like another. Everything found is said with its file and line."""
from __future__ import annotations

import csv
import io
import re
import unicodedata
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Tuple

MAX_FILES = 12
MAX_CHARACTERS = 1_000_000      # of all files together (the proxy refuses a request over 2 MB before it gets here)
MAX_ROWS = 2_000                # of one file: a phone system holds 2,000 people (app/document/model.py)
MAX_COLUMNS = 40
MAX_CELL = 500

# error: must be put right, and nothing goes into the draft until it is. gap: PhotonVox can't do this (yet), and what the draft gets instead. note: worth knowing.
LEVELS = ("error", "gap", "note")

# What a person can't see or a database can't store: control characters (tab and line ends are the file's own), the invisible and the direction-changing
# ones, private-use ones, halves of a character (JSON can carry them), and the mark a wrongly decoded file is full of.
HIDDEN = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f\xad\u061c\u115f\u1160\u17b4\u17b5\u180b-\u180e\u200b-\u200f\u2028-\u202e\u2060-\u206f\u3164\ud800-\udfff"
                    "\ue000-\uf8ff\ufe00-\ufe0f\ufeff\uffa0\ufff0-\uffff\U000e0000-\U0010ffff]")
FORMULA = re.compile(r"^(?:[=@]|[+-](?![0-9()\s.\-]*$))")      # "+1 (724) 555-0100" and "-" are not formulas; "-1+cmd|..." is one
SCIENTIFIC = re.compile(r"^[0-9](?:[.,][0-9]+)?E\+?[0-9]{1,2}$", re.I)


@dataclass(frozen=True)
class Finding:
    file: str
    line: int                   # 0: about the whole file, or about no file at all
    column: str
    level: str
    message: str


@dataclass(frozen=True)
class File:
    name: str
    text: str


@dataclass(frozen=True)
class Row:
    """One line of a table: its cells by column (every column of the table, "" where the file has none)."""
    file: str
    line: int
    cells: Dict[str, str]

    def __getitem__(self, column: str) -> str:
        return self.cells.get(column, "")


@dataclass
class Sheet:
    """One file as it was read: its headings and lines, before anybody knows which table it is."""
    file: str
    headings: List[str] = field(default_factory=list)
    heading_line: int = 0
    lines: List[Tuple[int, List[str]]] = field(default_factory=list)
    findings: List[Finding] = field(default_factory=list)


def shown_name(name: str) -> str:
    """A file's name as it is said back: what can't be seen taken out, and not longer than a person reads."""
    return " ".join(HIDDEN.sub("", name.replace("\t", " ").replace("\n", " ").replace("\r", " ")).split())[:80] or "a file without a name"


def too_much(files: Sequence[File]) -> Optional[str]:
    """Why these files are not read at all, or None."""
    if not files:
        return "Choose at least one file."
    if len(files) > MAX_FILES:
        return f"That is {len(files)} files. The template has one for each table: send at most {MAX_FILES}."
    if sum(len(f.text) for f in files) > MAX_CHARACTERS:
        return "The files are too big: one million characters together is the most. A list of a thousand people is far smaller. Are these the right files?"
    return None


def cell(raw: str) -> str:
    """Text as it is compared: one space between words, and a letter with its accent one character."""
    return unicodedata.normalize("NFC", " ".join(raw.split()))


def read_sheet(f: File) -> Sheet:
    name = shown_name(f.name)
    out = Sheet(name)

    def wrong(line: int, message: str, column: str = "") -> None:
        out.findings.append(Finding(name, line, column, "error", message))
    text = f.text.replace("\r\n", "\n").replace("\r", "\n").removeprefix("\ufeff")          # Excel's "CSV UTF-8" starts with the mark
    if text[:4] == "PK\x03\x04" or text[:4] == "\xd0\xcf\x11\xe0":
        wrong(0, "This is an Excel workbook, not a CSV file. In Excel, open each sheet, choose File, Save As, CSV UTF-8, and send those files.")
        return out
    for n, line in enumerate(text.split("\n"), start=1):
        if HIDDEN.search(line):
            if "\ufffd" in line:
                wrong(n, "A letter in this line is damaged: the file was saved in another character set. Save it again as CSV UTF-8.")
            else:
                wrong(n, "This line has a character that can't be seen (it often comes with text copied from a web page). Type the cell again.")
            if len(out.findings) == 20:
                wrong(0, "There are more lines like these. This may not be a CSV file.")
                return out
    text = HIDDEN.sub("", text)
    first = next((x for x in text.split("\n") if x.strip()), "")
    delimiter = max((",", ";", "\t"), key=first.count)          # Excel writes ";" where a comma is the decimal sign
    # strict: a quotation mark that is never closed would otherwise take every line after it into one cell, and nobody would miss them
    reader = csv.reader(io.StringIO(text, newline=""), delimiter=delimiter, strict=True)
    before = 0
    while True:
        try:
            raw = next(reader)
        except StopIteration:
            break
        except csv.Error:
            wrong(before + 1, "This line and what follows can't be read. A quotation mark at the start of a cell that is never closed does this.")
            break
        line, before = before + 1, reader.line_num
        cells = [cell(c) for c in raw]
        while cells and not cells[-1]:
            cells.pop()
        if not any(cells):
            continue
        if any(len(c) > MAX_CELL for c in cells):
            wrong(line, f"A cell here is longer than {MAX_CELL} characters.")
            continue
        if not out.headings:
            out.headings, out.heading_line = cells, line
            if len(cells) > MAX_COLUMNS:
                wrong(line, f"The file has more than {MAX_COLUMNS} columns.")
                break
            continue
        if len(out.lines) == MAX_ROWS:
            wrong(line, f"The file has more than {MAX_ROWS:,} lines. Nothing after this line was read.")
            break
        if len(cells) > len(out.headings):
            wrong(line, "This line has more cells than the headings. A comma inside a cell needs quotation marks around the cell.")
            continue
        out.lines.append((line, cells))
    if not out.headings and not out.findings:
        wrong(0, "The file is empty.")
    return out
