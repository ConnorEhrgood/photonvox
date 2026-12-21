"""Background jobs. `python -m app.worker` runs them; keep it a single process.

Now: keep the directory copy current (a periodic pull, so a lost notice delays a change and never loses it) and publish our role catalog to the
directory; keep each engine's vox-gateway current (pushes first, every tick; the sweep every five minutes: docs/A1-PLAN.md §8.4); publish
queued phone-system versions (with the post-publish check); look for hand edits on the engines; email open 911 address requests to carriers;
finish Telnyx's orders and 911 registrations (a minute's sweep);
add and remove phones in GDMS and keep their status (Step 4); and watch the monitor (its own service, `python -m app.monitor`, which collects
the engines' status): staff are emailed when it stops (app/monitor/watchdog.py, every minute). Later steps add the fraud breaker.
"""
from __future__ import annotations

import logging
import os
import time
from pathlib import Path
from typing import Any, Callable

from app import emergency, sync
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
HEARTBEAT_FILE = os.environ.get("WORKER_HEARTBEAT_FILE", "/tmp/worker.ok")   # the container healthcheck reads its age


def run_job(what: str, job: Callable[[Any], Any]) -> Any:
    """Run one job in a session of its own. A job that fails, or leaves its transaction broken, cannot take the next job down with it."""
    with SystemSession() as db:
        try:
            return job(db)
        except Exception:  # noqa: BLE001 - housekeeping must never take the worker down
            log.exception("%s failed", what)
            db.rollback()
            return None


def engine_jobs(state: dict, now: float, connect: service.Connect = service.connect, make: gateway.Make = gateway.HttpGateway) -> None:
    """The gateways first (a sign-out must reach them within seconds, and a publish can hold a tick for minutes): due pushes every tick, the
    sweep every five minutes. Then publishing, every tick (an integrator is waiting), and the gateways again if it published (a user it
    removed loses their devices now, not a tick later); hand edits every few minutes; carrier requests every tick."""
    run_job("gateway registry", lambda db: gateway.push_due(db, make))
    if now - state.get("gateway_sweep", float("-inf")) >= GATEWAY_SWEEP_EVERY_S:
        state["gateway_sweep"] = now
        run_job("gateway sweep", lambda db: gateway.sweep(db, make))
    interrupted = run_job("interrupted publishes", service.recover_interrupted)
    if interrupted:
        log.warning("marked %d interrupted publish(es) failed", interrupted)
    published = run_job("publish", lambda db: service.publish_queued(db, connect))
    if published:
        log.info("published %d version(s)", published)
        run_job("gateway registry", lambda db: gateway.push_due(db, make))
    run_job("carrier requests", emergency.send_open)
    if now - state.get("carrier_sweep", float("-inf")) >= CARRIER_SWEEP_EVERY_S:       # Telnyx's orders and 911 registrations (docs/TELNYX.md)
        state["carrier_sweep"] = now
        run_job("carrier sweep", lambda db: carrier_sweep.run(db))
    # Phones (Step 4): enrollments whose time has come (a new user's publish, just above, lets its phone go on at once), then status.
    run_job("enrollment", lambda db: enroll.run_due(db, connect=connect))
    run_job("phone status", lambda db: enroll.refresh_status(db, connect=connect))
    if now - state.get("drift", float("-inf")) >= DRIFT_EVERY_S:
        state["drift"] = now
        run_job("drift", lambda db: service.check_all_drift(db, connect))


def tick(state: dict, clock: Callable[[], float] = time.monotonic, connect: service.Connect = service.connect,
         make: gateway.Make = gateway.HttpGateway) -> None:
    """One pass: whatever is due. `state` remembers when each job last ran."""
    now = clock()
    if now - state.get("watchdog", float("-inf")) >= watchdog.CHECK_EVERY_S:      # first: a long publish must not hold it off
        state["watchdog"] = now
        run_job("monitor watchdog", lambda db: watchdog.check(db, state, utcnow()))
    engine_jobs(state, now, connect, make)
    directory = get_directory()
    if directory is None:
        return
    if now - state.get("pull", float("-inf")) >= settings.directory_pull_every_s:
        state["pull"] = now
        result = run_job("directory pull", lambda db: sync.pull(db, directory, utcnow()))
        if result is not None and result.applied:
            log.info("directory: applied %d change(s)", result.applied)
    if now >= state.get("publish", float("-inf")):
        sent = run_job("role catalog", lambda db: sync.publish_roles(db, directory))
        # Until the directory has accepted the catalog, try again in ten minutes; after that the hash makes an hourly check free.
        state["publish"] = now + (PUBLISH_RETRY_S if sent is None else 3600)
        if sent:
            log.info("directory: published the role catalog")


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
    state: dict = {}
    while True:
        tick(state)
        try:
            Path(HEARTBEAT_FILE).touch()
        except OSError:
            log.exception("could not write the heartbeat file")
        time.sleep(TICK_S)


if __name__ == "__main__":  # pragma: no cover
    main()
