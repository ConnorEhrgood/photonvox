"""app.throttle: the sliding window, the sweep, the client key, and the same from several threads at once."""
import itertools
import sys
import threading
import time
from collections import deque

import pytest
from fastapi import HTTPException

from app.throttle import Throttle, client_key


class Req:
    def __init__(self, host): self.client = type("C", (), {"host": host})() if host else None


def test_client_keys_group_ipv6_by_prefix_and_pass_others_through():
    assert client_key(Req("203.0.113.9")) == "203.0.113.9"
    assert client_key(Req("2001:db8:1:2:3:4:5:6")) == client_key(Req("2001:db8:1:2:ffff::1")) == "2001:db8:1:2::/64"
    assert client_key(Req("fe80::1%eth0")) == "fe80::/64"
    assert client_key(Req("not-an-ip")) == "not-an-ip"
    assert client_key(Req(None)) == "unknown"


def test_the_window_slides_and_forgotten_keys_are_swept():
    now = [0.0]
    t = Throttle(2, 10, clock=lambda: now[0])
    assert t.allow("a") and t.allow("a") and not t.allow("a")
    assert t.allow("b")
    now[0] = 11
    assert t.allow("a")                          # a's old hits aged out
    now[0] = 30
    t.allow("c")                                 # the sweep drops keys whose window has emptied
    assert set(t.hits) == {"c"}


def test_check_raises_429_when_over_the_limit():
    t = Throttle(1, 60)
    t.check(Req("1.2.3.4"))
    with pytest.raises(HTTPException) as e:
        t.check(Req("1.2.3.4"))
    assert e.value.status_code == 429


def test_only_the_hits_that_have_aged_out_are_forgotten():
    now = [0.0]
    t = Throttle(2, 10, clock=lambda: now[0])
    assert t.allow("a")
    now[0] = 8
    assert t.allow("a") and not t.allow("a")
    now[0] = 11                                   # the hit at 0 is out of the window, the one at 8 is not
    assert t.allow("a") and not t.allow("a")


# ---- from several threads at once (FastAPI runs the sync routes that ask a throttle in its threadpool) ----
# Before the lock, the first three failed on every run: the sweep walked the keys while another thread added one ("dictionary changed size
# during iteration"), and two threads dropped the same aged-out hit, so one key let a request through past its limit. The last holds the
# limit exactly with many threads on one key (the lock makes the check and the hit one step).

def hammer(threads, work):
    """Runs work(n) on `threads` threads started together, switching threads as often as the interpreter can; the errors they raised."""
    errors, start = [], threading.Barrier(threads)

    def run(n):
        start.wait()
        try:
            work(n)
        except Exception as e:                    # noqa: BLE001 (what the threadpool would have turned into a 500)
            errors.append(repr(e))

    switch = sys.getswitchinterval()
    sys.setswitchinterval(1e-6)
    try:
        ts = [threading.Thread(target=run, args=(n,)) for n in range(threads)]
        for t in ts:
            t.start()
        for t in ts:
            t.join()
    finally:
        sys.setswitchinterval(switch)
    return errors


def test_many_threads_with_new_keys_while_the_sweep_runs():
    """Keys a stranger makes up (a guessed token, an address) arrive from every thread while the sweep forgets the old ones."""
    for _round in range(3):
        clock = [0.0]
        t = Throttle(3, 1.0, clock=lambda: clock[0])
        names = itertools.count()

        def work(n):
            for _ in range(2000):
                assert t.allow(f"k{next(names)}"), "a new key is always allowed"
                clock[0] += 0.01                  # the window empties every 100 calls, so the sweep runs throughout
        assert hammer(8, work) == []
        assert len(t.hits) <= 8 * 2000


def test_one_key_from_many_threads_as_its_hits_age_out():
    """One organization's polls (or one address's pairing attempts) on every thread, its hits ageing out and the sweep forgetting it."""
    for _round in range(3):
        clock = [0.0]
        t = Throttle(2, 1.0, clock=lambda: clock[0])

        def work(n):
            for _ in range(3000):
                t.allow("same")
                clock[0] += 0.3
        assert hammer(8, work) == []


class SlowDeque(deque):
    """A key's hits that hand the interpreter to another thread each time the oldest is read: between a thread finding the oldest hit
    aged out and dropping it."""

    def __getitem__(self, i):
        value = super().__getitem__(i)
        time.sleep(0.005)
        return value


def test_two_threads_never_drop_the_same_aged_out_hit():
    """One hit aged out, one still in the window, room for one more: exactly one of two requests at once is allowed. Without the lock both
    found the old hit aged out and each dropped one (the second, the hit still in the window), so both were allowed."""
    clock = [0.0]
    t = Throttle(2, 10.0, clock=lambda: clock[0])
    assert t.allow("k")                           # at 0
    clock[0] = 9.0
    assert t.allow("k")                           # at 9: the limit
    clock[0] = 10.5
    assert t.allow("other")                       # the sweep runs now (and keeps k: its last hit is recent), not during the race
    t.hits["k"] = SlowDeque(t.hits["k"])
    clock[0] = 10.6                               # the hit at 0 has aged out, the one at 9 has not
    allowed = []
    assert hammer(2, lambda n: allowed.append(t.allow("k"))) == []
    assert sorted(allowed) == [False, True]
    assert list(t.hits["k"]) == [9.0, 10.6]


def test_the_limit_holds_exactly_under_concurrent_use():
    for _round in range(20):
        t = Throttle(40, 60.0, clock=lambda: 5.0)
        allowed = [0] * 8

        def work(n):
            for _ in range(25):
                allowed[n] += t.allow("same")
        assert hammer(8, work) == []
        assert sum(allowed) == 40


def test_asking_whether_a_key_is_full_counts_nothing_and_forgets_with_the_window():
    clock = [0.0]
    t = Throttle(2, 10.0, clock=lambda: clock[0])
    assert not t.full("k") and "k" not in t.hits
    assert t.allow("k") and not t.full("k") and t.allow("k")
    assert t.full("k") and t.full("k") and not t.full("other") and len(t.hits["k"]) == 2
    clock[0] = 10.5
    assert not t.full("k")
