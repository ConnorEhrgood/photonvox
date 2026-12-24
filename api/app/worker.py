"""Background jobs. `python -m app.worker` runs them; keep it a single process.

Two loops, each a thread of its own, so an engine that does not answer never holds up who may do what (December audit VOX-A-5: one loop did
everything in turn, and a publish that hung held the sign-outs behind it):

- **access**: keep the directory copy current (a periodic pull, so a lost notice delays a change and never loses it) and publish our role catalog
  to the directory; keep each engine's vox-gateway current (pushes every tick; the sweep every five minutes: docs/A1-PLAN.md §8.4); and watch the
  monitor (its own service, `python -m app.monitor`, which collects the engines' status) and that copy: staff are emailed when either stops
  (app/monitor/watchdog.py, every minute).
- **engines**: publish queued phone-system versions (with the post-publish check) and put back what a failed one could not; look for hand edits on
  the engines; email open 911 address requests to carriers; finish Telnyx's orders and 911 registrations (a minute's sweep); add and remove phones
  in GDMS and keep their status (Step 4). One thread, one engine write at a time.

The main thread watches the two: a job that runs past its loop's limit (every wait inside it is bounded, so it should not), or a loop that died,
ends the process, and Docker starts it again. Later steps add the fraud breaker.
"""
from __future__ import annotations

import logging
import os
import threading
import time
from pathlib import Path
from typing import Any, Callable, Dict, Optional, Tuple

from app import emergency, sync
from app.buttons import service as buttons
from app.carrier import sweep as carrier_sweep
from app.phones import enroll
from app.config import settings
from app.db import SystemSession
from app.deps import get_directory
from app.engine import service
from app.gateway import sync as gateway
from app.models import utcnow
from app.monitor import watchdog

log = logging.getLogger("photonvox.worker")

TICK_S = 15
PUBLISH_RETRY_S = 600
DRIFT_EVERY_S = 300
GATEWAY_SWEEP_EVERY_S = 300
CARRIER_SWEEP_EVERY_S = 60
# The longest one job may run before the process is ended: a publish with its backup and a queue behind it takes minutes, the access loop's
# waits are seconds each.
LIMIT_S = {"engines": 3600.0, "access": 900.0}
FRESH_S = 60                   # the heartbeat file is touched while both loops completed a pass this recently
HEARTBEAT_FILE = os.environ.get("WORKER_HEARTBEAT_FILE", "/tmp/worker.ok")   # the container healthcheck reads its age


_running: Dict[str, Tuple[str, float]] = {}         # loop -> (the job it is in, since when)


def run_job(what: str, job: Callable[[Any], Any]) -> Any:
    """Run one job in a session of its own. A job that fails, or leaves its transaction broken, cannot take the next job down with it."""
    loop = threading.current_thread().name
    _running[loop] = (what, time.monotonic())
    try:
        with SystemSession() as db:
            try:
                return job(db)
            except Exception:  # noqa: BLE001 - housekeeping must never take the worker down
                log.exception("%s failed", what)
                db.rollback()
                return None
    finally:
        _running.pop(loop, None)


def engine_jobs(state: dict, now: float, connect: service.Connect = service.connect, make: gateway.Make = gateway.HttpGateway) -> None:
    """Publishing first, every tick (an integrator is waiting), and the gateways' due pushes if it published (a user it removed loses their
    devices now, not at the access loop's next tick); hand edits every few minutes; carrier requests every tick."""
    interrupted = run_job("interrupted publishes", service.recover_interrupted)
    if interrupted:
        log.warning("marked %d interrupted publish(es) failed", interrupted)
    published = run_job("publish", lambda db: service.publish_queued(db, connect))
    if published:
        log.info("published %d version(s)", published)
        run_job("gateway registry", lambda db: gateway.push_due(db, make))
    run_job("put back", lambda db: service.retry_put_backs(db, connect))
    run_job("carrier requests", emergency.send_open)
    if now - state.get("carrier_sweep", float("-inf")) >= CARRIER_SWEEP_EVERY_S:       # Telnyx's orders and 911 registrations (docs/TELNYX.md)
        state["carrier_sweep"] = now
        run_job("carrier sweep", lambda db: carrier_sweep.run(db))
    # Phones (Step 4): enrollments whose time has come (a new user's publish, just above, lets its phone go on at once), then status.
    run_job("enrollment", lambda db: enroll.run_due(db, connect=connect))
    run_job("phone status", lambda db: enroll.refresh_status(db, connect=connect))
    run_job("phone buttons", buttons.run_due)          # only what somebody confirmed for a phone, and nothing while PHONE_BUTTONS is empty
    if now - state.get("drift", float("-inf")) >= DRIFT_EVERY_S:
        state["drift"] = now
        run_job("drift", lambda db: service.check_all_drift(db, connect))


def access_jobs(state: dict, now: float, make: gateway.Make = gateway.HttpGateway) -> None:
    """The gateways (a sign-out must reach them within seconds): due pushes every tick, the sweep every five minutes. The directory copy every few
    minutes, and the role catalog when it changed."""
    if now - state.get("watchdog", float("-inf")) >= watchdog.CHECK_EVERY_S:
        state["watchdog"] = now
        run_job("monitor watchdog", lambda db: watchdog.check(db, state, utcnow()))
    run_job("gateway registry", lambda db: gateway.push_due(db, make))
    if now - state.get("gateway_sweep", float("-inf")) >= GATEWAY_SWEEP_EVERY_S:
        state["gateway_sweep"] = now
        run_job("gateway sweep", lambda db: gateway.sweep(db, make))
    directory = get_directory()
    if directory is None:
        return
    if now - state.get("pull", float("-inf")) >= settings.directory_pull_every_s:
        state["pull"] = now
        result = run_job("directory pull", lambda db: sync.pull(db, directory, utcnow()))
        if result is not None and result.applied:
            log.info("directory: applied %d change(s)", result.applied)
            run_job("gateway registry", lambda db: gateway.push_due(db, make))       # the sign-outs it brought
    if now >= state.get("publish", float("-inf")):
        sent = run_job("role catalog", lambda db: sync.publish_roles(db, directory))
        # Until the directory has accepted the catalog, try again in ten minutes; after that the hash makes an hourly check free.
        state["publish"] = now + (PUBLISH_RETRY_S if sent is None else 3600)
        if sent:
            log.info("directory: published the role catalog")


LOOPS: Dict[str, Callable[[dict, float], None]] = {"engines": engine_jobs, "access": access_jobs}


def loop(name: str, passed: Dict[str, float], stop: threading.Event) -> None:
    """One loop's thread: its jobs, a tick apart, for as long as the process lives."""
    state: dict = {}
    while not stop.is_set():
        LOOPS[name](state, time.monotonic())
        passed[name] = time.monotonic()
        stop.wait(TICK_S)


def trouble(threads: Dict[str, threading.Thread], now: float) -> Optional[str]:
    """Why the process should be ended and started again, or None: a loop that died, or a job past its loop's limit."""
    for name, t in threads.items():
        if not t.is_alive():
            return f"the {name} loop has stopped"
        what, since = _running.get(name, ("", now))
        if now - since > LIMIT_S[name]:
            return f"{what} has run for {int(now - since)} s in the {name} loop"
    return None


def check_config() -> None:
    """The worker refuses to start on an unsafe production configuration, as the API does."""
    problem = settings.production_safe()
    if problem:
        raise RuntimeError(f"Unsafe production configuration: {problem}")
    problem = settings.alerts_problem()          # MONITOR_ALERTS=on with no Postmark token, in any environment
    if problem:
        raise RuntimeError(f"Unsafe alert configuration: {problem}")


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    check_config()
    passed: Dict[str, float] = {}
    stop = threading.Event()
    threads = {name: threading.Thread(target=loop, args=(name, passed, stop), name=name, daemon=True) for name in LOOPS}
    for t in threads.values():
        t.start()
    try:
        while True:
            time.sleep(TICK_S)
            now = time.monotonic()
            why = trouble(threads, now)
            if why is not None:
                log.critical("%s: ending the worker, to be started again", why)
                logging.shutdown()
                os._exit(1)              # not sys.exit: a thread stuck in a call must not hold the process
            if all(now - passed.get(name, float("-inf")) <= FRESH_S for name in LOOPS):
                try:
                    Path(HEARTBEAT_FILE).touch()
                except OSError:
                    log.exception("could not write the heartbeat file")
    finally:
        stop.set()


if __name__ == "__main__":  # pragma: no cover
    main()
