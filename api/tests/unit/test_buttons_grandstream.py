"""A phone's buttons as Grandstream's GRP26xx phones take them (app/buttons/grandstream.py), against Grandstream's own parameter numbers (contract/gdms/grandstream-keys.json) and the fake GDMS."""
from __future__ import annotations

import json
from pathlib import Path
from xml.etree import ElementTree

import pytest

from app.buttons import grandstream as g
from app.buttons import model, rules
from app.buttons.rules import Directory, Engine, Key, Person
from app.buttons.shapes import MODELS as ALL
from app.document.model import Calling
from app.gdms.client import Credentials, GdmsClient
from tests.fake_gdms import FakeGdms

PINS = json.loads((Path(__file__).resolve().parents[3] / "contract" / "gdms" / "grandstream-keys.json").read_text())
WHO = Directory(people={"ada": Person("Ada & Co <1>", "101"), "ben": Person("Ben", "102")}, groups={"all": Person("Everybody", "700")})
MODELS = {n: s for n, s in ALL.items() if s.vendor == "grandstream"}
MAC = "00:0B:82:ED:16:CF"
EVERY_KIND = {"2": {"kind": "watch", "person": "ben"}, "3": {"kind": "park", "slot": 7}, "4": {"kind": "voicemail"}, "5": {"kind": "transfer", "number": "+17245550123"}, "6": {"kind": "page", "group": "all"},
              "7": {"kind": "dial", "person": "ada"}, "8": {"kind": "dial", "number": "+442079460000", "label": "London"}}


def keys(name, buttons, engine=Engine()):
    return rules.resolve(MODELS[name], [("org", model.parse(buttons))], WHO, engine, Calling()).keys


def values(name, buttons, engine=Engine(), clear=0):
    return dict(g.settings(MODELS[name], keys(name, buttons, engine), engine, clear))


# ---- the numbers ----

def test_every_keys_parameters_are_grandstreams_own():
    for n, p in PINS["main"].items():
        assert list(g.parameters("main", 0, int(n))) == p, n
    for n, p in PINS["extra"].items():
        assert list(g.parameters("extra", 0, int(n))) == p, n
    for n, p in PINS["module"].items():
        module, key = divmod(int(n) - 1, 40)
        assert list(g.parameters("module", module + 1, key + 1)) == p, n
    assert (len(PINS["main"]), len(PINS["extra"]), len(PINS["module"])) == (56, 24, 160)
    assert max(s.main.keys for s in MODELS.values()) == 56 and max(s.extra.keys for s in MODELS.values() if s.extra) == 24
    of = {"none": "none", "dial": "speeddial", "page": "speeddial", "watch": "blf", "voicemail": "voicemail", "transfer": "transfer", "intercom": "intercom", "park": "monitoredcallpark", "line": "line"}
    assert g.MODES == {ours: PINS["modes"][theirs] for ours, theirs in of.items()} and set(g.MODES) == set(model.KINDS)
    assert set(g.FIXED) == set(PINS["settings"])


def test_no_two_keys_share_a_parameter():
    spots = [("main", 0, n) for n in range(1, 57)] + [("extra", 0, n) for n in range(1, 25)] + [("module", m, n) for m in range(1, 5) for n in range(1, 41)]
    every = [p for s in spots for p in g.parameters(*s)]
    assert len(every) == len(set(every)) == 240 * 4 and not {f"P{p}" for p in every} & set(g.FIXED)


# ---- what is sent, model by model ----

@pytest.mark.parametrize("name", sorted(MODELS))
def test_every_model_gets_all_of_its_keys_in_order_and_nothing_else(name):
    """Also the empty ones: a key left out would remove every key after it, and what was on it before would stay."""
    shape = MODELS[name]
    out = g.settings(shape, keys(name, EVERY_KIND), Engine())
    names = [p for p, _v in out]
    assert len(names) == len(set(names)) and set(names) <= g.ALLOWED
    wanted = [f"P{p}" for spot in shape.places() for p in g.parameters(*spot)]
    assert names == ["P8369", "P6752", "P8374"] + wanted
    got = dict(out)
    modes = [got[f"P{g.parameters(*spot)[0]}"] for spot in shape.places()]
    assert modes[:8] == ["31", "1", "16", "6", "8", "0", "0", "0"] and set(modes[8:]) <= {"-1"}
    assert {got[f"P{g.parameters(*spot)[1]}"] for spot in shape.places()} == {"0"}                 # always the phone's first account


def test_a_grp2602_as_it_is_sent():
    assert values("GRP2602", EVERY_KIND) == {
        "P8369": "2", "P6752": "2", "P8374": "1",
        "P1363": "31", "P1364": "0", "P1465": "", "P1466": "",
        "P1365": "1", "P1366": "0", "P1467": "Ben", "P1468": "102",
        "P1367": "16", "P1368": "0", "P1469": "Park 7", "P1470": "park+*5907",
        "P1369": "6", "P1370": "0", "P1471": "Voicemail", "P1472": "*97",
        "P1371": "8", "P1372": "0", "P1473": "724-555-0123", "P1474": "17245550123",
        "P1373": "0", "P1374": "0", "P1475": "Everybody", "P1476": "700",
        "P23800": "0", "P23801": "0", "P23802": "Ada & Co <1>", "P23803": "101",
        "P23804": "0", "P23805": "0", "P23806": "London", "P23807": "011442079460000"}


def test_a_grp2612_has_sixteen_keys_and_its_empty_ones_are_switched_off():
    got = values("GRP2612", {"16": {"kind": "park", "slot": 1}})
    assert (got["P23836"], got["P23839"]) == ("16", "park+*5901") and got["P23832"] == "-1" and "P23840" not in got
    assert sum(v == "-1" for k, v in got.items()) == 14


def test_the_keys_on_the_body_and_on_side_modules():
    got = values("GRP2614", {"e1": {"kind": "watch", "person": "ben"}, "e24": {"kind": "voicemail"}})
    assert (got["P323"], got["P301"], got["P303"]) == ("1", "0", "102") and (got["P1460"], got["P1463"]) == ("6", "*97")
    got = values("GRP2650", {"m2.1": {"kind": "watch", "person": "ben"}})
    assert (got["P23200"], got["P23203"]) == ("1", "102") and got["P23000"] == "-1" and "P23400" not in got
    # A module that had buttons before and has none now is emptied, not forgotten.
    assert "P23000" not in values("GRP2650", {}) and values("GRP2650", {}, clear=1)["P23000"] == "-1"
    assert values("GRP2602", {}, clear=2).keys() == values("GRP2602", {}).keys()                  # this phone takes none


def test_answering_for_a_colleague_only_where_the_phone_system_can():
    """Without a code for it the phone's own is switched off: pressed while a colleague rings, it would dial **102, which nothing on the phone system answers."""
    assert values("GRP2602", EVERY_KIND)["P6752"] == "2" and "P1347" not in values("GRP2602", EVERY_KIND)
    can = values("GRP2602", EVERY_KIND, Engine(pickup=True))
    assert (can["P6752"], can["P1347"]) == ("1", "**")


def test_intercom_is_the_phones_own_kind():
    got = values("GRP2602", {"2": {"kind": "intercom", "person": "ben"}}, Engine(intercom=True))
    assert (got["P1365"], got["P1468"]) == ("10", "102")


# ---- 911 and the keypad ----

# What decides how a GRP26xx dials, whose line it uses and what it treats as an emergency (Grandstream's templates): the account's switch, server, names and passwords, dial plans,
# the emergency numbers of the keypad lock and of its E911 service, off-hook auto dial, keys 0-9.
DIALING = {"P271", "P47", "P35", "P36", "P34", "P3", "P48", "P290", "P459", "P559", "P8385", "P8597", "P8580", "P71", "P4210", "P1357"} | {f"P{n}" for n in range(8682, 8722)}


def test_nothing_that_decides_how_the_keypad_dials_can_ever_be_in_the_file():
    assert not DIALING & g.ALLOWED
    for name in MODELS:
        for engine in (Engine(), Engine(True, True)):
            assert not DIALING & set(values(name, EVERY_KIND, engine, clear=4))


def test_the_phone_can_always_hold_a_call_and_make_another_whatever_is_on_its_keys():
    """Account mode in every file, also one with no buttons: in line mode a phone with one line key has one line."""
    assert all(values(name, b)["P8369"] == "2" for name in MODELS for b in ({}, EVERY_KIND)) and "P8369" in g.FIXED


def test_a_setting_that_is_not_a_buttons_stops_the_file(monkeypatch):
    monkeypatch.setitem(g.MODES, "none", -1)
    monkeypatch.setattr(g, "ALLOWED", g.ALLOWED - {"P1468"})
    with pytest.raises(ValueError, match="not a button's"):
        values("GRP2602", {})


def test_an_unsafe_key_stops_the_file():
    with pytest.raises(ValueError, match="would not be safe"):
        g.settings(MODELS["GRP2602"], [Key("main", 0, 1, "line"), Key("main", 0, 2, "dial", "911")], Engine())
    with pytest.raises(ValueError, match="own line"):
        g.settings(MODELS["GRP2602"], [Key("main", 0, 1, "none")], Engine())


# ---- the file, and GDMS ----

def test_the_file_is_the_form_gdms_reads_and_a_name_cannot_break_it():
    xml = g.build_xml("00-0b-82-ed-16-cf", [("P1467", "Ada & Co <1> \"x\""), ("P1468", "101")])
    assert xml == (b'<?xml version="1.0" encoding="UTF-8"?><gs_provision version="1"><mac>000B82ED16CF</mac><config version="1"><P1467>Ada &amp; Co &lt;1&gt; "x"</P1467><P1468>101</P1468>'
                   b"</config></gs_provision>")
    assert ElementTree.fromstring(xml).findtext("config/P1467") == 'Ada & Co <1> "x"'


@pytest.fixture()
def gdms():
    fake = FakeGdms()
    site = fake.op_site_add({"siteName": "S"}, {})["id"]
    fake.op_device_add([{"mac": MAC, "sn": "20EYZK0JA0ED16CF", "siteId": site, "deviceName": "x"}], {})
    return fake


@pytest.fixture()
def writer(gdms):
    creds = Credentials(host="www.gdms.cloud", client_id=gdms.client_id, client_secret=gdms.client_secret, username=gdms.username, password_hash=gdms.password_hash, org_id=gdms.org_id)
    return g.Gdms(GdmsClient(creds, transport=gdms, clock=gdms.clock, sleep=lambda s: None))


def test_what_gdms_knows_of_a_phone(gdms, writer):
    assert writer.look(MAC) == {"online": False, "current": True, "since": ""} and writer.look("000B82000000") is None
    gdms.power_on(MAC)
    assert writer.look(MAC) == {"online": True, "current": True, "since": "2026-12-12 10:00:00"}


@pytest.mark.parametrize("status, busy", [("Idle", False), ("", False), ("InCall", True), ("Ringing", True), ("Hold", True), ("Calling", True), ("Connecting", True), ("Disconnecting", True)])
def test_a_phone_on_a_call(gdms, writer, status, busy):
    assert writer.on_call(MAC) is False                                   # no line on it: nothing to interrupt
    server = gdms.op_sip_server_add({"serverName": "s", "sipServer": "x.test"}, {})["id"]
    account = gdms.op_sip_account_add_single({"sipServerId": server, "sipUserId": "101"}, {})["id"]
    gdms.devices["000B82ED16CF"]["lines"] = {1: account}
    gdms.call_status["000B82ED16CF"] = status
    assert writer.on_call(MAC) is busy


def test_the_file_reaches_the_phone_through_gdms(gdms, writer):
    gdms.power_on(MAC)
    shape = MODELS["GRP2602"]
    writer.send(MAC, shape, keys("GRP2602", EVERY_KIND), Engine(), 0)
    (call,) = gdms.config_calls
    assert call["mac"] == "000B82ED16CF" and call["apply"] is True and gdms.settings(MAC) == values("GRP2602", EVERY_KIND)
    seen = writer.look(MAC)
    assert seen["current"] and seen["since"] != "2026-12-12 10:00:00"
