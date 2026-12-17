"""A removal's new password when the engine's password-read function is not installed (app/phones/retire.py, app/engine/passwords.py, CRITICAL; seen on
Hickory's live engine 2026-12-17: removing the phone on extension 207, a phone enrolled for a new user, stopped with "PhotonVox cannot read this extension's
password", because retire read the engine's password through engine/live/gate-ext-password.sql, which was never applied there).

PhotonVox holds the password of every extension it created (`engine_secret`), so that is the old value and nothing is read for it. The engine's write login
cannot compare a password it cannot read, so without the function the change is made only if the row shows nobody edited it since PhotonVox wrote it
(passwords.change_untouched). The statements here run as a login like the real one: it may update `v_extensions` and read every column but `password`
(tests/api/fpbx.py `writer`), so a statement that read the password column would fail."""
from __future__ import annotations

import json
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import create_engine, select, text

from app import crypto
from app.db import SystemSession
from app.engine import passwords
from app.models import Enrollment, EngineSecret, GdmsSipAccount, PasswordRotation, Phone
from app.phones import convert, enroll, retire
from app.routes import platform
from tests.api import fpbx
from tests.api.conftest import auth
from tests.api.test_phone_system import built, eng, ps_row, run                            # noqa: F401 - fixtures
from tests.api.test_phones import MAC, MAC2, SN, add, agent, connect, connected, extension_password_reader, gdms, phone_row, published   # noqa: F401
from tests.api.test_retire import ada, card, engine_password, factory, gdms_password, last_removal, ops, remove, second_phone, stored_password   # noqa: F401 - fixtures and helpers
from tests.takeover_fixture import D

FUNCTION = ("create function photonvox_extension_password(p_domain uuid, p_extension text) returns text language sql stable as "
            "$f$ select password from v_extensions where domain_uuid = p_domain and extension = p_extension $f$")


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


def edit_by_hand(eng, ext="100", when="now() - interval '1 hour'", user=False):
    """Someone changes the password in FusionPBX: its bookkeeping is stamped (`update_date`, and `update_user` for the web page's edit)."""
    with eng.begin() as c:
        c.execute(text(f"update v_extensions set password = 'changed-by-hand', update_date = {when}, update_user = {'gen_random_uuid()' if user else 'null'} where extension = :e"),
                  {"e": ext})


def rotations():
    with SystemSession() as s:
        return [(r.state, r.steps, r.old_sealed, r.new_sealed) for r in s.execute(select(PasswordRotation)).scalars()]


def removals():
    with SystemSession() as s:
        return list(s.execute(select(Enrollment).where(Enrollment.kind == "remove").order_by(Enrollment.created_at)).scalars())


# ---- the removal of a phone whose extension PhotonVox created, on an engine without the function ----

def test_a_removal_finishes_without_the_read_function_when_photonvox_holds_the_password(client, world, ada, gdms, eng, narrow, agent):
    base = f"/tenants/{world.a}"
    old = stored_password(world)
    assert engine_password(eng) == old
    assert remove(client, base, ada).status_code == 202 and phone_row(ada).state == "removed"
    new = engine_password(eng)
    assert new != old and len(new) == 24 and new.isalnum() and new == stored_password(world)       # the engine, and PhotonVox's own record, hold the new one
    assert agent.calls.count("cache") >= 1 and gdms.accounts == {} and gdms.was_reset(MAC) and gdms.held(MAC) is None
    seen = ops(gdms)
    assert seen.index("task/add") < seen.index("device/delete") < seen.index("sip/account/delete")
    got = card(client, base, ada)
    assert got["enrollment"]["steps"] == ["reset_requested", "reset_checked", "device_deleted", "credential_done", "gdms_account_removed"]
    assert got["enrollment"]["result"]["credential"]["code"] == "rotated"
    assert rotations() == [("forgotten", ["engine_changed"], "", "")]                               # the sealed copies are gone once the engine holds the new one
    assert old not in json.dumps([got, last_removal().result]) and new not in json.dumps([got, last_removal().result])
    with eng.connect() as c:                       # the row was changed once: its bookkeeping now says so, which is how the next change knows it was PhotonVox's own
        assert c.execute(text("select update_date is not null and update_user is null from v_extensions where extension = '100'")).scalar() is True


def test_the_removal_that_stopped_for_want_of_the_password_is_finished_by_remove_again_with_no_second_reset_or_device_delete(client, world, ada, gdms, eng, narrow, monkeypatch):
    """Extension 207 on production: the reset and the device delete had happened and the credential step had not. Reproduced by making PhotonVox not know the
    password (the engine cannot be read either), then by letting it know it: the second Remove changes the password and asks GDMS for nothing again."""
    base = f"/tenants/{world.a}"
    old = engine_password(eng)
    monkeypatch.setattr(retire, "_held", lambda db, ps, ext: None)
    assert remove(client, base, ada).status_code == 202
    stopped = card(client, base, ada)
    assert stopped["state"] == "ready" and stopped["enrollment"]["steps"] == ["reset_requested", "reset_checked", "device_deleted"]
    assert stopped["error"] == retire_error_setup("100") and engine_password(eng) == old
    assert ops(gdms).count("task/add") == 1 and ops(gdms).count("device/delete") == 1 and rotations() == []
    monkeypatch.undo()
    assert remove(client, base, ada).status_code == 202 and phone_row(ada).state == "removed"
    new = engine_password(eng)
    assert new != old and new == stored_password(world)
    assert ops(gdms).count("task/add") == 1 and ops(gdms).count("device/delete") == 1                # not asked again
    first, second = removals()
    assert first.state == "failed" and second.state == "done" and second.steps[:3] == ["reset_requested", "reset_checked", "device_deleted"]
    assert second.result["reset"]["task_id"] == first.result["reset"]["task_id"] and second.result["credential"]["code"] == "rotated"
    assert gdms.accounts == {} and rotations() == [("forgotten", ["engine_changed"], "", "")]


def test_a_rotation_that_stopped_after_the_engine_changed_is_finished_without_the_function_and_without_changing_it_again(client, world, ada, gdms, eng, narrow, agent):
    base = f"/tenants/{world.a}"
    old = engine_password(eng)
    agent.fail_cache_after = agent.calls.count("cache")                         # the password is written, then the cache clear fails
    assert remove(client, base, ada).status_code == 202
    stopped = card(client, base, ada)
    assert stopped["state"] == "ready" and "did not answer while the password was being changed (RuntimeError)" in stopped["error"]
    changed = engine_password(eng)
    assert changed != old and [(r[0], r[1]) for r in rotations()] == [("applying", [retire.TRIED])]        # a write may have reached the engine: the record stays, marked
    agent.fail_cache_after = None
    assert remove(client, base, ada).status_code == 202 and phone_row(ada).state == "removed"
    assert engine_password(eng) == changed == stored_password(world)           # the same password: the retry did not read it, wrote it again, cleared the cache
    assert [(r[0], r[1]) for r in rotations()] == [("forgotten", [retire.TRIED, "engine_changed"])] and ops(gdms).count("task/add") == 1 and ops(gdms).count("device/delete") == 1


def test_a_row_edited_in_fusionpbx_is_never_written_over_without_the_function(client, world, ada, gdms, eng, narrow):
    base = f"/tenants/{world.a}"
    edit_by_hand(eng, user=True)                                                # the web page's edit: update_user and update_date
    assert remove(client, base, ada).status_code == 202
    got = card(client, base, ada)
    assert got["state"] == "ready" and got["error"] == retire_error_edited("100")
    assert "Remove it again to finish" not in got["error"] and "Photon has been told" not in got["error"]
    assert engine_password(eng) == "changed-by-hand" and crypto.unseal(secret_row(world).sealed) == stored_password(world) != "changed-by-hand"
    assert rotations() == [] and "sip/account/delete" not in ops(gdms)                  # a refusal that wrote nothing leaves no rotation behind (see the tests below)
    assert got["enrollment"]["steps"] == ["reset_requested", "reset_checked", "device_deleted"] and phone_row(ada).state == "ready"


def test_an_edit_that_left_only_its_date_is_seen_too(client, world, ada, gdms, eng, narrow):
    edit_by_hand(eng, when="now() - interval '1 day'")
    assert remove(client, f"/tenants/{world.a}", ada).status_code == 202
    assert card(client, f"/tenants/{world.a}", ada)["error"] == retire_error_edited("100") and engine_password(eng) == "changed-by-hand"


def test_a_password_someone_changed_is_never_written_over_with_the_function_either(client, world, ada, gdms, eng):
    base = f"/tenants/{world.a}"
    edit_by_hand(eng)
    assert remove(client, base, ada).status_code == 202
    got = card(client, base, ada)
    assert got["state"] == "ready" and got["error"] == retire_error_changed("100") and engine_password(eng) == "changed-by-hand"
    assert crypto.unseal(secret_row(world).sealed) == stored_password(world) and "sip/account/delete" not in ops(gdms)


def test_a_row_stamped_by_an_earlier_change_is_refused_without_the_function_and_finished_once_it_is_there(client, world, ada, gdms, eng, narrow, agent):
    """The limit of the read-free write, stated by a test: a row PhotonVox's own earlier change stamped (a second removal on the same extension, a publish that touched
    the row) is older than the rotation, so without the function it is not written, and the sentence says the setup is what finishes it. With the function the
    compare is the password itself and the same removal goes through."""
    base = f"/tenants/{world.a}"
    with eng.begin() as c:
        c.execute(text("update v_extensions set update_date = now() - interval '1 hour' where extension = '100'"))        # PhotonVox's own earlier write
    assert remove(client, base, ada).status_code == 202
    assert card(client, base, ada)["error"] == retire_error_edited("100")
    old = engine_password(eng)
    with eng.begin() as c:
        c.execute(text(FUNCTION))
    client.app.dependency_overrides[platform.get_connect] = lambda: (lambda instance: (eng, agent))
    assert remove(client, base, ada).status_code == 202 and phone_row(ada).state == "removed" and engine_password(eng) == stored_password(world) != old


# ---- an extension PhotonVox holds no password for ----

def drop_record(world):
    ps = ps_row(world)
    with SystemSession() as s:
        s.delete(s.get(EngineSecret, (ps.id, "extension:100")))
        s.commit()


def secret_row(world):
    ps = ps_row(world)
    with SystemSession() as s:
        return s.get(EngineSecret, (ps.id, "extension:100"))


def test_with_no_held_password_and_no_function_the_removal_says_the_engine_needs_a_one_time_setup(client, world, ada, gdms, eng, narrow):
    base = f"/tenants/{world.a}"
    old = engine_password(eng)
    drop_record(world)
    assert remove(client, base, ada).status_code == 202
    got = card(client, base, ada)
    assert got["state"] == "ready" and got["error"] == retire_error_setup("100")
    assert "one-time setup by Photon" in got["error"] and "Ask Photon to do the setup" in got["error"] and "Remove it again to finish" not in got["error"]
    assert engine_password(eng) == old and rotations() == [] and phone_row(ada).state == "ready"


def test_with_no_held_password_the_engine_is_read_when_the_function_is_there_and_the_new_password_becomes_the_record(client, world, ada, gdms, eng):
    base = f"/tenants/{world.a}"
    old = engine_password(eng)
    drop_record(world)
    assert remove(client, base, ada).status_code == 202 and phone_row(ada).state == "removed"
    assert engine_password(eng) != old and engine_password(eng) == stored_password(world)


def test_with_no_held_password_an_extension_the_engine_does_not_have_says_so(client, world, ada, gdms, eng):
    base = f"/tenants/{world.a}"
    drop_record(world)
    with eng.begin() as c:
        c.execute(text("update v_extensions set extension = '999' where extension = '100'"))
    assert remove(client, base, ada).status_code == 202
    got = card(client, base, ada)
    assert got["state"] == "ready" and got["error"] == ("Removal stopped: PhotonVox cannot find extension 100 on the phone system's engine (or it is not one PhotonVox manages), "
                                                       "so it cannot change its password. Ask Photon to look at it; Remove it again after that.")


def test_with_no_held_password_an_engine_that_will_not_answer_is_told_apart_from_a_missing_setup(client, world, ada, gdms, eng, agent):
    base = f"/tenants/{world.a}"
    drop_record(world)

    class Failing:
        def connect(self):
            raise RuntimeError("no route")

        def dispose(self):
            pass

    client.app.dependency_overrides[platform.get_connect] = lambda: (lambda instance: (Failing(), agent))
    assert remove(client, base, ada).status_code == 202
    got = card(client, base, ada)
    assert got["error"] == "Removal stopped: The phone system's engine would not give extension 100's password (RuntimeError), so nothing was changed. Remove it again to finish."

    def down(instance):
        raise ConnectionError("down")

    client.app.dependency_overrides[platform.get_connect] = lambda: down
    assert remove(client, base, ada).status_code == 202
    assert card(client, base, ada)["error"] == ("Removal stopped: The phone system's engine did not answer (ConnectionError), so nothing was changed. Remove it again to finish.")
    assert rotations() == []


def test_a_held_password_the_engine_would_not_change_for_another_reason_is_said_with_its_kind(client, world, ada, gdms, eng, agent):
    base = f"/tenants/{world.a}"

    class Failing:
        def connect(self):
            raise RuntimeError("no route")

        begin = connect

        def dispose(self):
            pass

    client.app.dependency_overrides[platform.get_connect] = lambda: (lambda instance: (Failing(), agent))
    assert remove(client, base, ada).status_code == 202
    assert card(client, base, ada)["error"] == "Removal stopped: The engine would not change the password (RuntimeError). Remove it again to finish."
    assert engine_password(eng) == stored_password(world)


def test_a_login_that_may_not_run_the_function_is_the_same_as_none_installed(client, world, ada, gdms, eng, no_function, agent):
    """`not_allowed` (the login has no EXECUTE) is a missing setup too: the read-free write is used."""
    base = f"/tenants/{world.a}"
    rw = create_engine(fpbx.writer(eng, "vox_rw_held"))
    with eng.begin() as c:
        c.execute(text(FUNCTION))
        c.execute(text("revoke all on function photonvox_extension_password(uuid, text) from public"))
    client.app.dependency_overrides[platform.get_connect] = lambda: (lambda instance: (rw, agent))
    try:
        assert remove(client, base, ada).status_code == 202 and phone_row(ada).state == "removed"
    finally:
        rw.dispose()
    assert engine_password(eng) == stored_password(world)


# ---- a refusal that wrote nothing leaves no rotation behind ----

def put_back(eng, password):
    with eng.begin() as c:
        c.execute(text("update v_extensions set password = :p where extension = '100'"), {"p": password})


def test_a_phone_added_after_a_refusal_is_not_re_keyed_by_the_removal_pressed_again(client, world, ada, gdms, eng):
    """A refusal wrote nothing, so it left no rotation to be read later as "the engine already holds the new password": after Photon put the password back and a
    second phone registered with it, Remove again sees the extension shared and changes nothing under that phone."""
    base = f"/tenants/{world.a}"
    held = stored_password(world)
    edit_by_hand(eng)
    assert remove(client, base, ada).status_code == 202
    assert card(client, base, ada)["error"] == retire_error_changed("100") and rotations() == []
    put_back(eng, held)
    other = second_phone(client, world, gdms)
    assert remove(client, base, ada).status_code == 202 and phone_row(ada).state == "removed"
    assert engine_password(eng) == held == gdms_password(gdms) == gdms.held(MAC2)       # the other phone was not interrupted
    assert last_removal().result["credential"]["code"] == "shared" and rotations() == [] and card(client, base, other)["state"] == "ready"


def test_the_same_after_a_refusal_for_an_edit_without_the_function(client, world, ada, gdms, eng, narrow):
    base = f"/tenants/{world.a}"
    held = stored_password(world)
    edit_by_hand(eng, user=True)
    assert remove(client, base, ada).status_code == 202
    assert card(client, base, ada)["error"] == retire_error_edited("100") and rotations() == []
    put_back(eng, held)
    with eng.begin() as c:
        c.execute(text("update v_extensions set update_user = null, update_date = null where extension = '100'"))        # (Photon restores the row as it was)
    other = second_phone(client, world, gdms)
    assert remove(client, base, ada).status_code == 202 and phone_row(ada).state == "removed"
    assert engine_password(eng) == held == gdms.held(MAC2) and last_removal().result["credential"]["code"] == "shared" and rotations() == []


def test_a_refusal_is_remembered_by_nothing_so_the_next_try_has_its_own_start(client, world, ada, gdms, eng, narrow):
    """An edit stamped shortly before the first try is refused by it, and by the try after it too: a retry does not widen what it accepts (the skew is only for a try
    whose predecessor may have written, below)."""
    base = f"/tenants/{world.a}"
    edit_by_hand(eng, when="now() - interval '30 seconds'")                          # a direct edit that stamped the date and no user
    for _ in range(2):
        assert remove(client, base, ada).status_code == 202
        assert card(client, base, ada)["error"] == retire_error_edited("100") and engine_password(eng) == "changed-by-hand" and rotations() == []
    assert phone_row(ada).state == "ready" and ops(gdms).count("task/add") == 1 and ops(gdms).count("device/delete") == 1


def shift_start(seconds):
    """The rotation's start moves later than the stamp its own write left (the engine's clock behind ours by that much)."""
    with SystemSession() as s:
        row = s.execute(select(PasswordRotation)).scalar_one()
        row.created_at = row.created_at + timedelta(seconds=seconds)
        s.commit()


def test_a_retry_after_a_write_that_may_have_reached_the_engine_allows_for_its_own_stamp_and_no_more(client, world, ada, gdms, eng, narrow, agent):
    base = f"/tenants/{world.a}"
    agent.fail_cache_after = agent.calls.count("cache")
    assert remove(client, base, ada).status_code == 202
    assert "did not answer while the password was being changed" in card(client, base, ada)["error"] and [r[1] for r in rotations()] == [[retire.TRIED]]
    changed = engine_password(eng)
    agent.fail_cache_after = None
    shift_start(retire.SKEW_S + 180)                                                 # its stamp is older than the skew allows: the row now looks edited since
    assert remove(client, base, ada).status_code == 202 and card(client, base, ada)["error"] == retire_error_edited("100")
    assert [(r[0], r[1]) for r in rotations()] == [("applying", [retire.TRIED])] and engine_password(eng) == changed         # refused: the record stays, nothing more written
    shift_start(-(retire.SKEW_S + 180) + 60)                                         # 60 s: inside the skew
    assert remove(client, base, ada).status_code == 202 and phone_row(ada).state == "removed"
    assert engine_password(eng) == stored_password(world) == changed                  # the same password again: it was sealed before the first write


def test_a_retry_that_does_not_get_through_again_keeps_the_record_and_its_mark_once(client, world, ada, gdms, eng, narrow, agent):
    base = f"/tenants/{world.a}"
    agent.fail_cache_after = agent.calls.count("cache")
    for _ in range(2):
        assert remove(client, base, ada).status_code == 202
        assert "did not answer while the password was being changed" in card(client, base, ada)["error"]
        assert [(r[0], r[1]) for r in rotations()] == [("applying", [retire.TRIED])]
    agent.fail_cache_after = None
    assert remove(client, base, ada).status_code == 202 and phone_row(ada).state == "removed"
    assert [(r[0], r[1]) for r in rotations()] == [("forgotten", [retire.TRIED, "engine_changed"])]


def test_a_rotation_a_write_may_have_reached_still_makes_a_shared_extension_finish(client, world, ada, gdms, eng, agent):
    """The other half of the rule above: the cache clear failed after the write, a phone was added, and the retry finishes the rotation the engine already holds
    instead of calling the extension shared (the account step then brings the added phone's account up to the new password)."""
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


# ---- an extension PhotonVox holds the password of, but the engine does not have ----

def not_found(ext):
    return (f"Removal stopped: PhotonVox cannot find extension {ext} on the phone system's engine (or it is not one PhotonVox manages), so it cannot change its password. "
            "Ask Photon to look at it; Remove it again after that.")


def test_a_held_extension_the_engine_does_not_have_says_so_with_the_function(client, world, ada, gdms, eng):
    base = f"/tenants/{world.a}"
    with eng.begin() as c:
        c.execute(text("update v_extensions set extension = '999' where extension = '100'"))
    assert remove(client, base, ada).status_code == 202
    got = card(client, base, ada)
    assert got["state"] == "ready" and got["error"] == not_found("100") and rotations() == []
    assert "Someone changed" not in got["error"] and got["enrollment"]["steps"] == ["reset_requested", "reset_checked", "device_deleted"]


def test_a_held_extension_the_engine_does_not_have_says_so_without_the_function(client, world, ada, gdms, eng, narrow):
    base = f"/tenants/{world.a}"
    with eng.begin() as c:
        c.execute(text("update v_extensions set extension = '999' where extension = '100'"))
    assert remove(client, base, ada).status_code == 202
    got = card(client, base, ada)
    assert got["state"] == "ready" and got["error"] == not_found("100") and rotations() == []
    assert "(missing)" not in got["error"]
    with eng.begin() as c:
        c.execute(text("update v_extensions set extension = '100' where extension = '999'"))
    assert remove(client, base, ada).status_code == 202 and phone_row(ada).state == "removed"          # put right, the same button finishes it
    assert ops(gdms).count("task/add") == 1 and ops(gdms).count("device/delete") == 1


# ---- the add path says the same truths ----

def test_an_add_that_needs_the_password_says_why_it_cannot_have_it(eng, agent, world, ada):
    ps = ps_row(world)

    class Failing:
        def connect(self):
            raise RuntimeError("no route")

        def dispose(self):
            pass

    def asked(engine, ext="555"):
        with SystemSession() as s:
            with pytest.raises(enroll.StepFailed) as e:
                enroll.sip_password(s, ps, ext, lambda instance: (engine, agent))
        assert e.value.code == "no_credential"
        return e.value.message

    assert asked(eng) == ("PhotonVox cannot find extension 555 on the phone system's engine (or it is not one PhotonVox manages), so it cannot set up a GDMS account for it. "
                          "Ask Photon to look at it; try again after that.")
    assert asked(Failing()) == ("PhotonVox cannot read extension 555's SIP password from the phone system's engine (RuntimeError), so it cannot set up a GDMS account for it. "
                                "Try again in a few minutes; if it keeps happening, ask Photon.")
    with eng.begin() as c:
        c.execute(text("drop function photonvox_extension_password(uuid, text)"))
    said = asked(eng)
    assert said == ("PhotonVox holds no password for extension 555, and the phone system's engine needs a one-time setup by Photon before PhotonVox can read it, so it cannot "
                    "set up a GDMS account for it. Ask Photon to do the setup; try again after that.")
    assert "Photon has been told" not in said


# ---- the adapter's read-free write ----

@pytest.fixture()
def rw(eng):
    e = create_engine(fpbx.writer(eng, "vox_rw_held"))
    with eng.begin() as c:
        c.execute(text("insert into v_extensions (extension_uuid, domain_uuid, extension, password) values (gen_random_uuid(), cast(:d as uuid), '100', 'sip-secret-100')"), {"d": D})
        c.execute(text("insert into v_extensions (extension_uuid, domain_uuid, extension, password, update_date) values (gen_random_uuid(), cast(:d as uuid), '101', 'sip-secret-101', now() - interval '1 day')"), {"d": D})
        c.execute(text("insert into v_extensions (extension_uuid, domain_uuid, extension, password, update_user) values (gen_random_uuid(), cast(:d as uuid), '102', 'sip-secret-102', gen_random_uuid())"), {"d": D})
    yield e
    e.dispose()


def now():
    return datetime.now(timezone.utc)


def test_an_untouched_row_is_changed_by_a_login_that_cannot_read_the_password_and_gives_the_cache_entry(eng, rw):
    entry = passwords.change_untouched(rw, D, "100", "fresh-one", now() - timedelta(minutes=1))
    assert entry.startswith("directory.100@")
    with eng.connect() as c:
        row = c.execute(text("select password, update_date is not null from v_extensions where extension = '100'")).one()
        assert tuple(row) == ("fresh-one", True) and c.execute(text("select password from v_extensions where extension = '101'")).scalar() == "sip-secret-101"
    with pytest.raises(passwords.PasswordError) as e:
        passwords.read(rw, D, "100")
    assert e.value.kind in passwords.NO_FUNCTION                                # the login really cannot read it (the test schema's function runs as the caller)


def test_the_login_cannot_read_the_column_itself(eng, rw):
    with pytest.raises(Exception) as e:
        with rw.connect() as c:
            c.execute(text("select password from v_extensions where extension = '100'"))
    assert "permission denied" in str(e.value)


def test_a_row_edited_before_the_change_began_or_by_a_person_is_not_written(eng, rw):
    for ext in ("101", "102"):
        with pytest.raises(passwords.PasswordError) as e:
            passwords.change_untouched(rw, D, ext, "x", now())
        assert e.value.kind == "changed"
    with eng.connect() as c:
        assert [c.execute(text("select password from v_extensions where extension = :e"), {"e": x}).scalar() for x in ("101", "102")] == ["sip-secret-101", "sip-secret-102"]


def test_a_row_stamped_since_the_change_began_is_written_again_with_the_same_value(eng, rw):
    began = now() - timedelta(minutes=5)
    passwords.change_untouched(rw, D, "101", "first", now() - timedelta(days=2))        # (a login whose row was stamped a day ago, change began long before)
    passwords.change_untouched(rw, D, "101", "first", began)                            # the retry: stamped by the first write, after `began`
    with eng.connect() as c:
        assert c.execute(text("select password from v_extensions where extension = '101'")).scalar() == "first"


def test_an_extension_that_is_not_there_or_is_there_twice_is_missing_and_nothing_is_written(eng, rw):
    with pytest.raises(passwords.PasswordError) as e:
        passwords.change_untouched(rw, D, "555", "x", now())
    assert e.value.kind == "missing"
    with pytest.raises(passwords.PasswordError) as e:
        passwords.change_untouched(rw, str(uuid.uuid4()), "100", "x", now())
    assert e.value.kind == "missing"
    with eng.begin() as c:
        c.execute(text("alter table v_extensions drop constraint v_extensions_pkey"))
        c.execute(text("insert into v_extensions select * from v_extensions where extension = '100'"))
    with pytest.raises(passwords.PasswordError) as e:
        passwords.change_untouched(rw, D, "100", "x", now())
    assert e.value.kind == "missing"
    with eng.connect() as c:
        assert c.execute(text("select count(*) from v_extensions where password = 'x'")).scalar() == 0


def test_every_failure_of_the_read_free_write_is_cut_to_its_kind_and_carries_no_value():
    from sqlalchemy.exc import ProgrammingError
    from tests.api.test_passwords import Failing, Orig
    secret = "the-password-that-must-not-be-seen"
    for code, kind in (("42501", "not_allowed"), ("XX000", "ProgrammingError")):
        err = ProgrammingError(f"update ... [parameters: {secret}]", {"p": secret}, Orig(code))
        with pytest.raises(passwords.PasswordError) as e:
            passwords.change_untouched(Failing(err), D, "100", secret, now())
        assert e.value.kind == kind and secret not in str(e.value) and e.value.__cause__ is None and e.value.__suppress_context__


# ---- the shared step: only a held password may be written without the read ----

def test_a_conversion_never_writes_without_the_read(eng, agent, world, ada):
    """convert._engine_to without `untouched_since` (the operator's conversion and its undo) is as it was: no function, nothing written."""
    ps = ps_row(world)
    with eng.begin() as c:
        c.execute(text("drop function photonvox_extension_password(uuid, text)"))
    before = engine_password(eng)
    with SystemSession() as s:
        with pytest.raises(convert.ConvertError) as e:
            convert._engine_to(s, ps, "100", "new", before, lambda instance: (eng, agent))
    assert e.value.code == "engine_refused" and "not_installed" in e.value.message and engine_password(eng) == before


def test_with_the_function_there_the_compare_is_the_password_even_when_a_date_is_given(eng, agent, world, ada):
    ps = ps_row(world)
    before = engine_password(eng)
    with SystemSession() as s:
        with pytest.raises(convert.ConvertError) as e:
            convert._engine_to(s, ps, "100", "new", "not-the-old-one", lambda instance: (eng, agent), now())
    assert e.value.code == "engine_changed" and engine_password(eng) == before


def test_the_engine_step_compares_the_password_itself_before_it_asks_the_adapter_to_write(eng, agent, world, ada, monkeypatch):
    """The compare in `_engine_to` is its own: the adapter's write is never reached for a password that is neither of the two (pinned by a write that fails the test)."""
    ps = ps_row(world)
    before = engine_password(eng)
    monkeypatch.setattr(passwords, "change", lambda *a: pytest.fail("the adapter was asked to write"))
    for since in (None, now()):
        with SystemSession() as s:
            with pytest.raises(convert.ConvertError) as e:
                convert._engine_to(s, ps, "100", "new", "not-the-old-one", lambda instance: (eng, agent), since)
        assert e.value.code == "engine_changed" and "neither of the two" in e.value.message and engine_password(eng) == before


def test_an_extension_the_engine_does_not_have_is_missing_not_changed_for_every_caller(eng, agent, world, ada):
    ps = ps_row(world)
    for since in (None, now()):
        with SystemSession() as s:
            with pytest.raises(convert.ConvertError) as e:
                convert._engine_to(s, ps, "555", "new", "old", lambda instance: (eng, agent), since)
        assert e.value.code == "engine_missing" and "no extension 555" in e.value.message
    with eng.begin() as c:
        c.execute(text("drop function photonvox_extension_password(uuid, text)"))
    with SystemSession() as s:
        with pytest.raises(convert.ConvertError) as e:
            convert._engine_to(s, ps, "555", "new", "old", lambda instance: (eng, agent), now())        # the read-free write finds no row to lock
    assert e.value.code == "engine_missing"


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


def test_a_write_that_loses_the_race_for_the_row_is_the_same_answer(eng, agent, world, ada, monkeypatch):
    """The compare passed on the look and failed on the write (the row was edited between the two)."""
    ps = ps_row(world)
    before = engine_password(eng)

    def lost(*args):
        raise passwords.PasswordError("changed")
    monkeypatch.setattr(passwords, "change", lost)
    with SystemSession() as s:
        with pytest.raises(convert.ConvertError) as e:
            convert._engine_to(s, ps, "100", "new", before, lambda instance: (eng, agent), now())
    assert e.value.code == "engine_changed"


# ---- the sentences ----

def retire_error_setup(ext):
    return (f"Removal stopped: PhotonVox holds no password for extension {ext}, and the phone system's engine needs a one-time setup by Photon before PhotonVox can read it: "
            "without it PhotonVox cannot be sure nobody else changed the password, so it changed nothing. The phone is already removed from GDMS. "
            "Ask Photon to do the setup; Remove it again after that.")


def retire_error_edited(ext):
    return (f"Removal stopped: Extension {ext}'s record in FusionPBX was changed after PhotonVox set its password (by someone in FusionPBX, or by a change PhotonVox itself made, "
            "such as an earlier removal or a rename), and the phone system's engine needs a one-time setup by Photon before PhotonVox can read the password to check it is still "
            "the one it holds, so it changed nothing. The phone is already removed from GDMS. Ask Photon to do the setup; Remove it again after that.")


def retire_error_changed(ext):
    return (f"Removal stopped: Someone changed extension {ext}'s password in FusionPBX, so PhotonVox did not change it (it never writes over a change it did not make). "
            "The phone is already removed from GDMS and nothing else was touched. Ask Photon to look at the extension: Remove it again once its password is the one PhotonVox holds.")
