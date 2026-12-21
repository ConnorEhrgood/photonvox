"""A removal changes the extension's password unconditionally (app/phones/retire.py `_rotate`, app/engine/passwords.py `set_password`, CRITICAL; Connor, 2026-12-18).

The point of a removal is that the removed phone's credential stops working, so a new random password is written whatever the engine holds: no read of the old
password (so no dependency on the engine's function `photonvox_extension_password`, engine/live/gate-ext-password.sql, which was never applied on live-a: the removal of
extension 207 stopped there), no compare, no "edited since" guard, and no old password kept. A password someone set by hand is replaced too (PhotonVox then holds the new
one). What stays: the new password is sealed beside the record before the engine is written, the row is locked for the write, a retry writes the same sealed password
again, and the rules that decide whether to rotate at all (shared, original, adopted, a safety line: tests/api/test_retire*.py).

The statements run as a login like the real one: it may update `v_extensions` and read every column but `password` (tests/api/fpbx.py `writer`), so a statement that
read the password column would fail. The conversion's compare (convert._engine_to) is unchanged and tested at the end: it must not write over someone else's change."""
from __future__ import annotations

import json
import threading
import time
import uuid

import pytest
from sqlalchemy import create_engine, event, select, text

from app import crypto
from app.db import SystemSession
from app.engine import passwords
from app.models import Enrollment, EngineSecret, PasswordRotation
from app.phones import convert, enroll
from app.routes import platform
from tests.api import fpbx
from tests.api.test_phone_system import built, eng, ps_row, run                            # noqa: F401 - fixtures
from tests.api.test_phones import MAC, MAC2, SN, add, agent, connect, connected, extension_password_reader, gdms, phone_row, published   # noqa: F401
from tests.api.test_retire import ada, card, engine_password, factory, gdms_password, last_removal, ops, remove, second_phone, stored_password   # noqa: F401 - fixtures and helpers
from tests.takeover_fixture import D

FUNCTION = ("create function photonvox_extension_password(p_domain uuid, p_extension text) returns text language sql stable as "
            "$f$ select password from v_extensions where domain_uuid = p_domain and extension = p_extension $f$")
HAND = "changed-by-hand"


@pytest.fixture()
def no_function(eng):
    """The live engine as it is today: the read function is not there."""
    with eng.begin() as c:
        c.execute(text("drop function photonvox_extension_password(uuid, text)"))
    yield


@pytest.fixture()
def narrow(client, eng, agent, no_function):
    """The removal's connection to the engine is the write login without any right to read a password (as photonvox_rw is without the function)."""
    rw = create_engine(fpbx.writer(eng, "vox_rw_held"))
    client.app.dependency_overrides[platform.get_connect] = lambda: (lambda instance: (rw, agent))
    yield rw
    rw.dispose()


def edit_by_hand(eng, ext="100", user=False):
    """Someone sets the password in FusionPBX (the web page's edit stamps `update_user` too)."""
    with eng.begin() as c:
        c.execute(text(f"update v_extensions set password = '{HAND}', update_date = now() - interval '1 hour', update_user = {'gen_random_uuid()' if user else 'null'} "
                       "where extension = :e"), {"e": ext})


def rotations():
    with SystemSession() as s:
        return [(r.state, r.steps, r.old_sealed, r.new_sealed) for r in s.execute(select(PasswordRotation)).scalars()]


def removals():
    with SystemSession() as s:
        return list(s.execute(select(Enrollment).where(Enrollment.kind == "remove").order_by(Enrollment.created_at)).scalars())


def drop_record(world):
    """PhotonVox holds no password for the extension (an extension it did not create and did not convert)."""
    ps = ps_row(world)
    with SystemSession() as s:
        s.delete(s.get(EngineSecret, (ps.id, "extension:100")))
        s.commit()


def rename(eng, old, new):
    with eng.begin() as c:
        c.execute(text("update v_extensions set extension = :n where extension = :o"), {"o": old, "n": new})


def untouched(client, world, ada, eng, gdms):
    """The removal went as far as the credential step and no further: the reset was asked for once, and the device is still in GDMS (it is deleted only after the
    credential and the wait for the reset)."""
    got = card(client, f"/tenants/{world.a}", ada)
    assert got["state"] == "ready" and got["enrollment"]["steps"] == ["line_cleared", "reset_requested"]
    assert ops(gdms).count("task/add") == 1 and "device/delete" not in ops(gdms) and "sip/account/delete" not in ops(gdms) and gdms.devices
    return got


def finished(client, world, ada, eng, gdms):
    assert remove(client, f"/tenants/{world.a}", ada).status_code == 202 and phone_row(ada).state == "removed"
    assert ops(gdms).count("task/add") == 1 and ops(gdms).count("device/delete") == 1                 # no second reset, no second device delete


class Down:
    """An engine that does not answer: every statement fails (the write may have reached it, or not)."""
    def connect(self):
        raise RuntimeError("no route")

    begin = connect

    def dispose(self):
        pass


def not_found(ext):
    return (f"Removal stopped: PhotonVox cannot find extension {ext} on the phone system's engine (or it is not one PhotonVox manages), so it cannot change its password. "
            "Ask Photon to look at it; Remove it again after that.")


# ---- the password changes whatever the engine can say about it ----

def test_a_removal_with_no_read_function_and_no_held_password_still_rotates(client, world, ada, gdms, eng, narrow, agent):
    base = f"/tenants/{world.a}"
    old = engine_password(eng)
    drop_record(world)
    assert remove(client, base, ada).status_code == 202 and phone_row(ada).state == "removed"
    new = engine_password(eng)
    assert new != old and len(new) == 24 and new.isalnum() and new == stored_password(world)           # PhotonVox records the password it wrote
    assert agent.calls.count("cache") >= 1 and gdms.accounts == {} and gdms.was_reset(MAC) and gdms.held(MAC) is None
    got = card(client, base, ada)
    assert got["enrollment"]["steps"] == ["line_cleared", "reset_requested", "credential_done", "reset_checked", "device_deleted", "gdms_account_removed"]
    assert got["enrollment"]["result"]["credential"]["code"] == "rotated" and rotations() == [("forgotten", ["engine_changed"], "", "")]       # no old password kept
    assert old not in json.dumps([got, last_removal().result]) and new not in json.dumps([got, last_removal().result])


def test_a_removal_with_no_read_function_but_a_held_password_rotates_and_never_reads_the_column(client, world, ada, gdms, eng, narrow):
    old = stored_password(world)
    assert remove(client, f"/tenants/{world.a}", ada).status_code == 202 and phone_row(ada).state == "removed"
    assert engine_password(eng) != old and engine_password(eng) == stored_password(world)
    seen = ops(gdms)
    assert seen.index("task/add") < seen.index("device/delete") < seen.index("sip/account/delete")
    with eng.connect() as c:
        assert c.execute(text("select update_date is not null from v_extensions where extension = '100'")).scalar() is True


def test_a_password_someone_set_by_hand_is_replaced_with_the_function_there(client, world, ada, gdms, eng):
    base = f"/tenants/{world.a}"
    edit_by_hand(eng)
    assert remove(client, base, ada).status_code == 202 and phone_row(ada).state == "removed"
    new = engine_password(eng)
    assert new != HAND and new == stored_password(world) and HAND not in json.dumps(card(client, base, ada))
    assert last_removal().result["credential"]["code"] == "rotated" and rotations() == [("forgotten", ["engine_changed"], "", "")]


@pytest.mark.parametrize("user", [False, True])
def test_a_password_someone_set_by_hand_is_replaced_without_the_function_too(client, world, ada, gdms, eng, narrow, user):
    """The web page's edit (it stamps `update_user`) and a direct one (only the date): neither is a reason to leave the removed phone's password alive."""
    base = f"/tenants/{world.a}"
    edit_by_hand(eng, user=user)
    assert remove(client, base, ada).status_code == 202 and phone_row(ada).state == "removed"
    assert engine_password(eng) != HAND and engine_password(eng) == stored_password(world) and rotations() == [("forgotten", ["engine_changed"], "", "")]


def test_a_login_that_may_not_run_the_function_makes_no_difference(client, world, ada, gdms, eng, no_function, agent):
    """`not_allowed` (the login has no EXECUTE) is the same as none installed: the removal does not ask the function anything."""
    rw = create_engine(fpbx.writer(eng, "vox_rw_held"))
    with eng.begin() as c:
        c.execute(text(FUNCTION))
        c.execute(text("revoke all on function photonvox_extension_password(uuid, text) from public"))
    client.app.dependency_overrides[platform.get_connect] = lambda: (lambda instance: (rw, agent))
    drop_record(world)
    try:
        assert remove(client, f"/tenants/{world.a}", ada).status_code == 202 and phone_row(ada).state == "removed"
    finally:
        rw.dispose()
    assert engine_password(eng) == stored_password(world)


def test_a_second_removal_on_the_same_extension_rotates_without_the_function(client, world, ada, gdms, eng, narrow):
    """A row an earlier change stamped (a first removal, a publish that touched it) used to be refused without the function: now it is not a reason."""
    with eng.begin() as c:
        c.execute(text("update v_extensions set update_date = now() - interval '1 hour' where extension = '100'"))
    old = engine_password(eng)
    assert remove(client, f"/tenants/{world.a}", ada).status_code == 202 and phone_row(ada).state == "removed" and engine_password(eng) not in (old, HAND)


# ---- the extension is not on the engine ----

@pytest.mark.parametrize("held", [True, False])
def test_an_extension_the_engine_does_not_have_says_so_and_leaves_no_rotation(client, world, ada, gdms, eng, narrow, held):
    base = f"/tenants/{world.a}"
    if not held:
        drop_record(world)
    rename(eng, "100", "999")
    assert remove(client, base, ada).status_code == 202
    got = untouched(client, world, ada, eng, gdms)
    assert got["error"] == not_found("100") and rotations() == [] and phone_row(ada).state == "ready"
    assert "one-time setup" not in got["error"] and "Someone changed" not in got["error"] and "(missing)" not in got["error"]
    rename(eng, "999", "100")
    finished(client, world, ada, eng, gdms)                                                    # put right, the same button finishes it
    assert engine_password(eng) == stored_password(world)


def test_a_missing_extension_leaves_no_rotation_that_re_keys_a_phone_added_later(client, world, ada, gdms, eng):
    """No live record is left to be read later as "the engine already holds the new password": after the extension is back and a second phone is on it, Remove again
    sees the extension shared and changes nothing under that phone."""
    base = f"/tenants/{world.a}"
    held = stored_password(world)
    rename(eng, "100", "999")
    assert remove(client, base, ada).status_code == 202
    assert card(client, base, ada)["error"] == not_found("100") and rotations() == []
    rename(eng, "999", "100")
    other = second_phone(client, world, gdms)
    assert remove(client, base, ada).status_code == 202 and phone_row(ada).state == "removed"
    assert engine_password(eng) == held == gdms_password(gdms) == gdms.held(MAC2)               # the other phone was not interrupted
    assert last_removal().result["credential"]["code"] == "shared" and rotations() == [] and card(client, base, other)["state"] == "ready"


def test_an_extension_that_went_after_an_earlier_try_that_may_have_written_drops_that_record_too(client, world, ada, gdms, eng, agent):
    base = f"/tenants/{world.a}"
    agent.fail_cache_after = agent.calls.count("cache")
    assert remove(client, base, ada).status_code == 202 and [r[0] for r in rotations()] == ["applying"]
    agent.fail_cache_after = None
    rename(eng, "100", "999")
    assert remove(client, base, ada).status_code == 202 and card(client, base, ada)["error"] == not_found("100") and rotations() == []


# ---- the engine does not answer, and a retry converges ----

def test_a_record_an_earlier_try_made_stays_when_a_later_try_cannot_reach_the_engine(client, world, ada, gdms, eng, agent):
    """The earlier try may have written (the cache clear failed after it); the later one fails before any statement: the record is still the earlier try's."""
    base = f"/tenants/{world.a}"
    agent.fail_cache_after = agent.calls.count("cache")
    assert remove(client, base, ada).status_code == 202 and [r[0] for r in rotations()] == ["applying"]
    agent.fail_cache_after = None
    client.app.dependency_overrides[platform.get_connect] = lambda: (lambda instance: (Down(), agent))
    assert remove(client, base, ada).status_code == 202 and "did not answer" in card(client, base, ada)["error"] and [r[0] for r in rotations()] == ["applying"]

def test_a_retry_after_a_write_that_reached_the_engine_writes_the_same_password_again(client, world, ada, gdms, eng, narrow, agent):
    base = f"/tenants/{world.a}"
    old = engine_password(eng)
    agent.fail_cache_after = agent.calls.count("cache")                         # the password is written, then the cache clear fails
    assert remove(client, base, ada).status_code == 202
    stopped = card(client, base, ada)
    assert stopped["state"] == "ready" and stopped["error"] == ("Removal stopped: The phone system's engine did not answer while the password was being changed "
                                                                 "(RuntimeError). Remove it again to finish.")
    changed = engine_password(eng)
    assert changed != old and [(r[0], r[1], r[2]) for r in rotations()] == [("applying", [], "")] and rotations()[0][3] != ""        # the sealed new one stays
    assert crypto.unseal(rotations()[0][3]) == changed
    agent.fail_cache_after = None
    finished(client, world, ada, eng, gdms)
    assert engine_password(eng) == changed == stored_password(world)                           # the same password: it was sealed before the first write
    assert rotations() == [("forgotten", ["engine_changed"], "", "")]


def test_a_retry_that_does_not_get_through_again_keeps_the_one_record(client, world, ada, gdms, eng, narrow, agent):
    base = f"/tenants/{world.a}"
    agent.fail_cache_after = agent.calls.count("cache")
    for _ in range(3):
        assert remove(client, base, ada).status_code == 202
        assert "did not answer while the password was being changed" in card(client, base, ada)["error"]
        assert [(r[0], r[1]) for r in rotations()] == [("applying", [])]
        assert len(rotations()) == 1
    agent.fail_cache_after = None
    finished(client, world, ada, eng, gdms)
    assert [(r[0], r[1]) for r in rotations()] == [("forgotten", ["engine_changed"])]


def test_an_engine_whose_write_fails_is_retried_with_the_kind_said(client, world, ada, gdms, eng, agent):
    base = f"/tenants/{world.a}"
    old = engine_password(eng)
    client.app.dependency_overrides[platform.get_connect] = lambda: (lambda instance: (Down(), agent))
    assert remove(client, base, ada).status_code == 202
    got = untouched(client, world, ada, eng, gdms)
    assert got["error"] == ("Removal stopped: The phone system's engine did not answer while the password was being changed (RuntimeError). Remove it again to finish.")
    assert engine_password(eng) == old and rotations() == []                                   # the statement never ran, so there is no record
    client.app.dependency_overrides[platform.get_connect] = lambda: (lambda instance: (eng, agent))
    finished(client, world, ada, eng, gdms)
    assert engine_password(eng) != old and engine_password(eng) == stored_password(world) and rotations()[0][0] == "forgotten"


def test_an_engine_that_did_not_answer_leaves_no_record_that_makes_a_phone_added_later_look_unshared(client, world, ada, gdms, eng, agent):
    """The connection is lazy (it fails inside the write, after the record was sealed): the unreachable engine's try wrote nothing, so a second phone added for the same
    extension is still protected when Remove is pressed again (it was reported by review: the left record turned `shared` into a rotation under the live phone)."""
    base = f"/tenants/{world.a}"
    held = engine_password(eng)
    client.app.dependency_overrides[platform.get_connect] = lambda: (lambda instance: (Down(), agent))
    assert remove(client, base, ada).status_code == 202 and "did not answer" in card(client, base, ada)["error"] and rotations() == []
    client.app.dependency_overrides[platform.get_connect] = lambda: (lambda instance: (eng, agent))
    other = second_phone(client, world, gdms)
    assert remove(client, base, ada).status_code == 202 and phone_row(ada).state == "removed"
    assert last_removal().result["credential"] == {"code": "shared", "others": 1} and rotations() == []
    assert engine_password(eng) == held == gdms_password(gdms) == gdms.held(MAC2) and card(client, base, other)["state"] == "ready"


def test_a_write_the_engine_refused_says_so_leaves_no_record_and_does_not_ask_to_retry(client, world, ada, gdms, eng, agent):
    """A login that lost its UPDATE grant: the engine answered and said no. That is not "did not answer", and Remove again does not fix it until it is put right."""
    base = f"/tenants/{world.a}"
    old = engine_password(eng)
    rw = create_engine(fpbx.writer(eng, "vox_rw_held"))
    with eng.begin() as c:
        c.execute(text("revoke update on v_extensions from vox_rw_held"))
    client.app.dependency_overrides[platform.get_connect] = lambda: (lambda instance: (rw, agent))
    try:
        assert remove(client, base, ada).status_code == 202
        got = untouched(client, world, ada, eng, gdms)
    finally:
        rw.dispose()
    assert got["error"] == ("Removal stopped: The phone system's engine would not change extension 100's password (not_allowed). Ask Photon to look at it; Remove it again after that.")
    assert "did not answer" not in got["error"] and engine_password(eng) == old and rotations() == []
    client.app.dependency_overrides[platform.get_connect] = lambda: (lambda instance: (eng, agent))
    finished(client, world, ada, eng, gdms)
    assert engine_password(eng) != old and engine_password(eng) == stored_password(world)


@pytest.mark.parametrize("kind", ["not_installed", "ProgrammingError", "DataError"])
def test_every_refusal_kind_is_said_as_a_refusal(client, world, ada, gdms, eng, agent, monkeypatch, kind):
    def refuse(*args):
        raise passwords.PasswordError(kind)
    monkeypatch.setattr(passwords, "set_password", refuse)
    assert remove(client, f"/tenants/{world.a}", ada).status_code == 202
    got = untouched(client, world, ada, eng, gdms)
    assert got["error"] == f"Removal stopped: The phone system's engine would not change extension 100's password ({kind}). Ask Photon to look at it; Remove it again after that."
    assert rotations() == []


def test_a_commit_that_fails_may_have_written_so_its_record_stays_and_the_retry_writes_the_same_password(client, world, ada, gdms, eng, agent):
    """The one failure that is not proof of nothing written: the engine did not answer the commit. The sealed password stays and the next try writes it again."""
    base = f"/tenants/{world.a}"
    old = engine_password(eng)
    rw = create_engine(fpbx.writer(eng, "vox_rw_held"))
    fail = [True]

    @event.listens_for(rw, "commit")
    def _(conn):
        if fail[0]:
            raise RuntimeError("connection lost at the commit")

    client.app.dependency_overrides[platform.get_connect] = lambda: (lambda instance: (rw, agent))
    try:
        assert remove(client, base, ada).status_code == 202
        got = untouched(client, world, ada, eng, gdms)
        assert "did not answer while the password was being changed (RuntimeError)" in got["error"]
        assert [(r[0], r[1], r[2]) for r in rotations()] == [("applying", [], "")] and rotations()[0][3] != ""
        sealed = crypto.unseal(rotations()[0][3])
        fail[0] = False
        finished(client, world, ada, eng, gdms)
    finally:
        rw.dispose()
    assert engine_password(eng) == sealed == stored_password(world) != old and rotations() == [("forgotten", ["engine_changed"], "", "")]


def test_an_engine_that_cannot_be_reached_at_all_wrote_nothing_and_leaves_no_record(client, world, ada, gdms, eng, agent):
    base = f"/tenants/{world.a}"
    old = engine_password(eng)

    def down(instance):
        raise ConnectionError("down")

    client.app.dependency_overrides[platform.get_connect] = lambda: down
    assert remove(client, base, ada).status_code == 202
    got = untouched(client, world, ada, eng, gdms)
    assert got["error"] == "Removal stopped: The phone system's engine did not answer while the password was being changed (ConnectionError). Remove it again to finish."
    assert engine_password(eng) == old and rotations() == []
    client.app.dependency_overrides[platform.get_connect] = lambda: (lambda instance: (eng, agent))
    finished(client, world, ada, eng, gdms)
    assert engine_password(eng) != old and engine_password(eng) == stored_password(world)


def test_the_removal_of_207_that_stopped_before_the_credential_is_finished_by_remove_again(client, world, ada, gdms, eng, agent):
    """Production, 2026-12-17: the credential step stopped (then after the device was deleted; now before it: the device stays in GDMS until the reset has ended). Remove again: the password changes, the reset is not asked for again, the device is deleted once."""
    base = f"/tenants/{world.a}"
    old = engine_password(eng)

    def down(instance):
        raise ConnectionError("down")

    client.app.dependency_overrides[platform.get_connect] = lambda: down
    assert remove(client, base, ada).status_code == 202
    untouched(client, world, ada, eng, gdms)
    client.app.dependency_overrides[platform.get_connect] = lambda: (lambda instance: (eng, agent))
    finished(client, world, ada, eng, gdms)
    first, second = removals()
    assert first.state == "failed" and second.state == "done" and second.steps[:5] == ["line_cleared", "reset_requested", "credential_done", "reset_checked", "device_deleted"]
    assert second.result["reset"]["task_id"] == first.result["reset"]["task_id"] and second.result["credential"]["code"] == "rotated"
    assert engine_password(eng) not in (old, HAND) and engine_password(eng) == stored_password(world) and gdms.accounts == {}


def test_a_record_the_older_code_left_is_finished_with_its_sealed_password_and_forgets_the_old_one(client, world, ada, gdms, eng, agent):
    """A live removal record from before this change (both passwords sealed): its new password is the one written, and no old one is kept afterwards."""
    base = f"/tenants/{world.a}"
    ps = ps_row(world)
    old = engine_password(eng)
    with SystemSession() as s:
        s.add(PasswordRotation(tenant_id=ps.tenant_id, phone_system_id=ps.id, extension="100", purpose="removal", state="applying", operator="x",
                               old_sealed=crypto.seal(old), new_sealed=crypto.seal("sealed-by-the-older-code"), phones=[MAC]))
        s.commit()
    assert remove(client, base, ada).status_code == 202 and phone_row(ada).state == "removed"
    assert engine_password(eng) == "sealed-by-the-older-code" == stored_password(world) and rotations() == [("forgotten", ["engine_changed"], "", "")]


# ---- the rules that decide whether to rotate are not affected ----

def test_a_shared_extension_is_not_rotated_even_when_the_engine_cannot_be_read_or_the_password_was_set_by_hand(client, world, ada, gdms, eng, narrow):
    base = f"/tenants/{world.a}"
    edit_by_hand(eng)
    other = second_phone(client, world, gdms)
    assert remove(client, base, ada).status_code == 202 and phone_row(ada).state == "removed"
    assert engine_password(eng) == HAND and last_removal().result["credential"]["code"] == "shared" and rotations() == []
    assert gdms.held(MAC2) == gdms_password(gdms) and card(client, base, other)["state"] == "ready"


def test_a_rotation_a_write_may_have_reached_still_makes_a_shared_extension_finish(client, world, ada, gdms, eng, agent):
    """The cache clear failed after the write, a phone was added, and the retry finishes the rotation the engine already holds instead of calling the extension
    shared (the account step then brings the added phone's account up to the new password)."""
    base = f"/tenants/{world.a}"
    old = engine_password(eng)
    agent.fail_cache_after = agent.calls.count("cache")
    assert remove(client, base, ada).status_code == 202
    changed = engine_password(eng)
    assert changed != old
    agent.fail_cache_after = None
    other = second_phone(client, world, gdms)
    assert card(client, base, other)["state"] == "ready"
    assert remove(client, base, ada).status_code == 202 and phone_row(ada).state == "removed"
    assert last_removal().result["credential"]["code"] == "rotated" and engine_password(eng) == changed
    assert last_removal().result["account"] == {"code": "in_use"} and gdms.held(MAC2) == changed == gdms_password(gdms)      # the account step brings the other phone's account up


# ---- the add path still says the same truths (it does read the password) ----

def test_an_add_that_needs_the_password_says_why_it_cannot_have_it(eng, agent, world, ada):
    ps = ps_row(world)

    def asked(engine, ext="555"):
        with SystemSession() as s:
            with pytest.raises(enroll.StepFailed) as e:
                enroll.sip_password(s, ps, ext, lambda instance: (engine, agent))
        assert e.value.code == "no_credential"
        return e.value.message

    assert asked(eng) == ("PhotonVox cannot find extension 555 on the phone system's engine (or it is not one PhotonVox manages), so it cannot set up a GDMS account for it. "
                          "Ask Photon to look at it; try again after that.")
    assert asked(Down()) == ("PhotonVox cannot read extension 555's SIP password from the phone system's engine (RuntimeError), so it cannot set up a GDMS account for it. "
                             "Try again in a few minutes; if it keeps happening, ask Photon.")
    with eng.begin() as c:
        c.execute(text("drop function photonvox_extension_password(uuid, text)"))
    said = asked(eng)
    assert said == ("PhotonVox holds no password for extension 555, and the phone system's engine needs a one-time setup by Photon before PhotonVox can read it, so it cannot "
                    "set up a GDMS account for it. Ask Photon to do the setup; try again after that.")
    assert "Photon has been told" not in said


# ---- the adapter's unconditional write ----

@pytest.fixture()
def rw(eng):
    e = create_engine(fpbx.writer(eng, "vox_rw_held"))
    with eng.begin() as c:
        c.execute(text("insert into v_extensions (extension_uuid, domain_uuid, extension, password) values (gen_random_uuid(), cast(:d as uuid), '100', 'sip-secret-100')"), {"d": D})
        c.execute(text("insert into v_extensions (extension_uuid, domain_uuid, extension, password, update_date) values (gen_random_uuid(), cast(:d as uuid), '101', 'sip-secret-101', now() - interval '1 day')"), {"d": D})
        c.execute(text("insert into v_extensions (extension_uuid, domain_uuid, extension, password, update_user) values (gen_random_uuid(), cast(:d as uuid), '102', 'sip-secret-102', gen_random_uuid())"), {"d": D})
    yield e
    e.dispose()


def test_set_password_writes_whatever_the_row_holds_by_a_login_that_cannot_read_the_password(eng, rw):
    for ext in ("100", "101", "102"):                                           # untouched, stamped by a date, stamped by a person: all the same
        entry = passwords.set_password(rw, D, ext, f"fresh-{ext}")
        assert entry.startswith(f"directory.{ext}@")
    with eng.connect() as c:
        got = {r[0]: (r[1], r[2]) for r in c.execute(text("select extension, password, update_date is not null from v_extensions where extension in ('100','101','102')"))}
    assert got == {"100": ("fresh-100", True), "101": ("fresh-101", True), "102": ("fresh-102", True)}
    passwords.set_password(rw, D, "100", "fresh-100")                            # the same value again (a retry): harmless
    with pytest.raises(passwords.PasswordError) as e:
        passwords.read(rw, D, "100")
    assert e.value.kind in passwords.NO_FUNCTION                                # the login really cannot read it (the test schema's function runs as the caller)


def test_set_password_never_touches_another_domains_extension_of_the_same_number(eng, rw):
    other = str(uuid.uuid4())
    with eng.begin() as c:
        c.execute(text("insert into v_extensions (extension_uuid, domain_uuid, extension, password) values (gen_random_uuid(), cast(:d as uuid), '100', 'other-secret-100')"), {"d": other})
    passwords.set_password(rw, D, "100", "fresh-100")
    with eng.connect() as c:
        got = dict(c.execute(text("select domain_uuid::text, password from v_extensions where extension = '100'")).all())
    assert got == {D: "fresh-100", other: "other-secret-100"}                        # the domain half of the write's condition is pinned
    with pytest.raises(passwords.PasswordError) as e:
        passwords.set_password(rw, str(uuid.uuid4()), "100", "x")                    # a domain with no such extension is missing, not "the one that has it"
    assert e.value.kind == "missing" and e.value.sent is False


def test_a_failure_before_the_commit_says_nothing_was_sent_and_one_at_the_commit_says_it_may_have_been(eng, rw):
    from sqlalchemy.exc import OperationalError
    from tests.api.test_passwords import Failing, Orig
    with pytest.raises(passwords.PasswordError) as e:
        passwords.set_password(Failing(OperationalError("x", {}, Orig("08006"))), D, "100", "x")
    assert e.value.sent is False
    fail = [True]

    @event.listens_for(rw, "commit")
    def _(conn):
        if fail[0]:
            raise RuntimeError("lost")

    with pytest.raises(passwords.PasswordError) as e:
        passwords.set_password(rw, D, "100", "x")
    assert e.value.sent is True and e.value.kind == "RuntimeError"
    fail[0] = False


def test_the_login_cannot_read_the_column_itself(eng, rw):
    with pytest.raises(Exception) as e:
        with rw.connect() as c:
            c.execute(text("select password from v_extensions where extension = '100'"))
    assert "permission denied" in str(e.value)


def test_set_password_locks_the_row_so_a_change_made_at_the_same_moment_finishes_first(eng, rw):
    holder = eng.connect()
    tx = holder.begin()
    holder.execute(text("select 1 from v_extensions where extension = '100' for update"))         # someone else's edit of the extension is in progress
    done = []
    t = threading.Thread(target=lambda: done.append(passwords.set_password(rw, D, "100", "mine")))
    t.start()
    time.sleep(0.5)
    assert t.is_alive()                                  # waiting for their row, then writing over it: the last word is the removal's
    holder.execute(text("update v_extensions set password = 'theirs' where extension = '100'"))
    tx.commit()
    holder.close()
    t.join(10)
    assert done and passwords.read(eng, D, "100") == "mine"


def test_an_extension_that_is_not_there_or_is_there_twice_is_missing_and_nothing_is_written(eng, rw):
    with pytest.raises(passwords.PasswordError) as e:
        passwords.set_password(rw, D, "555", "x")
    assert e.value.kind == "missing"
    with pytest.raises(passwords.PasswordError) as e:
        passwords.set_password(rw, str(uuid.uuid4()), "100", "x")
    assert e.value.kind == "missing"
    with eng.begin() as c:
        c.execute(text("alter table v_extensions drop constraint v_extensions_pkey"))
        c.execute(text("insert into v_extensions select * from v_extensions where extension = '100'"))
    with pytest.raises(passwords.PasswordError) as e:
        passwords.set_password(rw, D, "100", "x")
    assert e.value.kind == "missing"
    with eng.connect() as c:
        assert c.execute(text("select count(*) from v_extensions where password = 'x'")).scalar() == 0


def test_every_failure_of_the_write_is_cut_to_its_kind_and_carries_no_value():
    from sqlalchemy.exc import ProgrammingError
    from tests.api.test_passwords import Failing, Orig
    secret = "the-password-that-must-not-be-seen"
    for code, kind in (("42501", "not_allowed"), ("XX000", "ProgrammingError")):
        err = ProgrammingError(f"update ... [parameters: {secret}]", {"p": secret}, Orig(code))
        with pytest.raises(passwords.PasswordError) as e:
            passwords.set_password(Failing(err), D, "100", secret)
        assert e.value.kind == kind and secret not in str(e.value) and e.value.__cause__ is None and e.value.__suppress_context__


# ---- the conversion's compare is unchanged: it must not write over someone else's change ----

def test_a_conversion_never_writes_without_the_read(eng, agent, world, ada):
    ps = ps_row(world)
    with eng.begin() as c:
        c.execute(text("drop function photonvox_extension_password(uuid, text)"))
    before = engine_password(eng)
    with SystemSession() as s:
        with pytest.raises(convert.ConvertError) as e:
            convert._engine_to(s, ps, "100", "new", before, lambda instance: (eng, agent))
    assert e.value.code == "engine_refused" and "not_installed" in e.value.message and engine_password(eng) == before


def test_the_engine_step_compares_the_password_itself_before_it_asks_the_adapter_to_write(eng, agent, world, ada, monkeypatch):
    """The compare in `_engine_to` is its own: the adapter's write is never reached for a password that is neither of the two (pinned by a write that fails the test)."""
    ps = ps_row(world)
    before = engine_password(eng)
    monkeypatch.setattr(passwords, "change", lambda *a: pytest.fail("the adapter was asked to write"))
    monkeypatch.setattr(passwords, "set_password", lambda *a: pytest.fail("the unconditional write was used by a conversion"))
    with SystemSession() as s:
        with pytest.raises(convert.ConvertError) as e:
            convert._engine_to(s, ps, "100", "new", "not-the-old-one", lambda instance: (eng, agent))
    assert e.value.code == "engine_changed" and "neither of the two" in e.value.message and engine_password(eng) == before


def test_an_extension_the_engine_does_not_have_is_missing_not_changed_for_a_conversion(eng, agent, world, ada):
    ps = ps_row(world)
    with SystemSession() as s:
        with pytest.raises(convert.ConvertError) as e:
            convert._engine_to(s, ps, "555", "new", "old", lambda instance: (eng, agent))
    assert e.value.code == "engine_missing" and "no extension 555" in e.value.message


def test_a_row_that_goes_between_the_look_and_the_write_is_missing_too(eng, agent, world, ada, monkeypatch):
    ps = ps_row(world)
    before = engine_password(eng)

    def gone(*args):
        raise passwords.PasswordError("missing")
    monkeypatch.setattr(passwords, "change", gone)
    with SystemSession() as s:
        with pytest.raises(convert.ConvertError) as e:
            convert._engine_to(s, ps, "100", "new", before, lambda instance: (eng, agent))
    assert e.value.code == "engine_missing"
