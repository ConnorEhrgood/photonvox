"""PhotonVox's Telnyx client (app/carrier/telnyx.py) against the fake Telnyx (tests/fake_telnyx.py): each call's request exactly, each answer's reading,
which calls are tried again and which never are, the sentence each failure becomes, and that the key is nowhere but the Authorization header."""
import json
import logging

import pytest

from app.carrier import telnyx
from app.carrier.telnyx import Address, NumberQuery, TelnyxClient, TelnyxError, cents, is_registered, parse_emergency, plain
from tests.fake_telnyx import CONNECTION_ID, DEFAULT_KEY, PROFILE_ID, FakeTelnyx

ADDR = Address("57 East Chestnut Street", "", "Washington", "PA", "15301")


class Script:
    """A transport that answers from a list (status, json) in order, or raises what the list holds; records what it was asked."""

    def __init__(self, *answers):
        self.answers, self.calls = list(answers), []

    def __call__(self, method, url, query, body, timeout, headers):
        self.calls.append((method, url, dict(query), body, timeout, dict(headers)))
        a = self.answers.pop(0)
        if isinstance(a, Exception):
            raise a
        return a


def client(*answers):
    sleeps = []
    t = Script(*answers)
    return TelnyxClient("KEY_secret_abcdefghijklmnop", transport=t, sleep=sleeps.append), t, sleeps


@pytest.fixture()
def fake():
    return FakeTelnyx()


# ---- the account ----

def test_the_balance_is_read_as_telnyx_writes_it(fake):
    b = fake.client().balance()
    assert (b.balance, b.available_credit, b.currency) == ("50.00", "50.00", "USD") and b.as_dict()["currency"] == "USD"
    call = fake.calls[0]
    assert (call["method"], call["path"], call["body"]) == ("GET", "/balance", None)


def test_the_connection_and_the_profile_are_found_by_name_across_pages(fake):
    fake.connections = [{"id": str(i), "connection_name": f"c{i}"} for i in range(150)] + [{"id": CONNECTION_ID, "connection_name": "photonvox-live-a"}]
    c = fake.client()
    assert c.find_connection("photonvox-live-a").id == CONNECTION_ID
    assert [x["query"]["page[number]"] for x in fake.calls] == ["1", "2"]
    assert c.find_connection("nope") is None and c.find_profile("photonvox-live-a").id == PROFILE_ID and c.find_profile("nope") is None


def test_a_page_that_is_not_json_has_no_match():
    c, _t, _s = client((200, None))
    assert c.find_connection("x") is None


# ---- numbers ----

def test_a_search_sends_exactly_the_filters_asked_for_and_reads_prices_in_cents(fake):
    fake.offer("+17245550123", "1.00", "0.995")
    fake.offer("+17245550124", "2", "1")
    fake.offer("+14125550100", city="Pittsburgh")
    found = fake.client().search(NumberQuery("PA", "724", "Washington", "local", 20))
    assert fake.calls[0]["query"] == {"filter[country_code]": "US", "filter[phone_number_type]": "local", "filter[features][]": "voice", "filter[limit]": "20",
                                      "filter[best_effort]": "false", "filter[administrative_area]": "PA", "filter[national_destination_code]": "724",
                                      "filter[locality]": "Washington"}
    assert [(n.number, n.monthly_cents, n.upfront_cents, n.city, n.state, n.currency) for n in found] == [
        ("+17245550123", 100, 100, "Washington", "PA", "USD"), ("+17245550124", 200, 100, "Washington", "PA", "USD")]
    assert all(n.e911_capable is None for n in found)           # Telnyx's feature list here has no "emergency": not known


def test_a_toll_free_search_without_filters_and_a_limit_kept_between_one_and_fifty(fake):
    fake.offer("+18885550123", kind="toll_free")
    fake.client().search(NumberQuery(type="toll_free", limit=500))
    assert fake.calls[0]["query"]["filter[phone_number_type]"] == "toll_free" and fake.calls[0]["query"]["filter[limit]"] == "50"
    assert "filter[locality]" not in fake.calls[0]["query"]
    fake.client().search(NumberQuery(limit=0))
    assert fake.calls[1]["query"]["filter[limit]"] == "1"


def test_a_number_that_lists_emergency_among_its_features_is_marked_capable(fake):
    fake.features = ("voice", "emergency")
    fake.offer("+17245550123")
    assert fake.client().search(NumberQuery("PA"))[0].e911_capable is True


def test_a_result_without_a_price_is_not_offered():
    c, _t, _s = client((200, {"data": [{"phone_number": "+17245550123", "cost_information": {}}, {"phone_number": "+17245550124"},
                                       {"phone_number": "+17245550125", "cost_information": {"monthly_cost": "1.00", "upfront_cost": "1.00"},
                                        "region_information": [{"region_type": "state", "region_name": "PA"}], "features": ["voice"]}]}))
    got = c.search(NumberQuery("PA"))
    assert [(n.number, n.city, n.state, n.features) for n in got] == [("+17245550125", "", "PA", ("voice",))]


def test_the_price_of_one_number_is_read_by_an_exact_match(fake):
    fake.offer("+17245550123", "1.50", "2.25")
    fake.offer("+17245550133")
    n = fake.client().available("+17245550123")
    assert (n.number, n.monthly_cents, n.upfront_cents) == ("+17245550123", 150, 225)
    assert fake.calls[0]["query"] == {"filter[phone_number][contains]": "7245550123", "filter[country_code]": "US", "filter[limit]": "5"}
    assert fake.client().available("+17245559999") is None


def test_a_number_on_the_account_is_found_with_its_connection_and_911_settings(fake):
    fake.put_number("+17243504845")
    n = fake.client().find_number("+17243504845")
    assert (n.number, n.status, n.connection_id, n.emergency.enabled, n.emergency.status) == ("+17243504845", "active", CONNECTION_ID, False, "disabled")
    assert fake.calls[0]["query"] == {"filter[phone_number]": "+17243504845"}
    assert fake.client().find_number("+17245550000") is None


def test_an_order_is_one_post_with_the_connection_and_a_reference_and_is_read_until_it_ends(fake):
    c = fake.client()
    o = c.order("+17245550123", CONNECTION_ID, "photonvox:+17245550123")
    assert fake.writes[0]["path"] == "/number_orders" and fake.writes[0]["body"] == {
        "phone_numbers": [{"phone_number": "+17245550123"}], "connection_id": CONNECTION_ID, "customer_reference": "photonvox:+17245550123"}
    assert o.status == "pending" and c.get_order(o.id).status == "success"
    with pytest.raises(TelnyxError) as e:
        c.get_order("1")
    assert e.value.message == "Telnyx does not have that."


def test_a_number_is_moved_to_a_connection_by_a_patch(fake):
    n = fake.put_number("+17245550123", "1111")
    fake.client().set_connection(n["id"], CONNECTION_ID)
    assert fake.writes[0]["method"] == "PATCH" and fake.writes[0]["body"] == {"connection_id": CONNECTION_ID} and n["connection_id"] == CONNECTION_ID


def test_releasing_a_number_deletes_it_and_a_number_telnyx_no_longer_has_counts_as_released(fake):
    n = fake.put_number("+17245550123")
    c = fake.client()
    c.release(n["id"])
    assert "+17245550123" not in fake.numbers
    c.release(n["id"])                                          # 404: gone already


def test_a_number_under_a_deletion_lock_is_refused_in_plain_words(fake):
    n = fake.put_number("+17245550123")
    fake.deletion_locked.add(n["id"])
    with pytest.raises(TelnyxError) as e:
        fake.client().release(n["id"])
    assert e.value.message == telnyx.LOCKED and "+17245550123" in fake.numbers
    c, _t, _s = client((200, {"data": {"deletion_lock_enabled": True}}), (500, None), (500, None), (500, None))
    with pytest.raises(TelnyxError, match="deletion lock"):
        c.release("1")
    with pytest.raises(TelnyxError) as e2:                     # any other refusal is passed on
        c.release("1")
    assert e2.value.transient


# ---- 911 ----

def test_an_address_telnyx_accepts_is_valid(fake):
    check = fake.client().validate_address(ADDR)
    assert check.valid and check.suggested is None
    assert fake.calls[0]["body"] == {"street_address": "57 East Chestnut Street", "extended_address": "", "locality": "Washington", "administrative_area": "PA",
                                     "postal_code": "15301", "country_code": "US"}


def test_an_invalid_address_is_an_answer_with_the_suggestion_not_an_error(fake):
    fake.invalid_addresses["57 East Chestnut Street"] = {"suggested": {"street_address": "57 E Chestnut St", "extended_address": "Suite 2", "locality": "Washington",
                                                                        "administrative_area": "PA", "postal_code": "15301-2345"}}
    check = fake.client().validate_address(ADDR)
    assert not check.valid and check.suggested == Address("57 E Chestnut St", "Suite 2", "Washington", "PA", "15301-2345")


def test_an_address_with_only_errors_says_why(fake):
    fake.invalid_addresses["57 East Chestnut Street"] = {"errors": [{"title": "Invalid", "detail": "The house number is missing"}]}
    check = fake.client().validate_address(ADDR)
    assert (check.valid, check.suggested, check.message) == (False, None, "The house number is missing")
    fake.invalid_addresses["57 East Chestnut Street"] = {"errors": []}
    assert fake.client().validate_address(ADDR).message == ""


def test_a_validation_that_says_invalid_with_200_or_has_no_data_is_not_valid():
    c, _t, _s = client((200, {"data": {"result": "invalid"}}), (200, None), (422, {"errors": ["odd"]}))
    assert c.validate_address(ADDR).valid is False
    assert c.validate_address(ADDR).valid is False
    assert c.validate_address(ADDR).message == ""


def test_an_address_record_is_made_with_all_three_names_and_validation_on(fake):
    ref = fake.client().create_address(ADDR, "Photon Industries", "photonvox:loc-1")
    assert fake.writes[0]["path"] == "/addresses" and fake.writes[0]["body"] == {
        "first_name": "PhotonVox", "last_name": "Emergency", "business_name": "Photon Industries", "street_address": "57 East Chestnut Street",
        "extended_address": "", "locality": "Washington", "administrative_area": "PA", "postal_code": "15301", "country_code": "US",
        "customer_reference": "photonvox:loc-1", "address_book": True, "validate_address": True}
    assert ref in fake.addresses
    assert fake.client().create_address(ADDR, "", "r") and fake.writes[1]["body"]["business_name"] == "PhotonVox"


def test_an_address_answer_without_an_id_is_an_error():
    c, _t, _s = client((200, {"data": {}}))
    with pytest.raises(TelnyxError, match="did not make the address"):
        c.create_address(ADDR, "x", "r")


def test_emergency_is_enabled_at_once_or_asynchronously_and_read_back(fake):
    n = fake.put_number("+17243504845")
    aid = fake.client().create_address(ADDR, "Photon", "r")
    c = fake.client()
    s = c.enable_emergency(n["id"], aid)
    assert fake.writes[-1]["body"] == {"emergency_enabled": True, "emergency_address_id": aid}
    assert is_registered(s, aid) and is_registered(c.emergency_state(n["id"]), aid)
    fake.async_emergency = True
    s = c.enable_emergency(n["id"], aid)
    assert s.status == "provisioning" and not is_registered(s, aid)
    assert c.emergency_state(n["id"]).status == "provisioning"       # first read
    assert is_registered(c.emergency_state(n["id"]), aid)             # second read: active


def test_the_voice_read_back_is_accepted_nested_or_flat(fake):
    n = fake.put_number("+17243504845")
    c = fake.client()
    aid = c.create_address(ADDR, "Photon", "r")
    c.enable_emergency(n["id"], aid)
    nested = c.emergency_state(n["id"])
    fake.flat_voice = True
    assert c.emergency_state(n["id"]) == nested


def test_emergency_is_turned_off_without_an_address(fake):
    n = fake.put_number("+17243504845")
    c = fake.client()
    aid = c.create_address(ADDR, "Photon", "r")
    c.enable_emergency(n["id"], aid)
    s = c.enable_emergency(n["id"], aid, enabled=False)
    # Telnyx's schema requires both fields, off as well as on
    assert fake.writes[-1]["body"] == {"emergency_enabled": False, "emergency_address_id": aid} and not s.enabled and s.status == "disabled"


def test_the_fake_refuses_a_body_without_a_required_field(fake):
    n = fake.put_number("+17243504845")
    for body in ({"emergency_enabled": False}, {"emergency_address_id": "a"}):
        status, data = fake.transport("POST", f"https://api.telnyx.com/v2/phone_numbers/{n['id']}/actions/enable_emergency", {}, json.dumps(body).encode(), 5,
                                      {"Authorization": f"Bearer {fake.key}"})
        assert status == 422 and "Missing required field" in data["errors"][0]["title"]


def test_an_answer_without_settings_is_read_as_what_was_asked():
    c, _t, _s = client((202, {"data": {}}), (200, {}))
    assert c.enable_emergency("1", "a1") == telnyx.EmergencyState(True, "a1", "provisioning")
    assert c.enable_emergency("1", "", enabled=False) == telnyx.EmergencyState(False, "", "disabled")


def test_registered_means_enabled_active_and_the_address_that_was_made():
    ok = telnyx.EmergencyState(True, "a1", "active")
    assert is_registered(ok, "a1")
    assert not is_registered(ok, "a2")                                                   # another address on the number
    assert not is_registered(telnyx.EmergencyState(False, "a1", "active"), "a1")        # not enabled
    for status in ("provisioning", "provisioning-failed", "deprovisioning", "disabled"):
        assert not is_registered(telnyx.EmergencyState(True, "a1", status), "a1")


def test_settings_without_a_status_are_unknown_never_a_guess():
    assert parse_emergency({"emergency_enabled": True, "emergency_address_id": "a"}).status == "unknown"
    assert parse_emergency({}) == telnyx.EmergencyState(False, "", "unknown")
    assert parse_emergency({"emergency": {"emergency_enabled": True, "emergency_address_id": "a", "emergency_status": "active"}}).status == "active"


# ---- money ----

@pytest.mark.parametrize("text,want", [("1.00", 100), ("0.995", 100), ("0.994", 99), ("2", 200), (" 12.5 ", 1250), (0, 0), ("0.005", 1)])
def test_prices_become_whole_cents_by_decimal_halves_up(text, want):
    assert cents(text) == want


@pytest.mark.parametrize("bad", ["", "abc", "-1", "NaN", "Infinity", None])
def test_a_price_that_is_not_an_amount_is_refused(bad):
    with pytest.raises(ValueError):
        cents(bad)


# ---- retries ----

def test_a_read_is_tried_again_after_a_502_a_429_and_a_lost_network_with_waits_of_half_and_one_and_a_half_seconds():
    c, t, sleeps = client((502, None), (429, None), (200, {"data": {"balance": "1.00", "available_credit": "1.00", "currency": "USD"}}))
    assert c.balance().balance == "1.00" and sleeps == [0.5, 1.5] and len(t.calls) == 3
    c, t, sleeps = client(TelnyxError(None, None, telnyx.NOT_ANSWERING, True), (200, {"data": {}}))
    c.balance()
    assert sleeps == [0.5] and len(t.calls) == 2


def test_a_read_that_keeps_failing_gives_up_after_three_tries_with_the_transient_sentence():
    c, t, sleeps = client((503, None), (503, None), (503, None))
    with pytest.raises(TelnyxError) as e:
        c.balance()
    assert e.value.transient and e.value.message == telnyx.NOT_ANSWERING and len(t.calls) == 3 and sleeps == [0.5, 1.5]


def test_a_post_and_a_patch_are_never_tried_again():
    for call in (lambda c: c.order("+17245550123", "c", "r"), lambda c: c.create_address(ADDR, "x", "r"), lambda c: c.set_connection("1", "c"),
                 lambda c: c.enable_emergency("1", "a")):
        c, t, sleeps = client((502, None), (200, {"data": {"id": "1"}}))
        with pytest.raises(TelnyxError):
            call(c)
        assert len(t.calls) == 1 and sleeps == []
    c, t, sleeps = client(TelnyxError(None, None, telnyx.NOT_ANSWERING, True), (200, {"data": {"id": "1"}}))
    with pytest.raises(TelnyxError) as e:
        c.order("+17245550123", "c", "r")
    assert e.value.status is None and e.value.transient and len(t.calls) == 1


def test_a_refusal_by_telnyx_is_never_tried_again():
    for status in (400, 401, 404, 422):
        c, t, sleeps = client((status, {"errors": [{"title": "No"}]}), (200, {"data": {}}))
        with pytest.raises(TelnyxError):
            c.balance()
        assert len(t.calls) == 1 and sleeps == []


def test_each_call_carries_the_key_in_the_header_and_a_timeout():
    c, t, _s = client((200, {"data": {}}))
    c.balance()
    method, url, query, body, timeout, headers = t.calls[0]
    assert url == "https://api.telnyx.com/v2/balance" and timeout == 15.0 and headers["Authorization"] == "Bearer KEY_secret_abcdefghijklmnop"
    assert headers["Accept"] == "application/json"


# ---- the sentences ----

@pytest.mark.parametrize("status,code,title,sentence,transient", [
    (401, None, "x", telnyx.REFUSED_KEY, False), (403, "1", "Forbidden", "Telnyx refused it: Forbidden", False), (400, "10009", "x", telnyx.REFUSED_KEY, False),
    (404, None, "x", "Telnyx does not have that.", False), (429, None, "", telnyx.NOT_ANSWERING, True), (500, None, "", telnyx.NOT_ANSWERING, True),
    (None, None, "", telnyx.NOT_ANSWERING, True), (422, "85009", "x", telnyx.BY_HAND, False),
    (422, None, "Phone number not valid", "Telnyx refused it: Phone number not valid", False), (422, None, "", "Telnyx refused it: no reason given", False),
    (422, None, "y" * 300, "Telnyx refused it: " + "y" * 160, False)])
def test_every_failure_becomes_one_plain_sentence(status, code, title, sentence, transient):
    assert plain(status, code, title) == (sentence, transient)


def test_a_422_with_a_title_is_quoted_and_the_key_is_removed_from_it_if_telnyx_echoes_it():
    c, _t, _s = client((422, {"errors": [{"code": 10015, "title": "Bad value KEY_secret_abcdefghijklmnop here", "detail": "KEY_secret_abcdefghijklmnop"}]}))
    with pytest.raises(TelnyxError) as e:
        c.balance()
    assert e.value.message == "Telnyx refused it: Bad value … here" and e.value.code == "10015" and not e.value.key_refused
    c, _t, _s = client((401, "not even json"), (500, {"errors": "odd"}), (500, {"errors": ["odd"]}), (500, None))
    for _ in range(2):
        with pytest.raises(TelnyxError):
            c.balance()


def test_the_85009_code_reads_as_validate_by_hand():
    c, _t, _s = client((422, {"errors": [{"code": "85009", "title": "Unable to validate"}]}))
    with pytest.raises(TelnyxError) as e:
        c.balance()
    assert e.value.message == telnyx.BY_HAND


# ---- the key never leaves the header ----

def test_the_key_is_in_no_message_repr_log_or_recorded_call(fake, caplog):
    caplog.set_level(logging.DEBUG)
    c = fake.client()
    assert DEFAULT_KEY not in repr(c)
    fake.offer("+17245550123")
    c.balance()
    c.search(NumberQuery("PA"))
    n = fake.put_number("+17243504845")
    c.create_address(ADDR, "x", "r")
    errors = []
    with pytest.raises(TelnyxError) as refused:
        fake.client("KEY_wrong_0123456789abcdef").balance()
    errors.append(refused.value)
    assert errors[0].message == telnyx.REFUSED_KEY and errors[0].key_refused
    everything = json.dumps(fake.calls) + repr(c) + " ".join(str(e) for e in errors) + caplog.text
    assert DEFAULT_KEY not in everything and "KEY_wrong" not in everything
    assert n["id"]


def test_a_client_made_without_a_transport_cannot_reach_the_network_in_a_test():
    with pytest.raises(AssertionError, match="real Telnyx network function"):
        TelnyxClient("KEY_secret_abcdefghijklmnop").balance()


def test_a_search_answer_that_names_another_number_does_not_match():
    other = {"phone_number": "+17245559999", "id": "1", "cost_information": {"monthly_cost": "1", "upfront_cost": "1"}}
    c, _t, _s = client((200, {"data": [other]}), (200, {"data": [other]}))
    assert c.available("+17245550123") is None and c.find_number("+17245550123") is None


def test_a_read_back_without_a_status_falls_back_to_the_numbers_own_record(fake):
    n = fake.put_number("+17243504845")
    c = fake.client()
    aid = c.create_address(ADDR, "Photon", "r")
    c.enable_emergency(n["id"], aid)
    fake.voice_without_status = True
    assert c.emergency_state(n["id"]) == telnyx.EmergencyState(True, aid, "active")
    assert [x["path"] for x in fake.calls[-2:]] == [f"/phone_numbers/{n['id']}/voice", f"/phone_numbers/{n['id']}"]


def test_a_read_back_with_no_status_anywhere_is_unknown():
    c, _t, _s = client((200, {"data": {"emergency": {"emergency_enabled": True}}}), (200, {"data": {"id": "1"}}))
    assert c.emergency_state("1").status == "unknown"
    c, _t, _s = client((200, {}), (200, None))              # an empty answer, twice
    assert c.emergency_state("1").status == "unknown"


def test_a_malformed_list_is_not_a_number_that_left_the_account():
    for bad in ({}, {"data": None}, {"data": {"phone_number": "x"}}, None):
        c, _t, _s = client((200, bad))
        with pytest.raises(TelnyxError) as e:
            c.find_number("+17243504845")
        assert e.value.transient and e.value.message == telnyx.NOT_ANSWERING
    c, _t, _s = client((200, {"data": []}))
    assert c.find_number("+17243504845") is None            # an empty list is an answer


TOS = "You must accept the Emergency Terms of Service before you can enable emergency services for a phone number."


def test_telnyxs_own_sentence_is_used_when_it_has_one_else_the_title_else_no_reason():
    """The production case of 2026-12-21: Telnyx said why in `detail`, and PhotonVox showed only the title 'Bad Request'."""
    from tests.fake_telnyx import FakeTelnyx
    f = FakeTelnyx()
    f.put_number("+17243504845")
    for given, said in (({"title": "Bad Request", "detail": TOS}, "Telnyx refused it: " + TOS), ({"title": "Bad Request"}, "Telnyx refused it: Bad Request"),
                        ({"title": None}, "Telnyx refused it: no reason given"), ({"title": "Bad Request", "detail": "   "}, "Telnyx refused it: Bad Request")):
        f.fail_next("POST /phone_numbers/*", 422, "10015", **given)
        with pytest.raises(TelnyxError) as e:
            f.client().enable_emergency(f.numbers["+17243504845"]["id"], "addr", True)
        assert e.value.message == said and e.value.status == 422 and e.value.code == "10015" and not e.value.transient and not e.value.key_refused


def test_a_detail_is_cut_and_never_quotes_a_key_an_id_or_a_number():
    long = "Word " * 80
    assert plain(422, None, "T", long) == ("Telnyx refused it: " + "Word " * 39 + "Word…", False)            # between two words, and it says so
    assert telnyx.shortened("Two words", 9) == "Two words" and telnyx.shortened("Two words", 8) == "Two…" and telnyx.shortened("x" * 30, 9) == "x" * 8 + "…"
    assert len(plain(422, None, "T", long)[0]) <= len("Telnyx refused it: ") + telnyx.DETAIL_MAX
    # long words (keys, ids, links), long numbers (a phone number) and control characters are taken out; the rest is still Telnyx's sentence
    assert plain(422, None, "T", "Key KEY0123456789ABCDEF_fake0123456789ABCDEF is bad for +1 (724) 350-4845\nnow") == ("Telnyx refused it: Key is bad for now", False)
    assert plain(422, None, "T", "id 3119458000000000001") == ("Telnyx refused it: id", False)
    # nothing readable left: the title
    assert plain(422, None, "Bad Request", "+17243504845") == ("Telnyx refused it: Bad Request", False)
    assert plain(422, None, "Bad Request", "12345678901234567890123456789") == ("Telnyx refused it: Bad Request", False)
    # the special cases keep their own sentences whatever the detail says
    assert plain(401, None, "x", TOS) == (telnyx.REFUSED_KEY, False) and plain(400, "10009", "x", TOS) == (telnyx.REFUSED_KEY, False)
    assert plain(422, "85009", "x", TOS) == (telnyx.BY_HAND, False) and plain(404, None, "x", TOS) == (telnyx.NOT_THERE, False)
    assert plain(429, None, "x", TOS) == (telnyx.NOT_ANSWERING, True) and plain(503, None, "x", TOS) == (telnyx.NOT_ANSWERING, True)


def test_only_a_401_or_code_10009_says_the_key_is_refused_a_403_is_that_calls_own_refusal():
    c, _t, _s = client((403, {"errors": [{"code": "10010", "title": "Forbidden by role"}]}))
    with pytest.raises(TelnyxError) as e:
        c.balance()
    assert e.value.message == "Telnyx refused it: Forbidden by role" and not e.value.key_refused and not e.value.transient and e.value.status == 403
    c, _t, _s = client((401, None))
    with pytest.raises(TelnyxError) as e:
        c.balance()
    assert e.value.key_refused


def test_no_call_starts_after_the_deadline_and_nothing_is_sent():
    now = [0.0]
    c, t, _s = client((200, {"data": {}}), (200, {"data": {}}))
    c.clock, c.deadline = lambda: now[0], 10.0
    c.balance()
    now[0] = 10.5
    with pytest.raises(TelnyxError) as e:
        c.balance()
    assert e.value.out_of_time and not e.value.transient and not e.value.key_refused and len(t.calls) == 1
    c.deadline = None                                    # no deadline: as always
    c.balance()
    assert len(t.calls) == 2


def test_a_client_with_no_retries_asks_once_even_for_a_read_that_fails():
    sleeps = []
    t = Script((503, None), (200, {"data": {}}))
    c = TelnyxClient("KEY_secret_abcdefghijklmnop", transport=t, sleep=sleeps.append, retries=0, timeout_s=8.0)
    with pytest.raises(TelnyxError) as e:
        c.balance()
    assert e.value.transient and len(t.calls) == 1 and sleeps == [] and t.calls[0][4] == 8.0
