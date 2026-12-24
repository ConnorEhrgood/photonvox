"""Bulk import and templates (app/document): pasted rows, with or without a header, tabs or commas, each with its problems in words."""
import json
import pathlib

import pytest

from app.document import importer, templates
from app.document.model import PhoneSystem

SITES = {"s1": "Main office", "s2": "Annex"}
DOC = {"users": {"u-ann": {"name": "Ann", "site": "s1", "extension": "100"}}, "numbers": {"+17245550123": {}},
       "groups": {"everyone": {"members": ["u-ann"]}}}


def test_columns_by_position_tabs_and_auto_extensions():
    rows = importer.preview("Bo Smith\t\tbo@example.com\t724-555-0123\tAnnex\nCy\n", DOC, "s1", SITES)
    assert rows[0]["user"] == {"name": "Bo Smith", "site": "s2", "extension": "101", "email": "bo@example.com", "direct_number": "+17245550123",
                               "show": "direct"} and rows[0]["problems"] == [] and rows[0]["line"] == 1
    assert rows[1]["user"]["extension"] == "102" and rows[1]["user"]["site"] == "s1"


def test_a_header_names_the_columns_in_any_order_with_common_aliases():
    rows = importer.preview("E-mail,Full name,Location,DID\nann2@example.com,Ann,s2,+1 (724) 555-0123\n", DOC, "s1", SITES)
    assert rows[0]["user"]["direct_number"] == "+17245550123" and rows[0]["user"]["site"] == "s2" and rows[0]["line"] == 2
    assert rows[0]["id"] == "u-ann-2"                        # "u-ann" is taken


@pytest.mark.parametrize("line,problem", [
    ("Dee,911", "'911' cannot be an extension"), ("Dee,9001", "'9001' cannot be an extension"), ("Dee,100", "extension 100 is taken"),
    ("Dee,,,555-0100", "'555-0100' is not a North American number"), ("Dee,,,724-555-0199", "+17245550199 is not one of the organization's numbers"),
    ("Dee,,,,Warehouse", "no site called 'Warehouse'"),
    ("<b>Dee</b>", "the name has characters that cannot be used"), ("Dee 100%", "the name has characters that cannot be used"),
    ("Dee,,dee@example.com%0a", "'dee@example.com%0a' is not an email address"),
])
def test_each_problem_is_said_in_words(line, problem):
    assert any(p.startswith(problem) for p in importer.preview(line, DOC, "s1", SITES)[0]["problems"])


def test_each_problem_names_its_column():
    rows = importer.preview("name,extension,email,direct_number,site\n<b>,911,x,555-0100,Warehouse\n,205,,,\nBo,206,,,\n", DOC, "s1", SITES)
    assert [e["field"] for e in rows[0]["errors"]] == ["name", "site", "extension", "email", "direct_number"]
    assert rows[1]["errors"] == [{"field": "name", "message": "no name"}] and rows[2]["errors"] == []
    assert all(r["problems"] == [e["message"] for e in r["errors"]] for r in rows)


def test_an_extension_or_number_somebody_or_something_has_is_refused_and_never_given():
    doc = {**DOC, "sites": {"s1": {"outside_prefix": "8"}, "s2": {}}, "doors": {"front": {"extension": "101"}}, "pages": {"all": {"extension": "102"}},
           "users": {**DOC["users"], "u-pat": {"name": "Pat", "site": "s1", "extension": "103", "direct_number": "+17245550123"}}}
    rows = importer.preview("name,extension,direct_number,site\nBo,101,,\nCy,102,,\nDi,801,,\nEd,802,,s2\nFlo,,(724) 555-0123,\n", doc, "s1", SITES)
    assert [r["problems"] for r in rows] == [["extension 101 is taken: the door station “front” has it"], ["extension 102 is taken: the paging group “all” has it"], ["at this site 8 starts an outside call, so no extension may start with it"], [],
                                             ["+17245550123 is already Pat’s direct number"]]
    assert rows[4]["user"]["extension"] == "104"
    two = importer.preview("name,direct_number\nBo,7245550123\nCy,7245550123\n", DOC, "s1", SITES)
    assert [r["problems"] for r in two] == [[], ["+17245550123 is already Bo’s direct number"]]          # one person's, inside the rows too
    assert importer.preview("Bo,205\nCy,205\n", DOC, "s1", SITES)[1]["problems"] == ["extension 205 is taken: Bo has it"]
    # A voicemail is named by one key, a person's or a shared mailbox's: nobody new gets a mailbox's.
    assert importer.preview("Ops\n", {**DOC, "boxes": {"u-ops": {"name": "Ops"}}}, "s1", SITES)[0]["id"] == "u-ops-2"


def test_the_next_free_extension_passes_the_codes_and_the_sites_outside_line_digit():
    assert importer._next_free({str(n) for n in range(100, 211)}, None) == "212"          # 211 is a service code
    assert importer._next_free({str(n) for n in range(100, 800)}, "8") == "1000"          # 8xx dials out at that site, 9xx anywhere
    assert importer._next_free({str(n) for n in range(100, 800)}, None) == "800"


def test_an_email_the_document_would_refuse_for_its_length_is_refused_here():
    rows = importer.preview(f"Bo,,{'a' * 320}@example.com\n", DOC, "s1", SITES)
    assert rows[0]["errors"][0]["field"] == "email"


def test_two_sites_with_one_name_are_never_guessed_between():
    """A person's site is where 911 sends help."""
    rows = importer.preview("Bo,,,,main OFFICE\nCy,,,,s2\n", DOC, "s1", {"s1": "Main office", "s2": "Main office"})
    assert rows[0]["errors"] == [{"field": "site", "message": "2 sites are called 'main OFFICE': give them different names in PhotonID"}] and rows[1]["user"]["site"] == "s2"


def test_the_headings_are_the_ones_the_web_table_knows_too():
    shared = json.loads((pathlib.Path(__file__).resolve().parents[3] / "contract/people/headings.json").read_text(encoding="utf-8"))
    assert {k: tuple(v) for k, v in shared.items() if k != "$comment"} == importer.HEADINGS and list(importer.HEADINGS) == list(importer.COLUMNS)
    for column, words in importer.HEADINGS.items():
        for h in words:
            other = "Name" if column != "name" else "Ext"
            row = importer.preview(f"{h.upper()} :,{other}\n205,205\n", DOC, "s1", {"205": "x", **SITES})[0]
            assert row["line"] == 2, h                                                    # read as a heading, not as somebody


def test_no_room_for_rows_that_are_each_right():
    rows = importer.preview("A\nB\n", DOC, "s1", SITES)
    here = {**DOC, "groups": {"all": {"members": [f"u{i}" for i in range(199)]}}}
    assert importer.no_room(here, rows) == "" == importer.no_room({**here, "groups": {"all": {"members": ["u"] * 198}}}, rows, "all")
    assert "“all” holds 200 people: it has 199 already" in importer.no_room(here, rows, "all")
    assert "no ring group “desk” any more" in importer.no_room(here, rows, "desk")
    assert importer.no_room({"users": {str(i): {} for i in range(1999)}}, rows).startswith("A phone system holds 2000 people: this one has 1999 already.")
    assert importer.no_room({"users": {str(i): {} for i in range(1998)}}, rows) == ""


def test_blank_input_and_blank_lines():
    assert importer.preview("  \n", DOC, "s1", SITES) == []
    assert len(importer.preview("A\n,,\nB\n", DOC, "s1", SITES)) == 2


def test_apply_adds_only_good_rows_and_joins_the_group_once():
    rows = importer.preview("Bo\nCy,100\n", DOC, "s1", SITES)
    d = importer.apply(DOC, rows, "everyone")
    assert set(d["users"]) == {"u-ann", "u-bo"} and d["groups"]["everyone"]["members"] == ["u-ann", "u-bo"]
    assert importer.apply(d, rows, "everyone")["groups"]["everyone"]["members"] == ["u-ann", "u-bo"]
    assert "groups" not in importer.apply({"users": {}}, rows, "everyone") and importer.apply(DOC, rows)["groups"] == DOC["groups"]


@pytest.mark.parametrize("key", list(templates.TEMPLATES))
def test_every_template_makes_a_valid_document(key):
    site = "11111111-1111-4111-8111-111111111111"
    d = templates.build(key, site, "main", "+17245550100", {"u-ann": {"name": "Ann", "site": site, "extension": "100"}})
    PhoneSystem.model_validate(d)
    assert d["sites"][site]["emergency_number"] == "+17245550100" and d["numbers"]["+17245550100"]["closed"] == {"voicemail": "general"}


def test_a_row_without_a_name_or_with_a_bad_email_is_refused():
    rows = importer.preview(",205\nEve,,not-an-email\n", DOC, "s1", SITES)
    assert rows[0]["problems"] == ["no name"] and rows[1]["problems"] == ["'not-an-email' is not an email address"]
    assert importer.preview("Fay,206\n", DOC, "s1", SITES)[0]["user"]["extension"] == "206"


def test_the_catalog_lists_every_template():
    assert [t["key"] for t in templates.catalog()] == list(templates.TEMPLATES)
