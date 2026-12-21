"""What a removal may never do (app/phones/retire.py, CRITICAL), on Hickory's shape (a taken-over phone system, test_phones_taken_over.py): its six desk phones and
the elevator's HT801 are adopted and never reset or re-keyed; an extension that was there before PhotonVox keeps its password when a phone of PhotonVox's own is
removed from it; a phone that is neither enrolled nor marked converted is not reset or re-keyed either (a converted one, marked by the operator's command, is PhotonVox's own:
tests/api/test_converted.py); a safety line never is.
Accidentally wiping or re-keying a live office phone is the worst outcome of a removal, so each way it could happen is a test here."""
from __future__ import annotations

import json
import types
import uuid

import pytest
from sqlalchemy import select, text

from app.db import SystemSession
from app.gdms.client import GdmsClient
from app.models import Enrollment, EngineSecret, GdmsSipAccount, Phone
from app.phones import enroll, retire, rules
from tests.api.conftest import auth
from tests.api.test_convert import MAC100, PhoneSim, run_apply
from tests.api.test_phones_taken_over import (MACS, NEW, NEW2, Agent, agent, card, connect, eng, factory as _plain_factory, gdms, instance, post, pw, reader,   # noqa: F401
                                              remove, run, settle, snapshot, start_new, taken, worker)

WRITES = ("task/add", "device/delete", "sip/account/edit", "sip/account/delete")


@pytest.fixture()
def factory(gdms):
    """The client's sleep passes the fake GDMS's time: the wait for a reset is the seconds it would be."""
    return lambda creds: GdmsClient(creds, transport=gdms, clock=gdms.clock, sleep=gdms.advance)


def writes(g):
    return [op for _m, op in g.calls if op in WRITES]


def engine_password(eng, ext):
    with eng.connect() as c:
        return c.execute(text("select password from v_extensions where extension = :e"), {"e": ext}).scalar()


@pytest.mark.parametrize("ext", ["100", "101", "701"])
def test_an_adopted_phone_is_never_reset_re_keyed_or_removed(client, world, taken, gdms, factory, connect, eng, ext):
    """Hickory's desk phones and the elevator's adapter: refused at the request, refused again by the worker if something queued it, and nothing is sent to GDMS."""
    mac = MACS[ext][0].replace(":", "")
    pid = next(p["id"] for p in client.get(f"{taken['base']}/phones", headers=auth("a-owner")).json() if p["mac"].replace(":", "") == mac)
    assert card(client, taken, pid)["adopted"] is True and card(client, taken, pid)["removal"] is None
    for flag in ("true", "false"):
        r = client.delete(f"{taken['base']}/phones/{pid}", params={"with_user": flag, "no_reset": "true"}, headers=auth("a-owner"))
        assert r.status_code == 409 and r.json()["detail"]["code"] == "adopted"
    with SystemSession() as s:                      # something queues a removal of it anyway: the worker fails it without touching GDMS or the engine
        e = Enrollment(tenant_id=s.get(Phone, uuid.UUID(pid)).tenant_id, phone_id=uuid.UUID(pid), kind="remove")
        s.add(e)
        s.commit()
        assert enroll.run_one(s, e.id, factory, connect) == "failed" and e.error_code == "adopted"
    assert writes(gdms) == [] and mac in gdms.devices and not gdms.reset_log and snapshot(eng) == taken["before"]
    assert engine_password(eng, ext) == pw(ext) and gdms.held(mac) is not None


def test_the_retire_steps_themselves_refuse_a_phone_that_must_not_be_touched(taken, gdms, factory):
    """The guard is in the steps too, not only the request: whatever calls them with an adopted, a not-enrolled or a safety phone gets no GDMS call and no change."""
    class Untouchable:
        def __getattr__(self, name):
            raise AssertionError(f"GDMS was asked ({name}) for a phone that must not be touched")

    ok = dict(adopted=False, enrolled=True, safety=False, has_extension=True, with_user=False, original_extension=False, others=0)
    for why, kw in (("adopted", {"adopted": True}), ("not_enrolled", {"enrolled": False}), ("safety_user", {"safety": True})):
        leave = rules.Leaving(**{**ok, **kw})
        assert retire.ask(Phone(mac="000B82ED16CF"), Untouchable(), leave, False) == {"code": "not_reset", "why": why}
        assert rules.credential_plan(leave) == why
    skipped = retire.ask(Phone(mac="000B82ED16CF"), Untouchable(), rules.Leaving(**ok), True)
    assert skipped == {"code": "not_reset", "why": "skipped"}


def test_a_phone_added_on_an_extension_that_was_there_before_keeps_that_extensions_password(client, world, taken, gdms, factory, connect, eng):
    got = post(client, world, taken, kind="user", user="u-101")
    settle(connect, factory)
    gdms.power_on(NEW[0])
    c = card(client, taken, got["id"])
    assert c["state"] == "ready" and c["removal"] == {"reset": True, "password": "original", "others": 1, "account": ""}
    gdms.calls.clear()
    assert client.delete(f"{taken['base']}/phones/{got['id']}", headers=auth("a-owner")).status_code == 202
    settle(connect, factory)
    done = card(client, taken, got["id"])
    assert done["state"] == "removed"
    r = done["enrollment"]["result"]
    assert r["reset"]["code"] == "reset" and gdms.was_reset(NEW[0]) and r["credential"]["code"] == "original"
    assert "before PhotonVox managed the phone system" in r["credential"]["text"]
    assert engine_password(eng, "101") == pw("101") and snapshot(eng) == taken["before"]                    # the engine is exactly as it was
    assert "sip/account/edit" not in writes(gdms)
    assert gdms.accounts[taken["accounts"]["101"]]["sipAuthenticationPassword"] == pw("101")
    assert gdms.devices[MACS["101"][0].replace(":", "")]["lines"] == {1: taken["accounts"]["101"]} and not gdms.was_reset(MACS["101"][0])    # the desk phone is untouched
    with SystemSession() as s:
        assert s.execute(select(EngineSecret)).first() is None


def test_a_phone_that_is_no_longer_adopted_but_was_never_marked_converted_is_still_not_enrolled_and_is_not_reset_or_re_keyed(client, world, taken, gdms, factory, connect, eng, agent):
    """Nothing is guessed: a phone whose `adopted` flag is gone but that carries no conversion mark (one converted before the mark existed; none is, on production) is
    treated exactly as before: removed in GDMS only, no reset, no new password. Only `Phone.converted_at`, set by the operator's conversion, makes it PhotonVox's own."""
    sim = PhoneSim(gdms, eng, agent)
    out = run_apply(world, taken, sim, factory, connect)
    assert out["state"] == "done"
    with SystemSession() as s:
        p = s.execute(select(Phone).where(Phone.mac == MAC100)).scalar_one()
        assert p.adopted is False and p.converted_at is not None
        p.converted_at = None                                       # as if it had been converted by the code that had no mark
        s.commit()
    pid = next(p["id"] for p in client.get(f"{taken['base']}/phones", headers=auth("a-owner")).json() if p["mac"].replace(":", "") == MAC100)
    c = card(client, taken, pid)
    assert c["adopted"] is False and c["converted"] is False and c["locked"] == "" and c["removal"] == {"reset": False, "password": "not_enrolled", "others": 0, "account": ""}
    held = gdms.held(MAC100)
    new = engine_password(eng, "100")
    gdms.calls.clear()
    assert client.delete(f"{taken['base']}/phones/{pid}", headers=auth("a-owner")).status_code == 202
    settle(connect, factory)
    done = card(client, taken, pid)
    assert done["state"] == "removed" and done["enrollment"]["result"] == {
        "reset": {"code": "not_reset", "text": "The phone was not reset: PhotonVox did not add this phone, so it never resets it. It keeps its settings until someone resets it by hand."},
        "credential": {"code": "not_enrolled", "text": "PhotonVox did not add this phone, so its password was not changed."}}
    assert writes(gdms) == ["device/delete"] and not gdms.reset_log and engine_password(eng, "100") == new and gdms.held(MAC100) == held


def test_a_safety_line_is_never_reset_or_re_keyed_even_when_photonvox_enrolled_it(client, world, taken, gdms, factory, connect, eng):
    got = post(client, world, taken, kind="new", name="Gate Phone")
    settle(connect, factory)
    with SystemSession() as s:
        s.get(Phone, uuid.UUID(got["id"])).model = "HT801V2"                                          # an analog adapter: a safety line whatever the user is called
        s.commit()
    gdms.power_on(NEW[0])
    assert card(client, taken, got["id"])["removal"] == {"reset": False, "password": "safety_user", "others": 0, "account": ""}
    gdms.calls.clear()
    assert client.delete(f"{taken['base']}/phones/{got['id']}", params={"with_user": "true"}, headers=auth("a-owner")).status_code == 202
    settle(connect, factory)
    done = card(client, taken, got["id"])
    assert done["state"] == "removed" and not gdms.reset_log and "task/add" not in writes(gdms) and gdms.unassigned == []
    r = done["enrollment"]["result"]
    assert r["reset"]["code"] == "not_reset" and "safety line" in r["reset"]["text"] and r["credential"]["code"] == "safety_user"
    assert "safety line" in r["credential"]["text"]


def test_a_new_user_and_phone_removed_online_is_reset_first_and_its_password_dies_with_the_extension(client, world, taken, gdms, factory, connect, eng):
    before = snapshot(eng)
    pid = start_new(client, world, taken, connect, factory)
    gdms.power_on(NEW[0])
    held = gdms.held(NEW[0])
    assert held is not None and card(client, taken, pid)["removal"] == {"reset": True, "password": "rotate", "others": 0, "account": "delete"}
    gdms.calls.clear()
    seen, real = {}, gdms.op_task_list

    def first_look(d, q):
        if "list" not in seen:                  # at the first look at the task: the user's extension is already off the engine and the device and account are still in GDMS
            with SystemSession() as s:
                seen["list"] = {"extension": engine_password(eng, "103"), "devices": len(gdms.devices), "accounts": len(gdms.accounts),
                                "steps": list(s.execute(select(Enrollment.steps).where(Enrollment.kind == "remove")).scalar_one())}
        return real(d, q)

    gdms.op_task_list = first_look
    remove(client, taken, pid)
    settle(connect, factory)
    assert seen["list"]["extension"] is None and seen["list"]["steps"] == ["line_cleared", "reset_requested", "user_unpublished", "credential_done"] and seen["list"]["accounts"] >= 1
    done = card(client, taken, pid)
    assert done["state"] == "removed"
    assert done["enrollment"]["steps"] == ["line_cleared", "reset_requested", "user_unpublished", "credential_done", "reset_checked", "device_deleted", "account_deleted", "records"]
    assert done["enrollment"]["result"] == {"reset": {"code": "reset", "text": "The phone was reset (GDMS confirmed)."},
                                            "credential": {"code": "user_removed", "text": "Its password no longer works: the user's extension was removed."},
                                            "line": {"code": "cleared", "text": "The phone's line was cleared in GDMS before the reset, so it comes back without its account."}}
    seen = [op for _m, op in gdms.calls]
    assert seen.index("task/add") < seen.index("task/list") < seen.index("device/delete") < seen.index("sip/account/delete")
    assert gdms.was_reset(NEW[0]) and gdms.held(NEW[0]) is None and engine_password(eng, "103") is None and snapshot(eng) == before
    with SystemSession() as s:
        assert s.execute(select(EngineSecret)).first() is None and s.execute(select(GdmsSipAccount)).first() is None
        assert held not in json.dumps(s.execute(select(Enrollment.result)).scalars().all())


def test_a_removal_that_stops_and_is_pressed_again_does_not_ask_for_the_reset_twice_or_lose_its_result(client, world, taken, gdms, factory, connect, eng):
    pid = start_new(client, world, taken, connect, factory)
    gdms.power_on(NEW[0])
    gdms.fail.append(("sip/account/delete", 50005))
    remove(client, taken, pid)
    settle(connect, factory)
    c = card(client, taken, pid)
    assert c["enrollment"]["removal_stopped"] is True and c["enrollment"]["steps"][:6] == ["line_cleared", "reset_requested", "user_unpublished", "credential_done", "reset_checked", "device_deleted"]
    assert c["enrollment"]["result"]["reset"]["code"] == "reset"
    assert client.delete(f"{taken['base']}/phones/{pid}", headers=auth("a-owner")).status_code == 202
    settle(connect, factory)
    done = card(client, taken, pid)
    assert done["state"] == "removed" and [op for _m, op in gdms.calls].count("task/add") == 1
    assert done["enrollment"]["result"]["reset"] == {"code": "reset", "text": "The phone was reset (GDMS confirmed)."}      # not "GDMS no longer had the phone"
    assert done["enrollment"]["result"]["credential"]["code"] == "user_removed"


def test_pressing_remove_again_takes_over_only_what_an_earlier_removal_did_about_the_reset(client, world, taken, gdms, factory, connect, eng):
    """The inherited steps are the earlier failed removal's that asked for the reset (a later one that stopped before it is passed over); a first removal inherits
    nothing, and one that already holds the steps is left alone."""
    pid = start_new(client, world, taken, connect, factory)
    now = types.SimpleNamespace(clock=lambda: 1000.0)                                                 # (the GDMS client's clock: the reset was asked 10 s ago)
    with SystemSession() as s:
        phone = s.get(Phone, uuid.UUID(pid))
        first = Enrollment(tenant_id=phone.tenant_id, phone_id=phone.id, kind="remove", state="failed", steps=["reset_requested"],
                           result={"reset": {"code": "requested", "why": "offline", "task_id": 7, "requested_at": 990.0}, "no_reset": True})
        s.add(first)
        s.commit()
        stopped_early = Enrollment(tenant_id=phone.tenant_id, phone_id=phone.id, kind="remove", state="failed", steps=[])
        s.add(stopped_early)
        s.commit()
        mine = Enrollment(tenant_id=phone.tenant_id, phone_id=phone.id, kind="remove", result={"reset_wait_s": 30})
        s.add(mine)
        s.commit()
        retire.inherit(s, mine, phone, now)
        assert mine.steps == ["reset_requested"] and mine.result == {"reset_wait_s": 30, "reset": {"code": "requested", "why": "offline", "task_id": 7, "requested_at": 990.0}}
        retire.inherit(s, mine, phone, now)                                                                # already holds them: left alone
        assert mine.steps == ["reset_requested"]
        s.execute(text("update enrollment set state = 'done' where id = :i"), {"i": first.id})
        s.commit()
        none = Enrollment(tenant_id=phone.tenant_id, phone_id=phone.id, kind="remove")
        s.add(none)
        s.commit()
        retire.inherit(s, none, phone, now)
        assert none.steps == [] and none.result == {}
        # A reset asked for long ago (its window and the look after it have passed) that was never waited out is not carried: this removal asks for a fresh one. The password
        # an earlier try changed is still taken over. A wait that was finished, or a device already deleted, is carried whatever its age.
        old = {"code": "requested", "why": "unconfirmed", "task_id": 8, "requested_at": 100.0, "window_s": 300, "waiting": True}
        ended = {**old, "waiting": False, "ended": "window"}
        for steps, reset, carried, kept in ((["reset_requested", "credential_done"], old, ["credential_done"], None),
                                            (["reset_requested", "credential_done", "reset_checked"], ended, ["reset_requested", "reset_checked", "credential_done"], ended),
                                            (["reset_requested", "device_deleted"], old, ["reset_requested", "device_deleted"], old)):
            s.execute(text("delete from enrollment where kind = 'remove' and phone_id = :p"), {"p": phone.id})
            s.add(Enrollment(tenant_id=phone.tenant_id, phone_id=phone.id, kind="remove", state="failed", steps=steps, result={"reset": reset, "credential": {"code": "rotated", "others": 0}}))
            s.commit()
            again = Enrollment(tenant_id=phone.tenant_id, phone_id=phone.id, kind="remove")
            s.add(again)
            s.commit()
            retire.inherit(s, again, phone, types.SimpleNamespace(clock=lambda: 100.0 + 300 + retire.RESET_GRACE_S))      # exactly window + grace after: over
            assert sorted(again.steps) == sorted(carried) and again.result.get("reset") == kept
        s.execute(text("delete from enrollment where kind = 'remove' and phone_id = :p"), {"p": phone.id})
        s.add(Enrollment(tenant_id=phone.tenant_id, phone_id=phone.id, kind="remove", state="failed", steps=["reset_requested"], result={"reset": old}))
        s.commit()
        again = Enrollment(tenant_id=phone.tenant_id, phone_id=phone.id, kind="remove")
        s.add(again)
        s.commit()
        retire.inherit(s, again, phone, types.SimpleNamespace(clock=lambda: 100.0 + 300 + retire.RESET_GRACE_S - 1))      # one second short: still waited for
        assert again.steps == ["reset_requested"] and again.result["reset"] == old
        s.execute(text("delete from enrollment where kind = 'remove' and phone_id = :p"), {"p": phone.id})
        s.add(Enrollment(tenant_id=phone.tenant_id, phone_id=phone.id, kind="remove", state="failed", steps=["reset_requested"], result={"reset": {"code": "requested", "task_id": 9}}))
        s.commit()
        again = Enrollment(tenant_id=phone.tenant_id, phone_id=phone.id, kind="remove")
        s.add(again)
        s.commit()
        retire.inherit(s, again, phone, types.SimpleNamespace(clock=lambda: 1.0))                                           # a record with no time cannot be measured: stale
        assert again.steps == [] and "reset" not in again.result
