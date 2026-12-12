"""Who may add a phone where (app/phones/rules.py, CRITICAL): the 911 rule first, and the label's MAC and serial."""
import pytest

from app.phones import rules

OK = rules.Facts(site_reached=True, gdms=True, published=True, adopted=False, simulated=False, address_validated=True)


def facts(**kw):
    return rules.Facts(**{**OK.__dict__, **kw})


@pytest.mark.parametrize("raw,want", [("00:0B:82:ED:16:CF", "000B82ED16CF"), ("00-0b-82-ed-16-cf", "000B82ED16CF"), ("000b.82ed.16cf", "000B82ED16CF"),
                                      (" 000B82ED16CF ", "000B82ED16CF"), ("000B82ED16C", None), ("000B82ED16CG", None), ("", None), (None, None)])
def test_a_mac_is_twelve_hex_digits_whatever_the_separators(raw, want):
    assert rules.normalize_mac(raw) == want


def test_grandstreams_prefixes_from_the_ieee_registry():
    assert all(rules.is_grandstream(p + "000000") for p in ("000B82", "144CFF", "C074AD", "EC74D7"))
    assert not rules.is_grandstream("001565000000")      # Yealink's


@pytest.mark.parametrize("raw,want", [("20eyzk0ja0ed16cf", "20EYZK0JA0ED16CF"), ("20EY ZK0J-A0ED16CF", "20EYZK0JA0ED16CF"), ("short", None),
                                      ("20EYZK0JA0ED16C!", None), ("", None), (None, None)])
def test_a_serial_is_letters_and_digits(raw, want):
    assert rules.normalize_serial(raw) == want


def test_a_serial_usually_ends_with_the_macs_last_six():
    assert rules.serial_matches_mac("20EYZK0JA0ED16CF", "000B82ED16CF")
    assert not rules.serial_matches_mac("20EYZK0JA0ED16CE", "000B82ED16CF")


@pytest.mark.parametrize("kw,code", [
    ({"site_reached": False}, "no_site"), ({"adopted": True}, "adopted"), ({"simulated": True}, "simulated"),
    ({"published": False}, "not_published"), ({"address_validated": False}, "no_emergency_address"), ({"gdms": False}, "no_gdms")])
def test_a_site_is_refused_for_each_reason_in_turn(kw, code):
    r = rules.site_refusal(facts(**kw))
    assert r is not None and r[1] == code


def test_the_911_rule_comes_before_gdms_and_says_so_plainly():
    r = rules.site_refusal(facts(address_validated=False, gdms=False))
    assert r[1] == "no_emergency_address" and "911" in r[2]
    assert rules.site_refusal(OK) is None


def test_enrolling_checks_the_site_first():
    assert rules.enroll_refusal(facts(address_validated=False), False, rules.Choice("none"))[1] == "no_emergency_address"


def test_a_mac_already_live_is_refused():
    assert rules.enroll_refusal(OK, True, rules.Choice("none"))[1] == "mac_taken"


def test_an_existing_user_must_be_published_and_at_the_phones_site():
    assert rules.enroll_refusal(OK, False, rules.Choice("user"))[1] == "no_user"
    assert rules.enroll_refusal(OK, False, rules.Choice("user", user_exists=True))[1] == "user_other_site"
    assert rules.enroll_refusal(OK, False, rules.Choice("user", user_exists=True, user_site_matches=True)) is None


def test_a_new_user_needs_the_right_to_build_at_the_site():
    assert rules.enroll_refusal(OK, False, rules.Choice("new"))[0] == 403
    assert rules.enroll_refusal(OK, False, rules.Choice("new", can_build=True)) is None


def test_nobody_yet_and_an_unknown_choice():
    assert rules.enroll_refusal(OK, False, rules.Choice("none")) is None
    assert rules.enroll_refusal(OK, False, rules.Choice("someone"))[1] == "bad_choice"
