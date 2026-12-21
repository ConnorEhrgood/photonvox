"""A paging speaker's allow list (app/phones/paging.py, CRITICAL): who counts as a speaker, what a list may hold, the file that is sent, and the one value PhotonVox
sends for "a number that is not on the list": 0, block."""
import json
from xml.etree import ElementTree

import pytest

from app.gdms.errors import GdmsError
from app.phones import paging


@pytest.mark.parametrize("model,ok", [("GSC3516", True), ("GSC3506", True), ("gsc3516", True), (" GSC3510 ", True), ("GSC35", True), ("GSC3610", False),
                                      ("GRP2602", False), ("HT801", False), ("", False), (None, False), ("XGSC3516", False)])
def test_only_a_gsc35_model_is_a_paging_speaker(model, ok):
    assert paging.supported(model) is ok


def test_the_refusals_come_in_this_order_with_plain_sentences():
    assert paging.refusal("GSC3516", "ready", True) is None
    assert paging.refusal("GRP2602", "ready", True)[1] == "not_a_speaker" and paging.refusal("", "ready", False)[1] == "not_a_speaker"
    for state in ("enrolling", "failed", "removing", "removed"):
        assert paging.refusal("GSC3516", state, True)[1] == "not_ready"
    assert paging.refusal("GSC3516", "ready", False)[:2] == (409, "no_gdms") and paging.refusal("GSC3516", "removed", False)[1] == "not_ready"


def test_a_list_is_trimmed_in_order_and_names_are_optional():
    got = paging.clean([{"number": " 101 ", "name": "  Ada Front "}, {"number": "+17245550100"}, {"number": "*72", "name": None}])
    assert got == [{"number": "101", "name": "Ada Front"}, {"number": "+17245550100", "name": ""}, {"number": "*72", "name": ""}]
    assert paging.clean([]) == []


@pytest.mark.parametrize("number", ["", " ", "1", "abc", "10 1", "+", "++101", "1234567890123456", "+1234567890123456", "*", "*abc", "**72", "*1234567890123456", "10-1", "１０１", "101\n102"])
def test_a_number_the_speaker_cannot_match_is_refused_with_its_place(number):
    with pytest.raises(paging.ListError) as e:
        paging.clean([{"number": "100"}, {"number": number}])
    assert e.value.code == "bad_number" and e.value.index == 1 and "number" in str(e.value)


@pytest.mark.parametrize("number", ["10", "101", "123456789012345", "+12", "+123456789012345", "*7", "*72", "*12345678901234"])
def test_numbers_of_the_allowed_shapes_pass(number):
    assert paging.clean([{"number": number}])[0]["number"] == number


def test_the_limits_duplicates_and_names():
    paging.clean([{"number": str(1000 + i)} for i in range(150)])
    with pytest.raises(paging.ListError) as e:
        paging.clean([{"number": str(1000 + i)} for i in range(151)])
    assert e.value.code == "too_many" and e.value.index is None and "150" in str(e.value)
    with pytest.raises(paging.ListError) as e:
        paging.clean([{"number": "101"}, {"number": "102"}, {"number": " 101 "}])
    assert (e.value.code, e.value.index) == ("duplicate", 2)
    assert paging.clean([{"number": "101", "name": "x" * 64}])[0]["name"] == "x" * 64
    with pytest.raises(paging.ListError) as e:
        paging.clean([{"number": "101", "name": "x" * 65}])
    assert e.value.code == "name_too_long"
    for bad in ("Ada\x07", "Ada\x00", "A\u200bda", "Ada\u2028B", "Ada\u2029B", "line\nbreak", "tab\there"):
        with pytest.raises(paging.ListError) as e:
            paging.clean([{"number": "101", "name": bad}])
        assert e.value.code == "bad_name", repr(bad)


def test_the_list_text_is_the_compact_json_pairs_the_speaker_page_writes():
    assert paging.list_text([{"number": "101", "name": "User 1"}]) == '[["101","User 1"]]'
    assert paging.list_text([{"number": "101", "name": ""}, {"number": "+1724", "name": "José"}]) == '[["101",""],["+1724","José"]]'
    assert paging.list_text([]) == "[]"


def test_the_file_is_the_proven_one_for_the_proven_list():
    xml = paging.build_xml("EC:74:D7:C1:B7:28", [{"number": "101", "name": "User 1"}])
    assert xml == ('<?xml version="1.0" encoding="UTF-8"?><gs_provision version="1"><mac>EC74D7C1B728</mac><config version="1">'
                   '<P22313>[["101","User 1"]]</P22313><P22209>0</P22209></config></gs_provision>').encode()


def test_the_file_is_well_formed_for_awkward_names_and_always_blocks_everyone_else():
    tricky = [{"number": "101", "name": 'Ada "Boss" & <Co> \'x\''}, {"number": "102", "name": "José ñ 日本"}, {"number": "103", "name": "]]></P22313>"}]
    xml = paging.build_xml("ec74d7c1b728", paging.clean(tricky))
    root = ElementTree.fromstring(xml)
    assert root.tag == "gs_provision" and root.findtext("mac") == "EC74D7C1B728"
    assert json.loads(root.find("config").findtext("P22313")) == [[t["number"], t["name"]] for t in tricky]
    assert root.find("config").findtext("P22209") == "0" == paging.BLOCK_THE_REST
    assert [c.tag for c in root.find("config")] == ["P22313", "P22209"]                  # nothing else is ever set
    assert paging.build_xml("EC74D7C1B728", []).count(b"<P22313>[]</P22313>") == 1


def test_the_action_value_is_zero_in_every_file_whatever_the_list():
    for allow in ([], [{"number": "101", "name": ""}], [{"number": str(1000 + i), "name": "n"} for i in range(150)]):
        assert ElementTree.fromstring(paging.build_xml("EC74D7C1B728", allow)).find("config").findtext("P22209") == "0"


class Spy:
    def __init__(self):
        self.calls = []

    def config_xml(self, mac, xml, apply=True):
        self.calls.append((mac, xml, apply))


def test_push_sends_the_whole_file_applied_and_never_for_another_model():
    spy = Spy()
    paging.push(spy, "EC74D7C1B728", "GSC3516", [{"number": "101", "name": ""}])
    assert spy.calls == [("EC74D7C1B728", paging.build_xml("EC74D7C1B728", [{"number": "101", "name": ""}]), True)]
    for model in ("GRP2602", "", "HT801"):
        with pytest.raises(ValueError):
            paging.push(spy, "EC74D7C1B728", model, [])
    assert len(spy.calls) == 1


def test_the_words_for_a_failed_send_have_no_full_stop_and_a_dead_network_is_not_blamed_on_gdms_codes():
    assert paging.words(GdmsError(None, "ConnectError", transient=True)) == "GDMS did not answer just now"
    assert paging.words(GdmsError(50004, "x", transient=True)) == "GDMS did not answer just now"
    one = paging.words(GdmsError(30014, "x"))
    assert one and not one.endswith(".") and "device" in one
    assert paging.SAVED_BUT.format(why=one).startswith("Saved, but the speaker was not updated: ") and paging.SAVED_BUT.format(why=one).endswith(". Try again.")
    assert paging.words(GdmsError(99999, "x")) == "GDMS refused the change (Photon has been told)"
