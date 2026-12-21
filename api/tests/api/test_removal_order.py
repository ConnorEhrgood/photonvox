"""The order of a removal and the wait for the factory reset (app/phones/enroll.py `_remove`, app/phones/retire.py `request`/`wait`/`watch`; docs/GDMS.md section 9;
Connor, 2026-12-20, after the first real observation: the device was deleted from GDMS right after the reset was asked for, the task ended 4 and the phone was not wiped).

The order is: the reset is asked for while GDMS still has the device; the password dies at once; the reset is WAITED for (task/list until status 3, another end state, the
task's window or the operator's limit); only then is the device deleted and the GDMS account removed. Nothing here lets the wait block the removal for ever or fail it: whatever
the wait ends on, the removal finishes and says so in words (never "reset" without GDMS's word), and the statuses seen are kept with the seconds since the request.

On the fake GDMS with its task lifecycle (statuses 1 waiting, 2 running, 3 finished, 4 ended; the window; and the three switches), whose time the client's sleep spends. Things that
happen at a given second of the wait (a phone plugged in, another run looking in, a crash) are scheduled on `Clockwork`."""
from __future__ import annotations

import json
import uuid
from datetime import timedelta
from typing import Callable, List, Tuple

import pytest
from sqlalchemy import select

from app import manage
from app.db import SystemSession
from app.gdms.client import GdmsClient
from app.models import AuditLog, Enrollment, Phone
from app.phones import enroll, operator, retire, rules
from tests.api.conftest import auth
from tests.api.test_phone_system import built, eng, ps_row, run                            # noqa: F401 - fixtures
from tests.api.test_phones import MAC, MAC2, SN2, add, agent, connect, connected, extension_password_reader, gdms, phone_row, published   # noqa: F401
from tests.api.test_retire import BARE, ada, card, engine_password, factory, gdms_password, last_removal, ops, op, remove, second_phone, stored_password   # noqa: F401

CONFIRMED = "The phone was reset (GDMS confirmed)."
DEAD = "The phone's password was changed so it cannot register; reset it by hand before it goes anywhere else."


class Clockwork:
    """The fake GDMS's time as the client spends it, with things that happen at a given second since `start()`: each runs once, the first time the clock is at or past it."""

    def __init__(self, gdms) -> None:
        self.g, self.t0, self.events = gdms, gdms.clock(), []
        self.waits: List[float] = []

    def at(self, seconds: float, fn: Callable[[float], None]) -> None:
        self.events.append((seconds, fn))

    def sleep(self, seconds: float) -> None:
        self.waits.append(seconds)
        self.g.advance(seconds)
        now = self.g.clock() - self.t0
        for ev in [e for e in self.events if e[0] <= now]:
            self.events.remove(ev)
            ev[1](now)

    def factory(self):
        return lambda creds: GdmsClient(creds, transport=self.g, clock=self.g.clock, sleep=self.sleep)

    def elapsed(self) -> float:
        return self.g.clock() - self.t0


def queue(pid, **options) -> uuid.UUID:
    """A removal queued as the Remove button queues it (the phone is `removing`), not yet run."""
    with SystemSession() as s:
        p = s.get(Phone, uuid.UUID(pid))
        p.state = "removing"
        e = Enrollment(tenant_id=p.tenant_id, phone_id=p.id, kind="remove", requested_by_label="tech", result=dict(options))
        s.add(e)
        s.commit()
        return e.id


def go(e_id, factory, connect) -> str:
    with SystemSession() as s:
        return enroll.run_one(s, e_id, factory, connect)


def row(e_id) -> Enrollment:
    with SystemSession() as s:
        return s.get(Enrollment, e_id)


def statuses(e_id) -> List[Tuple]:
    return [(x["task"], x["device"]) for x in row(e_id).result["reset"]["statuses"]]


def sticky(gdms, status=2):
    """GDMS keeps saying the task is `status`, whatever it is."""
    real = gdms.op_task_list
    gdms.op_task_list = lambda d, q: {**real(d, q), "result": [{**r, "status": status} for r in real(d, q)["result"]]}


# ---- the order ----

def test_the_reset_is_asked_for_the_password_dies_then_the_reset_is_waited_for_and_only_then_the_device_is_deleted(client, world, ada, gdms, eng, connect):
    base = f"/tenants/{world.a}"
    old = engine_password(eng)
    gdms.reset_latency_s = 40                                                  # the phone takes a while: the wait has to go on until GDMS says it is done
    assert gdms.delete_cancels_pending                                         # (and a delete before that would orphan the task: the first real observation)
    seen, real_list, real_delete = {}, gdms.op_task_list, gdms.op_device_delete

    def first_look(d, q):
        if "list" not in seen:
            seen["list"] = {"engine_changed": engine_password(eng) != old, "steps": list(last_removal().steps), "devices": len(gdms.devices), "wiped": gdms.was_reset(MAC),
                            "accounts": len(gdms.accounts)}
        return real_list(d, q)

    def delete(d, q):
        seen["delete"] = {"tasks": [t["status"] for t in gdms.tasks.values()], "wiped": gdms.was_reset(MAC), "accounts": len(gdms.accounts)}
        return real_delete(d, q)

    gdms.op_task_list, gdms.op_device_delete = first_look, delete
    before = gdms.clock()
    assert remove(client, base, ada).status_code == 202 and phone_row(ada).state == "removed"
    # At the first look at the task: the reset was asked for, the password is already dead, and the device and its account are still in GDMS (the phone is not yet wiped).
    assert seen["list"] == {"engine_changed": True, "steps": ["line_cleared", "reset_requested", "credential_done"], "devices": 1, "wiped": False, "accounts": 1}
    # At the delete: the task reads finished, the phone is wiped, and the account is still there (it goes after the device).
    assert seen["delete"] == {"tasks": [3], "wiped": True, "accounts": 1}
    names = ops(gdms)
    assert names.index("task/add") < names.index("task/list") < names.index("device/delete") < names.index("sip/account/delete")
    got = card(client, base, ada)
    assert got["enrollment"]["steps"] == ["line_cleared", "reset_requested", "credential_done", "reset_checked", "device_deleted", "gdms_account_removed"]
    assert got["enrollment"]["result"]["reset"] == {"code": "reset", "text": CONFIRMED}
    assert got["enrollment"]["result"]["credential"]["code"] == "rotated" and engine_password(eng) == stored_password(world) != old
    r = last_removal().result["reset"]
    assert (r["code"], r["ended"], r["task_status"], r["waiting"], r["window_s"]) == ("reset", "finished", 3, False, 300) and 40 <= r["waited_s"] <= 55
    assert [(x["task"], x["device"]) for x in r["statuses"]] == [(2, "online"), (3, "online")] and r["statuses"][0]["t"] == 0 and 40 <= r["statuses"][1]["t"] <= 55
    assert 40 <= gdms.clock() - before <= 60 and gdms.accounts == {} and gdms.devices == {}


# ---- what the wait ends on, and what is said ----

def test_a_reset_gdms_says_ended_without_finishing_ends_the_wait_at_once_and_is_said_truthfully(client, world, ada, gdms, eng):
    base = f"/tenants/{world.a}"
    gdms.fail_reset = True                                                          # the task ends 4, the phone is untouched
    old, before = engine_password(eng), gdms.clock()
    assert remove(client, base, ada).status_code == 202 and phone_row(ada).state == "removed"
    assert gdms.clock() - before < 15                                               # the wait is over as soon as GDMS says so, not at the window
    r = last_removal().result["reset"]
    assert (r["code"], r["ended"], r["task_status"], r["why"]) == ("requested", "status", 4, "unconfirmed")
    assert card(client, base, ada)["enrollment"]["result"]["reset"] == {"code": "requested", "text": f"GDMS did not confirm the reset (status 4). {DEAD}"}
    assert not gdms.was_reset(MAC) and gdms.held(MAC) == old and engine_password(eng) != old and gdms.devices == {}           # not wiped, holds a dead password, and removed


def test_a_task_that_still_reads_running_when_its_window_has_passed_ends_the_wait_there_and_deletes_anyway(client, world, ada, gdms, eng):
    base = f"/tenants/{world.a}"
    gdms.reset_latency_s = 100_000
    sticky(gdms, 2)
    before = gdms.clock()
    assert remove(client, base, ada).status_code == 202 and phone_row(ada).state == "removed"
    waited = gdms.clock() - before
    assert 300 <= waited <= 330 and gdms.devices == {}                              # the window (5 minutes) and the one look after it
    r = last_removal().result["reset"]
    assert (r["code"], r["ended"], r["task_status"]) == ("requested", "window", 2) and 300 <= r["waited_s"] <= int(waited) and r["waited_s"] >= int(waited) - 3
    assert card(client, base, ada)["enrollment"]["result"]["reset"]["text"] == f"GDMS did not confirm the reset (status 2). {DEAD}"
    assert "(GDMS confirmed)" not in json.dumps(card(client, base, ada)["enrollment"]["result"])


def test_a_status_that_reads_3_only_after_the_window_is_still_seen_when_the_wait_reaches_it(client, world, ada, gdms):
    base = f"/tenants/{world.a}"
    gdms.finish_after_window = True                                                 # the phone is wiped at once; GDMS only says "finished" when the window closes
    before = gdms.clock()
    assert remove(client, base, ada).status_code == 202 and phone_row(ada).state == "removed"
    assert 295 <= gdms.clock() - before <= 330 and gdms.was_reset(MAC)
    assert card(client, base, ada)["enrollment"]["result"]["reset"] == {"code": "reset", "text": CONFIRMED}
    assert [(x["task"], x["device"]) for x in last_removal().result["reset"]["statuses"]] == [(2, "online"), (2, "offline"), (3, "offline")]      # wiped and restarted while GDMS still said "running"


def test_the_operators_limit_ends_the_wait_sooner_and_the_phone_is_said_not_confirmed(client, world, ada, gdms, eng, factory, connect, monkeypatch):
    monkeypatch.setattr(operator, "WAIT_S", 0)
    gdms.reset_latency_s = 100_000
    before = gdms.clock()
    done = op(world, MAC, "--reset-timeout", "60", connect=connect, factory=factory)
    assert done["state"] == "done" and 60 <= gdms.clock() - before <= 75
    assert last_removal().result["reset"]["ended"] == "timeout" and done["result"]["reset"]["text"] == f"GDMS did not confirm the reset (status 2). {DEAD}"
    # 330 is the longest, 331 and 4 are refused before anything is asked of GDMS.
    for bad in ("331", "4"):
        with pytest.raises(SystemExit):
            op(world, MAC, "--reset-timeout", bad, connect=connect, factory=factory)
    assert retire.clamp(10_000) == retire.RESET_WAIT_MAX == 330 and retire.RESET_WAIT_S == 330


# ---- a phone that is offline ----

@pytest.mark.parametrize("applied_on_connect", [False, True])
@pytest.mark.parametrize("delete_cancels", [True, False])
def test_an_offline_phone_that_stays_offline_is_waited_for_until_its_window_ends_and_is_said_so(client, world, connected, gdms, eng, applied_on_connect, delete_cancels):
    base = f"/tenants/{world.a}"
    gdms.apply_pending_on_connect, gdms.delete_cancels_pending = applied_on_connect, delete_cancels
    pid = add(client, base, site=world.a1, kind="user", user="u-ada-front").json()["id"]            # added, never plugged in: offline in GDMS
    old = engine_password(eng)
    gdms.devices[BARE]["held"] = {1: old}
    before = gdms.clock()
    assert remove(client, base, pid).status_code == 202 and phone_row(pid).state == "removed"
    assert 295 <= gdms.clock() - before <= 330                                       # the offline wait is the window too
    r = last_removal().result["reset"]
    assert (r["code"], r["why"], r["ended"], r["task_status"], r["phone_online"]) == ("requested", "offline", "status", 4, False)
    assert [(x["task"], x["device"]) for x in r["statuses"]] == [(1, "offline"), (4, "offline")]
    assert card(client, base, pid)["enrollment"]["result"]["reset"]["text"] == ("The phone was offline when the reset was asked for. "
                                                                               f"GDMS did not confirm the reset (status 4). {DEAD}")
    gdms.power_on(MAC)                                                               # plugged in later, in the drawer: the task is over, nothing resets it
    gdms.advance(10)
    assert not gdms.was_reset(MAC) and gdms.held(MAC) in (None, old) and gdms.held(MAC) != engine_password(eng)


def test_an_offline_phone_that_reconnects_inside_the_window_takes_the_reset_because_the_device_is_still_there(client, world, connected, gdms, eng, connect):
    base = f"/tenants/{world.a}"
    gdms.apply_pending_on_connect = True                                            # Connor's hypothesis
    pid = add(client, base, site=world.a1, kind="user", user="u-ada-front").json()["id"]
    gdms.reset_latency_s = 5
    clock = Clockwork(gdms)
    clock.at(100, lambda now: gdms.power_on(MAC))
    e = queue(pid)
    assert go(e, clock.factory(), connect) == "done" and phone_row(pid).state == "removed"
    assert gdms.was_reset(MAC) and gdms.devices == {}
    r = row(e).result["reset"]
    assert (r["code"], r["ended"], r["why"]) == ("reset", "finished", "") and 100 <= r["waited_s"] <= 125
    assert statuses(e) == [(1, "offline"), (2, "online"), (3, "online")] and [x["t"] for x in r["statuses"]][0] == 0 and rules.reset_words("reset") == CONFIRMED


def test_an_offline_phone_that_reconnects_but_whose_task_gdms_does_not_apply_ends_at_the_window(client, world, connected, gdms, eng, connect):
    base = f"/tenants/{world.a}"
    gdms.apply_pending_on_connect = False
    pid = add(client, base, site=world.a1, kind="user", user="u-ada-front").json()["id"]
    clock = Clockwork(gdms)
    clock.at(100, lambda now: gdms.power_on(MAC))
    e = queue(pid)
    assert go(e, clock.factory(), connect) == "done"
    assert not gdms.was_reset(MAC) and statuses(e) == [(1, "offline"), (1, "online"), (4, "online")]
    assert row(e).result["reset"]["task_status"] == 4 and 295 <= row(e).result["reset"]["waited_s"] <= 330


def test_the_operators_no_wait_does_not_wait_for_an_offline_phone_and_says_so(client, world, connected, gdms, eng, factory, connect, monkeypatch):
    monkeypatch.setattr(operator, "WAIT_S", 0)
    base = f"/tenants/{world.a}"
    add(client, base, site=world.a1, kind="user", user="u-ada-front")                 # offline
    plan = op(world, MAC, "--no-wait", "--dry-run", connect=connect, factory=factory)
    assert any("an offline phone is NOT waited for" in w for w in plan["would"]) and not [o for o in ops(gdms) if o == "task/add"]
    before = gdms.clock()
    done = op(world, MAC, "--no-wait", connect=connect, factory=factory)
    assert done["state"] == "done" and gdms.clock() - before < 10                    # one look, then on
    assert done["result"]["reset"]["text"] == ("The phone was offline when the reset was asked for, and the operator chose not to wait for it, so GDMS did not confirm it. "
                                              f"{DEAD}")
    assert last_removal().result["no_wait"] is True and last_removal().result["reset"]["ended"] == "skipped"
    assert done["steps"] == ["line_cleared", "reset_requested", "credential_done", "reset_checked", "device_deleted", "gdms_account_removed"] and gdms.devices == {}
    # (An online phone is waited for whatever --no-wait says: the option is about the phone that cannot answer.)
    again = add(client, base, mac=MAC2, sn=SN2, site=world.a1, kind="none").json()["id"]
    gdms.power_on(MAC2)
    gdms.reset_latency_s = 30
    before = gdms.clock()
    out = op(world, MAC2, "--no-wait", connect=connect, factory=factory)
    assert out["result"]["reset"]["text"] == CONFIRMED and gdms.clock() - before >= 30 and phone_row(again).state == "removed"


def test_the_operators_plan_says_the_order_and_what_is_waited_for(client, world, ada, gdms, eng, factory, connect):
    plan = op(world, MAC, "--dry-run", connect=connect, factory=factory)
    would = plan["would"]
    order = [next(i for i, w in enumerate(would) if key in w) for key in ("factory reset", "SIP password", "wait for the reset", "delete the phone in GDMS", "delete the GDMS SIP account")]
    assert order == sorted(order) and len(set(order)) == 5
    assert "up to 330 s" in would[order[2]] and "only after that wait" in would[order[3]] and "task/list status 3" in would[order[2]]
    short = op(world, MAC, "--dry-run", "--reset-timeout", "60", connect=connect, factory=factory)["would"]
    assert any("up to 60 s" in w for w in short)
    nowait = op(world, MAC, "--dry-run", "--no-wait", connect=connect, factory=factory)["would"]
    assert any("(--no-wait: one look, then on)" in w for w in nowait)
    plain = op(world, MAC, "--dry-run", "--no-reset", connect=connect, factory=factory)["would"]
    assert not any("wait for the reset" in w for w in plain)
    assert "task/add" not in ops(gdms) and engine_password(eng) == stored_password(world)


# ---- a restart in the middle of the wait, and the lease ----

class Crash(Exception):
    """The worker dies (its process is killed): nothing after this line runs, and nothing it had not committed is kept."""


def test_a_worker_that_restarts_in_the_middle_of_the_wait_goes_on_from_the_time_the_reset_was_asked_for_and_never_asks_again(client, world, ada, gdms, eng, connect):
    gdms.reset_latency_s = 150
    first = Clockwork(gdms)

    def die(now):
        raise Crash()

    first.at(60, die)
    e = queue(ada)
    with pytest.raises(Crash):
        go(e, first.factory(), connect)
    mid = row(e)
    assert mid.state == "queued" and mid.steps == ["line_cleared", "reset_requested", "credential_done"] and phone_row(ada).state == "removing"
    asked = mid.result["reset"]
    assert asked["waiting"] is True and asked["statuses"] == [{"t": 0, "task": 2, "device": "online"}] and gdms.devices                   # what was seen so far was kept; the device is still there
    assert ops(gdms).count("task/add") == 1 and "device/delete" not in ops(gdms) and engine_password(eng) == stored_password(world)
    # The lease still holds: another run (the worker's tick) does nothing at all.
    calls = len(gdms.calls)
    assert go(e, Clockwork(gdms).factory(), connect) == "queued" and len(gdms.calls) == calls
    # The lease runs out (the dead worker never renews it); a new worker takes over.
    with SystemSession() as s:
        s.get(Enrollment, e).next_try_at = enroll.utcnow()
        s.commit()
    second = Clockwork(gdms)
    assert go(e, second.factory(), connect) == "done" and phone_row(ada).state == "removed"
    done = row(e).result["reset"]
    assert ops(gdms).count("task/add") == 1 and ops(gdms).count("device/delete") == 1
    assert (done["code"], done["ended"]) == ("reset", "finished") and done["requested_at"] == asked["requested_at"]
    assert 150 <= done["waited_s"] <= 165 and 85 <= second.elapsed() <= 105                                  # from the request (not 60 + 150): the rest of the wait, not all of it again
    assert done["statuses"][0] == {"t": 0, "task": 2, "device": "online"} and done["statuses"][-1]["task"] == 3


def test_a_worker_that_restarts_after_the_window_has_passed_looks_once_and_finishes(client, world, ada, gdms, eng, connect):
    gdms.reset_latency_s = 100_000
    first = Clockwork(gdms)
    first.at(30, lambda now: (_ for _ in ()).throw(Crash()))
    e = queue(ada)
    with pytest.raises(Crash):
        go(e, first.factory(), connect)
    gdms.advance(600)                                                                # down for ten minutes
    with SystemSession() as s:
        s.get(Enrollment, e).next_try_at = enroll.utcnow()
        s.commit()
    second = Clockwork(gdms)
    before = gdms.now_ms
    assert go(e, second.factory(), connect) == "done" and gdms.now_ms - before < 5_000      # one look at the task (status 4: its window is long over), no more waiting
    r = row(e).result["reset"]
    assert (r["ended"], r["task_status"]) == ("status", 4) and r["waited_s"] >= 600 and ops(gdms).count("task/add") == 1
    assert row(e).result["reset"]["code"] == "requested" and phone_row(ada).state == "removed" and gdms.devices == {}


def test_the_lease_is_renewed_at_every_look_so_it_cannot_run_out_under_a_wait_that_is_still_going(client, world, ada, gdms, eng, connect, monkeypatch):
    """The first lease is 5 minutes and the wait is longer than that for a task GDMS keeps saying is running: another run that comes in after the first lease would
    have run out is still turned away."""
    e = queue(ada)
    base_now = enroll.utcnow() + timedelta(seconds=1)                                  # (after the enrollment was made: it is due)
    clock = Clockwork(gdms)
    monkeypatch.setattr(enroll, "utcnow", lambda: base_now + timedelta(seconds=clock.elapsed()))
    gdms.reset_latency_s = 100_000
    sticky(gdms, 2)
    other: List[Tuple[float, str, int]] = []

    def another_run(now):
        calls = len(gdms.calls)
        other.append((now, go(e, Clockwork(gdms).factory(), connect), len(gdms.calls) - calls))

    for at in (150, 290, 301, 312):                                                  # the last two are after the first lease would have ended
        clock.at(at, another_run)
    assert go(e, clock.factory(), connect) == "done"
    assert [(state, calls) for _t, state, calls in other] == [("queued", 0)] * 4 and other[-1][0] > enroll.LEASE_REMOVE_S
    assert ops(gdms).count("task/add") == 1 and ops(gdms).count("device/delete") == 1 and enroll.LEASE_REMOVE_S < retire.RESET_WAIT_MAX


def test_a_run_that_finds_the_enrollment_taken_over_stops_and_changes_nothing_more(client, world, ada, gdms, eng, connect):
    gdms.reset_latency_s = 100_000
    clock = Clockwork(gdms)

    def taken_over(now):                                                            # the lease ran out under it and another run claimed the enrollment: its value is not ours
        with SystemSession() as s:
            s.get(Enrollment, e).next_try_at = enroll.utcnow() + timedelta(hours=1)
            s.commit()

    clock.at(20, taken_over)
    e = queue(ada)
    assert go(e, clock.factory(), connect) == "queued"
    got = row(e)
    assert got.state == "queued" and got.steps == ["line_cleared", "reset_requested", "credential_done"] and "device/delete" not in ops(gdms) and gdms.devices and phone_row(ada).state == "removing"


def test_the_worker_takes_a_long_wait_in_slices_so_its_one_thread_is_not_held_and_the_reset_is_still_asked_once(client, world, ada, gdms, eng, connect):
    gdms.reset_latency_s = 150
    e = queue(ada)
    clock = Clockwork(gdms)
    runs = []
    for _ in range(20):
        with SystemSession() as s:
            s.get(Enrollment, e).next_try_at = enroll.utcnow()                           # (the few seconds the worker leaves between slices)
            s.commit()
            before = clock.elapsed()
            enroll.run_due(s, clock.factory(), connect)
            runs.append(clock.elapsed() - before)
        if len(runs) == 1:                                                                # after the first slice: the removal is as it was, waiting
            mid = row(e)
            assert mid.state == "queued" and mid.steps == ["line_cleared", "reset_requested", "credential_done"] and gdms.devices and phone_row(ada).state == "removing"
            assert mid.result["reset"]["waiting"] is True and mid.next_try_at > enroll.utcnow() and engine_password(eng) == stored_password(world)
        if row(e).state != "queued":
            break
    assert row(e).state == "done" and phone_row(ada).state == "removed" and len(runs) >= 5       # 150 s of waiting, in slices of about 30
    assert all(r <= enroll.WORKER_SLICE_S + 15 for r in runs) and max(runs) >= enroll.WORKER_SLICE_S
    assert ops(gdms).count("task/add") == 1 and ops(gdms).count("device/delete") == 1
    r = row(e).result["reset"]
    assert (r["code"], r["ended"]) == ("reset", "finished") and 150 <= r["waited_s"] <= 165 and r["statuses"][0]["t"] == 0


def test_the_lease_is_short_enough_for_a_restart_to_matter_and_the_wait_is_longer_than_it(client):
    assert enroll.LEASE_REMOVE_S == 300 < retire.RESET_WAIT_MAX + retire.RESET_GRACE_S and enroll.LEASE_ADD_S == 120


# ---- what the page and the rest of the app see during the wait ----

def test_while_the_reset_is_waited_for_the_card_says_so_the_password_is_already_changed_and_no_phone_is_added_for_the_user(client, world, ada, gdms, eng, connect):
    base = f"/tenants/{world.a}"
    gdms.reset_latency_s = 60
    clock = Clockwork(gdms)
    seen = {}

    def look(now):
        c = card(client, base, ada)
        seen["card"] = c
        seen["add"] = add(client, base, mac=MAC2, sn=SN2, site=world.a1, kind="user", user="u-ada-front")
        seen["list"] = client.get(f"{base}/phones", headers=auth("tech")).json()
        seen["done_before"] = card(client, base, ada)["enrollment"]["steps"]

    clock.at(30, look)
    e = queue(ada)
    assert go(e, clock.factory(), connect) == "done"
    c = seen["card"]
    assert c["state"] == "removing" and c["enrollment"]["kind"] == "remove"
    p = c["enrollment"]["progress"]
    assert (p["stage"], p["up_to_s"], p["password_changed"], p["phone_online"], p["task_status"]) == ("resetting", 300, True, True, 2) and p["requested_at"].endswith("+00:00")
    assert seen["done_before"] == ["line_cleared", "reset_requested", "credential_done"] and any(x["state"] == "removing" for x in seen["list"])
    # What the card's result says while the wait is under way is not a verdict: the reset is not over (it never says "did not confirm" before the wait has ended).
    assert c["enrollment"]["result"]["reset"] == {"code": "requested", "text": "A factory reset was asked for and GDMS has not finished it yet (the last status GDMS showed was 2). "
                                                                                 "The phone's password is already changed, so it cannot register."}
    # A phone for the same user is refused until the removal has finished: its account step would put the extension's new password into the phone that is leaving.
    assert seen["add"].status_code == 409 and seen["add"].json()["detail"]["code"] == "phone_leaving"
    assert "up to 5 minutes" in seen["add"].json()["detail"]["detail"] and ops(gdms).count("device/add") == 1
    after = card(client, base, ada)
    assert after["state"] == "removed" and after["enrollment"]["progress"] is None
    again = add(client, base, mac=MAC2, sn=SN2, site=world.a1, kind="user", user="u-ada-front")
    assert again.status_code == 201 or again.status_code == 202 or again.status_code == 200
    gdms.power_on(MAC2)
    assert card(client, base, again.json()["id"])["state"] == "ready" and gdms.held(MAC2) == engine_password(eng) == gdms_password(gdms)       # and it works


def test_a_phone_for_another_user_is_not_held_up_by_a_removal(client, world, ada, gdms, eng, connect):
    base = f"/tenants/{world.a}"
    gdms.reset_latency_s = 60
    clock = Clockwork(gdms)
    got = {}
    clock.at(30, lambda now: got.update(added=add(client, base, mac=MAC2, sn=SN2, site=world.a1, kind="user", user="u-ben-office")))
    e = queue(ada)
    assert go(e, clock.factory(), connect) == "done"
    assert got["added"].status_code in (200, 201, 202)


# ---- what is never reset, shared extensions, a removal that stopped ----

def test_an_extension_another_phone_uses_is_still_waited_for_and_its_password_is_left_alone(client, world, ada, gdms, eng, connect):
    base = f"/tenants/{world.a}"
    second_phone(client, world, gdms)
    old = engine_password(eng)
    gdms.reset_latency_s = 40
    seen = {}
    real = gdms.op_device_delete
    gdms.op_device_delete = lambda d, q: (seen.update(tasks=[t["status"] for t in gdms.tasks.values()]), real(d, q))[1]
    assert remove(client, base, ada).status_code == 202 and phone_row(ada).state == "removed"
    assert seen["tasks"] == [3] and engine_password(eng) == old and gdms.held(MAC2) == old                  # waited for, then deleted; the other phone not interrupted
    assert last_removal().steps == ["line_cleared", "reset_requested", "credential_done", "reset_checked", "device_deleted"]
    r = card(client, base, ada)["enrollment"]["result"]
    assert r["reset"]["text"] == CONFIRMED and r["credential"]["code"] == "shared" and r["credential"]["text"].endswith("The phone was reset after its line was cleared in GDMS, so it should hold no password.")


def test_an_extension_another_phone_uses_says_to_reset_by_hand_when_the_reset_was_not_confirmed(client, world, ada, gdms, eng):
    base = f"/tenants/{world.a}"
    second_phone(client, world, gdms)
    gdms.fail_reset = True
    assert remove(client, base, ada).status_code == 202
    r = card(client, base, ada)["enrollment"]["result"]
    assert r["reset"]["text"] == "GDMS did not confirm the reset (status 4). Reset it by hand before it goes anywhere else."
    assert r["credential"]["text"] == "This extension is shared with 1 other phone, so its password was not changed. The removed phone may still hold the password."


def test_a_removal_that_stopped_at_the_password_asked_for_the_reset_once_and_finishes_when_pressed_again(client, world, ada, gdms, eng, agent):
    """The engine does not answer when the password is to change: the removal stops there, with the reset asked for and the device still in GDMS (nothing was deleted
    before the credential). Remove again changes the password, waits out what is left of the reset, deletes the device: no second reset, no second delete."""
    base = f"/tenants/{world.a}"
    agent.fail_cache_after = agent.calls.count("cache")
    old = engine_password(eng)
    assert remove(client, base, ada).status_code == 202
    got = card(client, base, ada)
    assert got["state"] == "ready" and got["enrollment"]["steps"] == ["line_cleared", "reset_requested"] and got["enrollment"]["removal_stopped"] is True
    assert gdms.devices and ops(gdms).count("task/add") == 1 and "device/delete" not in ops(gdms)
    agent.fail_cache_after = None
    assert remove(client, base, ada).status_code == 202 and phone_row(ada).state == "removed"
    assert ops(gdms).count("task/add") == 1 and ops(gdms).count("device/delete") == 1 and engine_password(eng) != old
    assert last_removal().steps == ["line_cleared", "reset_requested", "credential_done", "reset_checked", "device_deleted", "gdms_account_removed"]
    assert last_removal().result["reset"]["code"] == "reset"                       # the task the first try asked for was followed to its end


# ---- the operator's control: a reset with the device kept ----

def probe(world, *args, mac=MAC, rc=0, connect=None, factory=None):
    out = __import__("io").StringIO()
    code = manage.main(["gdms", "reset-probe", world.a, mac, *args], out=out, connect=connect, gdms_client=factory)
    assert code == rc
    return json.loads(out.getvalue())


def test_the_probe_resets_an_online_phone_keeps_its_device_and_removes_nothing(client, world, ada, gdms, eng, factory, connect):
    old, before = engine_password(eng), gdms.clock()
    gdms.reset_latency_s = 25
    dry = probe(world, "--dry-run", connect=connect, factory=factory)
    assert dry["dry_run"] is True and "the device STAYS in GDMS" in dry["would"][0] and "task/add" not in ops(gdms) and not gdms.reset_log
    out = probe(world, connect=connect, factory=factory)
    assert out["removed"] is False and out["password_changed"] is False and out["phone"] == "00:0B:82:ED:16:CF"
    r = out["reset"]
    assert (r["code"], r["ended"], r["task_status"]) == ("reset", "finished", 3) and out["words"] == CONFIRMED
    assert [(x["task"]) for x in r["statuses"]] == [2, 3] and r["statuses"][0]["t"] == 0 and 25 <= r["statuses"][1]["t"] <= 40
    # Nothing else happened: the device and its account are in GDMS, the phone is `ready`, its password is as it was, nothing was deleted.
    assert gdms.was_reset(MAC) and BARE in gdms.devices and len(gdms.accounts) == 1 and phone_row(ada).state == "ready"
    assert engine_password(eng) == old == stored_password(world) and not {"device/delete", "sip/account/delete", "sip/account/edit"} & set(ops(gdms))
    with SystemSession() as s:
        assert s.execute(select(Enrollment).where(Enrollment.kind == "remove")).first() is None
        assert [a.detail["code"] for a in s.execute(select(AuditLog)).scalars() if a.action == "phone.reset_probed"] == ["reset"]
    assert gdms.clock() - before >= 25


def test_the_probe_of_a_phone_that_is_offline_waits_the_window_unless_told_not_to(client, world, connected, gdms, eng, factory, connect):
    base = f"/tenants/{world.a}"
    add(client, base, site=world.a1, kind="user", user="u-ada-front")
    before = gdms.clock()
    out = probe(world, connect=connect, factory=factory)
    assert out["reset"]["ended"] == "status" and out["reset"]["why"] == "offline" and out["words"] == "The phone was offline when the reset was asked for. GDMS did not confirm the reset (status 4)."
    assert 295 <= gdms.clock() - before <= 330 and BARE in gdms.devices
    quick = probe(world, "--no-wait", connect=connect, factory=factory)
    assert quick["reset"]["ended"] == "skipped" and quick["reset"]["waited_s"] == 0 and "chose not to wait" in quick["words"]


def test_the_probe_refuses_a_phone_photonvox_did_not_add_an_adopted_one_a_safety_line_one_that_is_busy_and_removes_nothing(client, world, ada, gdms, eng, factory, connect):
    with SystemSession() as s:
        s.get(Phone, uuid.UUID(ada)).adopted = True
        s.commit()
    got = probe(world, connect=connect, factory=factory)
    assert got["refused"]["code"] == "adopted" and "reset" not in got and "task/add" not in ops(gdms)
    with SystemSession() as s:
        p = s.get(Phone, uuid.UUID(ada))
        p.adopted, p.converted_at = False, None
        s.execute(__import__("sqlalchemy").text("update enrollment set steps = '[]'::jsonb where kind = 'add'"))              # PhotonVox never put it in GDMS
        s.commit()
    assert probe(world, connect=connect, factory=factory)["refused"]["code"] == "not_enrolled"
    with SystemSession() as s:
        s.execute(__import__("sqlalchemy").text("update enrollment set steps = '[\"device\"]'::jsonb where kind = 'add'"))
        s.get(Phone, uuid.UUID(ada)).model = "HT801V2"
        s.commit()
    assert probe(world, connect=connect, factory=factory)["refused"]["code"] == "safety_user"
    with SystemSession() as s:
        p = s.get(Phone, uuid.UUID(ada))
        p.model, p.state = "GRP2602G", "removing"
        s.commit()
    assert probe(world, connect=connect, factory=factory)["refused"]["code"] == "busy"
    with SystemSession() as s:
        p = s.get(Phone, uuid.UUID(ada))
        p.state, p.user_key, p.adopted, p.converted_at = "ready", "u-ada-front", False, enroll.utcnow()                         # a converted safety phone: never, whatever --elevator says
        p.model = "GRP2602G"
        s.commit()
    assert not [o for o in ops(gdms) if o in ("task/add", "device/delete")] and not gdms.reset_log and phone_row(ada).state == "ready"
    assert engine_password(eng) == stored_password(world) and BARE in gdms.devices


def test_the_probe_of_a_converted_safety_phone_is_refused_too(client, world, ada, gdms, eng, factory, connect, monkeypatch):
    monkeypatch.setattr(retire, "safety_line", lambda phone, doc: True)
    got = probe(world, connect=connect, factory=factory)
    assert got["refused"] == {"code": "safety_line", "detail": rules.SAFETY_LINE_SENTENCE} and "task/add" not in ops(gdms)


def test_the_probe_says_when_gdms_has_no_such_device_or_is_not_connected_and_checks_its_options(client, world, ada, gdms, eng, factory, connect):
    del gdms.devices[BARE]
    out = probe(world, connect=connect, factory=factory)
    assert out["reset"] == {"code": "not_reset", "why": "gone"} and out["words"].startswith("The phone was not reset: GDMS no longer had the phone")
    for bad in (("--reset-timeout",), ("--reset-timeout", "x"), ("--reset-timeout", "2"), ("--force",), ("--with-user",)):
        with pytest.raises(SystemExit):
            probe(world, *bad, connect=connect, factory=factory)
    with SystemSession() as s:
        s.execute(__import__("sqlalchemy").text("delete from gdms_connection"))
        s.commit()
    with pytest.raises(SystemExit):
        manage.main(["gdms", "reset-probe", world.a, MAC], out=__import__("io").StringIO(), connect=connect, gdms_client=factory)


# ---- review fixes (2026-12-20) ----

def test_pressing_remove_again_long_after_a_stopped_removal_asks_for_a_fresh_reset_instead_of_reading_the_old_task(client, world, ada, gdms, eng, agent):
    """The first removal asked for the reset and stopped at the password (the engine did not answer). An hour later the phone has registered again from GDMS (its device was
    never deleted): the old task, whatever it reads, says nothing about the phone now. Remove again asks for a new reset and waits for that one."""
    base = f"/tenants/{world.a}"
    old = engine_password(eng)
    gdms.reset_latency_s = 100_000                                                  # the phone never takes the first task: it ends 4 at its window, the phone is untouched
    agent.fail_cache_after = agent.calls.count("cache")
    assert remove(client, base, ada).status_code == 202
    first = last_removal()
    assert first.steps == ["line_cleared", "reset_requested"] and ops(gdms).count("task/add") == 1 and [t["status"] for t in gdms.tasks.values()] == [2]
    gdms.advance(3600)
    assert [t["status"] for t in gdms.tasks.values()] == [4] and not gdms.was_reset(MAC)
    gdms.reset_latency_s = 5
    agent.fail_cache_after = None
    assert remove(client, base, ada).status_code == 202 and phone_row(ada).state == "removed"
    assert ops(gdms).count("task/add") == 2 and ops(gdms).count("device/delete") == 1 and engine_password(eng) != old
    second = last_removal()
    assert second.id != first.id and second.result["reset"]["task_id"] != first.result["reset"]["task_id"]
    assert (second.result["reset"]["code"], second.result["reset"]["ended"]) == ("reset", "finished") and second.result["reset"]["statuses"][0]["t"] == 0
    assert second.steps == ["line_cleared", "reset_requested", "credential_done", "reset_checked", "device_deleted", "gdms_account_removed"]


def test_the_operators_answer_says_the_reset_is_not_over_when_the_removal_stopped_before_the_wait_and_carries_the_status_log(client, world, ada, gdms, eng, agent, factory, connect, monkeypatch):
    monkeypatch.setattr(operator, "WAIT_S", 0)
    agent.fail_cache_after = agent.calls.count("cache")
    stopped = op(world, MAC, connect=connect, factory=factory)
    assert stopped["state"] == "failed" and stopped["steps"] == ["line_cleared", "reset_requested"]
    text = stopped["result"]["reset"]["text"]
    assert text == "A factory reset was asked for and GDMS has not finished it yet." and "did not confirm" not in text and "by hand" not in text
    assert stopped["reset_log"]["code"] == "requested" and stopped["reset_log"]["waiting"] is True and stopped["reset_log"]["statuses"] == []
    agent.fail_cache_after = None
    gdms.reset_latency_s = 40
    done = op(world, MAC, connect=connect, factory=factory)
    log = done["reset_log"]
    assert done["state"] == "done" and (log["code"], log["ended"], log["task_status"], log["window_s"]) == ("reset", "finished", 3, 300) and 40 <= log["waited_s"] <= 55
    assert [x["task"] for x in log["statuses"]] == [2, 3] and set(log["statuses"][0]) == {"t", "task", "device"} and "password" not in json.dumps(done["reset_log"]).lower()


def test_the_probe_refuses_a_phone_the_operator_converted_and_one_with_a_run_queued_and_asks_nothing(client, world, ada, gdms, eng, factory, connect):
    with SystemSession() as s:
        p = s.get(Phone, uuid.UUID(ada))
        p.adopted, p.converted_at = False, enroll.utcnow()
        s.execute(__import__("sqlalchemy").text("update enrollment set steps = '[]'::jsonb where kind = 'add'"))             # PhotonVox never put it in GDMS: a desk phone taken over
        s.commit()
    got = probe(world, connect=connect, factory=factory)
    assert got["refused"]["code"] == "not_added" and "converted" in got["refused"]["detail"] and "reset" not in got and "task/add" not in ops(gdms)
    with SystemSession() as s:
        s.get(Phone, uuid.UUID(ada)).converted_at = None
        s.execute(__import__("sqlalchemy").text("update enrollment set steps = '[\"device\"]'::jsonb where kind = 'add'"))
        s.add(Enrollment(tenant_id=s.get(Phone, uuid.UUID(ada)).tenant_id, phone_id=uuid.UUID(ada), kind="remove", state="queued"))
        s.commit()
    assert probe(world, connect=connect, factory=factory)["refused"]["code"] == "busy" and "task/add" not in ops(gdms) and not gdms.reset_log
