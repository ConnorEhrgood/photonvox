"""The PhotonConsole feed route's own parts with no database (app/routes/console.py; STEP5-PLAN WP10, its review); tests/api/
test_console_feed_api.py tests them through the route.
- The answer cache: FastAPI runs the route in its threadpool, and several organizations' polls land together, so keeping an answer while
  another thread keeps or reads its own never fails. Before the lock, two threads dropping the same stale answer raised KeyError, and one
  dropping while another kept raised "dictionary changed size during iteration": a 500 for that poll.
- The default timezone, the main site's: where most of the published document's phones are, whatever order the sites' ids sort in (the
  document is stored as JSONB, which reorders an object's keys; the first site stored was whichever id sorted first)."""
from __future__ import annotations

import sys
import threading
import uuid

from app.document.model import PhoneSystem as Document
from app.models import Site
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


def _doc(sites, users, doors=()):
    place = {"emergency_location": "main", "emergency_number": "+17245550100", "caller_id": "+17245550100"}
    return Document.model_validate({
        "sites": {k: place for k in sites},
        "users": {f"u{e}": {"name": f"Person {e}", "site": k, "extension": e} for e, k in users},
        "doors": {f"d{e}": {"name": f"Door {e}", "site": k, "extension": e, "open": {"user": f"u{users[0][0]}"}} for e, k in doors}})


def test_the_default_timezone_is_where_most_of_the_documents_phones_are():
    low, high, third = "00000000-0000-4000-8000-000000000001", "ffffffff-ffff-4fff-8fff-ffffffffffff", "77777777-7777-4777-8777-777777777777"
    sites = {low: Site(id=uuid.UUID(low), timezone="America/Chicago", status="active"),
             high: Site(id=uuid.UUID(high), timezone="America/New_York", status="active"),
             third: Site(id=uuid.UUID(third), timezone="Mars/Olympus", status="active")}
    zones = console._zones(sites)
    assert list(zones) == ["America/Chicago", "America/New_York"]
    # The sites as a published document comes back from its JSONB column: by id, whatever order they were written in.
    main_office = _doc([low, high], [("101", high), ("102", high), ("103", high), ("200", low)], [("150", low)])
    assert console._main(main_office, sites, zones) == "America/New_York", "3 phones there, 2 at the annex, whichever id sorts first"
    annex = _doc([low, high], [("101", high), ("200", low)], [("150", low)])
    assert console._main(annex, sites, zones) == "America/Chicago"
    tie = _doc([low, high], [("101", high), ("200", low)])
    assert console._main(tie, sites, zones) == "America/Chicago", "a tie: the document's sites in its stored order"
    moon = _doc([third, high], [("101", third), ("102", third), ("200", high)])
    assert console._main(moon, sites, zones) == "America/New_York", "a timezone the feed cannot name is never the default"
    assert console._main(None, sites, zones) == "America/Chicago", "no document: the sites by id"
    assert console._main(None, sites, {}) == "UTC"
