"""The PhotonConsole feed route's answer cache (app/routes/console.py; STEP5-PLAN WP10, its review): FastAPI runs the route in its
threadpool, and several organizations' polls land together, so keeping an answer while another thread keeps or reads its own never fails.
Before the lock, two threads dropping the same stale answer raised KeyError, and one dropping while another kept raised "dictionary changed
size during iteration": a 500 for that poll. tests/api/test_console_feed_api.py tests the cache through the route."""
from __future__ import annotations

import sys
import threading
import uuid

from app.routes import console


def test_answers_are_kept_and_dropped_safely_from_many_threads(monkeypatch):
    monkeypatch.setattr(console, "_cache", {})
    clock = [1000.0]
    monkeypatch.setattr(console.time, "monotonic", lambda: clock[0])
    orgs = [(uuid.uuid4(), "") for _ in range(64)]
    errors, start = [], threading.Barrier(8)

    def poll(n):
        start.wait()
        try:
            for i in range(400):
                key = orgs[(n * 7 + i) % len(orgs)]
                if console._cached(key) is None:
                    console._keep(key, {"org": str(key[0])})
                clock[0] += console.CACHE_S / 50          # answers go stale as others are kept
        except Exception as e:                            # noqa: BLE001 (what the threadpool would have turned into a 500)
            errors.append(repr(e))

    switch = sys.getswitchinterval()
    sys.setswitchinterval(1e-6)                           # switch threads as often as the interpreter can
    try:
        threads = [threading.Thread(target=poll, args=(n,)) for n in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
    finally:
        sys.setswitchinterval(switch)
    assert errors == []
    console._keep((uuid.uuid4(), ""), {})                 # the next answer kept drops every one gone stale meanwhile
    assert all(clock[0] - t < console.CACHE_S for t, _b in console._cache.values()), "only fresh answers are kept"


def test_a_fresh_answer_is_served_and_a_stale_one_is_not(monkeypatch):
    monkeypatch.setattr(console, "_cache", {})
    clock = [50.0]
    monkeypatch.setattr(console.time, "monotonic", lambda: clock[0])
    a, b = (uuid.uuid4(), ""), (uuid.uuid4(), "America/Chicago")
    console._keep(a, {"n": 1})
    clock[0] += console.CACHE_S - 0.5
    assert console._cached(a) == {"n": 1} and console._cached(b) is None
    clock[0] += 0.5
    assert console._cached(a) is None
    console._keep(b, {"n": 2})
    assert list(console._cache) == [b], "the stale answer is dropped when another is kept"
