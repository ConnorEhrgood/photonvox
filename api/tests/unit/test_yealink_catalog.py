"""The Yealink phones PhotonVox knows (app/yealink/catalog.py) and the writer of their buttons (app/yealink/buttons.py)."""
import pytest

from app.monitor.useragent import parse_user_agent
from app.yealink import buttons, catalog
from app.yealink.buttons import Button, ButtonError


@pytest.mark.parametrize("agent, want", [
    ("Yealink SIP-T46S 66.86.0.15 00:15:65:26:7d:b9", ("T46S", "66.86.0.15", "001565267DB9")),
    ("Yealink SIP-T56A  58.80.0.25 001565f429a4", ("T56A", "58.80.0.25", "001565F429A4")),
    ("Yealink SIP-T46S 66.86.0.15", ("T46S", "66.86.0.15", "")),
    ("Yealink CP960 73.86.0.165", ("CP960", "73.86.0.165", "")),
    ("Yealink W70B 146.85.0.20", ("W70B", "146.85.0.20", "")),
    ("Yealink SIP-T46S 66.86.0.15 00:15:65:26:7d", ("", "", "")),
    ("curl/8.1", ("", "", "")), ("", ("", "", "")),
])
def test_what_a_phone_calls_itself(agent, want):
    got = catalog.read_agent(agent)
    assert (got.model, got.firmware, got.mac) == want


def test_the_monitor_knows_a_yealink_by_the_same_name():
    ua = parse_user_agent("Yealink SIP-T46S 66.86.0.15")
    assert (ua.kind, ua.vendor, ua.model, ua.firmware) == ("desk", "Yealink", "T46S", "66.86.0.15")


@pytest.mark.parametrize("raw, want", [("SIP-T46S", "T46S"), ("t46s", "T46S"), ("Yealink SIP T48S", "T48S"), ("CP-960", "CP960"), ("GRP2602", ""), ("", ""), ("T46S\nx", "")])
def test_a_models_name(raw, want):
    assert catalog.clean_model(raw) == want


def test_an_unknown_model_gets_its_line_and_nothing_else():
    m = catalog.of("T99X")
    assert m is catalog.UNKNOWN and buttons.capacity(m) == 0
    assert buttons.lines(m, [])[0] == ("linekey.1.type", "15")


def test_cordless_bases_are_told_apart():
    assert all(catalog.is_dect(m) for m in ("W60B", "W70B", "W80DM", "W90", "W52P", "W60P", "AX83H")) and not any(catalog.is_dect(m) for m in ("T46S", "CP960", ""))


@pytest.mark.parametrize("wanted, has, want", [("66.86.0.165", "66.86.0.15", True), ("66.86.0.15", "66.86.0.15", False), ("66.84.0.121", "66.86.0.15", False),
                                               ("108.86.0.90", "66.86.0.15", False), ("66.86.0.165", "", False), ("latest", "66.86.0.15", False)])
def test_only_newer_firmware_of_the_same_family(wanted, has, want):
    assert catalog.newer(wanted, has) is want


def test_which_phones_a_factory_reset_would_lose():
    assert "too old" in catalog.redirect_problem("T46S", "66.82.0.20") and catalog.redirect_problem("T46S", "66.84.0.121") == ""
    assert "no longer answers this model" in catalog.redirect_problem("T46G", "28.83.0.120") and "no longer answers" in catalog.redirect_problem("SIP-T54S", "70.84.0.70")
    assert catalog.redirect_problem("T46U", "108.83.0.1") == catalog.redirect_problem("T46S", "") == catalog.redirect_problem("T46S", "28.83.0.1") == ""


def test_yealinks_mac_prefixes():
    assert catalog.is_yealink("001565123456") and catalog.is_yealink("805EC0123456") and not catalog.is_yealink("000B82123456")


# ---- buttons ----

def got(model, *b):
    return dict(buttons.lines(catalog.of(model), b))


@pytest.mark.parametrize("model, keys, capacity", [("T42S", 15, 14), ("T46S", 27, 266), ("T48S", 29, 268), ("T46U", 27, 206), ("T31P", 2, 1), ("CP960", 0, 0), ("T30", 0, 0)])
def test_how_many_buttons_fit(model, keys, capacity):
    m = catalog.of(model)
    assert m.keys == keys and buttons.capacity(m) == capacity
    assert sum(k.endswith(".type") for k in got(model)) == keys           # with no buttons, every key of the phone is written and no module's


def test_buttons_go_on_the_next_free_key_or_the_one_named():
    s = got("T42S", Button("watch", "101", "Ada"), Button("dial", "7245550100", "Supplier", n=5), Button("park", "5901", "Park 1"), Button("page", "170"), Button("voicemail"),
            Button("dnd"), Button("line", n=1), Button("transfer"), Button("transfer", "102"))
    assert (s["linekey.1.type"], s["linekey.1.line"], s["linekey.1.value"]) == ("15", "1", "")
    assert (s["linekey.2.type"], s["linekey.2.value"], s["linekey.2.label"], s["linekey.2.extension"]) == ("16", "101", "Ada", "")
    assert (s["linekey.3.type"], s["linekey.3.value"]) == ("16", "park+*5901")
    assert (s["linekey.4.type"], s["linekey.4.value"]) == ("13", "170")
    assert (s["linekey.5.type"], s["linekey.5.value"], s["linekey.5.label"]) == ("13", "7245550100", "Supplier")
    assert (s["linekey.6.type"], s["linekey.6.value"]) == ("12", "*97")
    assert (s["linekey.7.type"], s["linekey.7.line"], s["linekey.7.value"]) == ("5", "", "")
    assert [(s[f"linekey.{k}.type"], s[f"linekey.{k}.value"]) for k in (8, 9)] == [("3", ""), ("3", "102")]
    assert all(s[f"linekey.{k}.type"] == "0" for k in range(10, 16))        # what a previous provider left there is switched off


def test_a_pickup_code_goes_with_the_lamps_where_a_phone_system_has_one():
    s = dict(buttons.lines(catalog.of("T46S"), [Button("watch", "101"), Button("dial", "102")], pickup="**"))
    assert (s["linekey.2.extension"], s["linekey.3.extension"]) == ("**", "")


def test_a_key_module_is_written_whole_once_something_is_on_it():
    s = got("T46S", Button("watch", "101", n=21, module=2))
    assert s["expansion_module.2.key.21.type"] == "16" and s["expansion_module.1.key.40.type"] == "0" and "expansion_module.3.key.1.type" not in s
    s = got("T46S", *[Button("watch", str(200 + n)) for n in range(30)])   # 26 on the phone, the rest on the first module
    assert s["linekey.27.value"] == "225" and s["expansion_module.1.key.1.value"] == "226" and s["expansion_module.1.key.5.type"] == "0"


@pytest.mark.parametrize("model, button, say", [
    ("T46S", Button("dial", "911"), "always dialed on the keypad"), ("T46S", Button("dial", "9911"), "always dialed"), ("T46S", Button("dial", "988"), "always dialed"),
    ("T46S", Button("dial", "12;rm"), "can't be put on a dial button"), ("T46S", Button("watch", "911"), "always dialed"), ("T46S", Button("watch", "0"), "watch button"),
    ("T46S", Button("park", "5900"), "park button"), ("T46S", Button("shout"), "There is no"), ("T46S", Button("dnd", n=28), "no such key (28)"),
    ("T42S", Button("dnd", n=1, module=1), "no such key"), ("T46S", Button("dnd", n=1, module=7), "no such key"), ("CP960", Button("dnd"), "room for 0"), ("T46S", Button("dnd", n=1), "phone's own line"),
])
def test_what_a_button_can_not_be(model, button, say):
    with pytest.raises(ButtonError, match=".*") as e:
        got(model, button)
    assert say in str(e.value)


def test_two_buttons_on_one_key_are_refused():
    with pytest.raises(ButtonError, match="Two buttons are on key 3"):
        got("T46S", Button("dnd", n=3), Button("hold", n=3))
