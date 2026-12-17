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

import pytest
from sqlalchemy import select, text

from app import crypto, manage
from app.db import SystemSession
from app.gdms.client import GdmsClient
from app.models import AuditLog, EngineSecret, Enrollment, GdmsSipAccount, PasswordRotation, Phone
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
    assert got["removal"] == {"reset": True, "password": "rotate", "others": 0}                      # said before it is asked for
    assert remove(client, base, ada).status_code == 202
    assert phone_row(ada).state == "removed" and gdms.devices == {}
    # The phone: reset (its memory is blank), in the drawer, holding nothing that works.
    assert gdms.was_reset(MAC) and gdms.held(MAC) is None
    new = engine_password(eng)
    assert new != old and len(new) == 24 and new.isalnum() and gdms_password(gdms) == new == stored_password(world)
    assert any(o == "cache" for o in agent.calls) and (gdms.now_ms - before) < 20_000                  # it took a few seconds, not the whole wait
    # In order: the reset is asked for while the device exists; the device is deleted; only then is GDMS's account given the new password (so GDMS cannot push it
    # to the phone that is leaving).
    seen = ops(gdms)
    assert seen.index("task/add") < seen.index("device/delete") < len(seen) - 1 - seen[::-1].index("sip/account/edit")
    got = card(client, base, ada)
    assert got["state"] == "removed" and got["removal"] is None
    assert got["enrollment"]["steps"] == ["reset_requested", "reset_checked", "device_deleted", "credential_done"]
    assert got["enrollment"]["result"] == {"reset": {"code": "reset", "text": "The phone was reset."},
                                           "credential": {"code": "rotated", "text": "Its password no longer works."}}
    with SystemSession() as s:
        (row,) = s.execute(select(PasswordRotation)).scalars().all()
        assert (row.purpose, row.state, row.old_sealed, row.new_sealed, row.extension) == ("removal", "forgotten", "", "", "100")
        acct = s.execute(select(GdmsSipAccount).where(GdmsSipAccount.extension == "100")).scalar_one()
        assert enroll.same_secret(acct.secret_hash, new) and not enroll.same_secret(acct.secret_hash, old)
        audit = [a for a in s.execute(select(AuditLog)).scalars() if a.action in ("phone.password_changed", "phone.removed_in_gdms")]
        assert {a.action for a in audit} == {"phone.password_changed", "phone.removed_in_gdms"}
        done = next(a for a in audit if a.action == "phone.removed_in_gdms")
        assert done.detail["reset"] == "reset" and done.detail["password"] == "rotated"
        # No password is anywhere a person or a log could read it.
        everything = json.dumps([got, last_removal().result, [a.detail for a in audit]])
    assert old not in everything and new not in everything


def test_the_phone_added_again_gets_the_new_password_and_works(client, world, ada, gdms, eng):
    base = f"/tenants/{world.a}"
    assert remove(client, base, ada).status_code == 202
    again = add(client, base, mac=MAC2, sn=SN2, site=world.a1, kind="user", user="u-ada-front").json()["id"]
    gdms.power_on(MAC2)
    assert card(client, base, again)["state"] == "ready" and gdms.held(MAC2) == engine_password(eng) == gdms_password(gdms)
    assert len([r for r in ops(gdms) if r == "sip/account/edit"]) == 1                              # only the rotation edited it; the new phone found it right


# ---- a phone that is offline, and the three things nobody knows ----

@pytest.mark.parametrize("applied_on_connect", [False, True])
@pytest.mark.parametrize("delete_cancels", [True, False])
def test_an_offline_phone_never_keeps_a_working_password_whatever_gdms_does_with_the_task(client, world, connected, gdms, eng, applied_on_connect, delete_cancels):
    base = f"/tenants/{world.a}"
    gdms.apply_pending_on_connect, gdms.delete_cancels_pending = applied_on_connect, delete_cancels
    pid = add(client, base, site=world.a1, kind="user", user="u-ada-front").json()["id"]            # added, never plugged in: offline in GDMS
    old = engine_password(eng)
    gdms.devices[BARE]["held"] = {1: old}                                                           # (what it was given, as if it had been on once)
    before = gdms.now_ms
    assert remove(client, base, pid).status_code == 202
    assert phone_row(pid).state == "removed" and gdms.now_ms - before < 5_000                      # an offline phone is looked at once: no 45 s wait
    got = card(client, base, pid)["enrollment"]["result"]
    assert got["reset"] == {"code": "requested", "text": rules.reset_words("requested", "offline")}
    assert got["reset"]["text"].startswith("A reset was requested but the phone is offline; GDMS may apply it when the phone reconnects.")
    assert got["credential"]["code"] == "rotated"
    # The phone is plugged in later, in the drawer: it is wiped only if GDMS keeps the task for it. Either way what it holds no longer works.
    gdms.power_on(MAC)
    gdms.advance(10)
    assert gdms.was_reset(MAC) == (applied_on_connect and not delete_cancels)
    held = gdms.held(MAC)
    assert held in (None, old) and held != engine_password(eng) and engine_password(eng) == gdms_password(gdms)


def test_a_reset_that_does_not_finish_in_the_wait_is_requested_not_done_and_the_removal_goes_on(client, world, ada, gdms, eng):
    base = f"/tenants/{world.a}"
    gdms.fail_reset = True                                                                          # the task ends with status 4 and the phone is untouched
    old, before = engine_password(eng), gdms.now_ms
    assert remove(client, base, ada).status_code == 202 and phone_row(ada).state == "removed"
    waited = (gdms.now_ms - before) / 1000
    assert retire.RESET_WAIT_S - 2 <= waited <= retire.RESET_WAIT_S + 10                              # bounded: the wait, not more
    result = last_removal().result
    assert result["reset"]["code"] == "requested" and result["reset"]["why"] == "unconfirmed" and result["reset"]["task_status"] == 4
    assert not gdms.was_reset(MAC) and gdms.held(MAC) == old and engine_password(eng) != old       # not wiped, and it holds a dead password
    assert "has not confirmed" in card(client, base, ada)["enrollment"]["result"]["reset"]["text"]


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
    gdms.fail += [("task/add", "down")] * 3                                                         # the client's own three tries
    assert remove(client, base, ada).status_code == 202
    assert phone_row(ada).state == "removing" and last_removal().attempts == 1 and last_removal().steps == []     # nothing was deleted: GDMS is needed for that too
    with SystemSession() as s:
        e = last_removal()
        e = s.get(Enrollment, e.id)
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
    assert card(client, base, ada)["removal"] == {"reset": True, "password": "shared", "others": 1}
    gdms.calls.clear()
    assert remove(client, base, ada).status_code == 202 and phone_row(ada).state == "removed"
    assert engine_password(eng) == old == gdms_password(gdms) == gdms.held(MAC2)                    # the other phone is not interrupted
    assert "sip/account/edit" not in ops(gdms) and gdms.was_reset(MAC) and not gdms.was_reset(MAC2)
    r = card(client, base, ada)["enrollment"]["result"]
    assert r["reset"]["code"] == "reset" and r["credential"] == {"code": "shared", "text": (
        "This extension is shared with 1 other phone, so its password was not changed. The removed phone will be wiped when GDMS reaches it, or reset it by hand.")}
    with SystemSession() as s:
        assert s.execute(select(PasswordRotation)).first() is None
    # The last phone on it, removed later, is the one that changes the password.
    assert remove(client, base, other).status_code == 202
    assert engine_password(eng) != old and card(client, base, other)["enrollment"]["result"]["credential"]["code"] == "rotated"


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
    assert card(client, base, pid)["removal"] == {"reset": True, "password": "none", "others": 0}
    assert remove(client, base, pid).status_code == 202
    r = card(client, base, pid)["enrollment"]["result"]
    assert r["reset"]["code"] == "reset" and r["credential"]["code"] == "none" and "no password to change" in r["credential"]["text"]
    assert "sip/account/edit" not in ops(gdms)


def test_an_account_gdms_had_before_photonvox_is_never_edited_and_the_result_says_so(client, world, ada, gdms, eng):
    base = f"/tenants/{world.a}"
    ps = ps_row(world)
    with SystemSession() as s:
        s.get(GdmsSipAccount, (ps.id, "100", s.execute(select(GdmsSipAccount.connection_id)).scalar_one())).origin = "existing"
        s.commit()
    old = engine_password(eng)
    assert remove(client, base, ada).status_code == 202 and phone_row(ada).state == "removed"
    assert engine_password(eng) == old and "sip/account/edit" not in ops(gdms)
    assert card(client, base, ada)["enrollment"]["result"]["credential"]["code"] == "account_not_ours"


def test_a_lost_record_of_the_gdms_account_is_found_again_and_the_account_gets_the_new_password(client, world, ada, gdms, eng):
    base = f"/tenants/{world.a}"
    with SystemSession() as s:
        s.execute(text("delete from gdms_sip_account"))
        s.commit()
    assert remove(client, base, ada).status_code == 202
    assert gdms_password(gdms) == engine_password(eng) == stored_password(world)
    with SystemSession() as s:
        acct = s.execute(select(GdmsSipAccount)).scalar_one()
        assert acct.origin == "created" and enroll.same_secret(acct.secret_hash, engine_password(eng))


def test_an_extension_with_no_account_in_gdms_still_gets_its_password_changed_on_the_engine(client, world, ada, gdms, eng):
    base = f"/tenants/{world.a}"
    old = engine_password(eng)
    gdms.accounts.clear()
    assert remove(client, base, ada).status_code == 202 and engine_password(eng) != old and gdms.held(MAC) is None
    assert engine_password(eng) == stored_password(world) and "sip/account/edit" not in ops(gdms)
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


def test_a_removal_that_already_changed_the_password_is_finished_without_changing_it_again(client, world, ada, gdms, eng, factory, connect):
    base = f"/tenants/{world.a}"
    assert remove(client, base, ada).status_code == 202
    changed = engine_password(eng)
    with SystemSession() as s:                                  # stopped after the password was changed and its step recorded, before the phone was recorded removed
        p = s.get(Phone, uuid.UUID(ada))
        p.state = "removing"
        e = Enrollment(tenant_id=p.tenant_id, phone_id=p.id, kind="remove", steps=["reset_requested", "reset_checked", "device_deleted", "credential_done"],
                       result={"reset": {"code": "reset", "why": ""}, "credential": {"code": "rotated", "others": 0}})
        s.add(e)
        s.commit()
        assert enroll.run_one(s, e.id, factory, connect) == "done"
    assert phone_row(ada).state == "removed" and engine_password(eng) == changed
    with SystemSession() as s:
        assert len(s.execute(select(PasswordRotation)).scalars().all()) == 1


# ---- retries: nothing is done twice, nothing is left half done ----

def test_a_rotation_that_stopped_after_the_engine_changed_is_finished_by_the_next_try_whoever_else_is_on_the_extension(client, world, ada, gdms, eng, factory):
    base = f"/tenants/{world.a}"
    old = engine_password(eng)
    gdms.fail.append(("sip/account/edit", 50005))                                                   # GDMS refuses the account's edit: the removal stops there
    assert remove(client, base, ada).status_code == 202
    stopped = card(client, base, ada)
    assert stopped["state"] == "ready" and stopped["error"].startswith("Removal stopped") and stopped["enrollment"]["removal_stopped"] is True
    new = engine_password(eng)
    assert new != old and stored_password(world) == new and gdms_password(gdms) == old               # the engine and the stored password agree; GDMS not yet
    with SystemSession() as s:
        assert s.execute(select(PasswordRotation.state)).scalar_one() == "applying"
    # Another phone is added for the same user meanwhile: its add edits GDMS's account to the extension's own password, as it does for any changed one.
    other = add(client, base, mac=MAC2, sn=SN2, site=world.a1, kind="user", user="u-ada-front").json()["id"]
    assert card(client, base, other)["state"] == "ready" and gdms_password(gdms) == new
    # Remove again: the rotation that began is finished (not left alone because another phone is on the extension now), and the engine is not changed again.
    assert remove(client, base, ada).status_code == 202 and phone_row(ada).state == "removed"
    assert engine_password(eng) == new == gdms_password(gdms) == stored_password(world) and ops(gdms).count("task/add") == 1
    assert card(client, base, ada)["enrollment"]["result"]["credential"]["code"] == "rotated"
    with SystemSession() as s:
        assert s.execute(select(PasswordRotation.state)).scalar_one() == "forgotten"


def test_an_engine_that_cannot_be_read_stops_the_removal_and_changes_nothing_then_it_finishes(client, world, ada, gdms, eng):
    base = f"/tenants/{world.a}"
    old = engine_password(eng)
    with eng.begin() as c:
        c.execute(text("drop function photonvox_extension_password(uuid, text)"))
    assert remove(client, base, ada).status_code == 202
    got = card(client, base, ada)
    assert got["state"] == "ready" and "cannot read this extension's password" in got["error"] and got["enrollment"]["steps"] == ["reset_requested", "reset_checked", "device_deleted"]
    assert engine_password(eng) == old and "sip/account/edit" not in ops(gdms)
    with eng.begin() as c:
        c.execute(text("create function photonvox_extension_password(p_domain uuid, p_extension text) returns text language sql stable as "
                       "$f$ select password from v_extensions where domain_uuid = p_domain and extension = p_extension $f$"))
    assert remove(client, base, ada).status_code == 202 and phone_row(ada).state == "removed"
    assert engine_password(eng) != old and ops(gdms).count("task/add") == 1 and ops(gdms).count("device/delete") == 2    # the reset was not asked for again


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
    assert engine_password(eng) == changed == gdms_password(gdms)                                   # the same password: the retry read it, cleared the cache, went on


def test_a_password_someone_else_changed_meanwhile_is_never_written_over(client, world, ada, gdms, eng):
    base = f"/tenants/{world.a}"
    gdms.fail.append(("sip/account/edit", 50005))
    assert remove(client, base, ada).status_code == 202
    with eng.begin() as c:
        c.execute(text("update v_extensions set password = 'changed-by-hand' where extension = '100'"))
    assert remove(client, base, ada).status_code == 202
    got = card(client, base, ada)
    assert got["state"] == "ready" and "someone changed it" in got["error"] and engine_password(eng) == "changed-by-hand"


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
    assert plan["refused"] is None and plan["credential"] == {"plan": "rotate", "others": 0} and "factory reset" in plan["would"][0] and "SIP password" in plan["would"][-1]
    assert "wait up to 45 s" in plan["would"][0] and engine_password(eng) == old and "task/add" not in ops(gdms)
    skipped = op(world, MAC, "--no-reset", "--dry-run", connect=connect, factory=factory)
    assert "NOT reset" in skipped["would"][0] and "password still stops working" in skipped["would"][0]
    gdms.fail_reset = True
    before = gdms.now_ms
    done = op(world, BARE.lower(), "--reset-timeout", "12", connect=connect, factory=factory)
    assert done["state"] == "done" and done["phone_state"] == "removed" and 10 <= (gdms.now_ms - before) / 1000 <= 24
    assert done["result"]["reset"]["code"] == "requested" and done["result"]["credential"]["code"] == "rotated" and engine_password(eng) != old
    # --no-reset: the reset is not asked for, the password still stops working, and the choice is on the enrollment where a worker would find it.
    gdms.fail_reset = False
    gdms.reset_log.clear()
    tasks = ops(gdms).count("task/add")
    again = add(client, f"/tenants/{world.a}", site=world.a1, kind="user", user="u-ada-front").json()["id"]
    gdms.power_on(MAC)
    mid = engine_password(eng)
    out = op(world, MAC, "--no-reset", connect=connect, factory=factory)
    assert out["result"]["reset"] == {"code": "not_reset", "text": "The phone was not reset: the operator chose not to reset it. It keeps its settings until someone resets it by hand."}
    assert ops(gdms).count("task/add") == tasks and not gdms.was_reset(MAC) and engine_password(eng) != mid and phone_row(again).state == "removed"
    assert last_removal().result["no_reset"] is True


def test_the_operators_options_are_checked(world, connected, gdms, factory, connect):
    for bad in (("--reset-timeout",), ("--reset-timeout", "soon"), ("--reset-timeout", "2"), ("--reset-timeout", "301"), ("--force",)):
        with pytest.raises(SystemExit):
            op(world, MAC, *bad, connect=connect, factory=factory)


def test_an_online_phone_that_resets_at_once_ends_the_wait_at_once(client, world, ada, gdms):
    gdms.reset_latency_s = 0
    before = gdms.now_ms
    assert remove(client, f"/tenants/{world.a}", ada).status_code == 202
    assert last_removal().result["reset"]["code"] == "reset" and gdms.now_ms - before < 4_000


def test_the_waiting_looks_stop_at_the_bound_when_gdms_is_slow(client, world, ada, gdms, factory):
    """A client whose own clock runs faster than its looks (each look costs 20 s): the wait ends at the bound, not after all the looks."""
    gdms.fail_reset = True
    slow = lambda creds: _Slow(factory(creds), gdms)                                                # noqa: E731
    client.app.dependency_overrides[phone_routes.get_client_factory] = lambda: slow
    assert remove(client, f"/tenants/{world.a}", ada).status_code == 202
    looks = ops(gdms).count("task/list")
    assert 1 <= looks <= 3 and phone_row(ada).state == "removed"


class _Slow:
    """A GdmsClient whose every task look takes 20 s of the fake GDMS's time."""

    def __init__(self, inner, g):
        self._inner, self._g = inner, g

    def __getattr__(self, name):
        attr = getattr(self._inner, name)
        if name == "task_status":
            def slow(task_id):
                self._g.advance(20)
                return attr(task_id)
            return slow
        return attr
