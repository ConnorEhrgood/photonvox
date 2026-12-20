"""The wait for a factory reset (app/phones/retire.py `watch`, CRITICAL; docs/GDMS.md section 9), on its own against the fake GDMS's task lifecycle: every way it ends, what it
records of what it saw (`statuses`, the seconds since the request), how it measures from the recorded request time, and that it never goes on for ever.

Time here is the fake GDMS's: the client's sleep advances it."""
from __future__ import annotations

from typing import Any, Dict, List

import pytest

from app.gdms.client import Credentials, GdmsClient
from app.models import Enrollment, Phone
from app.phones import enroll, retire, rules
from tests.fake_gdms import FakeGdms

MAC, SN = "000B82ED16CF", "20EYZK0JA0ED16CF"
LEAVE = rules.Leaving(adopted=False, enrolled=True, safety=False, has_extension=True, with_user=False, original_extension=False, others=0)


class Rig:
    """A fake GDMS with one device, a client that spends fake time when it sleeps, and the callbacks `watch` is given (what they were told, in order)."""

    def __init__(self, online: bool = True, sleep=None) -> None:
        self.fake = FakeGdms()
        self.sleeps: List[float] = []
        self.saved: List[Dict[str, Any]] = []
        self.renewed = 0
        self.hook = None
        creds = Credentials(host="www.gdms.cloud", client_id=self.fake.client_id, client_secret=self.fake.client_secret, username=self.fake.username,
                            password_hash=self.fake.password_hash, org_id=self.fake.org_id)
        self.client = GdmsClient(creds, transport=self.fake, clock=self.fake.clock, sleep=sleep or self._sleep, retries=0)
        site = self.client.site_add("Hickory", None)
        self.client.device_add(MAC, SN, site, "Visitor")
        if online:
            self.fake.power_on(MAC)
        self.phone = Phone(mac=MAC)

    def _sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.fake.advance(seconds)
        if self.hook:
            self.hook(self.fake.clock())

    def ask(self) -> Dict[str, Any]:
        return retire.ask(self.phone, self.client, LEAVE, False)

    def watch(self, asked=None, cap=retire.RESET_WAIT_S, skip=False, slice_s=None) -> Dict[str, Any]:
        return retire.watch(self.client, self.phone, asked or self.ask(), cap, skip, lambda s: self.saved.append(dict(s)), self._renew, slice_s)

    def _renew(self) -> None:
        self.renewed += 1


def test_a_reset_that_finishes_is_seen_the_first_time_gdms_says_3_and_only_then_is_it_called_reset():
    rig = Rig()
    rig.fake.reset_latency_s = 40
    out = rig.watch()
    assert (out["code"], out["ended"], out["task_status"], out["waiting"]) == ("reset", "finished", 3, False) and 40 <= out["waited_s"] <= 55
    assert [(e["task"], e["device"]) for e in out["statuses"]] == [(2, "online"), (3, "online")] and out["statuses"][0]["t"] == 0 and 40 <= out["statuses"][1]["t"] <= 55
    assert rig.fake.was_reset(MAC) and out["window_s"] == 300
    assert [s["task_status"] for s in rig.saved] == [2, 3] and rig.renewed == len(rig.sleeps)          # each change is saved as it is seen; the lease is renewed at every look that goes on
    assert rig.sleeps[:10] == [retire.RESET_POLL_FAST_S] * 10 and set(rig.sleeps[10:]) == {retire.RESET_POLL_S}      # quick at first, then gently


def test_a_reset_that_ends_without_finishing_is_not_called_reset_and_ends_the_wait_at_once():
    rig = Rig()
    rig.fake.fail_reset = True
    out = rig.watch()
    assert (out["code"], out["ended"], out["task_status"]) == ("requested", "status", 4) and out["waited_s"] <= 12 and not rig.fake.was_reset(MAC)
    assert out["why"] == "unconfirmed" and "went_offline" not in out


def test_a_status_that_stays_running_past_the_window_ends_the_wait_at_the_window_and_the_one_look_after_it():
    rig = Rig()
    real = rig.fake.op_task_list
    rig.fake.op_task_list = lambda d, q: {**real(d, q), "result": [{**r, "status": 2} for r in real(d, q)["result"]]}       # GDMS keeps saying "under way"
    rig.fake.reset_latency_s = 100_000
    out = rig.watch()
    assert (out["code"], out["ended"], out["task_status"]) == ("requested", "window", 2)
    assert retire.RESET_WINDOW_S <= out["waited_s"] <= retire.RESET_WINDOW_S + retire.RESET_GRACE_S + retire.RESET_POLL_S
    assert [e["task"] for e in out["statuses"]] == [2]                                                  # only changes are kept, not every look


def test_the_window_is_the_tasks_own_and_the_operators_limit_can_be_shorter():
    rig = Rig()
    asked = rig.ask()
    rig.fake.tasks[asked["task_id"]]["end"] = rig.fake.tasks[asked["task_id"]]["start"] + 60_000       # a task with a one-minute window
    rig.fake.reset_latency_s = 100_000
    out = rig.watch(asked)
    assert out["window_s"] == 60 and (out["ended"], out["task_status"]) == ("status", 4)                # (the fake ends it at its window: 4)
    other = Rig()
    other.fake.reset_latency_s = 100_000
    cut = other.watch(cap=20)
    assert cut["ended"] == "timeout" and 20 <= cut["waited_s"] <= 31 and cut["task_status"] == 2


def test_a_phone_offline_when_asked_is_waited_for_like_any_other_and_reset_if_it_connects_inside_the_window():
    rig = Rig(online=False)
    rig.fake.apply_pending_on_connect = True
    rig.hook = lambda now: rig.fake.power_on(MAC) if now - rig.t0 >= 100 and not rig.fake.was_reset(MAC) and rig.fake.devices[MAC]["status"] != 1 else None
    asked = rig.ask()
    rig.t0 = rig.client.clock()
    assert asked["why"] == "offline" and asked["phone_online"] is False
    out = rig.watch(asked)
    assert (out["code"], out["ended"]) == ("reset", "finished") and 100 <= out["waited_s"] <= 125 and rig.fake.was_reset(MAC)
    assert [(e["task"], e["device"]) for e in out["statuses"]]== [(1, "offline"), (2, "online"), (3, "online")]      # what a person would want to read back: it was waiting, then the phone came, then it finished


def test_a_phone_that_never_comes_back_is_waited_for_until_the_window_ends():
    rig = Rig(online=False)
    out = rig.watch()
    assert out["code"] == "requested" and out["why"] == "offline" and out["ended"] == "status" and out["task_status"] == 4 and 295 <= out["waited_s"] <= 315
    assert [(e["task"], e["device"]) for e in out["statuses"]] == [(1, "offline"), (4, "offline")]


def test_the_operators_no_wait_looks_once_for_a_phone_that_is_offline_and_never_for_one_that_is_online():
    rig = Rig(online=False)
    out = rig.watch(skip=True)
    assert out["ended"] == "skipped" and out["code"] == "requested" and out["waited_s"] == 0 and rig.sleeps == [] and out["statuses"] == [{"t": 0, "task": 1, "device": "offline"}]
    online = Rig()
    online.fake.reset_latency_s = 20
    done = online.watch(skip=True)
    assert done["ended"] == "finished" and done["waited_s"] >= 20                                         # an online phone is waited for whatever --no-wait says


def test_a_device_that_is_gone_ends_the_wait_because_the_task_cannot_go_on_without_it():
    rig = Rig()
    rig.fake.reset_latency_s = 100_000
    rig.fake.delete_cancels_pending = False
    rig.hook = lambda now: rig.fake.devices.pop(MAC, None)
    out = rig.watch()
    assert out["ended"] == "device_gone" and out["task_status"] == 2 and out["statuses"][-1]["device"] == "missing"


def _without_task_id(rig):
    real = rig.fake.op_task_add
    rig.fake.op_task_add = lambda d, q: {k: v for k, v in real(d, q).items() if k != "taskId"}          # GDMS's answer carried no task id: there is nothing to read


def test_without_a_task_id_only_the_phone_can_be_watched_and_going_offline_is_not_proof():
    rig = Rig()
    _without_task_id(rig)
    out = rig.watch()
    assert out["task_id"] is None and (out["code"], out["ended"], out["why"], out["went_offline"]) == ("requested", "restarting", "restarting", True)
    assert [e["task"] for e in out["statuses"]] == [None, None] and "task_status" in out


def test_without_a_task_id_and_nothing_changing_the_wait_is_short():
    rig = Rig(online=False)
    _without_task_id(rig)
    out = rig.watch()
    assert (out["ended"], out["code"]) == ("untracked", "requested") and retire.RESET_UNTRACKED_S <= out["waited_s"] <= retire.RESET_UNTRACKED_S + retire.RESET_POLL_S
    unsynchronized = Rig()
    _without_task_id(unsynchronized)
    unsynchronized.fake.devices[MAC]["isSynchronized"] = 0                                              # an online phone that has stopped following its configuration restarted too
    assert unsynchronized.watch()["ended"] == "restarting"


def test_a_look_that_fails_is_not_evidence_either_way():
    rig = Rig()
    rig.fake.reset_latency_s = 20
    asked = rig.ask()
    rig.fake.fail += [("task/list", "down"), ("device/list", "down")]                                   # the first look sees nothing at all
    out = rig.watch(asked)
    assert out["ended"] == "finished" and out["statuses"][0]["t"] >= retire.RESET_POLL_FAST_S - 1        # nothing was recorded for the look that failed
    half = Rig()
    asked = half.ask()
    half.fake.fail.append(("task/list", "down"))                                                        # the task is not read but the phone is
    out = half.watch(asked)
    assert out["statuses"][0] == {"t": 0, "task": None, "device": "online"} and out["ended"] == "finished"
    other = Rig()
    other.fake.reset_latency_s = 20
    asked = other.ask()
    other.fake.fail.append(("device/list", "down"))                                                     # the phone is not read but the task is
    assert other.watch(asked)["statuses"][0] == {"t": 0, "task": 2, "device": None}


def test_a_wait_that_resumes_goes_on_from_the_recorded_time_and_keeps_what_was_seen():
    rig = Rig()
    rig.fake.reset_latency_s = 100
    asked = rig.ask()
    first = dict(asked)
    rig.fake.advance(60)
    mid = retire.watch(rig.client, rig.phone, {**first, "statuses": [{"t": 0, "task": 2, "device": "online"}]}, retire.RESET_WAIT_S, False, lambda s: None, lambda: None)
    assert mid["ended"] == "finished" and 100 <= mid["waited_s"] <= 115 and mid["statuses"][0] == {"t": 0, "task": 2, "device": "online"}       # not 60 + 100: from the request
    assert mid["requested_at"] == asked["requested_at"]
    late = Rig()
    asked = late.ask()
    late.fake.reset_latency_s = 100_000
    late.fake.advance(400)                                                                              # the worker was down for longer than the window
    before = late.fake.now_ms
    over = late.watch(asked)
    assert over["ended"] == "status" and over["task_status"] == 4 and late.fake.now_ms == before and over["waited_s"] >= 400       # one look, no more waiting


def test_the_workers_slice_leaves_the_wait_and_it_is_taken_up_again_from_the_recorded_time():
    rig = Rig()
    rig.fake.reset_latency_s = 100
    asked = rig.ask()
    with pytest.raises(enroll.Waiting):
        rig.watch(asked, slice_s=20)
    assert 20 <= rig.fake.clock() - asked["requested_at"] <= 35 and rig.saved and rig.saved[-1]["statuses"] == [{"t": 0, "task": 2, "device": "online"}]
    left = rig.saved[-1]                                                                   # what the removal's result holds when the worker comes back
    again = rig.watch(left, slice_s=500)                                                   # (a slice longer than the wait never leaves it)
    assert again["ended"] == "finished" and 100 <= again["waited_s"] <= 115 and again["requested_at"] == asked["requested_at"]
    over = Rig()
    over.fake.reset_latency_s = 100_000
    sticky_end = over.watch(over.ask(), cap=10, slice_s=60)                                # the limit ends it before the slice does
    assert sticky_end["ended"] == "timeout"


def test_a_result_written_before_the_wait_had_a_clock_waits_from_now():
    rig = Rig()
    rig.fake.reset_latency_s = 10
    old = {"code": "requested", "why": "unconfirmed", "phone_online": True, "task_id": rig.client.factory_reset(MAC)}
    out = rig.watch(old)
    assert out["ended"] == "finished" and out["requested_at"] == pytest.approx(rig.fake.clock() - out["waited_s"], abs=15)


def test_the_log_of_statuses_is_kept_small(monkeypatch):
    monkeypatch.setattr(retire, "STATUS_LOG_MAX", 2)
    rig = Rig()
    rig.fake.reset_latency_s = 25
    out = rig.watch({**rig.ask(), "statuses": [{"t": 0, "task": 1, "device": "offline"}, {"t": 1, "task": 2, "device": "offline"}]})
    assert len(out["statuses"]) == 2 and out["statuses"][-1]["task"] == 3


def test_a_clock_that_does_not_move_cannot_hold_the_wait_for_ever():
    rig = Rig(sleep=lambda s: None)
    rig.fake.reset_latency_s = 100_000
    out = rig.watch()
    assert out["ended"] == "timeout" and out["waited_s"] == 0 and sum(1 for c in rig.fake.calls if c[1] == "task/list") == retire.RESET_LOOKS_MAX


def test_the_wait_the_operator_asks_for_is_kept_within_what_makes_sense():
    assert retire.clamp(None) == retire.clamp(0) == retire.clamp("soon") == retire.RESET_WAIT_S == 330
    assert retire.clamp(1) == retire.RESET_WAIT_MIN and retire.clamp(10_000) == retire.RESET_WAIT_MAX and retire.clamp(60) == 60 and retire.clamp("90") == 90


def test_the_pages_progress_is_there_only_while_the_removal_waits_for_the_reset():
    def removal(**kw):
        base = dict(kind="remove", state="queued", steps=["reset_requested"], result={"reset": {"code": "requested", "phone_online": True, "task_id": 7, "window_s": 300,
                                                                                               "requested_at_utc": "2026-12-20T10:00:00+00:00", "task_status": 2}})
        return Enrollment(**{**base, **kw})
    assert retire.progress(removal()) == {"stage": "resetting", "requested_at": "2026-12-20T10:00:00+00:00", "up_to_s": 300, "password_changed": False, "task_status": 2, "phone_online": True}
    changed = removal(steps=["reset_requested", "credential_done"], result={**removal().result, "credential": {"code": "rotated"}})
    assert retire.progress(changed)["password_changed"] is True
    user = removal(steps=["reset_requested", "credential_done"], result={**removal().result, "credential": {"code": "user_removed"}})
    assert retire.progress(user)["password_changed"] is True
    kept = removal(steps=["reset_requested", "credential_done"], result={**removal().result, "credential": {"code": "shared"}})
    assert retire.progress(kept)["password_changed"] is False                                           # said only when it is true
    short = removal(result={**removal().result, "reset_wait_s": 60})
    assert retire.progress(short)["up_to_s"] == 60
    assert retire.progress(removal(kind="add")) is None and retire.progress(removal(state="failed")) is None and retire.progress(removal(steps=[])) is None
    assert retire.progress(removal(steps=["reset_requested", "reset_checked"])) is None
    assert retire.progress(removal(result={"reset": {"code": "not_reset", "why": "gone"}})) is None and retire.progress(removal(result={})) is None


def test_a_removals_words_say_what_gdms_confirmed_and_what_the_password_came_to():
    waited = {"code": "requested", "why": "unconfirmed", "task_status": 4, "ended": "status"}
    said = retire.words({"reset": waited, "credential": {"code": "rotated"}})
    assert said["reset"]["text"] == ("GDMS did not confirm the reset (status 4). The phone's password was changed so it cannot register; reset it by hand before it goes anywhere else.")
    kept = retire.words({"reset": waited, "credential": {"code": "shared", "others": 1}})
    assert kept["reset"]["text"] == "GDMS did not confirm the reset (status 4). Reset it by hand before it goes anywhere else." and kept["credential"]["text"].endswith("may still hold the password.")
    assert retire.words({"reset": waited})["reset"]["text"] == "GDMS did not confirm the reset (status 4)."        # the password not decided yet: nothing is said of it
    assert retire.words({"reset": {"code": "reset"}, "credential": {"code": "rotated"}})["reset"]["text"] == "The phone was reset (GDMS confirmed)."
    assert retire.words({"reset": {"code": "requested", "why": "offline", "task_status": 1, "ended": "status"}, "credential": {"code": "user_removed"}})["reset"]["text"].startswith(
        "The phone was offline when the reset was asked for. GDMS did not confirm the reset (status 1). The phone's password was changed")


def _status_3_only_after(rig, seconds_after_end):
    """GDMS keeps saying 2 and says 3 only `seconds_after_end` after the task's endTime (the window): a late word."""
    real = rig.fake.op_task_list
    rig.fake.reset_latency_s = 100_000

    def listed(d, q):
        out = real(d, q)
        return {**out, "result": [{**r, "status": 3 if rig.fake.now_ms >= r["endTime"] + seconds_after_end * 1000 else 2} for r in out["result"]]}
    rig.fake.op_task_list = listed


def test_a_status_3_that_comes_a_few_seconds_after_the_window_is_still_seen_in_the_one_look_after_it():
    rig = Rig()
    _status_3_only_after(rig, 8)                                                                       # at 308 s: inside RESET_GRACE_S (15)
    out = rig.watch()
    assert (out["code"], out["ended"], out["task_status"]) == ("reset", "finished", 3)
    assert retire.RESET_WINDOW_S < out["waited_s"] <= retire.RESET_WINDOW_S + retire.RESET_GRACE_S


def test_a_status_3_that_comes_after_the_window_and_the_one_look_after_it_is_not_waited_for():
    rig = Rig()
    _status_3_only_after(rig, retire.RESET_GRACE_S + 10)
    out = rig.watch()
    assert (out["code"], out["ended"], out["task_status"]) == ("requested", "window", 2)
    assert retire.RESET_WINDOW_S + retire.RESET_GRACE_S <= out["waited_s"] < retire.RESET_WINDOW_S + retire.RESET_GRACE_S + retire.RESET_POLL_S


def test_a_removal_that_has_not_waited_yet_is_not_said_to_have_failed_to_confirm_the_reset():
    pending = {"reset": {"code": "requested", "why": "unconfirmed", "task_id": 7, "waiting": True, "task_status": 2}, "credential": {"code": "rotated", "others": 0}}
    said = retire.words(pending)["reset"]["text"]
    assert said == "A factory reset was asked for and GDMS has not finished it yet (the last status GDMS showed was 2). The phone's password is already changed, so it cannot register."
    assert "did not confirm" not in said
    assert retire.words({"reset": {"code": "requested", "waiting": True}})["reset"]["text"] == "A factory reset was asked for and GDMS has not finished it yet."
    done = retire.words({"reset": {**pending["reset"], "waiting": False, "ended": "window"}, "credential": pending["credential"]})["reset"]["text"]
    assert done.startswith("GDMS did not confirm the reset (status 2).")
