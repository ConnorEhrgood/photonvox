"""Who may add a phone where (app/phones/rules.py, CRITICAL): the 911 rule first, and the label's MAC and serial."""
import json
import re
from pathlib import Path

import pytest

from app.phones import rules

LABEL_CASES = json.loads((Path(__file__).parent.parent / "fixtures" / "phone_label_rules.json").read_text())

OK = rules.Facts(site_reached=True, gdms=True, published=True, simulated=False, address_validated=True)


def facts(**kw):
    return rules.Facts(**{**OK.__dict__, **kw})


@pytest.mark.parametrize("raw,want", [("00:0B:82:ED:16:CF", "000B82ED16CF"), ("00-0b-82-ed-16-cf", "000B82ED16CF"), ("000b.82ed.16cf", "000B82ED16CF"),
                                      (" 000B82ED16CF ", "000B82ED16CF"), ("000B82ED16C", None), ("000B82ED16CG", None), ("", None), (None, None)])
def test_a_mac_is_twelve_hex_digits_whatever_the_separators(raw, want):
    assert rules.normalize_mac(raw) == want


@pytest.mark.parametrize("raw,want", LABEL_CASES["mac"])
def test_the_servers_mac_check_agrees_with_the_scanners_table(raw, want):
    """The same table web/src/phones/label.test.ts reads: the two copies of the rule cannot drift apart."""
    assert rules.normalize_mac(raw) == want


@pytest.mark.parametrize("raw,want", LABEL_CASES["serial"])
def test_the_servers_serial_check_agrees_with_the_scanners_table(raw, want):
    assert rules.normalize_serial(raw) == want


def test_grandstreams_prefixes_from_the_ieee_registry():
    assert all(rules.is_grandstream(p + "000000") for p in ("000B82", "144CFF", "C074AD", "EC74D7"))
    assert not rules.is_grandstream("001565000000")      # Yealink's


@pytest.mark.parametrize("raw,want", [("20eyzk0ja0ed16cf", "20EYZK0JA0ED16CF"), ("20EY ZK0J-A0ED16CF", "20EYZK0JA0ED16CF"), ("short", None), ("6947273704133", None),
                                      ("20EYZK0JA0ED16C!", None), ("", None), (None, None)])
def test_a_serial_is_letters_and_digits(raw, want):
    assert rules.normalize_serial(raw) == want


@pytest.mark.parametrize("sn", ["34C04Y06FC", "34C04YF9B4", "34702F8407", "357089F977", "34C04Y7D16"])
def test_real_ten_character_serials_are_valid_whatever_their_mac(sn):
    """The GRP2602G box label (2026-12-17) and Hickory's devices in GDMS: none ends with its MAC's last six digits, and nothing compares them."""
    assert rules.normalize_serial(sn) == sn
    assert rules.normalize_serial(sn.lower()) == sn
    assert not hasattr(rules, "serial_matches_mac")


@pytest.mark.parametrize("raw,ok", [("A" * 8, True), ("A1" * 12, True), ("A" * 7, False), ("A" * 25, False), ("34C04Y06F!", False)])
def test_a_serial_is_8_to_24_letters_and_digits(raw, ok):
    assert (rules.normalize_serial(raw) is not None) == ok


@pytest.mark.parametrize("kw,code", [
    ({"site_reached": False}, "no_site"), ({"simulated": True}, "simulated"),
    ({"published": False}, "not_published"), ({"address_validated": False}, "no_emergency_address"), ({"gdms": False}, "no_gdms")])
def test_a_site_is_refused_for_each_reason_in_turn(kw, code):
    r = rules.site_refusal(facts(**kw))
    assert r is not None and r[1] == code


def test_the_911_rule_comes_before_gdms_and_says_so_plainly():
    r = rules.site_refusal(facts(address_validated=False, gdms=False))
    assert r[1] == "no_emergency_address" and "911" in r[2]
    assert rules.site_refusal(OK) is None


def test_enrolling_checks_the_site_first():
    assert rules.enroll_refusal(facts(address_validated=False), False, rules.Choice("none"), True)[1] == "no_emergency_address"


def test_a_mac_already_live_is_refused():
    assert rules.enroll_refusal(OK, True, rules.Choice("none"), True)[1] == "mac_taken"


def test_an_existing_user_must_be_published_and_at_the_phones_site():
    assert rules.enroll_refusal(OK, False, rules.Choice("user"), True)[1] == "no_user"
    assert rules.enroll_refusal(OK, False, rules.Choice("user", user_exists=True), True)[1] == "user_other_site"
    assert rules.enroll_refusal(OK, False, rules.Choice("user", user_exists=True, user_site_matches=True), True) is None


def test_a_new_user_needs_the_right_to_build_at_the_site():
    assert rules.enroll_refusal(OK, False, rules.Choice("new"), True)[0] == 403
    assert rules.enroll_refusal(OK, False, rules.Choice("new", can_build=True), True) is None


USER_OK = rules.Choice("user", user_exists=True, user_site_matches=True)


def test_no_second_phone_goes_on_a_safety_user_a_user_being_removed_or_a_user_whose_911_address_is_not_known():
    for flag, code in (("safety_user", "safety_user"), ("user_leaving", "user_leaving"), ("address_unknown", "address_unknown"), ("phone_leaving", "phone_leaving")):
        r = rules.enroll_refusal(OK, False, rules.Choice("user", user_exists=True, user_site_matches=True, **{flag: True}), True)
        assert r is not None and r[0] == 409 and r[1] == code
    assert rules.enroll_refusal(OK, False, USER_OK, True) is None
    # a new user or nobody yet is not about an existing user: the flags do not apply
    assert rules.enroll_refusal(OK, False, rules.Choice("new", can_build=True, safety_user=True, user_leaving=True, address_unknown=True, phone_leaving=True), True) is None


def test_a_safety_user_is_one_named_for_what_it_is_or_holding_an_analog_adapter():
    assert rules.is_safety("The Elevator", []) and rules.is_safety("Fire alarm panel", ["GRP2602"]) and rules.is_safety("Main Office", ["HT801"])
    assert rules.is_safety("Main Office", ["grp2602", "ht802"]) and not rules.is_safety("Main Office", ["GRP2602", ""]) and not rules.is_safety("Fireside Room", [])


def test_nobody_yet_and_an_unknown_choice():
    assert rules.enroll_refusal(OK, False, rules.Choice("none"), True) is None
    assert rules.enroll_refusal(OK, False, rules.Choice("someone"), True)[1] == "bad_choice"


def test_the_person_must_confirm_the_phone_will_be_at_the_sites_address_before_anything_else_is_asked():
    r = rules.enroll_refusal(OK, False, rules.Choice("none"), False)
    assert r[0] == 422 and r[1] == "confirm_location" and "address" in r[2]
    assert rules.enroll_refusal(facts(address_validated=False), False, rules.Choice("none"), False)[1] == "no_emergency_address"     # the site's own reasons first
    assert rules.enroll_refusal(OK, True, rules.Choice("none"), False)[1] == "confirm_location"                                    # then this, before the MAC


def test_a_site_taken_over_in_place_is_no_longer_refused_as_such():
    """The refusal that said "adopted" is gone: Facts has no such field, and what it protected is handled where it can happen (rules.py's docstring)."""
    assert "adopted" not in rules.Facts.__dataclass_fields__
    assert rules.site_refusal(OK) is None


REMOVAL = rules.Removal(adopted_phone=False, state="ready", with_user=False, created_user=True, other_phones=False, original_extension=False,
                        user_in_document=True, user_problem="", can_build=True)


def removal(**kw):
    return rules.Removal(**{**REMOVAL.__dict__, **kw})


@pytest.mark.parametrize("kw,code", [
    ({"adopted_phone": True}, "adopted"), ({"safety_line": True}, "safety_line"), ({"state": "enrolling"}, "busy"), ({"with_user": True, "can_build": False}, "not_allowed"), ({"state": "removing"}, "busy"), ({"state": "removed"}, "busy"),
    ({"with_user": True, "original_extension": True}, "user_not_removable"), ({"with_user": True, "created_user": False}, "user_not_removable"),
    ({"with_user": True, "other_phones": True}, "user_in_use"), ({"with_user": True, "user_problem": "group main names them"}, "user_in_use")])
def test_a_removal_is_refused_for_each_reason_in_turn(kw, code):
    r = rules.removal_refusal(removal(**kw))
    assert r is not None and r[0] == (403 if code == "not_allowed" else 409) and r[1] == code


def test_removing_the_phone_alone_is_always_allowed_when_it_is_idle_and_not_adopted():
    assert rules.removal_refusal(removal(state="failed")) is None
    assert rules.removal_refusal(removal(created_user=False, original_extension=True, other_phones=True, user_problem="x", can_build=False)) is None     # no role beyond enrolling is needed for the phone alone


def test_removing_the_user_too_is_allowed_only_for_a_user_the_enrollment_added_nobody_else_uses_and_the_document_can_do_without():
    assert rules.removal_refusal(removal(with_user=True)) is None
    assert rules.removal_refusal(removal(with_user=True, user_in_document=False, user_problem="stale")) is None       # already out of the document
    said = rules.removal_refusal(removal(with_user=True, original_extension=True))[2]
    assert "set up by hand" in said and "does not hold its password yet" in said and "Remove the phone alone" in said


def test_the_refusals_a_person_reads_say_why_and_what_to_do():
    """The same two sentences are the API's refusals, the worker's and what the Phones page says (web/src/pages/Phones.tsx LOCKED_WORDS): one place for each."""
    adopted = rules.removal_refusal(removal(adopted_phone=True))
    assert adopted == (409, "adopted", rules.ADOPTED_SENTENCE) and "set up before PhotonVox took over" in adopted[2] and "take it over once" in adopted[2]
    safety = rules.removal_refusal(removal(safety_line=True))
    assert safety == (409, "safety_line", rules.SAFETY_LINE_SENTENCE) and "only by Photon staff" in safety[2] and "emergency line" in safety[2]
    assert rules.removal_refusal(removal(adopted_phone=True, safety_line=True))[1] == "adopted"            # an adopted safety phone keeps the code it always had
    assert rules.removal_refusal(removal(safety_line=True, with_user=True, state="removing"))[1] == "safety_line"   # before anything about its state or its user


def test_a_safety_line_that_was_there_before_is_kept_converted_or_not_and_one_staff_enrolled_is_not():
    for adopted, converted, name, models, kept in (
            (True, False, "Elevator", ["HT801"], True), (False, True, "Elevator", ["HT801"], True),          # the elevator: adopted, or converted by the operator
            (True, False, "Alarm panel", ["GRP2602"], True), (False, True, "Lobby", ["ht802"], True),         # by its name, by its model
            (True, False, "Main Office", ["GRP2650"], False), (False, True, "Main Office", ["GRP2602"], False),   # an ordinary desk phone is not
            (False, False, "Elevator", ["HT801"], False)):                                                      # enrolled through the add screen: its adder removes it
        assert rules.kept_safety_line(name, models, adopted, converted) is kept
    assert [rules.locked(a, s) for a, s in ((False, False), (True, False), (True, True), (False, True))] == ["", "adopted", "safety", "safety"]


def test_the_phones_page_says_what_the_api_says_about_a_phone_that_cannot_be_changed():
    """The two sentences are in two languages: rules.py's (the API's refusals and the worker's) and web/src/pages/Phones.tsx's LOCKED_WORDS (the page). They are one
    text; this reads the page's and compares (the page writes its apostrophes curled)."""
    page = Path(__file__).resolve().parents[3] / "web" / "src" / "pages" / "Phones.tsx"
    if not page.exists():                   # only the api folder was copied (LXC 800): the runner's run reads it
        pytest.skip("web/ is not here")
    block = re.search(r"export const LOCKED_WORDS = \{(.*?)\} as const", page.read_text(), re.S).group(1)
    words = {k: v.replace("’", "'") for k, v in re.findall(r"^\s*(\w+): '([^\n]*)',$", block, re.M)}
    assert words == {"adopted": rules.ADOPTED_SENTENCE, "safety": rules.SAFETY_LINE_SENTENCE}


# ---- taking a user out of the draft (the Users page's Remove) ----

FREE = rules.UserRemoval(original_extension=False, safety_user=False, has_phone=False, used_by=(), voicemail_messages=None)


def gone(**kw):
    return rules.UserRemoval(**{**FREE.__dict__, **kw})


def test_a_user_nothing_holds_may_be_removed():
    assert rules.user_removal_refusal(FREE) is None
    assert rules.user_removal_refusal(gone(voicemail_messages=0)) is None            # an empty box is no reason


@pytest.mark.parametrize("kw,code", [
    ({"original_extension": True}, "user_not_removable"), ({"safety_user": True}, "safety_user"), ({"has_phone": True}, "user_has_phone"),
    ({"used_by": ("the ring group “everyone”",)}, "user_in_use"), ({"voicemail_messages": 3}, "voicemail_not_empty")])
def test_each_thing_that_holds_a_user_refuses_with_its_own_sentence(kw, code):
    r = rules.user_removal_refusal(gone(**kw))
    assert r is not None and r[0] == 409 and r[1] == code and r[2].endswith(".")


def test_the_oldest_reason_is_said_first():
    held = {"original_extension": True, "safety_user": True, "has_phone": True, "used_by": ("the number “+1”",), "voicemail_messages": 2}
    free = {"original_extension": False, "safety_user": False, "has_phone": False, "used_by": (), "voicemail_messages": None}
    codes = []
    while held:
        codes.append(rules.user_removal_refusal(gone(**{**free, **held}))[1])
        held.pop(next(iter(held)))
    assert codes == ["user_not_removable", "safety_user", "user_has_phone", "user_in_use", "voicemail_not_empty"]


def test_the_phone_and_the_groups_are_named_in_the_sentences():
    assert "Remove the phone first" in rules.user_removal_refusal(gone(has_phone=True))[2]
    said = rules.user_removal_refusal(gone(used_by=("the ring group “everyone”", "the menu “main”")))[2]
    assert "the ring group “everyone”, the menu “main”" in said and "Call flows" in said


@pytest.mark.parametrize("path,want", [
    ("groups.everyone.members.2", "the ring group “everyone”"), ("groups.everyone.then", "the ring group “everyone”"),
    ("numbers.+17245550100.open", "the number “+17245550100”"), ("menus.main.options.1", "the menu “main”"), ("menus.main.timeout", "the menu “main”"),
    ("doors.front.open", "the door station “front”"), ("pages.all.members.0", "the paging group “all”"), ("sites.x.caller_id", "sites.x.caller_id"),
    ("call_rules.no_answer", "the organization’s call settings"), ("users.ana.call_rules.busy", "the call settings of “ana”"),
    ("sites.s1.call_rules.no_answer", "the call settings of the site “s1”"), ("users.ana.site", "users.ana.site")])
def test_where_a_user_is_still_named_is_said_in_words(path, want):
    assert rules.where_used(path) == want


def test_a_user_taken_off_the_users_page_is_not_given_a_phone():
    refused = rules.enroll_refusal(OK, False, rules.Choice(kind="user", user_exists=True, user_site_matches=True, removal_pending=True), True)
    assert refused is not None and refused[:2] == (409, "user_removal_pending") and "not published yet" in refused[2]
    assert rules.enroll_refusal(OK, False, rules.Choice(kind="user", user_exists=True, user_site_matches=True), True) is None


def test_a_version_that_drops_a_user_is_refused_under_a_phone_or_over_messages_and_not_otherwise():
    assert rules.dropped_user_refusal("Cy", True, None)[:2] == (409, "user_has_phone")
    assert rules.dropped_user_refusal("Cy", True, 4)[1] == "user_has_phone"            # the phone first
    one, many = rules.dropped_user_refusal("Cy", False, 1), rules.dropped_user_refusal("Cy", False, 3)
    assert one[1] == many[1] == "voicemail_not_empty" and "has 1 message." in one[2] and "has 3 messages." in many[2]
    assert "adapter" not in one[2]
    assert rules.dropped_user_refusal("Cy", False, 0) is None and rules.dropped_user_refusal("Cy", False, None) is None


# ---- what a removal does to the phone's memory and to the password it holds ----

def leaving(**kw):
    base = dict(adopted=False, enrolled=True, safety=False, has_extension=True, with_user=False, original_extension=False, others=0)
    return rules.Leaving(**{**base, **kw})


def test_only_a_phone_photonvox_enrolled_is_ever_reset_or_re_keyed():
    assert rules.leaving_refusal(leaving()) is None
    adopted = rules.leaving_refusal(leaving(adopted=True, enrolled=False))
    assert adopted[:2] == (409, "adopted") and "never resets it" in adopted[2]
    assert rules.leaving_refusal(leaving(adopted=True))[1] == "adopted"                      # adopted wins even if something enrolled it
    never = rules.leaving_refusal(leaving(enrolled=False))
    assert never[:2] == (409, "not_enrolled") and "did not add this phone" in never[2]
    safety = rules.leaving_refusal(leaving(safety=True))
    assert safety[:2] == (409, "safety_user") and "elevator" in safety[2]
    for refused in (leaving(adopted=True), leaving(enrolled=False), leaving(safety=True)):
        assert rules.credential_plan(refused) == rules.leaving_refusal(refused)[1] and rules.removal_effects(refused)["reset"] is False


@pytest.mark.parametrize("kw,plan", [({}, "rotate"), ({"has_extension": False}, "none"), ({"with_user": True}, "user_removed"),
                                     ({"original_extension": True}, "original"), ({"others": 1}, "shared"), ({"others": 3}, "shared"),
                                     ({"with_user": True, "others": 2}, "user_removed"), ({"original_extension": True, "others": 2}, "original"),
                                     ({"has_extension": False, "others": 2}, "none")])
def test_what_becomes_of_the_password_the_phone_holds(kw, plan):
    assert rules.credential_plan(leaving(**kw)) == plan
    assert rules.removal_effects(leaving(**kw)) == {"reset": True, "password": plan, "others": kw.get("others", 0), "account": ""}      # no account recorded: nothing to delete


@pytest.mark.parametrize("kw,origin,plan,account", [({}, "created", "rotate", "delete"), ({}, "", "rotate", ""), ({}, "existing", "account_not_ours", ""),
                                                    ({"others": 1}, "existing", "shared", ""), ({"others": 1}, "created", "shared", ""),
                                                    ({"original_extension": True}, "existing", "original", ""), ({"with_user": True}, "created", "user_removed", ""),
                                                    ({"has_extension": False}, "existing", "none", "")])
def test_the_account_phone_systems_gdms_account_comes_from_changes_what_removal_will_do_not_what_it_says_otherwise(kw, origin, plan, account):
    """One decision for the removal, the card and the operator's plan: an account GDMS had before PhotonVox is never changed or deleted, so the card must not
    promise either (rules.with_account); only `rotate` is turned into `account_not_ours`, and only a created account is said to be deleted."""
    assert rules.with_account(rules.credential_plan(leaving(**kw)), origin) == plan
    assert rules.removal_effects(leaving(**kw), origin) == {"reset": True, "password": plan, "others": kw.get("others", 0), "account": account}


def test_the_results_are_said_in_plain_words():
    assert rules.reset_words("reset") == "The phone was reset (GDMS confirmed)."
    by_hand = "Reset it by hand before it goes anywhere else."
    dead = "The phone's password was changed so it cannot register; reset it by hand before it goes anywhere else."
    # Not confirmed: the status GDMS last showed is said; the password's fate decides the rest (changed, not changed, or not in question: the operator's probe).
    assert rules.reset_words("requested", "unconfirmed", 4, "status", True) == f"GDMS did not confirm the reset (status 4). {dead}"
    assert rules.reset_words("requested", "unconfirmed", 2, "window", False) == f"GDMS did not confirm the reset (status 2). {by_hand}"
    assert rules.reset_words("requested", "unconfirmed", 2, "window") == "GDMS did not confirm the reset (status 2)."
    assert rules.reset_words("requested", "unconfirmed", None, "timeout", True) == f"GDMS did not confirm the reset (it showed no status). {dead}"
    assert rules.reset_words("requested", "offline", 1, "window", True) == f"The phone was offline when the reset was asked for. GDMS did not confirm the reset (status 1). {dead}"
    assert rules.reset_words("requested", "offline", 1, "skipped", True) == ("The phone was offline when the reset was asked for, and the operator chose not to wait for it, "
                                                                         f"so GDMS did not confirm it. {dead}")
    assert rules.reset_words("requested", "unconfirmed", 2, "device_gone", False) == (f"GDMS did not confirm the reset (status 2). The phone's device was no longer in GDMS. {by_hand}")
    followed = rules.reset_words("requested", "restarting", None, "restarting", False)
    assert followed.startswith("GDMS did not say which task it made") and "the phone did restart" in followed and followed.endswith(by_hand)
    assert "it saw nothing change" in rules.reset_words("requested", "unconfirmed", None, "untracked", True)
    for said in (rules.reset_words("requested", "offline", 4, "status", True), rules.reset_words("requested", "unconfirmed", 4, "status", True)):
        assert "(GDMS confirmed)" not in said and "was reset" not in said                                    # never "reset" without GDMS's word
    for why, said in (("refused", "GDMS would not take the request"), ("gone", "GDMS no longer had the phone"), ("not_enrolled", "never resets it"),
                      ("adopted", "adopted as it was set up"), ("safety_user", "safety line"),
                      ("skipped", "the operator chose not to reset it"), ("anything", "GDMS could not do it")):
        words = rules.reset_words("not_reset", why)
        assert words.startswith("The phone was not reset: ") and said in words and "resets it by hand" in words
    assert rules.credential_words("rotated") == "Its password no longer works."
    assert rules.credential_words("rotated", 0, "reset", "none") == rules.credential_words("rotated", 0, "reset", "") == "Its password no longer works."      # no account of ours: nothing to add
    assert rules.credential_words("rotated", 0, "", "deleted") == "Its password no longer works. Its Grandstream account was deleted; a new phone for this user gets a new one."
    assert rules.credential_words("rotated", 0, "", "in_use") == ("Its password no longer works. Another phone was added for this user meanwhile, so its Grandstream account "
                                                                   "was kept for that phone.")
    lost = rules.credential_words("rotated", 0, "", "unrecorded")
    assert lost.startswith("Its password no longer works. PhotonVox had lost its record") and "it did not delete it" in lost and "old password, which no longer works" in lost
    kept = rules.credential_words("rotated", 0, "", "kept")
    assert kept.startswith("Its password no longer works. Grandstream would not delete") and "still holds the old password, which no longer works" in kept
    for code in ("shared", "original", "account_not_ours", "user_removed", "none", "adopted", "safety_user", "not_enrolled"):                   # the account is said only after a rotation
        assert rules.credential_words(code, 1, "", "deleted") == rules.credential_words(code, 1, "", "")
    assert rules.credential_words("user_removed") == "Its password no longer works: the user's extension was removed."
    assert "no password to change" in rules.credential_words("none")
    held = "The removed phone may still hold the password."
    assert rules.credential_words("shared", 2) == f"This extension is shared with 2 other phones, so its password was not changed. {held}"
    assert "shared with 1 other phone, so" in rules.credential_words("shared", 1)
    assert rules.credential_words("original").endswith(held) and "before PhotonVox managed the phone system" in rules.credential_words("original")
    assert rules.credential_words("account_not_ours").endswith(held) and "account before PhotonVox" in rules.credential_words("account_not_ours")
    # Where the password stays, a finished reset is never taken as the end of it, and nothing says GDMS will wipe the phone later (the device is deleted).
    for code in ("shared", "original", "account_not_ours"):
        for reset in ("reset", "requested", "not_reset", ""):
            said = rules.credential_words(code, 1, reset)
            assert ("Reset it by hand" in said) == (reset == "reset") and "wiped" not in said
            assert (reset == "reset") or said.endswith("The removed phone may still hold the password.")      # the reset's own sentence tells the person to reset it by hand
    assert rules.credential_words("shared", 1, "reset").endswith("The phone was reset, but it may have loaded its settings again before it was removed. Reset it by hand to be sure.")
    assert rules.credential_words("not_enrolled") == "PhotonVox did not add this phone, so its password was not changed."
    assert "adopted" in rules.credential_words("adopted") and "safety line" in rules.credential_words("safety_user")
