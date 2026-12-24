"""A customer's spreadsheet into a draft (app/moveover, docs/MOVE-OVER.md): the files as they are read, hostile ones too; every rule of the checker, on a
line of its own; and that nothing gets in that isn't this organization's. The routes: tests/api/test_move_over_api.py."""
import csv
import io
import time

import pytest

from app.carrier.e911 import address_hash
from app.document import importer
from app.document.model import PhoneSystem
from app.moveover import check, files, sources
from app.moveover.check import Address, Facts

MAIN, ANNEX, THEIRS = "11111111-1111-4111-8111-111111111111", "22222222-2222-4222-8222-222222222222", "33333333-3333-4333-8333-333333333333"
TEMP, TEMP2, REAL, ADAS, STILL = "+17245550190", "+17245550191", "+17245550100", "+17245550101", "+17245550177"
HOME = {"street": "100 Main St", "unit": "Suite 2", "city": "Pittsburgh", "state": "PA", "zip": "15222"}

SITES = "site,street,unit,city,state,zip,911 number,outside calls show,hours,outside line digit"
OFFICE = "Main office,100 Main St,Suite 2,Pittsburgh,PA,15222,724-555-0190,,Office,9"
PEOPLE = "name,extension,email,direct number,site,voicemail"
NUMBERS = "number,rings,after hours,hours,site"
GROUPS = "group,members,kind,order,ring seconds,then,extension,site"
MENUS = "menu,key,goes to"
HOURS = "hours,days,open,close,closed on holidays"
BOXES = "mailbox,email"
PHONES = "mac,extension,model,serial,site,keep"


CHECKED = {MAIN: [Address("main", "100 Main St, Suite 2, Pittsburgh, PA 15222", address_hash(HOME), "validated")]}      # as Photon staff left it


def lines(*rows):
    return "\n".join(rows) + "\n"


# A small office, as somebody would write it down. Two of its numbers are still with the other provider.
WHOLE = {
    "sites.csv": lines(SITES, OFFICE),
    "people.csv": lines(PEOPLE, "Ada Front,101,ada@example.com,724-555-0101,,", "Ben Office,102,,,,", "Break room,,,,,no"),
    "numbers.csv": lines(NUMBERS, "724-555-0100,menu Main,voicemail General,,", "(724) 555-0190,group Front desk,,,"),
    "groups.csv": lines(GROUPS, "Front desk,101 102,,,20,voicemail General,,"),
    "menus.csv": lines(MENUS, 'Main,greeting,"Thank you for calling. For the front desk, press 1."', "Main,1,group Front desk", "Main,2,102", "Main,no key,group Front desk"),
    "hours.csv": lines(HOURS, "Office,mon-fri,8:00 AM,5:00 PM,yes", "Office,Sat,9,12:00,"),
    "mailboxes.csv": lines(BOXES, "General,office@example.com"),
    "phones.csv": lines(PHONES, "EC:74:D7:00:00:01,101,GRP2602G,34C00000FC,,"),
}


def facts(assigned=(TEMP,), addresses=None, sites=None):
    return Facts(sites=sites or {MAIN: "Main office", ANNEX: "Annex"}, assigned=frozenset(assigned), addresses=addresses or {}, same_address=address_hash)


def dumped(document=None):
    return PhoneSystem.model_validate(document or {"version": 1}).model_dump(mode="json")


def read(given, draft=None, f=None):
    tables = sources.SOURCES["template"].read([files.File(n, t) for n, t in given.items()])
    return check.check(tables, dumped(draft), f or facts())


def with_(**changed):
    """The small office with some of its files changed (None: left out)."""
    out = {**WHOLE, **{f"{k}.csv": v for k, v in changed.items()}}
    return {k: v for k, v in out.items() if v is not None}


def said(r, level="error"):
    return [(x.file, x.line, x.message) for x in r.findings if x.level == level]


def one(r, file, line, words, level="error"):
    """Exactly this was said on that line (and, for an error, nothing else is wrong)."""
    found = said(r, level)
    assert any(f == file and n == line and words in m for f, n, m in found), found
    if level == "error":
        assert len(found) == 1 and not r.right, found


# ---- the whole of it ----

def test_a_small_office_becomes_a_draft_and_what_is_not_photons_yet_waits():
    r = read(WHOLE)
    assert said(r) == [] and r.right
    d = PhoneSystem.model_validate(r.document)
    site = d.sites[MAIN]
    assert (site.emergency_number, site.caller_id, site.emergency_location, site.hours, site.outside_prefix) == (TEMP, TEMP, "main", "office", "9")
    assert {u.extension: (u.name, u.site, u.voicemail) for u in d.users.values()} == {
        "101": ("Ada Front", MAIN, True), "102": ("Ben Office", MAIN, True), "100": ("Break room", MAIN, False)}
    assert set(d.numbers) == {TEMP}                                                       # nothing the other provider still has
    assert d.users["u-ada-front"].direct_number is None and d.users["u-ada-front"].show == "site"
    assert d.groups["front-desk"].model_dump() == {"members": ["u-ada-front", "u-ben-office"], "strategy": "simultaneous", "ring_seconds": 20, "then": {"voicemail": "general"}}
    assert d.menus["main"].options["2"].model_dump() == {"user": "u-ben-office"} and d.menus["main"].timeout.model_dump() == {"group": "front-desk"}
    assert d.hours["office"].week == {**{k: ["08:00-17:00"] for k in ("mon", "tue", "wed", "thu", "fri")}, "sat": ["09:00-12:00"]} and d.hours["office"].holidays == "us-federal"
    assert d.boxes["general"].email == "office@example.com" and d.boxes["general"].number == 9901
    assert [(w["number"], w["rings"], w["person"]) for w in r.waiting] == [(ADAS, "extension 101", "Ada Front"), (REAL, "menu Main", "")]
    assert r.new_addresses == [{"site": MAIN, "key": "main", "address": HOME}]
    assert [(p["mac"], p["name"], p["site"], p["keep"]) for p in r.phones] == [("EC74D7000001", "Ada Front", "Main office", False)]
    assert r.new == 9 and r.counts["numbers"] == {"new": 1, "waiting": 2} and r.counts["phones"] == {"listed": 1}


def test_the_same_files_again_on_the_day_the_numbers_move_add_only_what_waited():
    first = read(WHOLE)
    again = read(WHOLE, first.document, facts(addresses=CHECKED))
    assert again.right and again.new == 0 and again.document == dumped(first.document) and len(again.waiting) == 2
    assert again.counts["people"] == {"there": 3} and again.new_addresses == []          # the free extension given the first time is known again
    moved = facts((TEMP, REAL, ADAS), CHECKED)
    shows = with_(sites=lines(SITES, OFFICE.replace("0190,,", "0190,724-555-0100,")))
    r = read(shows, first.document, moved)
    d = PhoneSystem.model_validate(r.document)
    assert r.right and r.waiting == [] and set(d.numbers) == {TEMP, REAL, ADAS} and d.numbers[REAL].closed.model_dump() == {"voicemail": "general"}
    assert d.users["u-ada-front"].direct_number == ADAS and d.users["u-ada-front"].show == "direct"
    # Outside calls show the customer's own number again; 911 keeps the temporary one until somebody changes it, once its address is confirmed.
    assert d.sites[MAIN].caller_id == REAL and d.sites[MAIN].emergency_number == TEMP
    assert any("911 calls still show 724-555-0190" in m for _, _, m in said(r, "note"))
    assert read(shows, r.document, moved).new == 0


def test_what_somebody_changed_in_the_draft_is_never_written_over():
    draft = read(WHOLE).document
    draft["users"]["u-ada-front"]["email"] = "front@example.com"
    draft["groups"]["front-desk"]["ring_seconds"] = 60
    draft["hours"]["office"]["week"].pop("sat")
    draft["menus"]["main"]["greeting"] = "Hello."
    draft["numbers"][TEMP]["open"] = {"user": "u-ben-office"}
    r = read(WHOLE, draft, facts(addresses=CHECKED))
    assert r.right and r.new == 0 and r.document == dumped(draft)
    assert sum(c.get("kept", 0) for c in r.counts.values()) == 5 == len([m for _, _, m in said(r, "note") if "It stays as it is in the draft" in m])


def test_a_direct_number_somebody_gave_by_hand_stays():
    draft = read(with_(numbers=lines(NUMBERS, "724-555-0190,101,,,", "724-555-0177,102,,,")), f=facts((TEMP, STILL))).document
    draft["users"]["u-ada-front"].update(direct_number=STILL, show="direct")
    r = read(WHOLE, draft, facts((TEMP, STILL, ADAS)))
    assert r.document["users"]["u-ada-front"]["direct_number"] == STILL and any("another direct number" in m for _, _, m in said(r, "note"))
    draft["users"]["u-ada-front"].update(direct_number=ADAS)
    assert read(WHOLE, draft, facts((TEMP, STILL, ADAS))).document["users"]["u-ada-front"]["direct_number"] == ADAS


# ---- 911 ----

@pytest.mark.parametrize("number,words", [
    ("", "Every site needs a number for 911 that Photon holds already"), ("724-555-0100", "911 calls can't show 724-555-0100: Photon doesn't hold it"),
    ("911", "“911” isn't a phone number"), ("724-555-0191", "Say in the Numbers file what 724-555-0191 rings: a 911 dispatcher calls it back")])
def test_a_site_needs_a_911_number_that_is_photons_already_and_rings_somebody(number, words):
    r = read(with_(sites=lines(SITES, OFFICE.replace("724-555-0190", number))), f=facts((TEMP, TEMP2)))
    one(r, "sites.csv", 2, words)


def test_a_911_number_whose_own_line_is_wrong_is_said_once():
    one(read(with_(numbers=lines(NUMBERS, "724-555-0190,199,,,"))), "numbers.csv", 2, "Nobody has extension 199.")


def test_one_911_number_is_one_sites():
    annex = "Annex,7 Hill Rd,,Pittsburgh,PA,15222,724-555-0190,,,"
    people = lines(PEOPLE, "Ada Front,101,,,Main office,", "Ben Office,102,,,Annex,")
    numbers = lines(NUMBERS, "724-555-0190,101,,,Main office")
    r = read({"sites.csv": lines(SITES, OFFICE.replace("Office,9", ","), annex), "people.csv": people, "numbers.csv": numbers})
    one(r, "sites.csv", 3, "724-555-0190 belongs to another site in the Numbers file. A 911 call would send help there.")


def test_the_911_address_in_the_file_and_the_one_in_photonvox_must_be_the_same():
    same = {MAIN: [Address("hq", "100 Main St, Suite 2, Pittsburgh, PA 15222", address_hash({**HOME, "street": "100  MAIN ST"}), "validated")]}
    r = read(WHOLE, f=facts(addresses=same))
    assert r.right and r.new_addresses == [] and r.document["sites"][MAIN]["emergency_location"] == "hq"          # however it is typed
    other = {MAIN: [Address("hq", "9 Elm St, Pittsburgh, PA 15222", address_hash({**HOME, "street": "9 Elm St"}), "pending")]}
    one(read(WHOLE, f=facts(addresses=other)), "sites.csv", 2, "PhotonVox has another 911 address for this site: 9 Elm St, Pittsburgh, PA 15222.")
    back = {MAIN: [Address("hq", "100 Main St", address_hash(HOME), "rejected")]}
    one(read(WHOLE, f=facts(addresses=back)), "sites.csv", 2, "Photon could not confirm this 911 address and sent it back")


def test_a_site_already_set_up_keeps_its_address_and_a_file_that_says_another_is_refused():
    draft = read(WHOLE).document
    both = [Address("main", "100 Main St", address_hash(HOME), "validated"), Address("new", "9 Elm St", address_hash({**HOME, "street": "9 Elm St"}), "validated")]
    elm = with_(sites=lines(SITES, OFFICE.replace("100 Main St", "9 Elm St")))
    one(read(elm, draft, facts(addresses={MAIN: both})), "sites.csv", 2, "another 911 address for this site: 100 Main St.")
    one(read(WHOLE, draft, facts()), "sites.csv", 2, "another 911 address for this site: none.")          # the draft names one PhotonVox doesn't have
    blank = with_(sites=lines(SITES, "Main office,,,,,,724-555-0190,,Office,9"))
    assert read(blank, draft, facts(addresses={MAIN: both})).right


def test_a_line_without_an_address_takes_the_only_one_there_is_and_never_guesses():
    blank = with_(sites=lines(SITES, "Main office,,,,,,724-555-0190,,Office,9"))
    one(read(blank), "sites.csv", 2, "Write the address 911 sends help to.")
    hq = Address("hq", "100 Main St", address_hash(HOME), "pending")
    assert read(blank, f=facts(addresses={MAIN: [hq]})).document["sites"][MAIN]["emergency_location"] == "hq"
    one(read(blank, f=facts(addresses={MAIN: [hq, Address("x", "x", "x", "validated")]})), "sites.csv", 2, "Write the address 911 sends help to.")


@pytest.mark.parametrize("before,after,words", [
    ("100 Main St", "<b>", "Write the street of the 911 address"), ("Pittsburgh", "P", "Write the city"), (",PA,", ",Penn,", "Write the state as two letters"),
    ("15222", "522", "Write the ZIP code as five digits. Excel cuts a zero"), (",9", ",7", "Write 8, 9 or nothing")])
def test_an_address_is_checked_field_by_field(before, after, words):
    one(read(with_(sites=lines(SITES, OFFICE[::-1].replace(before[::-1], after[::-1], 1)[::-1]))), "sites.csv", 2, words)


def test_what_a_site_shows_waits_for_its_number_and_must_ring_something():
    show = with_(sites=lines(SITES, OFFICE.replace("0190,,", "0190,724-555-0177,")))
    r = read(show)
    assert r.right and r.document["sites"][MAIN]["caller_id"] == TEMP and any("724-555-0177 isn't Photon's yet" in m for _, _, m in said(r, "note"))
    one(read(show, f=facts((TEMP, STILL))), "sites.csv", 2, "Say in the Numbers file what 724-555-0177 rings")
    one(read(with_(sites=lines(SITES, OFFICE.replace("0190,,", "0190,555,")))), "sites.csv", 2, "“555” isn't a phone number")


# ---- another organization's things ----

def test_another_organizations_number_reads_like_any_number_that_is_not_photons():
    """`assigned` holds this organization's only; a number of somebody else's isn't in it, and is told apart from none at all by nothing."""
    theirs = read(with_(sites=lines(SITES, OFFICE.replace("0190", "0177"))))
    nobodys = read(with_(sites=lines(SITES, OFFICE.replace("0190", "0178"))))
    assert [m.replace("0177", "x") for _, _, m in said(theirs)] == [m.replace("0178", "x") for _, _, m in said(nobodys)]


@pytest.mark.parametrize("name", [THEIRS, MAIN, "Shop", "main office "])
def test_a_site_is_named_and_an_id_is_no_name(name):
    r = read(with_(sites=lines(SITES, OFFICE.replace("Main office", name)), people=None, groups=None, menus=None, numbers=lines(NUMBERS), phones=None))
    if name == "main office ":
        assert "no site called" not in str(r.findings)
    else:
        assert any("This organization has no site called" in m for _, _, m in said(r))


def test_ids_and_keys_of_the_draft_are_no_places_for_a_call():
    for place in ("u-ada-front", "user u-ada-front", MAIN, f"extension {THEIRS}"):
        r = read(with_(numbers=lines(NUMBERS, f"724-555-0190,{place},,,")))
        one(r, "numbers.csv", 2, "isn't a place for a call")


def test_a_recording_on_the_engine_can_not_be_named():
    r = read(with_(menus=lines(MENUS, "Main,greeting,recording:../other.sip/secret.wav", "Main,no key,hang up"), numbers=lines(NUMBERS, "724-555-0190,101,,,")))
    one(r, "menus.csv", 2, "A recording can't be named here")


# ---- hostile and broken files ----

@pytest.mark.parametrize("cell", ['=HYPERLINK("http://x")', "@SUM(A1)", "-1+cmd|' /C calc'!A0", "+cmd|x", "=1+1"])
def test_a_formula_is_refused_where_it_stands(cell):
    text = io.StringIO()
    csv.writer(text).writerow([cell, "101", "", "", "", ""])
    r = read(with_(people=lines(PEOPLE) + text.getvalue() + "Ben Office,102,,,,\n", numbers=lines(NUMBERS, "724-555-0190,102,,,"), groups=None, menus=None, phones=None))
    assert ("people.csv", 2, "This looks like a formula. Type the value itself, starting with a letter or a digit.") in said(r)


@pytest.mark.parametrize("hidden", ["\u202e", "\u200b", "\x00", "\x1b", "\ud800", "\U000e0041", "\u2066"])
def test_a_character_nobody_can_see_is_refused_with_its_line(hidden):
    r = read(with_(people=WHOLE["people.csv"].replace("Ada Front", f"Ada{hidden} Front")))
    one(r, "people.csv", 2, "a character that can't be seen")
    str(r.document).encode()                    # and none of it is left anywhere


def test_a_file_in_another_character_set_is_told_so():
    one(read(with_(people=WHOLE["people.csv"].replace("Ada", "Ad\ufffd"))), "people.csv", 2, "saved in another character set")


def test_a_workbook_is_not_a_csv_and_an_empty_file_is_empty():
    assert [m for _, _, m in said(read({"book.xlsx": "PK\x03\x04\x14\x00"}))] == [
        "This is an Excel workbook, not a CSV file. In Excel, open each sheet, choose File, Save As, CSV UTF-8, and send those files."]
    assert said(read({"x.csv": " \n\n"})) == [("x.csv", 0, "The file is empty.")]


def test_a_file_full_of_rubbish_ends_after_twenty_lines_of_complaint():
    r = read({"x.csv": "\x01\n" * 5000})
    assert len(said(r)) == 21 and "This may not be a CSV file" in str(said(r))


def test_the_limits():
    f = files.File
    assert files.too_much([]) == "Choose at least one file." and "13 files" in files.too_much([f("a", "")] * 13)
    assert "too big" in files.too_much([f("a", "x" * 600_000), f("b", "x" * 600_000)]) and files.too_much([f("a", "x")]) is None
    many = files.read_sheet(f("p.csv", PEOPLE + "\n" + "A,,,,,\n" * 2100))
    assert len(many.lines) == files.MAX_ROWS and "more than 2,000 lines" in many.findings[0].message and many.findings[0].line == 2002
    wide = files.read_sheet(f("p.csv", ",".join(["name"] * 41) + "\nA\n"))
    assert "more than 40 columns" in wide.findings[0].message and wide.lines == []
    assert "longer than 500" in files.read_sheet(f("p.csv", lines(PEOPLE, "A" * 501))).findings[0].message
    assert files.read_sheet(f("p.csv", lines(PEOPLE, '"' + "A" * 200_000))).findings[0].message.startswith("This line and what follows can't be read.")
    assert files.shown_name("a\u202eb\n" + "c" * 200) == "ab " + "c" * 77 and files.shown_name("\x00") == "a file without a name"


def test_the_biggest_file_is_read_in_seconds():
    people = lines(PEOPLE, *(f"Person {i},{1000 + i},,,," for i in range(1999)))
    start = time.monotonic()
    r = read({"sites.csv": WHOLE["sites.csv"].replace("Office,9", ","), "people.csv": people, "numbers.csv": lines(NUMBERS, "724-555-0190,1000,,,")})
    assert r.right and len(r.document["users"]) == 1999 and time.monotonic() - start < 30


def test_a_line_keeps_its_number_through_blank_lines_quotes_and_line_ends():
    text = "\ufeffname;extension;email\r\n\r\n\"Ada\nFront\";101;\r\n;;\r\nBen;102;no\r\n"
    sheet = files.read_sheet(files.File("p.csv", text))
    assert sheet.lines == [(3, ["Ada Front", "101"]), (6, ["Ben", "102", "no"])] and sheet.heading_line == 1
    assert "more cells than the headings" in files.read_sheet(files.File("p.csv", "name,extension\nFront, Ada,101\n")).findings[0].message


def test_a_quotation_mark_that_is_never_closed_swallows_nobody_in_silence():
    for text in ('"Ada Front,101,,,,\nBen Office,102,,,,\n', '"Ada Front,101,,,,\n"Ben Office",102,,,,\n'):
        r = read(with_(people=PEOPLE + "\n" + text))
        assert ("people.csv", 2, "This line and what follows can't be read. A quotation mark at the start of a cell that is never closed does this.") in said(r)
    fine = read(with_(people=lines(PEOPLE, 'Ada "Ace" Front,101,,,,', '"Ben ""B"" Office",102,,,,')))
    assert fine.right and {u["name"] for u in fine.document["users"].values()} == {'Ada "Ace" Front', 'Ben "B" Office'}


def test_a_file_is_known_by_its_headings():
    r = read(with_(people="Surname,Phone\nx,y\n", groups=None, menus=None, phones=None, numbers=lines(NUMBERS)))
    assert ("people.csv", 1, "The first line doesn't have the headings of one of the template's files. Download the template and copy its first line.") in said(r)
    twice = read(with_(people="name,extension,ext\nAda,101,\n", groups=None, menus=None, phones=None, numbers=lines(NUMBERS)))
    assert any("Two columns are both “extension”" in m for _, _, m in said(twice))
    r = read({**with_(people=None), "whatever.csv": lines("Full Name,Ext,Shoe size,", "Ada Front,101,9", "Ben Office,102,")})
    assert r.right and said(r, "note")[-1][2] == "The column “Shoe size” isn't one of the template's. It wasn't read."


def test_what_excel_does_to_numbers_is_said_as_that():
    r = read(with_(numbers=lines(NUMBERS, "7.24556E+09,101,,,", "724-555-0190,101,,,")))
    assert ("numbers.csv", 2, "Excel changed this into 7.24556E+09. Make the column Text in Excel, type it again and save.") in said(r)


# ---- people, as the people table reads them ----

def test_the_people_tables_own_rules_answer_with_the_line_of_the_file():
    r = read(with_(people=lines(PEOPLE, "Ada Front,101,,,,", "Ben Office,102,,,,", ",105,,,,", "Cy,101,,,,", "Di,911,,,,", "Ed,103,no-email,,,", "Fay,104,,555-0100,,")))
    got = {line: m for f, line, m in said(r) if f == "people.csv"}
    assert got[4] == "There is no name on this line." and got[5] == "Extension 101 is taken." and got[6].startswith("'911' cannot be an extension")
    assert got[7] == "'no-email' is not an email address." and got[8] == "'555-0100' is not a North American number."


def test_a_column_is_named_when_the_people_table_names_it(monkeypatch):
    real = importer.preview
    monkeypatch.setattr(importer, "preview", lambda *a: [{**x, "errors": [{"field": "extension", "message": m} for m in x["problems"]]} for x in real(*a)])
    r = read(with_(people=lines(PEOPLE, "Ada Front,101,,,,", "Ben Office,102,,,,", "Cy,101,,,,")))
    assert [f.column for f in r.findings if f.level == "error"] == ["extension"]


def test_an_extension_somebody_typed_is_theirs_before_an_empty_one_gets_the_next():
    r = read(with_(people=lines(PEOPLE, "Ada Front,101,,,,", "New one,,,,,", "Ben Office,102,,,,", "Early,100,,,,")))
    assert {u["name"]: u["extension"] for u in r.document["users"].values()} == {"Ada Front": "101", "New one": "103", "Ben Office": "102", "Early": "100"}
    assert ("people.csv", 3, "New one gets extension 103, the next free one.") in said(r, "note")


def test_an_extension_a_door_a_paging_group_or_the_outside_line_has_is_nobodys():
    draft = dumped({"version": 1, "sites": {MAIN: {"emergency_location": "main", "emergency_number": TEMP, "caller_id": TEMP, "outside_prefix": "8"}},
                    "numbers": {TEMP: {"site": MAIN, "open": {"user": "u-x"}}}, "users": {"u-x": {"name": "X", "site": MAIN, "extension": "200"}},
                    "doors": {"d": {"name": "Door", "site": MAIN, "extension": "301", "open": {"user": "u-x"}}}})
    r = read({"people.csv": lines(PEOPLE, "Ada,301,,,,", "Ben,802,,,,")}, draft)
    got = {line: m for _, line, m in said(r)}
    assert "301 is taken" in got[2].lower() and "starts an outside call" in got[3]
    one(read(with_(sites=lines(SITES, OFFICE[:-1] + "8"), people=WHOLE["people.csv"] + "Cy,803,,,,\n")), "people.csv", 5, "At this site 8 starts an outside call")


def test_a_site_must_be_named_when_there_are_two_and_be_there_when_named():
    r = read(with_(people=lines(PEOPLE, "Ada Front,101,,,,", "Ben Office,102,,,Annex,")))
    assert ("people.csv", 3, "“Annex” isn't set up for phones yet: put it in the Sites file, with its 911 address.") in said(r)
    nothing = read({"people.csv": lines(PEOPLE, "Ada Front,101,,,,")})
    one(nothing, "people.csv", 2, "No site is set up for phones yet: send the Sites file too.")
    two = with_(sites=lines(SITES, OFFICE, "Annex,7 Hill Rd,,Pittsburgh,PA,15222,724-555-0191,,,"), numbers=lines(NUMBERS, "724-555-0190,101,,,Main office", "724-555-0191,102,,,Annex"),
                people=lines(PEOPLE, "Ada Front,101,,,,", "Ben Office,102,,,Annex,"), groups=None, menus=None, phones=None)
    one(read({**two, "numbers.csv": two["numbers.csv"].replace("101", "102")}, f=facts((TEMP, TEMP2))), "people.csv", 2, "Which site? Write its name.")
    alike = facts(sites={MAIN: "Main office", ANNEX: "main OFFICE"})
    assert any("has 2 sites called “Main office”" in m for _, _, m in said(read(WHOLE, f=alike)))


def test_sites_are_written_once_and_with_a_name():
    r = read(with_(sites=lines(SITES, OFFICE, OFFICE, ",1 A St,,Pittsburgh,PA,15222,,,,")))
    assert [(n, m) for f, n, m in said(r)] == [(3, "“Main office” is on line 2 too."), (4, "Write the site's name, as in PhotonID.")]


def test_voicemail_is_yes_or_no():
    r = read(with_(people=lines(PEOPLE, "Ada Front,101,,,,yes", "Ben Office,102,,,,maybe")))
    one(r, "people.csv", 3, "Write yes or no: “maybe” is neither.")


def test_a_direct_number_is_one_persons_and_rings_them_when_the_numbers_file_says_nothing():
    people = lines(PEOPLE, "Ada Front,101,,724-555-0101,,", "Ben Office,102,,724-555-0101,,")
    one(read(with_(people=people)), "people.csv", 3, "724-555-0101 is the direct number on line 2 too.")
    r = read(WHOLE, f=facts((TEMP, ADAS)))
    assert r.document["numbers"][ADAS] == {"site": MAIN, "open": {"user": "u-ada-front"}} and r.document["users"]["u-ada-front"]["direct_number"] == ADAS
    listed = with_(numbers=WHOLE["numbers.csv"] + "724-555-0101,group Front desk,,,\n")
    r = read(listed, f=facts((TEMP, ADAS)))
    assert r.document["numbers"][ADAS]["open"] == {"group": "front-desk"} and r.document["users"]["u-ada-front"]["show"] == "direct"
    assert [w["person"] for w in read(listed).waiting] == ["", "Ada Front"]


def test_one_mistake_is_said_once_where_it_was_made():
    """Ada's line is wrong, so nobody has 101 yet: the group, the menu, the number and the phone that name her are not wrong too."""
    r = read(with_(people=lines(PEOPLE, "Ada Front,101,no-email,,,", "Ben Office,102,,,,", "Break room,,,,,no"),
                   numbers=lines(NUMBERS, "724-555-0190,101,voicemail 101,,"), menus=lines(MENUS, "Main,greeting,Hi.", "Main,1,101", "Main,no key,101")))
    one(r, "people.csv", 2, "is not an email address")
    r = read(with_(sites=lines(SITES, OFFICE.replace("Main office", "Main offfice"))))
    one(r, "sites.csv", 2, "no site called “Main offfice”")


# ---- numbers ----

@pytest.mark.parametrize("line,words", [
    ("724-555-0190,102,,,", "724-555-0190 is on line 2 too"), ("0100,102,,,", "“0100” isn't a phone number of ten digits"),
    ("724-555-0100 x5,102,,,", "isn't a phone number"), ("724-555-0100,,,,", "“” isn't a place for a call"), ("724-555-0100,999,,,", "“999” isn't a place for a call"),
    ("724-555-0100,199,,,", "Nobody has extension 199."), ("724-555-0100,voicemail 199,,,", "Nobody has extension 199."),
    ("724-555-0100,group Sales,,,", "There is no group that rings called “Sales”"), ("724-555-0100,menu Night,,,", "There is no menu called “Night”"),
    ("724-555-0100,mailbox Fax,,,", "There is no shared mailbox called “Fax”"), ("724-555-0100,101,,Nights,", "There are no hours called “Nights”"),
    ("724-555-0100,412-555-0123,,,", "PhotonVox can't send calls to an outside number yet"), ("724-555-0100,101,group Sales,,", "There is no group that rings"),
    ("724-555-0100,101,,,Warehouse", "no site called “Warehouse”")])
def test_every_problem_of_a_number_is_said_on_its_line(line, words):
    one(read(with_(numbers=lines(NUMBERS, "724-555-0190,101,,,", line), menus=None)), "numbers.csv", 3, words)


def test_after_hours_needs_hours_its_own_or_its_sites():
    bare = with_(sites=lines(SITES, OFFICE.replace("Office,9", ",9")))
    one(read(bare), "numbers.csv", 2, "It has an after hours choice and no hours")
    assert read({**bare, "numbers.csv": WHOLE["numbers.csv"].replace("General,,", "General,Office,")}).right
    draft = read(WHOLE).document
    same = facts((TEMP, STILL), CHECKED)
    assert read({"numbers.csv": lines(NUMBERS, "724-555-0177,101,voicemail 101,,")}, draft, same).document["numbers"][STILL]["closed"] == {"voicemail": "u-ada-front"}
    draft["sites"][MAIN]["hours"] = None
    one(read({"numbers.csv": lines(NUMBERS, "724-555-0177,101,voicemail 101,,")}, draft, same), "numbers.csv", 2, "no hours")


# ---- groups ----

@pytest.mark.parametrize("line,words", [
    ("Front desk,101,,,,,,", "“Front desk” is on line 2 too."), ("front-desk,101,,,,,,", "“front-desk” and “Front desk” are too much alike"),
    ("!!,101,,,,,,", "There is no name here with a letter or a digit"), ("Sales,,,,,,,", "The group has nobody in it."), ("Sales,101 199,,,,,,", "Nobody has extension 199."),
    ("Sales,101 101,,,,,,", "Extension 101 is in the group twice."), ("Sales,724-555-0123,,,,,,", "can't ring an outside number in a group"),
    ("Sales,101,choir,,,,,", "“choir” isn't a kind of group"), ("Sales,101,,by age,,,,", "“by age” isn't an order"), ("Sales,101,,,5,,,", "from 10 to 120"),
    ("Sales,101,,,soon,,,", "from 10 to 120"), ("Sales,101,,,,group Nobody,,", "There is no group that rings called “Nobody”")])
def test_every_problem_of_a_group_is_said_on_its_line(line, words):
    r = read(with_(groups=WHOLE["groups.csv"] + line + "\n"))
    assert any(f == "groups.csv" and n == 3 and words in m for f, n, m in said(r)), said(r)


def test_a_long_list_of_extensions_is_not_a_phone_number_and_the_order_can_be_one_after_another():
    r = read(with_(groups=lines(GROUPS, 'Front desk,"101, 102",ring,One after another,,,,')))
    assert r.right and r.document["groups"]["front-desk"] == {"members": ["u-ada-front", "u-ben-office"], "strategy": "sequence", "ring_seconds": 25, "then": None}
    r = read(with_(people=lines(PEOPLE, *(f"P{i},{i},,,," for i in range(101, 105))), groups=lines(GROUPS, "Front desk,101 102 103 104,,,,,,")))
    assert len(r.document["groups"]["front-desk"]["members"]) == 4


def test_what_photonvox_has_no_match_for_is_said_with_what_comes_instead():
    r = read(with_(groups=lines(GROUPS, "Front desk,101 102,queue,round robin,,,200,", "Team,101 102,pickup,,,,,")))
    gaps = [m for _, _, m in said(r, "gap")]
    assert r.right and "no waiting line yet" in gaps[1] and "Nobody can dial a group by an extension (200) yet" in gaps[0] and "shared out in turn (“round robin”)" in gaps[2]
    assert "PhotonVox has no pickup groups" in gaps[3] and r.counts["groups"] == {"new": 1, "out": 1} and list(r.document["groups"]) == ["front-desk"]
    r = read(with_(groups=lines(GROUPS, "Front desk,101 102,,,,,,", "Team,101 102,pickup,,,,,"), numbers=lines(NUMBERS, "724-555-0190,group Team,,,")))
    one(r, "numbers.csv", 2, "There is no group that rings called “Team”")


def test_a_paging_group_has_an_extension_of_its_own_and_a_site():
    ok = read(with_(groups=WHOLE["groups.csv"] + "All call,101 102,page,,,,300,\n"))
    assert ok.right and ok.document["pages"]["all-call"] == {"name": "All call", "site": MAIN, "extension": "300", "members": ["u-ada-front", "u-ben-office"]}
    assert read(with_(groups=WHOLE["groups.csv"] + "All call,101 102,page,,,,300,\n"), ok.document, facts(addresses=CHECKED)).counts["groups"] == {"there": 2}
    for x, words in (("", "needs an extension"), ("911", "needs an extension"), ("101", "Extension 101 is taken.")):
        one(read(with_(groups=WHOLE["groups.csv"] + f"All call,101 102,page,,,,{x},\n")), "groups.csv", 3, words)
    one(read(with_(groups=WHOLE["groups.csv"] + "All call,101,page,,,,300,\nYard,102,page,,,,300,\n")), "groups.csv", 4, "Extension 300 is taken.")
    one(read(with_(groups=WHOLE["groups.csv"] + "All <call>,101,page,,,,300,\n")), "groups.csv", 3, "characters that can't be used")


# ---- menus, hours, mailboxes ----

@pytest.mark.parametrize("line,words", [
    ("Main,1,102", "“1” of this menu is on line 3 too"), ("Main,star,102", "“star” isn't a key"), ("Main,3,199", "Nobody has extension 199"),
    ("Side,1,102", "The menu has no greeting"), (",1,102", "There is no name here")])
def test_every_problem_of_a_menu_is_said_on_its_line(line, words):
    one(read(with_(menus=WHOLE["menus.csv"] + line + "\n")), "menus.csv", 6, words)


def test_a_key_photonvox_can_not_do_is_left_out_and_said():
    r = read(with_(menus=WHOLE["menus.csv"] + "Main,9,repeat\nMain,*,102\nMain,8,Dial by extension\nMain,7,hang up\n"))
    assert r.right and set(r.document["menus"]["main"]["options"]) == {"1", "2"} and r.counts["menus"] == {"out": 4, "new": 1}
    assert [m for _, _, m in said(r, "gap")] == ["A key can't repeat the menu yet. This line is left out.", "A menu has the keys 0 to 9 only. The line for * is left out.",
                                                 "Callers can't dial an extension from a menu yet. This line is left out.", "A key can't end the call yet. This line is left out."]


def test_when_nobody_presses_a_key():
    ends = read(with_(menus=lines(MENUS, "Main,greeting,Hello.", "Main,1,101", "Main,timeout,hang up")))
    assert ends.right and ends.document["menus"]["main"]["timeout"] is None and said(ends, "note") == said(read(with_(menus=WHOLE["menus.csv"])), "note")
    silent = read(with_(menus=lines(MENUS, "Main,greeting,Hello.", "Main,1,101")))
    assert ("menus.csv", 2, "When a caller presses nothing, the call ends. Add a line with the key “no key” to send it somewhere.") in said(silent, "note")


@pytest.mark.parametrize("line,words", [
    ("Office,someday,8,17,", "“someday” isn't days"), ("Office,sun,early,17,", "Write a time like 8:00 AM"), ("Office,sun,8,25:00,", "Write a time like 8:00 AM"),
    ("Office,sun,5:00 PM,8:00 AM,", "It closes before it opens"), ("Office,sat,11:00,13:00,", "These hours overlap others of “Office” (sat)"),
    ("Office,sun,8,17,perhaps", "Write yes or no")])
def test_every_problem_of_the_hours_is_said_on_its_line(line, words):
    r = read(with_(hours=WHOLE["hours.csv"] + line + "\n"))
    one(r, "hours.csv", 4, words)


def test_a_day_of_the_customers_own_is_left_out_and_said():
    r = read(with_(hours=WHOLE["hours.csv"] + "Office,12/24,8:00 AM,12:00 PM,\n"))
    assert r.right and "A day of your own (12/24) can't be set yet" in said(r, "gap")[0][2] and r.counts["hours"] == {"out": 1, "new": 1}


def test_times_and_days_as_people_and_excel_write_them():
    t, d = check.time_of, check.days_of
    assert [t(x) for x in ("8", "8 am", "8:30 p.m.", "17:00:00", "12:00 AM", "12 PM", "24:00")] == ["08:00", "08:00", "20:30", "17:00", "00:00", "12:00", "24:00"]
    assert [t(x) for x in ("", "noon", "25", "8:75", "13 pm", "0 am", "24:01")] == [None] * 7
    assert d("Mon – Fri") == d("monday to friday") == ["mon", "tue", "wed", "thu", "fri"] and d("Sat, Sun") == ["sat", "sun"] and d("sat-mon") == ["sat", "sun", "mon"]
    assert len(d("every day")) == 7 and d("") is None and d("mon-wed-fri") is None
    night = read(with_(hours=lines(HOURS, "Office,mon-fri,8:00 PM,12:00 AM,", "Office,tue-sat,12:00 AM,4 am,")))
    assert night.right and night.document["hours"]["office"]["week"]["tue"] == ["00:00-04:00", "20:00-24:00"]


def test_every_problem_of_a_mailbox_is_said_on_its_line():
    one(read(with_(mailboxes=WHOLE["mailboxes.csv"] + "Fax <1>,x@example.com\n")), "mailboxes.csv", 3, "characters that can't be used")
    one(read(with_(mailboxes=WHOLE["mailboxes.csv"] + "Fax,nobody\n")), "mailboxes.csv", 3, "isn't an email address")
    r = read(with_(mailboxes=lines(BOXES, "General,")))
    assert r.right and ("mailboxes.csv", 2, "Nobody is told when a message arrives in this mailbox.") in said(r, "note")


# ---- phones ----

@pytest.mark.parametrize("line,words", [
    ("B820000001,102,GRP2602G,,,", "A MAC is twelve characters"), ("ec74d7000001,102,GRP2602G,,,", "This phone is on line 2 too."),
    ("EC74D7000002,199,GRP2602G,,,", "Nobody has extension 199."), ("EC74D7000002,102,GRP2602G,0123456789,,", "“0123456789” isn't a serial number"),
    ("EC74D7000002,102,GRP2602G,,,perhaps", "Write yes or no")])
def test_every_problem_of_a_phone_is_said_on_its_line(line, words):
    r = read(with_(phones=WHOLE["phones.csv"] + line + "\n"))
    one(r, "phones.csv", 3, words)
    assert len(r.phones) == 1


def test_a_phone_stands_where_its_persons_911_address_is():
    two = with_(sites=lines(SITES, OFFICE, "Annex,7 Hill Rd,,Pittsburgh,PA,15222,724-555-0191,,,"), numbers=lines(NUMBERS, "724-555-0190,101,,,Main office", "724-555-0191,102,,,Annex"),
                people=lines(PEOPLE, "Ada Front,101,,,Main office,", "Ben Office,102,,,Annex,"), groups=None, menus=None)
    ok = read({**two, "phones.csv": lines(PHONES, "EC74D7000001,101,GRP2602G,34C00000FC,,", "EC74D7000002,,GRP2602G,34C00000FD,Annex,")}, f=facts((TEMP, TEMP2)))
    assert ok.right and [(p["name"], p["site"]) for p in ok.phones] == [("Ada Front", "Main office"), ("", "Annex")]
    r = read({**two, "phones.csv": lines(PHONES, "EC74D7000001,101,GRP2602G,34C00000FC,Annex,")}, f=facts((TEMP, TEMP2)))
    one(r, "phones.csv", 2, "Ada Front belongs to Main office: 911 from this phone would send help there.")


def test_a_phone_that_stays_an_adapter_and_another_makers_phone_are_said():
    r = read(with_(phones=lines(PHONES, "EC74D7000001,101,GRP2602G,,,", "EC74D7000002,102,HT801,34C00000FD,,", "805EC0000001,101,T46S,,,yes", "805EC0000002,102,T42S,,,",
                                "EC74D7000003,102,GRP2602G,34C00000FE,,yes")))
    notes, gaps = {n: m for f, n, m in said(r, "note") if f == "phones.csv"}, {n: m for f, n, m in said(r, "gap") if f == "phones.csv"}
    assert r.right and "scan the phone's label" in notes[2] and "An elevator, an alarm or a fax" in notes[3] and "release it on the day, not before" in notes[6]
    assert "ask Photon whether this model can stay" in gaps[4] and "This can't be the new phone" in gaps[5] and len(r.phones) == 5


# ---- the last word, the template, the sources ----

def test_the_document_has_the_last_word():
    many = {f"b{i}": {"name": f"B{i}", "number": 9901 + i} for i in range(100)}
    draft = {**read(WHOLE).document, "boxes": many}
    r = read({"mailboxes.csv": lines(BOXES, "One more,x@example.com")}, draft)
    assert not r.right and said(r)[0][2].startswith("The draft can't hold this (boxes): ") and said(r)[0][:2] == ("", 0)


def test_what_stands_in_two_files_is_said_with_both_names():
    r = read({**WHOLE, "more people.csv": lines(PEOPLE, "Cy,103,,724-555-0101,,"), "more numbers.csv": lines(NUMBERS, "724-555-0190,102,,,")})
    assert sorted(said(r)) == [("more numbers.csv", 2, "724-555-0190 is on line 3 of numbers.csv too."),
                               ("more people.csv", 2, "724-555-0101 is the direct number on line 2 of people.csv too.")]


def test_the_template_reads_as_what_it_shows():
    """Somebody who downloads the template, changes nothing and sends it back gets a draft (once its 911 number is Photon's), and no complaint."""
    given = {}
    for t in sources.template():
        text = io.StringIO()
        csv.writer(text).writerows([[c["title"] for c in t["columns"]], *t["example"]])
        given[t["key"] + ".csv"] = text.getvalue()
    r = read(given)
    assert said(r) == [] and r.right and r.new >= 8
    assert {f["table"] for f in sources.SOURCES["template"].read([files.File(n, t) for n, t in given.items()]).files} == set(sources.BY_KEY)


def test_every_source_says_what_it_is_and_the_people_columns_are_the_people_tables():
    assert all(s.key == k and s.title for k, s in sources.SOURCES.items())
    assert set(importer.COLUMNS) <= {c.key for c in sources.BY_KEY["people"].columns}


def test_another_source_needs_nothing_but_a_class_that_fills_the_tables(monkeypatch):
    """What an export of another system would be: its own reading, the same check, the line of its own file in every finding."""
    class Export:
        key, title = "export", "An export"

        def read(self, given):
            t = sources.Tables()
            for n, line in enumerate(given[0].text.splitlines(), start=1):
                x, name = line.split("|")
                t.rows["people"].append(files.Row(given[0].name, n, {"extension": x, "name": name}))
            return t
    tables = Export().read([files.File("lines.txt", "105|Cy\n101|Dee\n")])
    r = check.check(tables, read(WHOLE).document, facts())
    one(r, "lines.txt", 2, "Extension 101 is taken.")
