"""What a removed phone leaves behind (app/phones/retire.py, CRITICAL; docs/GDMS.md section 9): a phone PhotonVox enrolled is asked to factory reset before it is
deleted from GDMS (a short bounded wait, never blocking the removal), and the password it holds always stops working (a new one for an extension that stays, the
extension's removal with its user), or the result says plainly why not (a shared extension, one that was there before PhotonVox). Nothing PhotonVox did not
enroll is ever reset or re-keyed. On the fake GDMS with its three unknowns as switches (does GDMS apply a reset to a phone that was offline when it was asked, does
deleting the device cancel a task still waiting, how long does an online phone take), and a model of the phone's own memory.

Time here is the fake GDMS's own: the client's sleep advances it, so the wait for the reset is measured in the seconds it would take."""
from __future__ import annotations

import io
import json
import uuid
from datetime import timedelta

import pytest
from sqlalchemy import select, text

from app import crypto, manage
from app.db import SystemSession
from app.gdms.client import GdmsClient
from app.models import AuditLog, EngineSecret, Enrollment, GdmsSipAccount, GdmsSite, PasswordRotation, Phone
from app.phones import enroll, operator, retire, rules
from app.routes import phones as phone_routes
from tests.api.conftest import auth
from tests.api.test_phone_system import built, eng, ps_row, run                            # noqa: F401 - fixtures
from tests.api.test_phones import MAC, MAC2, SN, SN2, add, agent, connect, connected, extension_password_reader, gdms, key_file, phone_row, published   # noqa: F401
from tests.fake_gdms import FakeGdms

BARE = MAC.replace(":", "")


@pytest.fixture()
def factory(gdms):
    """As the phones tests' own, but the client's sleep passes the fake GDMS's time (the wait for a reset is then the seconds it would be)."""
    return lambda creds: GdmsClient(creds, transport=gdms, clock=gdms.clock, sleep=gdms.advance)


def engine_password(eng, ext="100"):
    with eng.connect() as c:
        return c.execute(text("select password from v_extensions where extension = :e"), {"e": ext}).scalar()


def gdms_password(g, ext="100"):
    return next(a["sipAuthenticationPassword"] for a in g.accounts.values() if a["sipUserId"] == ext)


def stored_password(world, ext="100"):
    ps = ps_row(world)
    with SystemSession() as s:
        return crypto.unseal(s.get(EngineSecret, (ps.id, f"extension:{ext}")).sealed)


def last_removal():
    with SystemSession() as s:
        return s.execute(select(Enrollment).where(Enrollment.kind == "remove").order_by(Enrollment.created_at.desc())).scalars().first()


def remove(client, base, pid, who="tech", **params):
    return client.delete(f"{base}/phones/{pid}", params=params, headers=auth(who))


def card(client, base, pid, who="tech"):
    return client.get(f"{base}/phones/{pid}", headers=auth(who)).json()


def queue_removal(pid, **options):
    """A removal queued as the Remove button queues it (the phone is `removing`), not yet run."""
    with SystemSession() as s:
        p = s.get(Phone, uuid.UUID(pid))
        p.state = "removing"
        e = Enrollment(tenant_id=p.tenant_id, phone_id=p.id, kind="remove", requested_by_label="tech", result=dict(options))
        s.add(e)
        s.commit()
        return e.id


def ops(g):
    return [op for _m, op in g.calls if op != "oauth/token"]


@pytest.fixture()
def ada(client, world, connected, gdms):
    """Ada's desk phone (extension 100, her password PhotonVox's own), added and plugged in: online, holding the extension's password."""
    base = f"/tenants/{world.a}"
    pid = add(client, base, site=world.a1, kind="user", user="u-ada-front").json()["id"]
    gdms.power_on(MAC)
    assert card(client, base, pid)["state"] == "ready"
    return pid


# ---- the usual removal: online ----

def test_an_online_phone_is_reset_then_deleted_and_its_password_stops_working(client, world, ada, gdms, eng, agent):
    base = f"/tenants/{world.a}"
    old = engine_password(eng)
    assert gdms.held(MAC) == old == gdms_password(gdms) == stored_password(world)
    before = gdms.now_ms
    got = card(client, base, ada)
    assert got["removal"] == {"reset": True, "password": "rotate", "others": 0, "account": "delete"}                      # said before it is asked for
    assert remove(client, base, ada).status_code == 202
    assert phone_row(ada).state == "removed" and gdms.devices == {}
    # The phone: reset (its memory is blank), in the drawer, holding nothing that works.
    assert gdms.was_reset(MAC) and gdms.held(MAC) is None
    new = engine_password(eng)
    assert new != old and len(new) == 24 and new.isalnum() and new == stored_password(world)
    assert any(o == "cache" for o in agent.calls) and (gdms.now_ms - before) < 20_000                  # it took a few seconds, not the whole wait
    # The new password is NOT put into GDMS (Connor, 2026-12-17): the user is dissociated instead, the account PhotonVox made is deleted, and nothing in GDMS holds
    # either password. In order: the reset is asked for while the device exists; the reset is followed to its end (task/list); the device is deleted; only then the account.
    assert gdms.accounts == {} and "sip/account/edit" not in ops(gdms)
    seen = ops(gdms)
    assert seen.index("task/add") < seen.index("task/list") < seen.index("device/delete") < seen.index("sip/account/delete") == len(seen) - 1 - seen[::-1].index("sip/account/delete")
    got = card(client, base, ada)
    assert got["state"] == "removed" and got["removal"] is None
    assert got["enrollment"]["steps"] == ["line_cleared", "reset_requested", "credential_done", "reset_checked", "device_deleted", "gdms_account_removed"]
    assert got["enrollment"]["result"] == {"reset": {"code": "reset", "text": "The phone was reset (GDMS confirmed)."},
                                           "credential": {"code": "rotated", "text": "Its password no longer works. Its Grandstream account was deleted; a new phone for this user gets a new one."},
                                           "line": {"code": "cleared", "text": "The phone's line was cleared in GDMS before the reset, so it comes back without its account."}}
    with SystemSession() as s:
        (row,) = s.execute(select(PasswordRotation)).scalars().all()
        assert (row.purpose, row.state, row.old_sealed, row.new_sealed, row.extension) == ("removal", "forgotten", "", "", "100")
        assert s.execute(select(GdmsSipAccount)).first() is None                                       # PhotonVox's record of the account goes with it
        audit = [a for a in s.execute(select(AuditLog)).scalars() if a.action in ("phone.password_changed", "phone.removed_in_gdms")]
        assert {a.action for a in audit} == {"phone.password_changed", "phone.removed_in_gdms"}
        done = next(a for a in audit if a.action == "phone.removed_in_gdms")
        assert done.detail["reset"] == "reset" and done.detail["password"] == "rotated" and done.detail["account"] == "deleted"
        # No password is anywhere a person or a log could read it.
        everything = json.dumps([got, last_removal().result, [a.detail for a in audit]])
    assert old not in everything and new not in everything


def test_the_phone_added_again_gets_the_new_password_and_works(client, world, ada, gdms, eng):
    base = f"/tenants/{world.a}"
    assert remove(client, base, ada).status_code == 202
    assert gdms.accounts == {}
    again = add(client, base, mac=MAC2, sn=SN2, site=world.a1, kind="user", user="u-ada-front").json()["id"]
    gdms.power_on(MAC2)
    # The new phone's enrollment makes a fresh account with the extension's current password (the one the removal changed); nothing edits one.
    assert card(client, base, again)["state"] == "ready" and gdms.held(MAC2) == engine_password(eng) == gdms_password(gdms) == stored_password(world)
    assert "sip/account/edit" not in ops(gdms) and ops(gdms).count("sip/account/add/single") == 2
    with SystemSession() as s:
        acct = s.execute(select(GdmsSipAccount)).scalar_one()
        assert acct.origin == "created" and enroll.same_secret(acct.secret_hash, engine_password(eng))


# ---- a phone that is offline, and the three things nobody knows: tests/api/test_removal_order.py (the wait, the window, a phone that comes back) ----

def test_a_reset_that_does_not_finish_is_requested_not_done_and_the_removal_goes_on(client, world, ada, gdms, eng):
    base = f"/tenants/{world.a}"
    gdms.fail_reset = True                                                                          # the task ends with status 4 and the phone is untouched
    old, before = engine_password(eng), gdms.now_ms
    assert remove(client, base, ada).status_code == 202 and phone_row(ada).state == "removed"
    assert (gdms.now_ms - before) / 1000 < 15                                                       # GDMS said the task is over: the wait is too
    result = last_removal().result
    assert result["reset"]["code"] == "requested" and result["reset"]["why"] == "unconfirmed" and result["reset"]["task_status"] == 4 and result["reset"]["ended"] == "status"
    assert not gdms.was_reset(MAC) and gdms.held(MAC) == old and engine_password(eng) != old       # not wiped, and it holds a dead password
    assert card(client, base, ada)["enrollment"]["result"]["reset"]["text"].startswith("GDMS did not confirm the reset (status 4).")


def test_a_phone_that_goes_offline_is_restarting_which_is_not_the_same_as_finished(client, world, ada, gdms):
    base = f"/tenants/{world.a}"
    real = gdms.op_task_add
    gdms.op_task_add = lambda d, q: {k: v for k, v in real(d, q).items() if k != "taskId"}          # GDMS's answer carried no task id: it cannot be followed
    assert remove(client, base, ada).status_code == 202
    assert "task/list" not in ops(gdms)
    r = last_removal().result["reset"]
    assert (r["code"], r["why"], r["went_offline"], r["task_id"]) == ("requested", "restarting", True, None) and phone_row(ada).state == "removed"


def test_a_look_at_gdms_that_fails_is_not_evidence_either_way(client, world, ada, gdms):
    base = f"/tenants/{world.a}"
    gdms.fail.append(("task/list", "down"))
    assert remove(client, base, ada).status_code == 202
    assert last_removal().result["reset"]["code"] == "reset"                                        # the next look saw it finished


def test_a_phone_gdms_no_longer_has_is_not_reset_and_its_password_is_still_changed(client, world, ada, gdms, eng):
    base = f"/tenants/{world.a}"
    del gdms.devices[BARE]
    old = engine_password(eng)
    assert remove(client, base, ada).status_code == 202
    assert "task/add" not in ops(gdms) and engine_password(eng) != old
    r = card(client, base, ada)["enrollment"]["result"]
    assert r["reset"]["code"] == "not_reset" and "GDMS no longer had the phone" in r["reset"]["text"] and r["credential"]["code"] == "rotated"


def test_a_reset_gdms_refuses_is_said_plainly_and_the_removal_goes_on(client, world, ada, gdms, eng):
    base = f"/tenants/{world.a}"
    gdms.fail.append(("task/add", 30050))
    old = engine_password(eng)
    assert remove(client, base, ada).status_code == 202 and phone_row(ada).state == "removed" and engine_password(eng) != old
    r = last_removal().result
    assert r["reset"] == {"code": "not_reset", "why": "refused", "gdms_code": 30050} and "keeps its settings until someone resets it by hand" in card(client, base, ada)["enrollment"]["result"]["reset"]["text"]


def test_a_gdms_that_cannot_be_reached_for_the_reset_is_retried_and_the_reset_is_asked_once(client, world, ada, gdms, factory, connect, eng):
    base = f"/tenants/{world.a}"
    old = engine_password(eng)
    gdms.fail += [("task/add", "down")] * 3                                                         # the client's own three tries
    assert remove(client, base, ada).status_code == 202
    assert phone_row(ada).state == "removing" and last_removal().attempts == 1 and last_removal().steps == ["line_cleared", "credential_done"]     # nothing was deleted (GDMS is needed for that too), but the password is already dead: it does not depend on GDMS
    assert engine_password(eng) != old and "device/delete" not in ops(gdms)
    with SystemSession() as s:
        e = last_removal()
        e = s.get(Enrollment, e.id)
        calls = len(gdms.calls)
        assert enroll.run_one(s, e.id, factory, connect) == "queued" and len(gdms.calls) == calls and enroll.run_due(s, factory, connect) == 0      # not due: not touched
        e.next_try_at = enroll.utcnow()
        s.commit()
        assert enroll.run_due(s, factory, connect) == 1
    assert phone_row(ada).state == "removed" and ops(gdms).count("task/add") == 4 and gdms.reset_log == [BARE]


# ---- the credential: shared, original, none, and the order of a rotation ----

def second_phone(client, world, gdms):
    base = f"/tenants/{world.a}"
    pid = add(client, base, mac=MAC2, sn=SN2, site=world.a1, kind="user", user="u-ada-front").json()["id"]
    gdms.power_on(MAC2)
    return pid


def test_an_extension_another_phone_uses_keeps_its_password_and_the_result_says_so(client, world, ada, gdms, eng):
    base = f"/tenants/{world.a}"
    other = second_phone(client, world, gdms)
    old = engine_password(eng)
    assert card(client, base, ada)["removal"] == {"reset": True, "password": "shared", "others": 1, "account": ""}
    gdms.calls.clear()
    assert remove(client, base, ada).status_code == 202 and phone_row(ada).state == "removed"
    assert engine_password(eng) == old == gdms_password(gdms) == gdms.held(MAC2)                    # the other phone is not interrupted
    assert "sip/account/edit" not in ops(gdms) and gdms.was_reset(MAC) and not gdms.was_reset(MAC2)
    assert "sip/account/delete" not in ops(gdms) and len(gdms.accounts) == 1 and "account" not in last_removal().result      # the other phone's account is never touched
    assert "gdms_account_removed" not in card(client, base, ada)["enrollment"]["steps"]
    r = card(client, base, ada)["enrollment"]["result"]
    assert r["reset"]["code"] == "reset" and r["credential"] == {"code": "shared", "text": (
        "This extension is shared with 1 other phone, so its password was not changed. The phone was reset after its line was cleared in GDMS, so it should hold no password.")}
    assert "wiped" not in json.dumps(r)
    with SystemSession() as s:
        assert s.execute(select(PasswordRotation)).first() is None
    # The last phone on it, removed later, is the one that changes the password.
    assert remove(client, base, other).status_code == 202
    assert engine_password(eng) != old and card(client, base, other)["enrollment"]["result"]["credential"]["code"] == "rotated"
    assert gdms.accounts == {} and last_removal().result["account"] == {"code": "deleted"}                  # and the one that dissociates the user from GDMS


def test_two_phones_on_an_extension_both_leaving_do_not_wait_for_each_other(client, world, ada, gdms):
    other = second_phone(client, world, gdms)
    with SystemSession() as s:
        first, second = s.get(Phone, uuid.UUID(ada)), s.get(Phone, uuid.UUID(other))
        ps = ps_row(world)
        assert retire.others_on(s, ps, first) == 1
        second.state = "removing"
        s.flush()
        assert retire.others_on(s, ps, first) == 0
        second.state = "removed"
        s.flush()
        assert retire.others_on(s, ps, first) == 0
        first.extension = None
        s.flush()
        assert retire.others_on(s, ps, first) == 0
        s.rollback()


def test_a_phone_for_nobody_has_no_password_to_change(client, world, connected, gdms, eng):
    base = f"/tenants/{world.a}"
    pid = add(client, base, site=world.a1, kind="none").json()["id"]
    gdms.power_on(MAC)
    assert card(client, base, pid)["removal"] == {"reset": True, "password": "none", "others": 0, "account": ""}
    assert remove(client, base, pid).status_code == 202
    r = card(client, base, pid)["enrollment"]["result"]
    assert r["reset"]["code"] == "reset" and r["credential"]["code"] == "none" and "no password to change" in r["credential"]["text"]
    assert "sip/account/edit" not in ops(gdms) and "sip/account/delete" not in ops(gdms) and gdms.accounts == {}


def test_an_account_gdms_had_before_photonvox_is_never_edited_and_the_result_says_so(client, world, ada, gdms, eng):
    base = f"/tenants/{world.a}"
    ps = ps_row(world)
    with SystemSession() as s:
        s.get(GdmsSipAccount, (ps.id, "100", s.execute(select(GdmsSipAccount.connection_id)).scalar_one())).origin = "existing"
        s.commit()
    old = engine_password(eng)
    assert remove(client, base, ada).status_code == 202 and phone_row(ada).state == "removed"
    assert engine_password(eng) == old and "sip/account/edit" not in ops(gdms)
    assert "sip/account/delete" not in ops(gdms) and len(gdms.accounts) == 1 and "account" not in last_removal().result     # GDMS's own account is never deleted either
    assert "gdms_account_removed" not in last_removal().steps
    assert card(client, base, ada)["enrollment"]["result"]["credential"]["code"] == "account_not_ours"


def test_a_lost_record_of_the_gdms_account_is_not_ours_to_delete_but_the_result_says_it_is_still_there_and_the_next_phone_brings_it_up_to_date(client, world, ada, gdms, eng):
    base = f"/tenants/{world.a}"
    old = engine_password(eng)
    with SystemSession() as s:
        s.execute(text("delete from gdms_sip_account"))
        s.commit()
    assert card(client, base, ada)["removal"] == {"reset": True, "password": "rotate", "others": 0, "account": ""}      # no record: the card does not promise a deletion
    assert remove(client, base, ada).status_code == 202
    assert engine_password(eng) != old and last_removal().result["account"] == {"code": "unrecorded"}      # no record of ours: PhotonVox deletes only what it recorded as made
    assert "sip/account/delete" not in ops(gdms) and gdms_password(gdms) == old                       # the account stays, holding the old (dead) password
    text_ = card(client, base, ada)["enrollment"]["result"]["credential"]["text"]
    assert text_ == ("Its password no longer works. PhotonVox had lost its record of the extension's Grandstream account, so it did not delete it: it still holds the "
                     "old password, which no longer works. Ask Photon to delete it.")
    assert "gdms_account_removed" in last_removal().steps
    again = add(client, base, mac=MAC2, sn=SN2, site=world.a1, kind="user", user="u-ada-front").json()["id"]
    gdms.power_on(MAC2)
    assert card(client, base, again)["state"] == "ready" and gdms_password(gdms) == engine_password(eng) == gdms.held(MAC2)
    with SystemSession() as s:
        acct = s.execute(select(GdmsSipAccount)).scalar_one()
        assert acct.origin == "created" and enroll.same_secret(acct.secret_hash, engine_password(eng))


def test_an_extension_with_no_account_in_gdms_still_gets_its_password_changed_on_the_engine(client, world, ada, gdms, eng):
    base = f"/tenants/{world.a}"
    old = engine_password(eng)
    gdms.accounts.clear()
    assert remove(client, base, ada).status_code == 202 and engine_password(eng) != old and gdms.held(MAC) is None
    assert engine_password(eng) == stored_password(world) and "sip/account/edit" not in ops(gdms)
    assert last_removal().result["account"] == {"code": "deleted"}                                   # GDMS says there is no such account (50025): already gone, which is done
    with SystemSession() as s:
        assert s.execute(select(GdmsSipAccount)).first() is None                                    # the record of an account that is gone: dropped, a new phone makes it again


def test_an_extension_with_neither_an_account_nor_a_record_is_changed_on_the_engine_alone(client, world, ada, gdms, eng):
    base = f"/tenants/{world.a}"
    old = engine_password(eng)
    gdms.accounts.clear()
    with SystemSession() as s:
        s.execute(text("delete from gdms_sip_account"))
        s.commit()
    assert remove(client, base, ada).status_code == 202 and phone_row(ada).state == "removed"
    assert engine_password(eng) != old and card(client, base, ada)["enrollment"]["result"]["credential"]["code"] == "rotated"
    assert last_removal().result["account"] == {"code": "none"} and "sip/account/delete" not in ops(gdms)


def test_a_removal_that_already_changed_the_password_is_finished_without_changing_it_again(client, world, ada, gdms, eng, factory, connect):
    base = f"/tenants/{world.a}"
    assert remove(client, base, ada).status_code == 202
    changed = engine_password(eng)
    assert gdms.accounts == {}
    with SystemSession() as s:                                  # stopped after the password was changed and its step recorded, before the phone was recorded removed
        p = s.get(Phone, uuid.UUID(ada))
        p.state = "removing"
        e = Enrollment(tenant_id=p.tenant_id, phone_id=p.id, kind="remove", steps=["reset_requested", "credential_done", "reset_checked", "device_deleted", "gdms_account_removed"],
                       result={"reset": {"code": "reset", "why": ""}, "credential": {"code": "rotated", "others": 0}, "account": {"code": "deleted"}})
        s.add(e)
        s.commit()
        deletes = ops(gdms).count("sip/account/delete")
        assert enroll.run_one(s, e.id, factory, connect) == "done"
    assert phone_row(ada).state == "removed" and engine_password(eng) == changed and ops(gdms).count("sip/account/delete") == deletes      # the account step is not run again
    with SystemSession() as s:
        assert len(s.execute(select(PasswordRotation)).scalars().all()) == 1


def test_a_removal_that_stopped_before_the_account_was_dealt_with_deletes_it_without_changing_the_password_again(client, world, ada, gdms, eng, factory, connect):
    base = f"/tenants/{world.a}"
    gdms.fail += [("sip/account/delete", "down")] * 3                                               # the client's three tries: the password is changed, the account stays for now
    assert remove(client, base, ada).status_code == 202
    got = last_removal()
    assert phone_row(ada).state == "removing" and got.steps == ["line_cleared", "reset_requested", "credential_done", "reset_checked", "device_deleted"] and got.attempts == 1
    changed = engine_password(eng)
    assert len(gdms.accounts) == 1 and gdms_password(gdms) != changed                               # the new password is not in GDMS, now or later
    with SystemSession() as s:
        e = s.get(Enrollment, got.id)
        e.next_try_at = enroll.utcnow()
        s.commit()
        assert enroll.run_due(s, factory, connect) == 1
    assert phone_row(ada).state == "removed" and engine_password(eng) == changed and gdms.accounts == {}
    assert last_removal().steps[-2:] == ["device_deleted", "gdms_account_removed"] and last_removal().result["account"] == {"code": "deleted"}
    with SystemSession() as s:
        assert len(s.execute(select(PasswordRotation)).scalars().all()) == 1 and s.execute(select(GdmsSipAccount)).first() is None


# ---- the GDMS account: gone when GDMS will, never in the way of the removal ----

def test_an_account_gdms_will_not_delete_stays_with_its_record_and_the_result_says_the_old_password_is_still_there(client, world, ada, gdms, eng, caplog):
    base = f"/tenants/{world.a}"
    old = engine_password(eng)
    gdms.fail.append(("sip/account/delete", 50005))                                                 # a refusal that is not a passing fault: the removal goes on
    assert remove(client, base, ada).status_code == 202 and phone_row(ada).state == "removed"
    assert last_removal().result["account"] == {"code": "kept", "gdms_code": 50005} and ops(gdms).count("sip/account/delete") == 1
    r = card(client, base, ada)["enrollment"]["result"]["credential"]
    assert r["code"] == "rotated" and r["text"] == ("Its password no longer works. Grandstream would not delete the extension's account, so it still holds the old "
                                                    "password, which no longer works. Ask Photon to delete it.")
    assert gdms_password(gdms) == old != engine_password(eng)                                       # the old (already dead) password; the new one is not in GDMS
    assert "gdms_account_removed" in last_removal().steps and "GDMS would not delete extension 100" in caplog.text
    with SystemSession() as s:
        acct = s.execute(select(GdmsSipAccount)).scalar_one()                                       # the record stays (GDMS still has the account)
        assert acct.origin == "created" and enroll.same_secret(acct.secret_hash, old)
    # A new phone for the user brings the account up to date (enroll._account: its recorded password differs from the extension's) and registers.
    again = add(client, base, mac=MAC2, sn=SN2, site=world.a1, kind="user", user="u-ada-front").json()["id"]
    gdms.power_on(MAC2)
    assert card(client, base, again)["state"] == "ready" and ops(gdms).count("sip/account/edit") == 1
    assert gdms_password(gdms) == engine_password(eng) == gdms.held(MAC2) == stored_password(world) and len(gdms.accounts) == 1


def test_an_account_refused_in_the_batch_answer_is_kept_the_same_way_and_one_that_may_pass_is_tried_again(client, world, ada, gdms, eng, factory, connect):
    base = f"/tenants/{world.a}"
    (account_id,) = gdms.accounts
    gdms.account_delete_refusals[account_id] = 50004                                                  # GDMS's own trouble, in the batch's answer: tried again, like any step
    assert remove(client, base, ada).status_code == 202
    got = last_removal()
    assert phone_row(ada).state == "removing" and got.attempts == 1 and got.steps[-1] == "device_deleted" and got.error_code == "retrying"
    changed = engine_password(eng)
    gdms.account_delete_refusals[account_id] = 31077                                                 # now a refusal that will not pass: recorded, the removal finishes
    with SystemSession() as s:
        s.get(Enrollment, got.id).next_try_at = enroll.utcnow()
        s.commit()
        assert enroll.run_due(s, factory, connect) == 1
    assert phone_row(ada).state == "removed" and engine_password(eng) == changed and last_removal().result["account"] == {"code": "kept", "gdms_code": 31077}
    assert len(gdms.accounts) == 1 and card(client, base, ada)["state"] == "removed"


def test_an_account_gdms_already_lost_is_done_whichever_way_it_says_so(client, world, ada, gdms, eng, factory, connect):
    base = f"/tenants/{world.a}"
    gdms.fail.append(("sip/account/delete", 31000))                                                  # "no such account", as the call's own answer
    assert remove(client, base, ada).status_code == 202 and phone_row(ada).state == "removed"
    assert last_removal().result["account"] == {"code": "deleted"} and len(gdms.accounts) == 1       # (the fake's account was not deleted: the fault was injected) and the record is gone
    with SystemSession() as s:
        assert s.execute(select(GdmsSipAccount)).first() is None


def test_a_phone_added_while_the_removal_finishes_keeps_the_account(client, world, ada, gdms, eng, factory, connect, agent):
    """The rotation stopped after the engine changed (its cache clear failed); another phone is then added for the user, and the removal is pressed again: the
    rotation that began is finished whoever else is on the extension now, and the account is the new phone's to keep."""
    base = f"/tenants/{world.a}"
    old = engine_password(eng)
    agent.fail_cache_after = agent.calls.count("cache")
    assert remove(client, base, ada).status_code == 202
    stopped = card(client, base, ada)
    assert stopped["state"] == "ready" and stopped["error"].startswith("Removal stopped") and stopped["enrollment"]["removal_stopped"] is True
    new = engine_password(eng)
    assert new != old
    with SystemSession() as s:
        assert s.execute(select(PasswordRotation.state)).scalar_one() == "applying"
    agent.fail_cache_after = None
    other = add(client, base, mac=MAC2, sn=SN2, site=world.a1, kind="user", user="u-ada-front").json()["id"]
    assert card(client, base, other)["state"] == "ready"
    assert remove(client, base, ada).status_code == 202 and phone_row(ada).state == "removed"
    assert engine_password(eng) == new == stored_password(world) and ops(gdms).count("task/add") == 1          # the engine was not changed again
    assert last_removal().result["account"] == {"code": "in_use"} and len(gdms.accounts) == 1 and "sip/account/delete" not in ops(gdms)
    assert card(client, base, ada)["enrollment"]["result"]["credential"]["text"] == (
        "Its password no longer works. Another phone was added for this user meanwhile, so its Grandstream account was kept for that phone.")
    with SystemSession() as s:
        assert s.execute(select(PasswordRotation.state)).scalar_one() == "forgotten" and s.execute(select(GdmsSipAccount)).scalar_one().origin == "created"


def test_a_kept_account_that_is_then_deleted_by_hand_is_made_again_for_the_next_phone_with_the_password_then_current(client, world, ada, gdms, eng):
    """The card tells the person to ask Photon to delete a kept account; they do, and PhotonVox's record of it is stale. The next phone finds that out (GDMS has no such
    account to edit), drops the record and makes a new account: never a failed add that no retry can mend."""
    base = f"/tenants/{world.a}"
    gdms.fail.append(("sip/account/delete", 50005))
    assert remove(client, base, ada).status_code == 202 and last_removal().result["account"] == {"code": "kept", "gdms_code": 50005}
    gdms.accounts.clear()                                                                           # Photon deleted it in GDMS
    new = engine_password(eng)
    again = add(client, base, mac=MAC2, sn=SN2, site=world.a1, kind="user", user="u-ada-front").json()["id"]
    gdms.power_on(MAC2)
    assert card(client, base, again)["state"] == "ready" and phone_row(again).error_code == ""
    assert ops(gdms).count("sip/account/edit") == 1 and ops(gdms).count("sip/account/add/single") == 2        # the edit found nothing; a new account was made
    assert gdms_password(gdms) == new == gdms.held(MAC2) == stored_password(world) and len(gdms.accounts) == 1
    with SystemSession() as s:
        acct = s.execute(select(GdmsSipAccount)).scalar_one()
        assert acct.origin == "created" and enroll.same_secret(acct.secret_hash, new) and acct.gdms_account_id in gdms.accounts


def test_an_edit_gdms_refuses_for_another_reason_still_fails_the_add_and_keeps_the_record(client, world, ada, gdms, eng):
    base = f"/tenants/{world.a}"
    gdms.fail.append(("sip/account/delete", 50005))
    assert remove(client, base, ada).status_code == 202
    gdms.fail.append(("sip/account/edit", 31077))                                                   # not "no such account": the record is not stale
    again = add(client, base, mac=MAC2, sn=SN2, site=world.a1, kind="user", user="u-ada-front").json()["id"]
    assert card(client, base, again)["state"] == "failed" and phone_row(again).error_code == "gdms_31077"
    with SystemSession() as s:
        assert s.execute(select(GdmsSipAccount)).scalar_one().origin == "created"                   # still there, still the one account


def test_a_refusal_in_words_is_a_refusal_not_a_delete(client, world, ada, gdms, eng):
    base = f"/tenants/{world.a}"
    (account_id,) = gdms.accounts
    gdms.account_delete_refusals[account_id] = "account is in use"                                    # a batch refusal whose message is not a number
    old = engine_password(eng)
    assert remove(client, base, ada).status_code == 202 and phone_row(ada).state == "removed"
    assert last_removal().result["account"] == {"code": "kept", "gdms_code": 0} and engine_password(eng) != old
    assert "Grandstream would not delete the extension's account" in card(client, base, ada)["enrollment"]["result"]["credential"]["text"]
    assert "was deleted" not in card(client, base, ada)["enrollment"]["result"]["credential"]["text"]
    with SystemSession() as s:
        assert s.execute(select(GdmsSipAccount)).scalar_one().gdms_account_id == account_id and account_id in gdms.accounts      # the record stays: GDMS still has it


def test_what_the_card_promises_is_what_the_removal_does_whichever_account_gdms_holds(client, world, ada, gdms, eng):
    """The Remove dialog is built from the card's `removal`: for an account GDMS had before PhotonVox, or none recorded, it must not promise a new password and an
    account deleted (the removal changes neither for the first, and deletes nothing for the second)."""
    base = f"/tenants/{world.a}"
    ps = ps_row(world)
    with SystemSession() as s:
        s.get(GdmsSipAccount, (ps.id, "100", s.execute(select(GdmsSipAccount.connection_id)).scalar_one())).origin = "existing"
        s.commit()
    assert card(client, base, ada)["removal"] == {"reset": True, "password": "account_not_ours", "others": 0, "account": ""}
    old = engine_password(eng)
    assert remove(client, base, ada).status_code == 202
    assert card(client, base, ada)["enrollment"]["result"]["credential"]["code"] == "account_not_ours" and engine_password(eng) == old and len(gdms.accounts) == 1


def test_a_phone_added_while_the_reset_is_waited_for_is_refused_so_nothing_is_changed_under_it(client, world, ada, gdms, eng, monkeypatch):
    """Swapping a handset: Remove is pressed, and the new phone is added while the removal waits for the reset. The device of the phone that is leaving is still in
    GDMS then, holding the extension's account, and the new phone's account step would edit that account to the extension's new password, which GDMS pushes to the
    phone that is leaving. So the new phone is refused until the removal has finished (409 `phone_leaving`: tests/api/test_removal_order.py has the page's view)."""
    base = f"/tenants/{world.a}"
    old = engine_password(eng)
    got = []
    real = gdms.advance

    def advance(seconds):
        if not got:
            got.append(add(client, base, mac=MAC2, sn=SN2, site=world.a1, kind="user", user="u-ada-front"))
        real(seconds)

    monkeypatch.setattr(gdms, "advance", advance)
    assert remove(client, base, ada).status_code == 202 and phone_row(ada).state == "removed"
    assert got[0].status_code == 409 and got[0].json()["detail"]["code"] == "phone_leaving" and ops(gdms).count("device/add") == 1
    assert last_removal().result["credential"] == {"code": "rotated", "others": 0} and engine_password(eng) != old and gdms.accounts == {}


@pytest.mark.parametrize("how", ["heals", "refused", "down"])
def test_a_phone_added_in_the_instant_before_the_password_changes_gets_the_account_brought_up_to_date(client, world, ada, gdms, eng, factory, connect, monkeypatch, how):
    """The narrowest window: the new phone's add ran against the old password after the look at who else is on the extension and before the engine's write. The
    removal then finds the account in use and gives it the extension's password (never leaves the new phone holding one that no longer works)."""
    base = f"/tenants/{world.a}"
    old = engine_password(eng)
    added = []
    real = retire._rotate

    def rotate(*args, **kw):
        # The route refuses a phone for a user whose phone is being removed (`phone_leaving`); the step still defends against one that got there another way (the
        # operator's tools, a removal that stopped and was pressed again), so the removal is made to look, for a moment, as one that is not running.
        with SystemSession() as s:
            s.get(Phone, uuid.UUID(ada)).state = "ready"
            s.commit()
        added.append(add(client, base, mac=MAC2, sn=SN2, site=world.a1, kind="user", user="u-ada-front").json()["id"])
        gdms.power_on(MAC2)
        with SystemSession() as s:
            s.get(Phone, uuid.UUID(ada)).state = "removing"
            s.commit()
        if how == "refused":
            gdms.fail.append(("sip/account/edit", 31077))
        if how == "down":
            gdms.fail.extend([("sip/account/edit", "down")] * 3)
        return real(*args, **kw)

    monkeypatch.setattr(retire, "_rotate", rotate)
    assert remove(client, base, ada).status_code == 202
    new = engine_password(eng)
    assert new != old and added and card(client, base, added[0])["state"] == "ready"
    if how == "down":                                                                               # GDMS unreachable: tried again like any step, nothing recorded yet
        got = last_removal()
        assert phone_row(ada).state == "removing" and got.steps[-1] == "device_deleted" and gdms.held(MAC2) == old
        with SystemSession() as s:
            s.get(Enrollment, got.id).next_try_at = enroll.utcnow()
            s.commit()
            assert enroll.run_due(s, factory, connect) == 1
    assert phone_row(ada).state == "removed" and last_removal().result["credential"]["code"] == "rotated"
    if how == "refused":
        assert last_removal().result["account"] == {"code": "in_use", "gdms_code": 31077} and gdms_password(gdms) == old     # said in the record; the removal still ended
        return
    assert last_removal().result["account"] == {"code": "in_use"} and "sip/account/delete" not in ops(gdms)
    assert ops(gdms).count("sip/account/add/single") == 1                                            # an unreachable GDMS is not "no such account": the record was never dropped
    assert gdms_password(gdms) == new == gdms.held(MAC2) == stored_password(world)                   # the new phone holds what the engine holds
    with SystemSession() as s:
        assert enroll.same_secret(s.execute(select(GdmsSipAccount)).scalar_one().secret_hash, new)


def test_a_removal_pressed_again_after_it_changed_the_password_is_not_judged_again_against_a_phone_added_since(client, world, ada, gdms, eng, factory, connect):
    base = f"/tenants/{world.a}"
    old = engine_password(eng)
    gdms.fail += [("sip/account/delete", "down")] * 3 * enroll.MAX_ATTEMPTS                         # the account step never gets through: the removal ends failed
    assert remove(client, base, ada).status_code == 202
    for _ in range(enroll.MAX_ATTEMPTS - 1):
        with SystemSession() as s:
            s.get(Enrollment, last_removal().id).next_try_at = enroll.utcnow()
            s.commit()
            enroll.run_due(s, factory, connect)
    gdms.fail.clear()
    assert last_removal().state == "failed" and phone_row(ada).state == "ready" and last_removal().steps[-1] == "device_deleted"
    changed = engine_password(eng)
    assert changed != old
    other = second_phone(client, world, gdms)                                                        # a new phone for the same user: it edits the account to the new password
    assert card(client, base, other)["state"] == "ready" and gdms.held(MAC2) == changed
    assert card(client, base, ada)["removal"]["password"] == "shared"                                # (the card's own look at it: the first removal's change is not on it)
    assert remove(client, base, ada).status_code == 202 and phone_row(ada).state == "removed"
    r = card(client, base, ada)["enrollment"]["result"]
    assert r["credential"]["code"] == "rotated" and "reset it by hand" not in r["credential"]["text"].lower()          # not "shared", not "reset it by hand"
    assert last_removal().result["account"] == {"code": "in_use"} and engine_password(eng) == changed and ops(gdms).count("task/add") == 1
    with SystemSession() as s:
        assert len(s.execute(select(PasswordRotation)).scalars().all()) == 1                          # the password was changed once
    assert gdms_password(gdms) == changed == gdms.held(MAC2)


def test_a_removal_that_stopped_at_the_account_finds_a_record_that_is_no_longer_ours_and_leaves_the_account_alone(client, world, ada, gdms, eng, factory, connect):
    base = f"/tenants/{world.a}"
    gdms.fail += [("sip/account/delete", "down")] * 3
    assert remove(client, base, ada).status_code == 202 and last_removal().steps[-1] == "device_deleted"
    with SystemSession() as s:
        s.execute(text("update gdms_sip_account set origin = 'existing'"))
        s.get(Enrollment, last_removal().id).next_try_at = enroll.utcnow()
        s.commit()
        assert enroll.run_due(s, factory, connect) == 1
    assert phone_row(ada).state == "removed" and last_removal().result["account"] == {"code": "none"} and len(gdms.accounts) == 1 and ops(gdms).count("sip/account/delete") == 3      # (the three tries that failed; none after)


def test_deleting_an_account_in_the_fake_leaves_the_devices_line_empty(gdms, client, world, ada):
    (account_id,) = gdms.accounts
    assert gdms.devices[BARE]["lines"] == {1: account_id} and gdms.held(MAC)
    assert gdms.op_sip_account_delete({"idList": [account_id]}, {})["success"] == 1
    assert gdms.devices[BARE]["lines"] == {} and gdms.held(MAC) is None and gdms.accounts == {}


# ---- retries: nothing is done twice, nothing is left half done ----

def test_an_engine_that_does_not_answer_when_the_password_is_changed_is_tried_again(client, world, ada, gdms, eng, agent):
    base = f"/tenants/{world.a}"
    agent.fail_cache_after = agent.calls.count("cache")                                             # the password is written, then the cache clear fails
    old = engine_password(eng)
    assert remove(client, base, ada).status_code == 202
    got = card(client, base, ada)
    assert got["state"] == "ready" and "did not answer while the password was being changed (RuntimeError)" in got["error"]
    changed = engine_password(eng)
    assert changed != old
    agent.fail_cache_after = None
    assert remove(client, base, ada).status_code == 202 and phone_row(ada).state == "removed"
    assert engine_password(eng) == changed == stored_password(world) and gdms.accounts == {}        # the same password: the retry wrote it again, cleared the cache, went on


def test_a_password_someone_set_by_hand_after_a_stopped_rotation_is_replaced_by_the_retry(client, world, ada, gdms, eng, agent):
    """The removal's goal is that the removed phone's password stops working, so the retry writes the sealed new password over whatever the engine holds now."""
    base = f"/tenants/{world.a}"
    agent.fail_cache_after = agent.calls.count("cache")                                             # the rotation begins and stops after the engine changed
    assert remove(client, base, ada).status_code == 202
    changed = engine_password(eng)
    agent.fail_cache_after = None
    with eng.begin() as c:
        c.execute(text("update v_extensions set password = 'changed-by-hand' where extension = '100'"))
    assert remove(client, base, ada).status_code == 202 and phone_row(ada).state == "removed"
    assert engine_password(eng) == changed == stored_password(world) != "changed-by-hand"


# ---- who may ask, and what the web app can never ask ----

def test_the_web_app_has_no_way_to_skip_the_reset_or_the_password(client, world, ada, gdms, eng):
    base = f"/tenants/{world.a}"
    old = engine_password(eng)
    assert remove(client, base, ada, no_reset="true", reset_wait_s=5, skip="true").status_code == 202
    assert gdms.was_reset(MAC) and engine_password(eng) != old and last_removal().result["reset"]["code"] == "reset"
    assert "no_reset" not in last_removal().result


def op(world, *args, rc=0, connect=None, factory=None):
    out = io.StringIO()
    code = manage.main(["gdms", "remove-phone", world.a, *args], out=out, connect=connect, gdms_client=factory)
    assert code == rc
    return json.loads(out.getvalue())


def test_the_operator_removes_a_phone_the_same_way_with_a_dry_run_and_two_options_of_his_own(client, world, ada, gdms, eng, factory, connect, monkeypatch):
    monkeypatch.setattr(operator, "WAIT_S", 0)
    old = engine_password(eng)
    plan = op(world, MAC, "--dry-run", connect=connect, factory=factory)
    assert plan["refused"] is None and plan["credential"] == {"plan": "rotate", "others": 0} and "factory reset" in plan["would"][0] and "SIP password" in plan["would"][1]
    assert "in the engine only, whatever it holds now (no compare" in plan["would"][1] and "compare-and-set" not in " ".join(plan["would"]) and "delete the GDMS SIP account PhotonVox made for 100" in plan["would"][-1]
    assert "wait for the reset to finish" in plan["would"][2] and "up to 330 s" in plan["would"][2] and engine_password(eng) == old and "task/add" not in ops(gdms)
    skipped = op(world, MAC, "--no-reset", "--dry-run", connect=connect, factory=factory)
    assert "NOT reset" in skipped["would"][0] and "password still stops working" in skipped["would"][0] and not any("wait for the reset" in w for w in skipped["would"])
    gdms.reset_latency_s = 100_000                                                                  # the task keeps running: only the operator's limit ends the wait
    before = gdms.now_ms
    done = op(world, BARE.lower(), "--reset-timeout", "12", connect=connect, factory=factory)
    assert done["state"] == "done" and done["phone_state"] == "removed" and 10 <= (gdms.now_ms - before) / 1000 <= 24
    assert done["result"]["reset"]["code"] == "requested" and done["result"]["credential"]["code"] == "rotated" and engine_password(eng) != old
    assert "Grandstream account was deleted" in done["result"]["credential"]["text"] and "gdms_account_removed" in done["steps"] and gdms.accounts == {}
    # --no-reset: the reset is not asked for, the password still stops working, and the choice is on the enrollment where a worker would find it.
    gdms.reset_latency_s = 5
    gdms.reset_log.clear()
    tasks = ops(gdms).count("task/add")
    again = add(client, f"/tenants/{world.a}", site=world.a1, kind="user", user="u-ada-front").json()["id"]
    gdms.power_on(MAC)
    mid = engine_password(eng)
    out = op(world, MAC, "--no-reset", connect=connect, factory=factory)
    assert out["result"]["reset"] == {"code": "not_reset", "text": "The phone was not reset: the operator chose not to reset it. It keeps its settings until someone resets it by hand."}
    assert ops(gdms).count("task/add") == tasks and not gdms.was_reset(MAC) and engine_password(eng) != mid and phone_row(again).state == "removed"
    assert last_removal().result["no_reset"] is True


def test_the_operators_dry_run_says_an_account_gdms_had_first_leaves_the_password_alone(client, world, ada, gdms, eng, factory, connect):
    ps = ps_row(world)
    with SystemSession() as s:
        s.get(GdmsSipAccount, (ps.id, "100", s.execute(select(GdmsSipAccount.connection_id)).scalar_one())).origin = "existing"
        s.commit()
    plan = op(world, MAC, "--dry-run", connect=connect, factory=factory)
    assert plan["credential"]["plan"] == "account_not_ours" and "GDMS had its account before PhotonVox" in plan["would"][1] and not any("delete the GDMS SIP account" in w for w in plan["would"])


def test_the_operators_dry_run_with_no_record_of_an_account_says_gdms_is_only_looked_at(client, world, ada, gdms, eng, factory, connect):
    with SystemSession() as s:
        s.execute(text("delete from gdms_sip_account"))
        s.commit()
    plan = op(world, MAC, "--dry-run", connect=connect, factory=factory)
    assert plan["credential"]["plan"] == "rotate" and "no GDMS account of ours is recorded for 100" in plan["would"][-1] and "not deleted" in plan["would"][-1]


def test_the_operators_options_are_checked(world, connected, gdms, factory, connect):
    for bad in (("--reset-timeout",), ("--reset-timeout", "soon"), ("--reset-timeout", "2"), ("--reset-timeout", "301"), ("--force",)):
        with pytest.raises(SystemExit):
            op(world, MAC, *bad, connect=connect, factory=factory)


def test_an_online_phone_that_resets_at_once_ends_the_wait_at_once(client, world, ada, gdms):
    gdms.reset_latency_s = 0
    before = gdms.now_ms
    assert remove(client, f"/tenants/{world.a}", ada).status_code == 202
    assert last_removal().result["reset"]["code"] == "reset" and gdms.now_ms - before < 4_000


def test_the_waiting_looks_stop_at_the_bound_when_gdms_is_slow(client, world, ada, gdms, factory, connect):
    """A client whose own clock runs faster than its looks (each look costs 20 s): the wait ends at the operator's bound, not after all the looks."""
    gdms.reset_latency_s = 100_000                                                                  # the task keeps running: only the bound ends the wait
    slow = lambda creds: _Slow(factory(creds), gdms)                                                # noqa: E731
    with SystemSession() as s:
        p = s.get(Phone, uuid.UUID(ada))
        p.state = "removing"
        e = Enrollment(tenant_id=p.tenant_id, phone_id=p.id, kind="remove", requested_by_label="tech", result={"reset_wait_s": 30})
        s.add(e)
        s.commit()
        assert enroll.run_one(s, e.id, slow, connect) == "done"
    looks = ops(gdms).count("task/list")
    assert 1 <= looks <= 3 and phone_row(ada).state == "removed" and last_removal().result["reset"]["ended"] == "timeout"


class _Slow:
    """A GdmsClient whose every task look takes 20 s of the fake GDMS's time."""

    def __init__(self, inner, g):
        self._inner, self._g = inner, g

    def __getattr__(self, name):
        attr = getattr(self._inner, name)
        if name == "task_row":
            def slow(task_id):
                self._g.advance(20)
                return attr(task_id)
            return slow
        return attr


# ---- one run of a removal at a time (the reset wait is long enough for the worker's tick to land inside it) ----

def test_a_worker_tick_inside_the_reset_wait_does_not_run_the_removal_a_second_time(client, world, ada, gdms, eng, factory, connect):
    base = f"/tenants/{world.a}"
    gdms.reset_latency_s = 100_000                                                                  # the wait runs its whole 45 s (the operator's limit below)
    ticks = []

    def tick(seconds):
        gdms.advance(seconds)
        with SystemSession() as s:
            ticks.append(enroll.run_due(s, factory, connect))                                       # the worker, every few seconds of the wait

    ticking = lambda creds: GdmsClient(creds, transport=gdms, clock=gdms.clock, sleep=tick)         # noqa: E731
    old = engine_password(eng)
    e = queue_removal(ada, reset_wait_s=45)
    with SystemSession() as s:
        assert enroll.run_one(s, e, ticking, connect) == "done"
    assert len(ticks) >= 10 and set(ticks) == {0}                                                   # nothing was due for the worker
    assert phone_row(ada).state == "removed" and ops(gdms).count("task/add") == 1 and ops(gdms).count("device/delete") == 1 and engine_password(eng) != old
    with SystemSession() as s:
        assert len(s.execute(select(PasswordRotation)).scalars().all()) == 1
        assert [a.action for a in s.execute(select(AuditLog)).scalars() if a.action == "phone.removed_in_gdms"] == ["phone.removed_in_gdms"]
    e = last_removal()
    assert e.state == "done" and e.next_try_at > enroll.utcnow()                                    # held for the lease, which a run that died would let run out


def test_a_run_that_died_leaves_the_removal_to_the_worker_when_its_lease_runs_out(client, world, ada, gdms, factory, connect):
    with SystemSession() as s:
        p = s.get(Phone, uuid.UUID(ada))
        p.state = "removing"
        e = Enrollment(tenant_id=p.tenant_id, phone_id=p.id, kind="remove", requested_by_label="tech")
        s.add(e)
        s.commit()
        eid = e.id
        assert enroll.run_one(s, eid, factory, connect) == "done"
        e = s.get(Enrollment, eid)
        e.state, e.next_try_at = "queued", enroll.utcnow() + timedelta(seconds=enroll.LEASE_REMOVE_S)       # as if a run claimed it and then died
        s.commit()
        assert enroll.run_due(s, factory, connect) == 0 and enroll.run_one(s, eid, factory, connect) == "queued"
        e.next_try_at = enroll.utcnow() - timedelta(seconds=1)
        s.commit()
        assert enroll.run_due(s, factory, connect) == 1


def test_a_late_failure_never_brings_a_removed_phone_back():
    p = Phone(state="removed", error_code="", error="")
    e = Enrollment(kind="remove", state="done", error_code="", error="")
    enroll._fail(p, e, "gdms_30050", "boom")
    assert (p.state, p.error, e.state, e.error_code) == ("removed", "", "done", "")
    enroll._fail(p, Enrollment(kind="add", state="queued", error_code="", error=""), "gdms_30050", "boom")      # an add is not what the guard is about
    assert p.state == "failed"
    q, f = Phone(state="removing", error_code="", error=""), Enrollment(kind="remove", state="queued", error_code="", error="")
    enroll._fail(q, f, "gdms_30050", "boom")
    assert (q.state, f.state) == ("ready", "failed")


def test_two_presses_of_remove_at_once_are_one_removal(client, world, ada, gdms):
    """The phone's row is locked while the first request decides, so the second waits for it and finds the phone 'removing'."""
    import threading
    base = f"/tenants/{world.a}"
    got = {}
    with SystemSession() as holder:
        holder.execute(select(Phone).where(Phone.id == uuid.UUID(ada)).with_for_update()).scalar_one()     # another request has the phone's row
        t = threading.Thread(target=lambda: got.setdefault("r", remove(client, base, ada)))
        t.start()
        t.join(1.5)
        assert t.is_alive() and "r" not in got                                                      # waiting for the row, not acting on a stale state
        holder.get(Phone, uuid.UUID(ada)).state = "removing"
        holder.commit()
        t.join(20)
    assert not t.is_alive() and got["r"].status_code == 409 and got["r"].json()["detail"]["code"] == "busy"
    assert ops(gdms).count("task/add") == 0


# ---- the reset wait is bounded whatever a stored enrollment says ----

@pytest.mark.parametrize("asked,low,high", [(99999, 295, 320), (1, 5, 9), (None, 295, 320)])
def test_the_reset_wait_is_clamped_to_what_the_operator_may_ask_for(client, world, ada, gdms, factory, connect, asked, low, high):
    """99999 is the longest (330 s, and the task's own window of 300 s ends it first: it reads 4 then), 1 is the shortest (5 s), none is the default."""
    gdms.reset_latency_s = 100_000
    with SystemSession() as s:
        p = s.get(Phone, uuid.UUID(ada))
        p.state = "removing"
        e = Enrollment(tenant_id=p.tenant_id, phone_id=p.id, kind="remove", requested_by_label="tech", result={} if asked is None else {"reset_wait_s": asked})
        s.add(e)
        s.commit()
        before = gdms.now_ms
        assert enroll.run_one(s, e.id, factory, connect) == "done"
    assert low <= (gdms.now_ms - before) / 1000 <= high


# ---- only a phone PhotonVox put in GDMS is ever reset ----

def forget(pid):
    """PhotonVox's own records of a phone gone (its device stays in GDMS): as a device that was in the organization before PhotonVox came to add it."""
    with SystemSession() as s:
        s.execute(text("delete from enrollment where phone_id = :p"), {"p": pid})
        s.execute(text("delete from phone where id = :p"), {"p": pid})
        s.commit()


def test_a_device_gdms_already_had_is_not_reset_when_it_is_removed(client, world, ada, gdms, eng):
    base = f"/tenants/{world.a}"
    forget(ada)
    old = engine_password(eng)
    again = add(client, base, site=world.a1, kind="user", user="u-ada-front")                    # 30007: GDMS already had it; the add reuses it
    assert again.status_code == 202 and card(client, base, again.json()["id"])["state"] == "ready"
    with SystemSession() as s:
        e = s.execute(select(Enrollment).where(Enrollment.kind == "add")).scalar_one()
        assert e.result.get("preexisting") is True and "device" in e.steps
    pid = again.json()["id"]
    assert card(client, base, pid)["removal"]["reset"] is False
    assert remove(client, base, pid).status_code == 202 and phone_row(pid).state == "removed"
    assert "task/add" not in ops(gdms) and not gdms.was_reset(MAC) and engine_password(eng) == old
    r = card(client, base, pid)["enrollment"]["result"]
    assert r["reset"]["code"] == "not_reset" and "did not add this phone" in r["reset"]["text"] and r["credential"]["code"] == "not_enrolled"


def test_a_phone_in_gdms_is_not_claimed_by_its_mac_address_alone_nor_out_of_another_customers_site(client, world, ada, gdms):
    """December audit VOX-A-6: a phone in Photon's GDMS account without a PhotonVox record could be claimed by anyone who knew its MAC address."""
    base = f"/tenants/{world.a}"
    forget(ada)
    lines = json.dumps(gdms.devices[BARE].get("lines"), default=str)
    r = add(client, base, site=world.a1, sn="20EYZK0J00000000", kind="user", user="u-ada-front")
    got = card(client, base, r.json()["id"])
    assert (got["state"], got["error_code"]) == ("failed", "in_gdms") and "contact Photon" in got["error"]
    assert client.post(f"{base}/phones/{r.json()['id']}/retry", headers=auth("tech")).status_code == 202            # asked again: refused again
    assert card(client, base, r.json()["id"])["error_code"] == "in_gdms"
    assert json.dumps(gdms.devices[BARE].get("lines"), default=str) == lines                                       # nothing was put on the phone
    forget(r.json()["id"])
    # the right serial number, but the phone sits in another customer's GDMS site
    with SystemSession() as s:
        s.add(GdmsSite(tenant_id=uuid.UUID(world.b), connection_id=uuid.uuid4(), gdms_site_id=gdms.devices[BARE]["siteId"], name="Birch Co"))
        s.commit()
    r = add(client, base, site=world.a1, kind="user", user="u-ada-front")
    assert card(client, base, r.json()["id"])["error_code"] == "in_gdms"


def test_a_phone_that_was_refused_stays_in_gdms_when_its_card_is_removed(client, world, ada, gdms):
    """Reviewed 2026-12-23: the claim was refused, and Remove on that card then deleted the other customer's phone from Photon's GDMS account."""
    base = f"/tenants/{world.a}"
    forget(ada)
    before = json.dumps(gdms.devices[BARE], default=str)
    pid = add(client, base, site=world.a1, sn="20EYZK0J00000000", kind="user", user="u-ada-front").json()["id"]
    assert card(client, base, pid)["error_code"] == "in_gdms"
    asked = len(ops(gdms))
    assert remove(client, base, pid).status_code == 202 and phone_row(pid).state == "removed"
    assert json.dumps(gdms.devices[BARE], default=str) == before and not {"device/delete", "task/add", "device/account/configuration"} & set(ops(gdms)[asked:])


def test_a_stop_before_the_claim_was_judged_does_not_let_it_through(client, world, ada, gdms, factory, connect, monkeypatch):
    base = f"/tenants/{world.a}"
    forget(ada)
    real = enroll._claimable

    def stopped(*_a):
        raise RuntimeError("the worker was stopped here")
    monkeypatch.setattr(enroll, "_claimable", stopped)
    pid = add(client, base, site=world.a1, sn="20EYZK0J00000000", kind="user", user="u-ada-front").json()["id"]
    monkeypatch.setattr(enroll, "_claimable", real)
    with SystemSession() as s:
        e = s.execute(select(Enrollment).where(Enrollment.phone_id == uuid.UUID(pid))).scalar_one()
        e.state, e.next_try_at = "queued", e.created_at
        s.commit()
        assert enroll.run_one(s, e.id, factory, connect) == "failed"
    assert card(client, base, pid)["error_code"] == "in_gdms"


def test_a_later_try_for_a_phone_that_was_already_in_gdms_is_still_not_ours(client, world, ada, gdms):
    base = f"/tenants/{world.a}"
    forget(ada)
    pid = add(client, base, site=world.a1, kind="user", user="u-ada-front").json()["id"]
    with SystemSession() as s:
        s.get(Phone, uuid.UUID(pid)).state = "failed"                                                # (as if a later step had failed)
        s.commit()
    assert client.post(f"{base}/phones/{pid}/retry", headers=auth("tech")).status_code == 202
    with SystemSession() as s:
        adds = s.execute(select(Enrollment).where(Enrollment.kind == "add").order_by(Enrollment.created_at)).scalars().all()
        assert [bool(a.result.get("preexisting")) for a in adds] == [True, True]
        assert not retire.enrolled(s, s.get(Phone, uuid.UUID(pid)))


def test_a_retry_after_our_own_device_add_does_not_take_the_device_for_a_stranger_s(client, world, connected, gdms):
    base = f"/tenants/{world.a}"
    gdms.foreign.add(BARE)                                                                           # the add stops at the device
    pid = add(client, base, site=world.a1, kind="user", user="u-ada-front").json()["id"]
    assert phone_row(pid).state == "failed"
    with SystemSession() as s:
        (e,) = s.execute(select(Enrollment)).scalars().all()
        assert e.result.get("device_asked") and "device" not in e.steps and not e.result.get("preexisting")
        assert not retire.enrolled(s, s.get(Phone, uuid.UUID(pid)))
    gdms.foreign.clear()
    assert client.post(f"{base}/phones/{pid}/retry", headers=auth("tech")).status_code == 202 and card(client, base, pid)["state"] == "ready"
    with SystemSession() as s:
        assert retire.enrolled(s, s.get(Phone, uuid.UUID(pid)))
    gdms.power_on(MAC)
    assert remove(client, base, pid).status_code == 202 and gdms.was_reset(MAC)


def test_a_phone_whose_add_failed_before_its_device_was_made_is_not_reset_by_remove(client, world, connected, gdms):
    """The add stopped before the device step, so PhotonVox put nothing in GDMS; a device of that MAC (someone else's) is not asked to reset."""
    base = f"/tenants/{world.a}"
    gdms.fail += [("sip/account/add/single", 31002)]
    pid = add(client, base, site=world.a1, kind="user", user="u-ada-front").json()["id"]
    got = card(client, base, pid)
    assert got["state"] == "failed" and got["removal"]["reset"] is False
    with SystemSession() as s:
        (e,) = s.execute(select(Enrollment)).scalars().all()
        assert not e.result.get("device_asked")
    gdms.devices[BARE] = {"orgId": gdms.org_id, "deviceName": "someone's", "deviceType": "GRP2602", "mac": MAC, "sn": SN, "status": 0, "accountStatus": 0, "siteId": 1,
                          "siteName": "x", "isSynchronized": 1, "lines": {}, "held": {}}
    assert remove(client, base, pid).status_code == 202 and "task/add" not in ops(gdms) and not gdms.was_reset(MAC)


# ---- the last removals stay readable (the one instruction a removal can leave must not depend on the page that asked for it) ----

def test_recent_removals_are_listed_with_what_they_came_to_for_the_people_who_may_look(client, world, ada, gdms):
    base = f"/tenants/{world.a}"
    got = lambda who="tech", **q: client.get(f"{base}/phones/removed", params=q, headers=auth(who))   # noqa: E731
    assert got().status_code == 200 and got().json() == []
    second_phone(client, world, gdms)
    assert remove(client, base, ada).status_code == 202
    (row,) = got().json()
    assert row["id"] == ada and row["state"] == "removed" and row["enrollment"]["result"]["credential"]["code"] == "shared"
    assert "should hold no password" in row["enrollment"]["result"]["credential"]["text"]
    assert got("a-admin-s1").json()[0]["id"] == ada and got("a-user-s2").status_code == 403
    assert client.get(f"/tenants/{world.b}/phones/removed", headers=auth("b-owner")).json() == []     # another organization's removals are not here
    assert got("stranger").status_code == 404
    with SystemSession() as s:
        s.get(Phone, uuid.UUID(ada)).removed_at = enroll.utcnow() - timedelta(hours=30)
        s.commit()
    assert got().json() == [] and [r["id"] for r in got(hours=48).json()] == [ada]
    assert got(hours=0).status_code == 422 and got(hours=1000).status_code == 422


def test_an_adopted_phone_is_never_one_photonvox_enrolled_whatever_its_enrollments_say(client, world, ada, gdms):
    with SystemSession() as s:
        p = s.get(Phone, uuid.UUID(ada))
        assert retire.enrolled(s, p) is True
        p.adopted = True
        s.flush()
        assert retire.enrolled(s, p) is False
        s.rollback()
