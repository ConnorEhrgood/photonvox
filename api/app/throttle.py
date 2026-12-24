from __future__ import annotations

import ipaddress
import threading
import time
from collections import defaultdict, deque
from typing import Callable, Deque, Dict

from fastapi import HTTPException, Request, status


def client_key(request: Request) -> str:
    """Who a request counts against."""
    return near(request.client.host if request.client else "unknown")


def near(host: str) -> str:
    """An address as one place: an IPv6 address is a whole /64 (a home or a carrier hands one person 2^64 of them), so group by prefix."""
    try:
        ip = ipaddress.ip_address(host.split("%")[0])
    except ValueError:
        return host
    if ip.version == 6:
        return str(ipaddress.ip_network(f"{ip}/64", strict=False))
    return host


class Throttle:
    """Sliding-window limiter, in memory (per process). Enough to stop code-guessing against the
    pairing endpoint; put a shared limiter (Redis/proxy) in front when running several workers.

    Thread-safe: FastAPI runs sync routes in its threadpool, so one throttle is asked from several threads at once. Each `allow()` holds
    the throttle's lock from reading the clock to recording the hit (the sweep included). Without it the sweep's walk over the keys
    raised "dictionary changed size during iteration" (or KeyError, two threads deleting one key) while another thread added a key, two
    threads could drop the same aged-out hit (losing a hit still in the window, or popping an empty deque), and a hit could be recorded
    in a key's deque that the sweep had just removed: a 500, or a request let through past the limit (tests/unit/test_throttle.py)."""

    def __init__(self, limit: int, window_s: float, clock: Callable[[], float] = time.monotonic) -> None:
        self.limit, self.window_s, self.clock = limit, window_s, clock
        self.hits: Dict[str, Deque[float]] = defaultdict(deque)
        self._next_sweep = 0.0
        self._lock = threading.Lock()

    def _sweep(self, now: float) -> None:
        """Forget keys whose window has emptied: keys can be chosen by a stranger (a token they made up), so they must not accumulate.
        Called with the lock held."""
        if now < self._next_sweep and len(self.hits) < 50_000:
            return
        self._next_sweep = now + self.window_s
        for k in [k for k, q in self.hits.items() if not q or now - q[-1] > self.window_s]:
            del self.hits[k]

    def allow(self, key: str) -> bool:
        with self._lock:
            now = self.clock()
            self._sweep(now)
            q = self.hits[key]
            while q and now - q[0] > self.window_s:
                q.popleft()
            if len(q) >= self.limit:
                return False
            q.append(now)
            return True

    def full(self, key: str) -> bool:
        """Whether the key has used up its limit, without counting this look."""
        with self._lock:
            now = self.clock()
            return sum(now - t <= self.window_s for t in self.hits.get(key, ())) >= self.limit

    def check(self, request: Request) -> None:
        if not self.allow(client_key(request)):
            raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "Too many attempts")
