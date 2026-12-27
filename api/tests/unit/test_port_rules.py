"""The rules of moving numbers in (app/carrier/port_rules.py; docs/PORTING.md) and Telnyx's calls for it (app/carrier/telnyx_ports.py), without a database: every status and code Telnyx has, the
worst of several, the days, the deadlines, and answers that are not what they should be."""
from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone

import pytest

from app import crypto
from app.carrier import port_rules as rules, shown, telnyx_ports as ports
from app.carrier.telnyx import NOT_ANSWERING, TelnyxError
from tests.fake_telnyx import FakeTelnyx

UTC = timezone.utc
NOW = datetime(2026, 12, 28, 15, 0, tzinfo=UTC)               # a Monday, ten in the morning in Pennsylvania


# ---- states ----

@pytest.mark.parametrize("telnyx, ours", [("draft", "draft"), ("in-process", "waiting"), ("submitted", "waiting"), ("exception", "attention"), ("foc-date-confirmed", "confirmed"),
                                          ("activation-in-progress", "moving"), ("ported", "done"), ("cancelled", "canceled"), ("cancel-pending", "canceling"), ("deleted", "canceled"),
                                          ("missing", "attention"), ("unknown", "attention"), ("Draft", "attention")])
def test_each_of_telnyxs_words(telnyx, ours):
    assert rules.order_state(telnyx, []) == ours


@pytest.mark.parametrize("telnyx, ours", [("draft", "draft"), ("in-process", "attention"), ("foc-date-confirmed", "attention"), ("activation-in-progress", "moving"), ("ported", "done"), ("cancelled", "canceled")])
def test_a_code_nobody_knows_on_an_order_that_is_under_way(telnyx, ours):
    assert rules.order_state(telnyx, [{"code": "OTHER"}, {"code": "BRAND_NEW"}]) == ours


def test_the_worst_order_is_the_transfers_state():
    order = ["attention", "moving", "canceling", "waiting", "confirmed", "draft", "done", "canceled"]
    for i, worst in enumerate(order):
        assert rules.overall(order[i:]) == rules.overall(reversed(order[i:])) == worst
    assert rules.overall([]) == "draft"


def test_when_telnyx_ends_it_by_itself():
    late = datetime(2026, 12, 29, 3, 0, tzinfo=UTC)            # still the 28th where Photon is
    assert rules.ends_on("draft", late, []) == date(2027, 1, 27) and rules.ends_on("waiting", late, [None]) is None
    assert rules.ends_on("attention", late, [None, late + timedelta(days=2), late]) == date(2027, 1, 11)


# ---- numbers ----

def test_what_somebody_pastes():
    good, wrong = rules.read_numbers([" (724) 555-0142", "+1 724 555 0143", "7245550142", "555-0142", "+442071234567", "+17870000000", "787-555-0100", "1-900-555-0100", "", "+17241550142"])
    assert good == ["+17245550142", "+17245550143", "+17875550100"]                                                  # (Puerto Rico is the United States)
    assert [w.number for w in wrong] == ["+17245550142", "555-0142", "+442071234567", "+17870000000", "+19005550100", "", "+17241550142"]
    assert not rules.CANADA & {"724", "412", "304", "330"} and len(rules.CANADA) > 40
    assert shown("+17245550100") == "(724) 555-0100" and rules.listed(["+17245550100"]) == "(724) 555-0100" and rules.listed(["+17245550100"] * 3) == "(724) 555-0100 and 2 more"


# ---- days ----

def hours(day, a=14, b=22):
    return datetime(2027, 1, day, a, tzinfo=UTC), datetime(2027, 1, day, b, tzinfo=UTC)


def test_the_days_all_orders_can_move_on():
    assert rules.offered([]) == [] and rules.offered([[hours(5), hours(9)]]) == [hours(5)]                           # January 9 is a Saturday
    assert rules.offered([[hours(5), hours(6), hours(7)], [hours(6, 16, 23), hours(7, 1, 3)]]) == [hours(6, 16, 22)]
    assert rules.is_offered(hours(5)[0], [hours(5)]) and not rules.is_offered(hours(5)[1], [hours(5)]) and not rules.is_offered(hours(9)[0], [hours(9)])
    late_sunday = datetime(2027, 1, 4, 2, tzinfo=UTC)          # Monday in UTC, Sunday evening here
    assert not rules.weekday(late_sunday) and rules.said_day(late_sunday) == "Sunday, January 3"


# ---- papers ----

def test_a_file_is_what_its_first_bytes_say():
    assert [rules.paper_type(b) for b in (b"%PDF-1.7", b"\xff\xd8\xff\xe0", b"\x89PNG\r\n\x1a\n..", b"GIF89a", b"<html>", b"")] == ["application/pdf", "image/jpeg", "image/png", None, None, None]


def test_the_letter_counts_for_sixty_days_and_the_bill_for_thirty():
    for kind, days in (("letter", 60), ("bill", 30)):
        signed = rules.today(NOW) - timedelta(days=days - 1)
        assert not rules.too_old(kind, signed, NOW) and rules.too_old(kind, signed - timedelta(days=1), NOW) and rules.too_old_on(kind, signed) == rules.today(NOW) + timedelta(days=1)


def test_a_sealed_file():
    kept = crypto.seal_bytes(b"\x00\xff letter")
    assert b"letter" not in kept and crypto.unseal_bytes(kept) == b"\x00\xff letter"


# ---- what is missing ----

HOLDER = {"name": "N", "signer": "S", "billing_number": "+17245550142", "address": {"street": "1 St", "city": "C", "state": "PA", "zip": "15301"}}


def facts(**over):
    base = dict(holder=HOLDER, account_number=True, scope={"type": "full"}, numbers=["+17245550142"], without_order=[], not_held=[], has_orders=True, letter_signed_on=rules.today(NOW),
                bill=True, bill_dated=None, unlinked=frozenset(), wished=NOW + timedelta(days=9), others_on_account=[])
    return rules.Facts(**{**base, **over})


def what(**over):
    return [m["what"] for m in rules.missing(facts(**over), NOW)]


def test_nothing_is_missing_and_each_thing_that_can_be():
    assert what() == [] == what(bill_dated=rules.today(NOW) - timedelta(days=29))
    assert what(has_orders=False, without_order=["+17245550142"]) == ["orders"] and what(without_order=["+17245550142"]) == ["numbers"] and what(not_held=["+17245550142"]) == ["numbers"]
    assert what(holder={}, account_number=False) == ["holder.name", "holder.signer", "holder.billing_number", "holder.account_number", "holder.address"]
    assert what(scope={}) == ["scope"] and what(others_on_account=["+17245550150"]) == ["scope"] and what(scope={"type": "partial", "rest": None}) == ["scope"]
    assert what(scope={"type": "partial", "rest": "keep"}) == ["scope.new_billing_number"] and what(scope={"type": "partial", "rest": "disconnect"}, others_on_account=["+17245550150"]) == []
    assert what(scope={"type": "partial", "rest": "keep"}, numbers=["+17245550143"]) == [] and what(scope={"type": "partial", "rest": "keep", "new_billing_number": "+17245550150"}) == []
    assert what(letter_signed_on=None) == ["papers.letter"] == what(letter_signed_on=rules.today(NOW) - timedelta(days=60)) == what(unlinked=frozenset({"letter"}))
    assert what(bill=False) == ["papers.bill"] == what(bill_dated=rules.today(NOW) - timedelta(days=30)) == what(unlinked=frozenset({"bill"}))
    assert what(wished=None) == ["day"] == what(wished=NOW)


@pytest.mark.parametrize("address, words", [({}, "the street, the city, the state and the ZIP code"), ({"street": "1", "city": "C"}, "the state and the ZIP code"),
                                            ({"street": "1", "city": "C", "state": "PA"}, "the ZIP code")])
def test_an_address_says_what_it_lacks(address, words):
    [m] = rules.missing_holder({**HOLDER, "address": address}, True)
    assert m == {"what": "holder.address", "text": f"The service address lacks {words}. Write it exactly as in the old provider's record."}


# ---- Telnyx's answers ----

@pytest.fixture()
def telnyx():
    return FakeTelnyx()


def answering(telnyx, answer, status=200):
    telnyx._route = lambda *a: (status, answer)
    return telnyx.client(retries=0)


def test_numbers_and_moments_as_telnyx_writes_them():
    assert [ports.e164(x) for x in ("17245550142", "+17245550142", "7245550142", "", None, "447911123456", "27245550142")] == ["+17245550142"] * 3 + [""] * 4
    assert ports.moment("2026-12-29T16:21:58.132Z") == datetime(2026, 12, 29, 16, 21, 58, 132000, tzinfo=UTC) and ports.moment("2026-12-29T16:21:58") == datetime(2026, 12, 29, 16, 21, 58, tzinfo=UTC)
    assert ports.moment(None) is ports.moment("soon") is ports.moment({}) is None


def test_every_code_of_the_description_and_every_field_to_correct():
    """Telnyx's own list (GET /porting_orders/exception_types, read in its sandbox on 2026-12-27)."""
    assert len(ports.CODES) == 44 and set(ports.STATUSES.values()) == set(rules.WORST)
    c = FakeTelnyx().client()
    fixes = lambda *f, paper=None: (p := ports.problem(c, FakeTelnyx.detail("OTHER", "x", f, paper)))["fixes"] + [p["paper"]]          # noqa: E731
    assert fixes("end_user.admin.billing_phone_number", "end_user.admin.account_number") == ["holder.billing_number", "holder.account_number", None]
    assert fixes("end_user.location", "end_user.location.postal_code") == ["holder.address", None] and fixes("misc") == ["scope", None] == fixes("misc.new_billing_phone_number")
    assert fixes("end_user.admin.pin_passcode") == ["holder.pin", None] and fixes("activation_settings.foc_datetime_requested") == ["day", None]
    assert fixes("end_user.admin.entity_name", "end_user.admin.auth_person_name") == ["holder.name", "holder.signer", None] and fixes("end_user") == [None] == fixes("something.else")
    assert fixes(paper="loa") == ["letter"] and fixes(paper="invoice") == ["bill"] and fixes(paper="passport") == [None]
    assert ports.problem(c, {}) == {"code": "UNKNOWN", "text": "UNKNOWN", "fixes": [], "paper": None}
    assert ports.problem(c, {"code": "X", "remediation": {"fields": "misc", "required_document": None}, "description": "12345678"})["text"] == "X"


def test_an_order_is_read_whole_and_a_confirmed_day_only_while_the_status_says_so(telnyx):
    c = telnyx.client()
    ref = ports.create(c, ["+17245550142"], "photonvox:x")[0].ref
    day = datetime(2027, 1, 5, 15, tzinfo=UTC)
    for status, promised in (("draft", False), ("in-process", False), ("exception", False), ("foc-date-confirmed", True), ("activation-in-progress", True), ("ported", True), ("cancel-pending", True),
                             ("cancelled", False), ("anything", False)):
        telnyx.port_becomes("+17245550142", status, day=day)
        [o] = ports.orders(c, "photonvox:x")
        assert (o.ref, o.status, o.numbers, o.confirmed) == (ref, status, ("+17245550142",), day if promised else None), status


def test_an_answer_that_is_no_list_of_orders_is_no_answer(telnyx):
    for answer in (None, [], {}, {"data": {}}, {"data": None}):
        for call in (lambda c: ports.orders(c, "r"), lambda c: ports.create(c, ["+17245550142"], "r")):
            with pytest.raises(TelnyxError) as e:
                call(answering(FakeTelnyx(), answer))
            assert e.value.transient and e.value.message == NOT_ANSWERING
    assert ports.orders(answering(telnyx, {"data": ["x", {"customer_reference": "r"}, {"customer_reference": "other", "id": "1"}]}), "r") == []
    [o] = ports.orders(answering(telnyx, {"data": [{"customer_reference": "r", "id": "1", "status": "draft", "phone_numbers": [{"phone_number": "x"}, 3]}]}), "r")
    assert (o.status, o.numbers, o.problems, o.wished, o.support_key) == ("unknown", (), (), None, "")
    with pytest.raises(TelnyxError):
        ports.create(answering(telnyx, {"data": []}), ["+17245550142"], "r")


def test_more_orders_than_one_page(telnyx):
    c = telnyx.client()
    for n in range(205):
        telnyx._new_port([f"+1724555{n:04d}"], "r")
    assert len(ports.orders(c, "r")) == 205 and len([x for x in telnyx.calls if x["path"] == "/porting_orders"]) == 3


def test_files_that_did_not_arrive_and_answers_about_something_else(telnyx):
    for answer in (None, {"data": {}}, b"<html>", "text"):
        with pytest.raises(TelnyxError) as e:
            ports.letter(answering(FakeTelnyx(), answer), "x")
        assert e.value.transient
    with pytest.raises(TelnyxError):
        ports.upload(answering(telnyx, {"data": {"filename": "x"}}), b"%PDF-", "letter.pdf", "r")
    with pytest.raises(TelnyxError):
        ports.ask_record(answering(telnyx, {"data": {}}), "+17245550142", {})
    assert ports.change(answering(telnyx, {"data": {"id": "another"}}), "x", {}) is None
    assert ports.windows(answering(telnyx, {"data": [{"started_at": "2027-01-05T15:00:00Z"}, {"started_at": "2027-01-05T15:00:00Z", "ended_at": "2027-01-05T15:00:00Z"}]}), "x") == []
    assert ports.coverage(answering(telnyx, {"data": [{"phone_number": "+17245550199", "has_csr_coverage": True}]}), "+17245550142") == (False, "", [])
    assert ports.coverage(answering(telnyx, {"data": [{"phone_number": "17245550142", "has_csr_coverage": True, "additional_data_required": None}]}), "+17245550142") == (True, "", [])


def test_a_record_shows_nothing_of_itself_and_is_only_one_asked_for_since(telnyx):
    c = telnyx.client()
    since = datetime.now(UTC)
    r = ports.ask_record(c, "+17245550142", {"name": "Example Bakery"})
    telnyx.record_done(r.ref, result={"admin": {"name": "Example Bakery", "account_number": "7766"}, "associated_phone_numbers": None})
    found = ports.record(c, r.ref)
    assert repr(found) == "Record(completed)" and found.found["account_number"] == "7766" and found.found["numbers"] == []
    assert ports.find_record(c, "+17245550142", since - timedelta(minutes=5)).ref == r.ref and ports.find_record(c, "+17245550142", since + timedelta(minutes=5)) is None
    telnyx.records[r.ref]["created_at"] = "never"
    assert ports.find_record(c, "+17245550142", since) is None


def test_what_is_hidden_is_taken_out_before_anything_else_is_done_with_a_sentence(telnyx):
    c = telnyx.client(retries=0)
    c.hidden = ("", "ACCT-99881234", "12")
    assert c.without("ACCT-99881234, not XACCT-99881234; 12 of 1234") == "…, not XACCT-99881234; … of 1234"
    telnyx.fail_next("GET /porting_orders", status=422, title="Account ACCT-99881234", detail=None)
    with pytest.raises(TelnyxError) as e:
        ports.orders(c, "r")
    assert e.value.message == "Telnyx refused it: Account …"
    assert "ACCT" not in json.dumps(ports.problem(c, FakeTelnyx.detail("OTHER", "No ACCT-99881234 here.")))


def test_a_comment_without_a_time_is_kept(telnyx):
    c = answering(telnyx, {"data": [{"body": "hello", "user_type": "system"}, {"body": "x", "user_type": "user", "created_at": "2026-12-29T17:25:53.607Z"}]})
    assert ports.comments(c, "x") == [{"at": "", "from": "telnyx", "text": "hello"}, {"at": "2026-12-29T17:25:53.607000+00:00", "from": "photon", "text": "x"}]


def test_the_client_asks_for_a_pdf_and_gives_a_large_file_its_time():
    seen = []

    def transport(method, url, query, body, timeout, headers):
        seen.append((method, headers["Accept"], timeout))
        return 200, b"%PDF-1.4" if method == "GET" else {"data": {"id": "1"}}
    c = FakeTelnyx().client()
    c.transport = transport
    ports.letter(c, "x")
    ports.upload(c, b"%PDF-", "letter.pdf", "r")
    assert seen == [("GET", "application/pdf", 15.0), ("POST", "application/json", 60.0)]
