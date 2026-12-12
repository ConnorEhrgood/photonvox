"""The answer caches of /v1/summary (app/routes/summary.py) and /monitor/customers (app/routes/monitor.py), with no database
(docs/STEP5-PLAN.md WP11). FastAPI runs both routes in its threadpool, and the PhotonID account app asks /v1/summary for many people at
once: keeping an answer while another thread keeps or reads its own never fails. Before their locks, a thread dropping stale answers
while another kept one raised "dictionary changed size during iteration" (or KeyError, two threads dropping the same answer): a 500 for
that request, as WP10's review found in the PhotonConsole feed's cache (tests/unit/test_console_route.py)."""
from __future__ import annotations

import sys
import threading
import uuid

import pytest

from app.routes import monitor, summary


@pytest.mark.parametrize("route", [summary, monitor], ids=["summary", "monitor"])
def test_answers_are_kept_and_dropped_safely_from_many_threads(route, monkeypatch):
    monkeypatch.setattr(route, "_cache", {})
    clock = [1000.0]
    monkeypatch.setattr(route.time, "monotonic", lambda: clock[0])
    keys = [("person", str(uuid.uuid4())) for _ in range(64)]
    errors, start = [], threading.Barrier(8)

    def ask(n):
        start.wait()
        try:
            for i in range(400):
                key = keys[(n * 7 + i) % len(keys)]
                assert route._cached(key, lambda: {"for": key}) == {"for": key}
                clock[0] += route.CACHE_S / 10          # answers go stale, and are dropped, as others are kept
        except Exception as e:                          # noqa: BLE001 (what the threadpool would have turned into a 500)
            errors.append(repr(e))

    switch = sys.getswitchinterval()
    sys.setswitchinterval(1e-6)                         # switch threads as often as the interpreter can
    try:
        threads = [threading.Thread(target=ask, args=(n,)) for n in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
    finally:
        sys.setswitchinterval(switch)
    assert errors == []


@pytest.mark.parametrize("route", [summary, monitor], ids=["summary", "monitor"])
def test_a_fresh_answer_is_served_from_the_cache_and_a_stale_one_is_built_again(route, monkeypatch):
    monkeypatch.setattr(route, "_cache", {})
    clock = [50.0]
    monkeypatch.setattr(route.time, "monotonic", lambda: clock[0])
    built = []

    def build():
        built.append(clock[0])
        return {"n": len(built)}
    assert route._cached(("k",), build) == {"n": 1}
    clock[0] += route.CACHE_S - 0.5
    assert route._cached(("k",), build) == {"n": 1}
    clock[0] += 0.5
    assert route._cached(("k",), build) == {"n": 2}
    assert built == [50.0, 50.0 + route.CACHE_S]
