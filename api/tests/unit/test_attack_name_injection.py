"""Names FreeSWITCH would run instead of show (attack test VOX-ATK-2; app/document/names.py). Seen on the staging engine, 2026-12-23, by calling an
extension named each way: `Ben ${hostname}` arrived as "Ben {hostname}" (FusionPBX drops the `$`), and `Ben &#36;{hostname}` arrived as "Ben
vox-staging": FreeSWITCH ran it. So the numeric reference is the one that counts on every call; the plain form runs where a script reads the column."""
from __future__ import annotations

import copy
import random
import re

import pytest

from app.compiler.compile import compile_plan
from app.document import names
from app.document.model import PhoneSystem
from app.engine import fusionpbx
from tests import golden_cases as cases

SAMPLE = cases._doc("everything")
ARMED = ["${lua ~x}", "a${foo}b", "Ada $${domain}", "x$\\{y}", "x$\\$\\{y}", "Ben &#36;{hostname}", "Ben &#x24;{hostname}", "Ben &#x0x24;{hostname}", "Ben &#036;&#123;hostname}",
         "Ben &$#36;{hostname}", "Ben $&#123;hostname}", "Ben &amp;#36;{hostname}", "Ben &#36;hostname"]
ORDINARY = ["Ada Front", "A$AP", "Price $5 Desk", "Ada (Front)", "O'Hara", "Smith & Sons", "Suite #4 & #5", "Lobby {2}", "Cash $$", "R&D #2", "Büro №1", "A \\ B", "Tips & $"]
ENTITIES = {"&amp;": "&", "&lt;": "<", "&gt;": ">", "&quot;": '"', "&apos;": "'"}


def _decoded(m):
    if m.group(0) in ENTITIES:
        return ENTITIES[m.group(0)]
    n = int(m.group(1), 16) if m.group(1) else int(m.group(2))
    return chr(n) if 0 < n < 0x110000 else m.group(0)


def directory(value):
    """What a call finds: FusionPBX 5.5.12's `xml.sanitize` (it drops every `$` and escapes < > " ', never `&`), then FreeSWITCH's reading of the attribute."""
    out = value.replace("$", "")
    for c, e in (("<", "&lt;"), (">", "&gt;"), ('"', "&quot;"), ("'", "&apos;")):
        out = out.replace(c, e)
    return re.sub(r"&#x(?:0[xX])?([0-9a-fA-F]+);|&#([0-9]+);|&(?:amp|lt|gt|quot|apos);", _decoded, out)


def runs(value):
    """FreeSWITCH's own test (switch_string_var_check): a `$`, then a `{`, with nothing but `$` and backslashes between."""
    return re.search(r"\$[$\\]*\{", value) is not None


def test_the_reference_is_what_runs_on_a_call_and_the_plain_form_does_not():
    assert directory("Ben ${hostname}") == "Ben {hostname}" and directory("Ben &#36;{hostname}") == "Ben ${hostname}"      # as seen on staging
    assert directory("Ben &amp;#36;{hostname}") == "Ben &#36;{hostname}" and directory("Ben &$#36;{hostname}") == "Ben ${hostname}"


@pytest.mark.parametrize("name", ARMED)
def test_a_name_that_could_run_reaches_the_engine_without_what_makes_it(name):
    assert names.expands(name) and not names.expands(names.plain(name))
    assert not runs(names.plain(name)) and not runs(directory(names.plain(name)))


@pytest.mark.parametrize("name", ORDINARY)
def test_ordinary_names_stay_exactly_as_they_are(name):
    assert not names.expands(name) and names.plain(name) == name and not runs(name) and not runs(directory(name))


def test_a_name_with_nothing_left_is_a_dash():
    assert names.plain("${}") == "-"


def test_nothing_made_of_these_pieces_gets_through():
    dice, pieces = random.Random(20261223), ["$", "{", "}", "&", "#", "#36;", "#x24;", "#123;", "#x7b;", "amp;", "\\", "x", ";", "0", "a b"]
    armed = 0
    for _ in range(30000):
        v = "".join(dice.choice(pieces) for _ in range(dice.randint(1, 9)))
        armed += runs(v) or runs(directory(v))
        if not names.expands(v):
            assert not runs(v) and not runs(directory(v)), v
        assert not runs(names.plain(v)) and not runs(directory(names.plain(v))), v
    assert armed > 500          # the pieces do make names that run


def _named(name):
    d = copy.deepcopy(SAMPLE)
    for part in ("users", "doors", "pages", "boxes"):
        assert d[part], part
        for x in d[part].values():
            x["name"] = name
    for m in d["menus"].values():
        m["greeting"] = name
    return d


@pytest.mark.parametrize("name", ARMED)
def test_a_stored_name_never_stops_the_document_and_no_row_carries_it(name):
    """The document is read and compiled with it (pages, undo, a 911 correction, the monitor), and the rows hold the harmless form only."""
    doc = PhoneSystem.model_validate(_named(name))
    build = fusionpbx.build(compile_plan(doc, cases.CTX_EVERYTHING), fusionpbx.Target(cases.PS, cases.DOMAIN_UUID, cases.GATEWAYS))
    plain = names.plain(name)
    assert {r["effective_caller_id_name"] for r in build.rows["v_extensions"]} == {r["directory_first_name"] for r in build.rows["v_extensions"]} == {plain}
    assert {r["voicemail_description"] for r in build.rows["v_voicemails"]} == {plain} == {r["ivr_menu_description"] for r in build.rows["v_ivr_menus"]}
    assert not [(t, c) for t, rows in build.rows.items() for r in rows for c, v in r.items() if isinstance(v, str) and name in v]


def test_only_a_new_name_is_refused():
    clean, armed = PhoneSystem.model_validate(SAMPLE), PhoneSystem.model_validate(_named("Ben &#36;{hostname}"))
    for part in ("users", "doors", "pages", "boxes"):
        d = copy.deepcopy(SAMPLE)
        next(iter(d[part].values()))["name"] = "Ben &#36;{hostname}"
        assert "“Ben &#36;{hostname}”" in names.refusal(clean, PhoneSystem.model_validate(d)), part
    assert names.refusal(clean, clean) == "" == names.refusal(armed, armed) == names.refusal(armed, clean)
