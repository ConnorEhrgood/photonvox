"""Phone buttons, the pure parts (docs/PHONE-BUTTONS.md): what may be on one (app/buttons/rules.py), which layout wins, what each phone model has (shapes.py), and that no button and no label can
ever stand in for 911."""
from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
from pydantic import ValidationError

from app.buttons import model, rules, shapes
from app.buttons.rules import ButtonError, Directory, Engine, Key, Person
from app.buttons.shapes import MODELS, Block, Shape
from app.compiler import classes
from app.document.model import Blocking, Calling
from app.yealink import catalog

CASES = json.loads((Path(__file__).resolve().parents[1] / "fixtures" / "button_rules.json").read_text())
WHO = Directory(people={"ada": Person("Ada Front", "101"), "ben": Person("Ben Office", "102"), "new": Person("New Person", "103", live=False), "odd": Person("Odd One", "112")},
                groups={"all": Person("Everybody", "700"), "later": Person("Later", "701", live=False), "g112": Person("Hall", "112")}, private=frozenset({"ben"}))
NONE, ALL = Engine(), Engine(pickup=True, intercom=True)


def lay(**buttons):
    """b2={"kind": ...} -> a layout with button 2."""
    return model.parse({k[1:].replace("_", ".") if k.startswith("b") else k.replace("_", "."): v for k, v in buttons.items()})


def check(layout, scope="org", before=None, who=WHO, engine=NONE, shape=None):
    out, problems = rules.check(layout, scope, before or {}, who, engine, shape)
    return out, [(p.place, p.field, p.code) for p in problems]


def resolve(*layers, shape="GRP2612", who=WHO, engine=NONE, calling=None):
    return rules.resolve(MODELS[shape] if isinstance(shape, str) else shape, layers, who, engine, calling or Calling())


# ---- numbers and labels: the table both the server and the page follow ----

@pytest.mark.parametrize("case", CASES["numbers"], ids=lambda c: repr(c["text"]))
def test_a_typed_number(case):
    if "number" in case:
        assert rules.read_number(case["text"]) == case["number"]
        assert rules.read_number(case["number"]) == case["number"]         # as it is stored, it reads the same again
    else:
        with pytest.raises(ButtonError) as e:
            rules.read_number(case["text"])
        assert e.value.code == case["code"]


@pytest.mark.parametrize("case", CASES["labels"], ids=lambda c: repr(c["text"]))
def test_a_label(case):
    if case["ok"]:
        rules.check_label(case["text"])
    else:
        with pytest.raises(ButtonError, match="can't say 911"):
            rules.check_label(case["text"])


def test_the_page_says_the_same_sentences():
    """(web/src/lib/buttons.test.ts holds the page to the same two)"""
    assert CASES["messages"] == {"emergency": rules.NOT_ON_A_BUTTON, "emergency_label": rules.NOT_ON_A_LABEL}


def test_every_short_number_is_refused_with_and_without_a_digit_for_an_outside_line():
    """The list is the compiler's own (app/compiler/classes.py), so a number added there is refused here too."""
    for n in classes.EMERGENCY + classes.SERVICES + classes.INFORMATION + classes.DIRECTORY_ASSISTANCE + ("112",):
        for typed in (n, f"9{n}", f"8{n}", f"9 {n}", f"*67{n}", f"1{n}", f"011{n}", f" {n[0]}-{n[1]}-{n[2]} "):
            with pytest.raises(ButtonError) as e:
                rules.read_number(typed)
            assert (e.value.code, str(e.value)) == ("emergency", rules.NOT_ON_A_BUTTON), typed
        assert rules.service(n) and rules.service(f"9{n}") and rules.service(f"8{n}")
    assert not any(rules.service(x) for x in ("", "101", "2911", "3112", "9101", "91", "11"))


def test_no_number_that_is_taken_can_contain_an_emergency_number_at_its_start_or_be_one():
    """Whatever is typed: if it is accepted, what the phone dials is a whole outside number, and no beginning of it that a switch could stop at is 911."""
    import random
    r = random.Random(7)
    taken = 0
    for _ in range(20_000):
        text = "".join(r.choice("0123456789 -+*()9119") for _ in range(r.randint(1, 16)))
        try:
            number = rules.read_number(text)
        except ButtonError:
            continue
        taken += 1
        dial = rules.dialed(number)
        assert rules.OUTSIDE.fullmatch(dial), (text, dial)
        assert not re.match(r"^1?[2-9]11", dial) and dial[4:7] != "911" and not rules.service(dial)
    assert taken > 100


def test_a_number_as_it_is_dialed_and_shown():
    assert (rules.dialed("+17245550123"), rules.pretty("+17245550123")) == ("17245550123", "724-555-0123")
    assert (rules.dialed("+442079460000"), rules.pretty("+442079460000")) == ("011442079460000", "+442079460000")


@pytest.mark.parametrize("number, calling, says", [
    ("+17245550123", Calling(), ""),
    ("+18005550199", Calling(), ""),
    ("+17245550123", Calling(national=False), "switched off"),
    ("+18005550199", Calling(toll_free=False), "switched off"),
    ("+19005550199", Calling(), "blocked"),
    ("+18765550199", Calling(), "blocked"),
    ("+18765550199", Calling(international=["1876"]), ""),
    ("+442079460000", Calling(), "country"),
    ("+442079460000", Calling(international=["44"]), ""),
    ("+8811234567", Calling(international=["44"]), "blocked"),
    ("+17245550123", Calling(blocking=Blocking(block=["+1724555"])), "blocked"),
    ("+18765550199", Calling(blocking=Blocking(allow_numbers=["+18765550199"])), ""),
])
def test_a_number_that_would_not_get_through_is_said_so(number, calling, says):
    note = rules.blocked(number, calling)
    assert (says in note) if says else note == ""


# ---- what is stored ----

def test_a_layout_keeps_only_what_was_set_and_reads_back_the_same():
    raw = {"1": {"kind": "line"}, "2": {"kind": "watch", "person": "ada", "label": ""}, "3": {"kind": "dial", "person": None, "number": "+17245550123", "label": "Supplier"}, "4": {"kind": "none"},
           "e2": {"kind": "voicemail"}, "m1.40": {"kind": "park", "slot": 9}}
    stored = model.dump(model.parse(raw))
    assert stored == {"1": {"kind": "line"}, "2": {"kind": "watch", "person": "ada"}, "3": {"kind": "dial", "number": "+17245550123", "label": "Supplier"}, "4": {"kind": "none"},
                      "e2": {"kind": "voicemail"}, "m1.40": {"kind": "park", "slot": 9}}
    assert model.dump(model.parse(stored)) == stored


@pytest.mark.parametrize("bad", [{"kind": "explode"}, {"kind": "watch"}, {"kind": "park", "slot": 0}, {"kind": "park", "slot": 100}, {"kind": "watch", "person": "ada", "extension": "911"}, {},
                                 {"kind": "voicemail", "label": "x" * 33}, {"kind": "voicemail", "label": "a<b"}, {"kind": "voicemail", "label": "a\nb"}, {"kind": "watch", "person": "../x"}])
def test_what_is_not_a_button_is_not_read(bad):
    with pytest.raises(ValidationError):
        model.parse({"2": bad})


def test_places():
    assert [model.place(p) for p in ("1", "56", "e3", "m2.40")] == [("main", 0, 1), ("main", 0, 56), ("extra", 0, 3), ("module", 2, 40)]
    assert [model.place(p) for p in ("0", "01", "100", "e0", "m0.1", "m7.1", "m1", "m1.0", "", "1\n", "x")] == [None] * 11
    assert all(model.named(*model.place(p)) == p for p in ("1", "56", "e3", "m2.40"))


# ---- saving a layout ----

def test_a_layout_that_is_fine_is_kept_with_its_numbers_in_one_form():
    out, problems = check(lay(b1={"kind": "line"}, b2={"kind": "watch", "person": "ada"}, b3={"kind": "park", "slot": 1}, b4={"kind": "voicemail"}, b5={"kind": "transfer", "person": "ben"},
                              b6={"kind": "page", "group": "all"}, b7={"kind": "dial", "number": "(724) 555-0123"}, b8={"kind": "none"}, b9={"kind": "dial", "person": "ada", "number": " "}))
    assert problems == [] and out["7"].number == "+17245550123" and out["9"].number is None


def test_button_1_is_always_the_phones_own_line():
    for b in ({"kind": "none"}, {"kind": "watch", "person": "ada"}, {"kind": "dial", "number": "7245550123"}):
        assert check(lay(b1=b))[1] == [("1", "", "first_line")]
    assert check(lay(b1={"kind": "line", "label": "Front desk"}))[1] == []


def test_every_problem_is_named_with_its_place():
    who = Directory(WHO.people, WHO.groups, WHO.private, reach=frozenset({"ada", "all", "odd", "g112"}))
    layout = {**lay(b2={"kind": "dial", "number": "911"}, b3={"kind": "dial"}, b4={"kind": "dial", "person": "ada", "number": "7245550123"}, b5={"kind": "transfer", "number": "9911"},
                    b6={"kind": "watch", "person": "nobody"}, b7={"kind": "watch", "person": "ben"}, b8={"kind": "watch", "person": "odd"}, b9={"kind": "intercom", "person": "ada"},
                    b10={"kind": "page", "group": "gone"}, b11={"kind": "page", "group": "g112"}, b12={"kind": "voicemail", "label": "911"}, b13={"kind": "page", "group": "later"},
                    e1={"kind": "line"}), "zz": model.Nothing(kind="none")}
    assert check(layout, who=who)[1] == [
        ("2", "number", "emergency"), ("3", "number", "one_target"), ("4", "number", "one_target"), ("5", "number", "emergency"), ("6", "person", "unknown"), ("7", "person", "unknown"),
        ("7", "person", "private"), ("8", "person", "emergency"), ("9", "", "not_yet"), ("10", "group", "unknown"), ("11", "group", "emergency"), ("12", "label", "emergency_label"),
        ("13", "group", "unknown"), ("e1", "", "not_a_line"), ("zz", "", "no_place")]


def test_the_sentence_about_an_extension_names_that_extension():
    who = Directory(people={"a": Person("Ann", "8112")}, groups={"g": Person("Hall", "211")})
    _out, problems = rules.check(lay(b2={"kind": "watch", "person": "a"}, b3={"kind": "page", "group": "g"}), "org", {}, who, NONE)
    assert [p.message for p in problems] == ["Ann has extension 8112, and many phones take 8112 for an emergency or service number, so it can't be on a button. Give them another extension first.",
                                             "Hall has extension 211, and many phones take 211 for an emergency or service number, so it can't be on a button. Give it another extension first."]


def test_somebody_nobody_may_watch_can_still_be_called_and_the_sentence_has_their_name():
    assert check(lay(b2={"kind": "dial", "person": "ben"}))[1] == []
    _out, problems = rules.check(lay(b2={"kind": "watch", "person": "ben"}), "org", {}, WHO, NONE)
    assert [p.code for p in problems] == ["private"] and "Ben Office" in problems[0].message
    assert problems[0].view() == {"place": "2", "field": "person", "code": "private", "message": problems[0].message}
    assert rules._name(WHO, "nobody") == "this person"


def test_a_button_nobody_touched_stays_whoever_saves():
    """A site's admin saves a layout that names somebody at another site, and one whose person has left: neither is theirs to repair."""
    before = lay(b2={"kind": "watch", "person": "left"}, b3={"kind": "watch", "person": "ben"})
    limited = Directory(WHO.people, WHO.groups, frozenset(), reach=frozenset({"ada"}))
    assert check({**before, **lay(b4={"kind": "watch", "person": "ada"})}, before=before, who=limited)[1] == []
    moved = lay(b5={"kind": "watch", "person": "left"}, b4={"kind": "watch", "person": "ben"})        # dragged to another place: still the same button
    assert check(moved, before=before, who=limited)[1] == []
    assert check(moved, who=limited)[1] == [("5", "person", "unknown"), ("4", "person", "unknown")]


def test_a_models_own_layout_fits_the_model():
    shape = MODELS["GRP2602"]
    assert check(lay(b8={"kind": "voicemail"}, b4={"kind": "line"}), "model", shape=shape)[1] == []
    assert check(lay(b9={"kind": "voicemail"}, b5={"kind": "line"}, e1={"kind": "none"}, m1_1={"kind": "voicemail"}), "model", shape=shape)[1] == [
        ("9", "", "no_place"), ("5", "", "not_a_line"), ("e1", "", "no_place"), ("m1.1", "", "no_place")]
    assert check(lay(m4_40={"kind": "voicemail"}, b9={"kind": "voicemail"}), "model", shape=MODELS["GRP2650"])[1] == []


def test_a_layout_has_an_end():
    many = {f"m{m}.{k}": model.Nothing(kind="none") for m in range(1, 7) for k in range(1, 91)}
    assert check(many)[1] == [("", "", "too_many")]


# ---- which layout wins ----

def test_the_more_specific_layout_wins_button_by_button_and_an_empty_place_is_the_same_as_everybody():
    org = lay(b2={"kind": "park", "slot": 1}, b3={"kind": "park", "slot": 2}, b4={"kind": "voicemail"}, b5={"kind": "watch", "person": "ada"})
    site = lay(b3={"kind": "page", "group": "all"})
    phone_model = lay(b4={"kind": "watch", "person": "ada"})
    person = lay(b5={"kind": "none"}, b6={"kind": "dial", "number": "+17245550123"})
    r = resolve(("org", org), ("site", site), ("model", phone_model), ("person", person))
    assert [(k.n, k.kind, k.value, k.scope) for k in r.keys[:7]] == [
        (1, "line", "", ""), (2, "park", "5901", "org"), (3, "page", "700", "site"), (4, "watch", "101", "model"), (5, "none", "", "person"), (6, "dial", "17245550123", "person"), (7, "none", "", "")]
    assert r.problems == [] and r.any and len(r.keys) == 16 and r.modules == 0
    assert not resolve().any and [k.kind for k in resolve().keys] == ["line"] + ["none"] * 15


def test_button_1_stays_the_line_even_if_a_stored_layout_says_otherwise():
    r = resolve(("person", lay(b1={"kind": "dial", "number": "+17245550123"})))
    assert (r.keys[0].kind, r.keys[0].value) == ("line", "")
    assert resolve(("org", lay(b1={"kind": "line", "label": "Front"}))).keys[0].label == "Front"


def test_labels_are_the_names_until_somebody_writes_one_and_never_longer_than_a_key_takes():
    who = Directory(people={"ada": Person("Ada " + "x" * 60, "101")}, groups=WHO.groups)
    r = resolve(("org", lay(b2={"kind": "watch", "person": "ada"}, b3={"kind": "watch", "person": "ada", "label": "Boss"}, b4={"kind": "park", "slot": 12}, b5={"kind": "voicemail"},
                            b6={"kind": "dial", "number": "+17245550123"}, b7={"kind": "page", "group": "all"})), who=who)
    assert [k.label for k in r.keys[1:7]] == ["Ada " + "x" * 28, "Boss", "Park 12", "Voicemail", "724-555-0123", "Everybody"]


# ---- what can't be on the phone is left empty, and said ----

def test_a_button_that_cannot_be_is_empty_with_the_reason_never_something_else():
    r = resolve(("org", lay(b2={"kind": "watch", "person": "left"}, b3={"kind": "watch", "person": "new"}, b4={"kind": "watch", "person": "ben"}, b5={"kind": "watch", "person": "odd"},
                            b6={"kind": "page", "group": "gone"}, b7={"kind": "page", "group": "later"}, b8={"kind": "intercom", "person": "ada"}, b9={"kind": "line"}, b17={"kind": "voicemail"},
                            b18={"kind": "none"}, e1={"kind": "voicemail"}, m1_1={"kind": "voicemail"})))
    assert [(p.place, p.code) for p in r.problems] == [("2", "gone"), ("3", "not_live"), ("4", "private"), ("5", "emergency"), ("6", "gone"), ("7", "not_live"), ("8", "not_yet"), ("9", "not_a_line"),
                                                       ("17", "no_room"), ("e1", "no_room"), ("m1.1", "no_room")]
    assert all(k.kind == "none" and k.value == "" and k.label == "" for k in r.keys[1:]) and r.modules == 0


def test_a_number_the_phone_system_blocks_stays_on_the_button_with_a_note():
    r = resolve(("org", lay(b2={"kind": "dial", "number": "+442079460000"}, b3={"kind": "transfer", "number": "+17245550123"})))
    assert [(k.kind, k.value) for k in r.keys[1:3]] == [("dial", "011442079460000"), ("transfer", "17245550123")] and [p.code for p in r.problems] == ["blocked"]


def test_something_stored_that_may_not_be_on_a_button_any_more_is_left_out_not_sent():
    """A layout from before a rule changed (written past the check, as such a one would be): the button is empty, says why, and nothing breaks."""
    r = resolve(("org", {"2": model.Dial(kind="dial", number="911"), "3": model.Transfer(kind="transfer", number="+17249110123")}))
    assert [(k.kind, k.value) for k in r.keys[1:3]] == [("none", ""), ("none", "")] and [(p.place, p.code) for p in r.problems] == [("2", "emergency"), ("3", "bad_number")]


def test_a_name_with_911_in_it_is_not_a_label():
    who = Directory(people={"desk": Person("Dial 911 desk", "120")})
    r = resolve(("org", lay(b2={"kind": "watch", "person": "desk"}, b3={"kind": "watch", "person": "desk", "label": "Desk"})), who=who)
    assert [(k.kind, k.value, k.label) for k in r.keys[1:3]] == [("watch", "120", "120"), ("watch", "120", "Desk")] and [(p.place, p.code) for p in r.problems] == [("2", "emergency_label")]


def test_a_label_holds_nothing_the_engine_would_run():
    """A phone may say a button's label in the call it makes (VOX-ATK-2, app/document/names.py). An ordinary `$`, `&` or `#` stays."""
    who = Directory(people={"bad": Person("Ann ${lua ~x()}", "101"), "fine": Person("Bolt & Co #1 $", "102"), "hidden": Person("Desk 9${11}", "120")})
    r = resolve(("org", lay(b2={"kind": "watch", "person": "bad"}, b3={"kind": "watch", "person": "fine"}, b4={"kind": "watch", "person": "fine", "label": "&#36;{hostname}"},
                            b5={"kind": "watch", "person": "hidden"})), who=who)
    assert [k.label for k in r.keys[1:5]] == ["Ann lua ~x()", "Bolt & Co #1 $", "#36;hostname", "120"]
    assert [(p.place, p.code) for p in r.problems] == [("5", "emergency_label")]          # looked at as it would be on the phone


def test_an_invisible_character_that_was_pasted_along_is_left_out():
    """U+FFFF isn't allowed in XML at all: with it in a name, the maker's service couldn't read the file, and the phone would never get its buttons."""
    who = Directory(people={"p": Person("Ann\uffff O\u200bre\u2028\x85", "101"), "c": Person("９\u200b１１ desk", "120"), "r": Person("$\u200b{hostname}", "121")})
    r = resolve(("org", lay(b2={"kind": "watch", "person": "p"}, b3={"kind": "watch", "person": "c"}, b4={"kind": "voicemail", "label": "\u200b"},
                            b5={"kind": "watch", "person": "r"})), who=who)
    assert [k.label for k in r.keys[1:5]] == ["Ann Ore", "120", "", "hostname"] and [(p.place, p.code) for p in r.problems] == [("3", "emergency_label")]


def test_intercom_only_where_the_phone_system_can():
    layout = lay(b2={"kind": "intercom", "person": "ada"})
    assert check(layout, engine=ALL)[1] == [] and [(k.kind, k.value) for k in resolve(("org", layout), engine=ALL).keys[1:2]] == [("intercom", "101")]


def test_a_side_module_is_there_when_a_button_is_on_it_and_not_for_an_empty_one():
    r = resolve(("person", lay(m2_40={"kind": "voicemail"}, m3_1={"kind": "none"})), shape="GRP2650")
    assert r.modules == 2 and len(r.keys) == 56 + 80 and r.keys[-1].place == "m2.40" and r.keys[-1].kind == "voicemail"
    assert resolve(("person", lay(m5_1={"kind": "voicemail"})), shape="GRP2650").modules == 4            # it takes four; the fifth is said to have no room
    assert resolve(("person", lay(e1={"kind": "voicemail"}, e24={"kind": "voicemail"})), shape="GRP2614").keys[-1].place == "e24"


# ---- the last look, and the fingerprint ----

def line():
    return Key("main", 0, 1, "line")


@pytest.mark.parametrize("bad", [
    Key("main", 0, 2, "dial", "911"), Key("main", 0, 2, "dial", "9911"), Key("main", 0, 2, "watch", "112"), Key("main", 0, 2, "transfer", "988"), Key("main", 0, 2, "page", "8911"),
    Key("main", 0, 2, "intercom", "211"), Key("main", 0, 2, "dial", "*67911"), Key("main", 0, 2, "dial", ""), Key("main", 0, 2, "dial", "17245550123,911"), Key("main", 0, 2, "park", "5900"),
    Key("main", 0, 2, "voicemail", "911"), Key("main", 0, 2, "none", "911"), Key("main", 0, 2, "speed", "101"), Key("main", 0, 2, "voicemail", "*97", "911"), Key("main", 0, 2, "voicemail", "*97", "９_1_1"), Key("main", 0, 2, "line", "911")])
def test_the_last_look_stops_whatever_got_past_the_rules(bad):
    with pytest.raises(ValueError, match="would not be safe"):
        rules.guard([line(), bad])


def test_the_last_look_wants_the_line_first():
    for keys in ([Key("main", 0, 2, "none")], [Key("main", 0, 1, "voicemail", "*97")]):
        with pytest.raises(ValueError, match="own line"):
            rules.guard(keys)
    rules.guard([])
    rules.guard([line(), Key("main", 0, 2, "park", "5999", "Park 99"), Key("module", 1, 1, "dial", "011442079460000", "London")])


def test_the_fingerprint_is_of_what_the_phone_gets_not_of_whose_layout_it_was():
    b = {"b2": {"kind": "watch", "person": "ada"}}
    one, other = resolve(("org", lay(**b))), resolve(("person", lay(**b)))
    assert rules.digest(one.keys, NONE) == rules.digest(other.keys, NONE) != rules.digest(one.keys, ALL)
    assert rules.digest(one.keys, NONE) != rules.digest(resolve(("org", lay(b3=b["b2"]))).keys, NONE)
    renamed = Directory(people={"ada": Person("Ada New", "101")})
    assert rules.digest(resolve(("org", lay(**b)), who=renamed).keys, NONE) != rules.digest(one.keys, NONE)        # a new name is a new label


# ---- the phones ----

GRANDSTREAMS = {m: s for m, s in MODELS.items() if s.vendor == "grandstream"}


def test_every_yealink_with_keys_is_drawn_as_its_catalog_says():
    for name, m in catalog.MODELS.items():
        s = MODELS.get(name)
        assert (s is None) == (m.keys == 0), name
        if s is not None:
            assert (s.vendor, s.main.keys, s.main.left + s.main.right, s.modules, s.module_name, s.module.keys if s.module else 0) == (
                "yealink", m.keys, m.page, m.modules, m.module, catalog.MODULE_KEYS.get(m.module, 0)), name
    assert [shapes.clean(x) for x in ("SIP-T46S", "t42s", "Yealink T54W", "CP960")] == ["T46S", "T42S", "T54W", "CP960"] and shapes.of("yealink", "CP960") is None


def test_the_grandstream_models_have_the_keys_their_guides_say():
    """Grandstream's VPK guide (2026-01): fixed and dynamic keys together."""
    assert {m: s.main.keys for m, s in GRANDSTREAMS.items()} == {
        "GRP2602": 8, "GRP2603": 12, "GRP2604": 12, "GRP2610": 8, "GRP2611": 12, "GRP2612": 16, "GRP2613": 24, "GRP2614": 16, "GRP2615": 40, "GRP2616": 24, "GRP2624": 32, "GRP2634": 32, "GRP2636": 48,
        "GRP2650": 56, "GRP2670": 48}
    assert {m: s.extra.keys for m, s in GRANDSTREAMS.items() if s.extra} == {"GRP2604": 10, "GRP2614": 24, "GRP2616": 24, "GRP2634": 10, "GRP2636": 24}
    assert {m for m, s in GRANDSTREAMS.items() if s.modules} == {"GRP2615", "GRP2624", "GRP2650", "GRP2670"} and MODELS["GRP2650"].module.keys == 40
    assert all(1 <= s.lines <= s.main.keys for s in GRANDSTREAMS.values())


def test_a_models_name_with_its_network_letters_is_the_same_phone_and_another_phone_is_not_guessed():
    assert [shapes.clean(m) for m in ("GRP2602G", "grp2612w", " GRP2602P ", "GRP2615 PRO", "GRP2602LITE", "", "HT801")] == ["GRP2602", "GRP2612", "GRP2602", "GRP2615 PRO", "GRP2602LITE", "", "HT801"]
    assert shapes.of("grandstream", "GRP2602G").model == "GRP2602" and shapes.of("yealink", "GRP2602") is None
    assert [shapes.of("grandstream", m) for m in ("GRP2601", "HT801", "GSC3516", "")] == [None] * 4


def test_a_yealink_fits_the_same_model():
    """feature/yealink's numbers (its docs/YEALINK.md): a T46S shows 9 of its 27 keys at a time, 5 on the left and 4 on the right (the tenth turns the page), and takes six modules of 40. The layout,
    the rules and the keys a writer gets are the same."""
    t46s = Shape("yealink", "T46S", Block(5, 4, 3), 27, "color", module=Block(10, 10, 2), modules=6, module_name="EXP40")
    r = resolve(("org", lay(b2={"kind": "watch", "person": "ada"}, b27={"kind": "park", "slot": 1}, m6_40={"kind": "voicemail"})), shape=t46s)
    assert len(r.keys) == 27 + 6 * 40 and r.problems == [] and r.modules == 6
    assert [(k.module, k.n, k.kind, k.value) for k in r.keys if k.kind != "none"] == [(0, 1, "line", ""), (0, 2, "watch", "101"), (0, 27, "park", "5901"), (6, 40, "voicemail", "*97")]
    assert t46s.view()["main"] == {"left": 5, "right": 4, "pages": 3, "paper": False}


def test_the_shapes_the_web_app_is_tested_with_are_these():
    """After a change of app/buttons/shapes.py: one line per model, `json.dumps(shape.view())`, in the order of their names."""
    kept = json.loads((Path(__file__).resolve().parents[3] / "contract" / "phone-buttons" / "shapes.json").read_text())
    assert kept == [s.view() for s in sorted(MODELS.values(), key=lambda s: s.model)]
