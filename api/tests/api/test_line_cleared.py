"""A removed phone's line 1 is cleared in GDMS BEFORE the factory reset is asked for (app/phones/retire.py `clear_line`, step `line_cleared`; docs/GDMS.md section 9;
Connor, 2026-12-21, proven on a real GRP2602G): the reset task is immediate, and a phone that restarts blank while GDMS still holds its line fetches the old account again.
With the line cleared first it comes back with none.

On the fake GDMS, whose `returns_after_reset_s` makes a wiped phone come back that many seconds later with whatever lines GDMS still holds for it, and whose
`finish_after_window` keeps the device in GDMS long enough for it to do so (the old order then returns the account, the new one returns blank)."""
from __future__ import annotations

import types
import uuid

import pytest
from sqlalchemy import text

from app.db import SystemSession
from app.gdms.client import Credentials, GdmsClient
from app.gdms.errors import GdmsError
from app.models import Enrollment, Phone
from app.phones import enroll, retire, rules
from tests.api.conftest import auth
from tests.api.test_phone_system import built, eng, ps_row, run                            # noqa: F401 - fixtures
from tests.api.test_phones import MAC, MAC2, SN2, add, agent, connect, connected, extension_password_reader, gdms, phone_row, published   # noqa: F401
from tests.api.test_retire import BARE, ada, card, engine_password, factory, gdms_password, last_removal, op, ops, remove, second_phone   # noqa: F401

BARE2 = MAC2.replace(":", "")
CLEARED_WORDS = "The phone's line was cleared in GDMS before the reset, so it comes back without its account."
REFUSED_WORDS = "GDMS would not clear the phone's line, so it may come back with its old account (its password no longer works)."


def slow_gdms(gdms):
    """The phone restarts after the wipe and is back in a second, while GDMS keeps the device for the whole window (the task reads 2 until it closes): the phone fetches
    whatever lines GDMS holds for it at that moment, which is what the real one did."""
    gdms.returns_after_reset_s = 1
    gdms.finish_after_window = True


# ---- the order, and what it is for ----

def test_the_old_order_returns_the_account_and_the_new_order_returns_a_blank_phone(client, world, ada, gdms, eng, monkeypatch):
    base = f"/tenants/{world.a}"
    old = engine_password(eng)
    slow_gdms(gdms)
    # The old order (no clearing): the phone is reset, restarts, fetches its settings from GDMS and has the old account again (its password is dead on the engine, but it is not blank).
    monkeypatch.setattr(retire, "clear_line", lambda *a, **k: None)
    assert remove(client, base, ada).status_code == 202 and phone_row(ada).state == "removed"
    assert gdms.was_reset(MAC) and gdms.held(MAC) == old and engine_password(eng) != old and gdms.unassigned == []
    assert "line_cleared" not in last_removal().steps


def test_the_new_order_clears_the_line_then_resets_then_the_phone_comes_back_blank(client, world, ada, gdms, eng):
    base = f"/tenants/{world.a}"
    old = engine_password(eng)
    slow_gdms(gdms)
    seen, real = {}, gdms.op_task_add

    def task_add(d, q):
        seen["lines"], seen["held"], seen["accounts"], seen["devices"] = dict(gdms.devices[BARE]["lines"]), gdms.held(MAC), len(gdms.accounts), len(gdms.devices)
        seen["steps"] = list(last_removal().steps)
        return real(d, q)

    gdms.op_task_add = task_add
    gdms.calls.clear()
    assert remove(client, base, ada).status_code == 202 and phone_row(ada).state == "removed"
    # At the moment the reset is asked for: the line is empty in GDMS, the account is still there, the phone still shows what it holds (it has not reloaded), the device is in GDMS.
    assert seen == {"lines": {}, "held": old, "accounts": 1, "devices": 1, "steps": ["line_cleared"]}
    # The phone was wiped, restarted, and fetched its settings: with no line to fetch it is blank.
    assert gdms.was_reset(MAC) and gdms.held(MAC) is None and gdms.unassigned == [(BARE, 1)]
    names = ops(gdms)
    assert names.index("device/account/configuration") < names.index("task/add") < names.index("task/list") < names.index("device/delete") < names.index("sip/account/delete")
    got = card(client, base, ada)["enrollment"]
    assert got["steps"] == ["line_cleared", "reset_requested", "credential_done", "reset_checked", "device_deleted", "gdms_account_removed"]
    assert last_removal().result["line"] == {"code": "cleared"} and got["result"]["line"] == {"code": "cleared", "text": CLEARED_WORDS}
    assert got["result"]["reset"]["text"] == "The phone was reset (GDMS confirmed)." and got["result"]["credential"]["code"] == "rotated"
    assert gdms.accounts == {} and engine_password(eng) != old


# ---- GDMS will not clear it ----

def test_a_refusal_to_clear_the_line_does_not_block_the_removal_and_the_words_say_the_old_account_may_come_back(client, world, ada, gdms, eng, caplog):
    base = f"/tenants/{world.a}"
    old = engine_password(eng)
    slow_gdms(gdms)
    gdms.fail.append(("device/account/configuration", 50005))
    assert remove(client, base, ada).status_code == 202 and phone_row(ada).state == "removed"
    e = last_removal()
    assert e.result["line"] == {"code": "not_cleared", "gdms_code": 50005} and e.steps[:2] == ["line_cleared", "reset_requested"]
    assert gdms.unassigned == [] and gdms.was_reset(MAC) and engine_password(eng) != old and gdms.devices == {}          # carried on exactly as without it
    assert gdms.held(MAC) == old                                                                                     # (the phone did come back with the old account: dead on the engine)
    r = card(client, base, ada)["enrollment"]["result"]
    assert r["line"] == {"code": "not_cleared", "text": REFUSED_WORDS}
    assert r["reset"]["text"] == f"The phone was reset (GDMS confirmed). {REFUSED_WORDS}"
    assert r["credential"]["code"] == "rotated" and "GDMS would not clear" in caplog.text


@pytest.mark.parametrize("code", [30000, 30014, 50025])
def test_a_device_gdms_does_not_know_is_nothing_to_clear(client, world, ada, gdms, eng, code):
    base = f"/tenants/{world.a}"
    gdms.fail.append(("device/account/configuration", code))
    assert remove(client, base, ada).status_code == 202 and phone_row(ada).state == "removed"
    assert last_removal().result["line"] == {"code": "cleared", "why": "gone"} and last_removal().steps[0] == "line_cleared"
    r = card(client, base, ada)["enrollment"]["result"]
    assert r["line"] == {"code": "cleared", "text": "GDMS no longer had the phone, so there was no line to clear."}
    assert "GDMS would not" not in r["reset"]["text"] and r["credential"]["code"] == "rotated"


def test_a_phone_that_is_not_in_gdms_at_all_is_not_cleared_not_reset_and_still_loses_its_password(client, world, ada, gdms, eng):
    base = f"/tenants/{world.a}"
    old = engine_password(eng)
    gdms.devices.pop(BARE)
    assert remove(client, base, ada).status_code == 202 and phone_row(ada).state == "removed"
    r = last_removal().result
    assert r["line"] == {"code": "cleared", "why": "gone"} and r["reset"] == {"code": "not_reset", "why": "gone"} and engine_password(eng) != old


# ---- GDMS cannot be reached ----

def test_a_gdms_that_cannot_be_reached_for_the_clearing_is_retried_and_the_line_is_cleared_once(client, world, ada, gdms, factory, connect, eng):
    base = f"/tenants/{world.a}"
    old = engine_password(eng)
    gdms.fail += [("device/account/configuration", "down")] * 3                                    # the client's own three tries
    assert remove(client, base, ada).status_code == 202
    e = last_removal()
    assert phone_row(ada).state == "removing" and e.attempts == 1 and e.steps == ["credential_done"]        # nothing irreversible was done; the password is dead anyway
    assert engine_password(eng) != old and "task/add" not in ops(gdms) and gdms.unassigned == []
    with SystemSession() as s:
        e = s.get(Enrollment, e.id)
        e.next_try_at = enroll.utcnow()
        s.commit()
        assert enroll.run_due(s, factory, connect) == 1
    assert phone_row(ada).state == "removed" and gdms.unassigned == [(BARE, 1)] and ops(gdms).count("task/add") == 1
    assert last_removal().steps[:3] == ["credential_done", "line_cleared", "reset_requested"] and last_removal().result["line"] == {"code": "cleared"}


# ---- pressed again ----

def test_a_removal_that_stopped_after_the_clearing_does_not_clear_the_line_again_when_pressed_again(client, world, ada, gdms, eng):
    base = f"/tenants/{world.a}"
    gdms.fail.append(("device/delete", 50099))                                      # the device cannot be deleted: the removal stops there, after the line and the reset
    assert remove(client, base, ada).status_code == 202
    assert phone_row(ada).state == "ready" and last_removal().state == "failed" and gdms.unassigned == [(BARE, 1)]
    assert last_removal().steps[:2] == ["line_cleared", "reset_requested"]
    assert remove(client, base, ada).status_code == 202 and phone_row(ada).state == "removed"
    again = last_removal()
    assert again.steps[:2] == ["line_cleared", "reset_requested"] and again.result["line"] == {"code": "cleared"}
    assert gdms.unassigned == [(BARE, 1)] and ops(gdms).count("task/add") == 1             # neither the line nor the reset was asked for twice


def test_a_refused_clearing_is_tried_again_when_remove_is_pressed_again(client, world, ada, gdms):
    base = f"/tenants/{world.a}"
    gdms.fail += [("device/account/configuration", 50005), ("device/delete", 50099)]
    assert remove(client, base, ada).status_code == 202 and phone_row(ada).state == "ready"
    assert last_removal().result["line"]["code"] == "not_cleared" and gdms.unassigned == []
    assert remove(client, base, ada).status_code == 202 and phone_row(ada).state == "removed"
    assert last_removal().result["line"] == {"code": "cleared"} and gdms.unassigned == [(BARE, 1)]


def test_inherit_carries_a_cleared_line_alone_with_a_reset_or_not_at_all(client, world, ada, gdms):
    now = types.SimpleNamespace(clock=lambda: 1000.0)
    with SystemSession() as s:
        phone = s.get(Phone, uuid.UUID(ada))
        asked = {"code": "requested", "why": "offline", "task_id": 7, "requested_at": 990.0}
        old = {"code": "requested", "why": "offline", "task_id": 8, "requested_at": 100.0, "window_s": 300}

        def again(steps, result, clock=now):
            s.execute(text("delete from enrollment where kind = 'remove' and phone_id = :p"), {"p": phone.id})
            s.add(Enrollment(tenant_id=phone.tenant_id, phone_id=phone.id, kind="remove", state="failed", steps=steps, result=result))
            s.commit()
            e = Enrollment(tenant_id=phone.tenant_id, phone_id=phone.id, kind="remove", result={"reset_wait_s": 30})
            s.add(e)
            s.commit()
            retire.inherit(s, e, phone, clock)
            return e

        e = again(["line_cleared"], {"line": {"code": "cleared"}})                                                    # stopped between the clearing and the reset
        assert e.steps == ["line_cleared"] and e.result == {"reset_wait_s": 30, "line": {"code": "cleared"}}
        retire.inherit(s, e, phone, now)                                                                            # already holds it: left alone
        assert e.steps == ["line_cleared"]
        e = again(["line_cleared"], {"line": {"code": "cleared", "why": "gone"}})
        assert e.result["line"] == {"code": "cleared", "why": "gone"}
        e = again(["line_cleared"], {"line": {"code": "not_cleared", "gdms_code": 50005}})                          # a refusal is tried again by the new one
        assert e.steps == [] and e.result == {"reset_wait_s": 30}
        e = again(["line_cleared", "reset_requested"], {"line": {"code": "cleared"}, "reset": asked})              # both, in the order they were done
        assert e.steps == ["line_cleared", "reset_requested"] and e.result["reset"] == asked and e.result["line"] == {"code": "cleared"}
        e = again(["line_cleared", "reset_requested"], {"line": {"code": "cleared"}, "reset": old}, types.SimpleNamespace(clock=lambda: 100.0 + 300 + retire.RESET_GRACE_S))
        assert e.steps == ["line_cleared"] and "reset" not in e.result and e.result["line"] == {"code": "cleared"}   # a stale reset is dropped; the line stays cleared
        e = again(["reset_requested"], {"reset": asked})                                                              # an earlier removal (before this step existed): as before
        assert e.steps == ["reset_requested"] and "line" not in e.result
        s.execute(text("delete from enrollment where kind = 'remove' and phone_id = :p"), {"p": phone.id})
        s.commit()


# ---- a shared extension ----

def test_a_shared_extension_clears_only_this_phones_line_and_the_other_phone_and_the_account_are_untouched(client, world, ada, gdms, eng):
    base = f"/tenants/{world.a}"
    other = second_phone(client, world, gdms)
    old = engine_password(eng)
    slow_gdms(gdms)
    lines_before = dict(gdms.devices[BARE2]["lines"])
    gdms.calls.clear()
    assert remove(client, base, ada).status_code == 202 and phone_row(ada).state == "removed"
    assert gdms.unassigned == [(BARE, 1)] and gdms.devices[BARE2]["lines"] == lines_before and len(gdms.accounts) == 1       # the other phone's line and the account stay
    assert gdms.held(MAC) is None and gdms.held(MAC2) == old == engine_password(eng) == gdms_password(gdms)                   # this one is blank, the other still registers
    assert "sip/account/edit" not in ops(gdms) and "sip/account/delete" not in ops(gdms) and not gdms.was_reset(MAC2)
    r = card(client, base, ada)["enrollment"]["result"]
    assert r["credential"]["code"] == "shared" and r["credential"]["text"].endswith("The phone was reset after its line was cleared in GDMS, so it should hold no password.")
    assert "may have loaded its settings again" not in r["credential"]["text"] and phone_row(other).state == "ready"


def test_a_shared_extension_whose_line_was_not_cleared_keeps_the_honest_words(client, world, ada, gdms, eng):
    base = f"/tenants/{world.a}"
    second_phone(client, world, gdms)
    gdms.fail.append(("device/account/configuration", 50005))
    assert remove(client, base, ada).status_code == 202
    r = card(client, base, ada)["enrollment"]["result"]
    assert r["credential"]["text"].endswith("The phone was reset, but it may have loaded its settings again before it was removed. Reset it by hand to be sure.")
    assert r["reset"]["text"] == "The phone was reset (GDMS confirmed). GDMS would not clear the phone's line, so it may come back with its old account."      # the password was not changed


def test_a_shared_extension_whose_reset_was_not_confirmed_still_says_to_reset_it_by_hand(client, world, ada, gdms, eng):
    base = f"/tenants/{world.a}"
    second_phone(client, world, gdms)
    gdms.fail_reset = True
    assert remove(client, base, ada).status_code == 202
    r = card(client, base, ada)["enrollment"]["result"]
    assert r["line"]["code"] == "cleared" and r["credential"]["text"].endswith("The removed phone may still hold the password.")
    assert "Reset it by hand before it goes anywhere else." in r["reset"]["text"]


# ---- a phone PhotonVox may not reset is never touched ----

def test_a_phone_photonvox_did_not_add_never_has_its_line_cleared(client, world, ada, gdms):
    from tests.api.test_retire import forget
    base = f"/tenants/{world.a}"
    forget(ada)
    again = add(client, base, site=world.a1, kind="user", user="u-ada-front")                    # 30007: GDMS already had the device; the add reuses it
    pid = again.json()["id"]
    gdms.calls.clear()
    gdms.unassigned.clear()
    assert remove(client, base, pid).status_code == 202 and phone_row(pid).state == "removed"
    assert "device/account/configuration" not in ops(gdms) and gdms.unassigned == [] and "task/add" not in ops(gdms)
    e = last_removal()
    assert "line_cleared" not in e.steps and "line" not in e.result and "line" not in card(client, base, pid)["enrollment"]["result"]


@pytest.mark.parametrize("what", ["adopted", "not_enrolled", "safety", "no_reset", "may"])
def test_clear_line_calls_nothing_unless_the_phone_may_be_reset(gdms, what):
    leave = rules.Leaving(adopted=what == "adopted", enrolled=what != "not_enrolled", safety=what == "safety", has_extension=True, with_user=False, original_extension=False, others=0)
    done, e = [], types.SimpleNamespace(id=uuid.uuid4(), result={"no_reset": True} if what == "no_reset" else {})
    client = GdmsClient(Credentials(host="www.gdms.cloud", client_id=gdms.client_id, client_secret=gdms.client_secret, username=gdms.username,
                                    password_hash=gdms.password_hash, org_id=gdms.org_id), transport=gdms, clock=gdms.clock, sleep=gdms.advance)
    gdms.devices[BARE] = {"orgId": gdms.org_id, "deviceName": "x", "deviceType": "GRP2602", "mac": MAC, "sn": "20EYZK0JA0ED16CF", "status": 1, "accountStatus": 1, "siteId": 1,
                          "siteName": "x", "isSynchronized": 1, "lines": {}, "held": {}}
    retire.clear_line(e, types.SimpleNamespace(mac=BARE), client, leave, done.append)
    if what == "may":
        assert done == ["line_cleared"] and gdms.unassigned == [(BARE, 1)] and e.result["line"] == {"code": "cleared"}
    else:
        assert done == [] and gdms.calls == [] and gdms.unassigned == [] and "line" not in e.result


def test_a_non_gdms_error_is_not_swallowed_by_the_clearing(gdms):
    leave = rules.Leaving(adopted=False, enrolled=True, safety=False, has_extension=True, with_user=False, original_extension=False, others=0)

    class Down:
        def unassign_line(self, mac):
            raise GdmsError(None, "ConnectError", transient=True)

    done, e = [], types.SimpleNamespace(id=uuid.uuid4(), result={})
    with pytest.raises(GdmsError):
        retire.clear_line(e, types.SimpleNamespace(mac=BARE), Down(), leave, done.append)
    assert done == [] and "line" not in e.result


# ---- the operator's --no-wait, and with the user ----

def test_the_operators_no_wait_clears_the_line_first_too(client, world, connected, gdms, eng, factory, connect, monkeypatch):
    from app.phones import operator
    monkeypatch.setattr(operator, "WAIT_S", 0)
    base = f"/tenants/{world.a}"
    add(client, base, site=world.a1, kind="user", user="u-ada-front")                 # offline
    done = op(world, MAC, "--no-wait", connect=connect, factory=factory)
    assert done["state"] == "done" and done["steps"][:2] == ["line_cleared", "reset_requested"] and gdms.unassigned == [(BARE, 1)]
    assert done["result"]["line"] == {"code": "cleared", "text": CLEARED_WORDS} and last_removal().result["reset"]["ended"] == "skipped"


def test_the_operators_no_reset_does_not_touch_the_line(client, world, ada, gdms, eng, factory, connect, monkeypatch):
    from app.phones import operator
    monkeypatch.setattr(operator, "WAIT_S", 0)
    done = op(world, MAC, "--no-reset", connect=connect, factory=factory)
    assert done["state"] == "done" and "line_cleared" not in done["steps"] and "line" not in done["result"] and gdms.unassigned == [] and not gdms.was_reset(MAC)


def test_the_words_of_the_line_are_one_sentence_each():
    assert rules.line_words("cleared") == CLEARED_WORDS
    assert rules.line_words("cleared", "gone") == "GDMS no longer had the phone, so there was no line to clear."
    assert rules.line_words("not_cleared", "", True) == REFUSED_WORDS
    assert rules.line_words("not_cleared", "", False) == "GDMS would not clear the phone's line, so it may come back with its old account."
    assert rules.line_words("not_cleared") == rules.line_words("not_cleared", "", False)
    # Only a refusal is added to the reset's sentence; a cleared line, or none recorded, adds nothing.
    for code in ("reset", "requested", "not_reset"):
        base = rules.reset_words(code, "refused", 4, "status", True)
        assert rules.reset_words(code, "refused", 4, "status", True, "cleared") == base == rules.reset_words(code, "refused", 4, "status", True, "")
        assert rules.reset_words(code, "refused", 4, "status", True, "not_cleared") == f"{base} {REFUSED_WORDS}"
    # A finished reset after a cleared line settles a password that stays; without it (refused, or a result written before this step) the doubt stays.
    for code in ("shared", "original", "account_not_ours"):
        assert rules.credential_words(code, 1, "reset", "", "cleared").endswith("so it should hold no password.")
        for line in ("not_cleared", ""):
            assert rules.credential_words(code, 1, "reset", "", line).endswith("Reset it by hand to be sure.")
        assert rules.credential_words(code, 1, "requested", "", "cleared").endswith("The removed phone may still hold the password.")
